"""
Phase 4.2 Reusable Workflow Execution Engine
----------------------------------------------
Coordinates persistent multi-step operational workflows with:
- Strict state-machine transition validation (no illegal restarts/bypasses).
- Timeout-isolated worker SQLAlchemy Sessions (Phase 3.1 pattern).
- Optimistic version locking preventing concurrent double execution.
- Safe declarative step registry (ZERO eval/exec/shell/SQL).
- Explicit `approval_required` pause point for Phase 4.3 human approvals.
- Commit-before-broadcast WebSocket events & append-only DecisionAuditLog.
- Startup recovery of interrupted `running` instances.
"""
import concurrent.futures
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Optional

import pandas as pd
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.agents.runtime import AGENT_REGISTRY, ensure_agents_seeded, run_agent
from app.models.ai import Recommendation
from app.models.user import Outlet, Role, User
from app.models.workflows import (
    WorkflowDefinition, WorkflowInstance, WorkflowStep, WorkflowStepExecution,
)
from app.services.audit_trail import record_audit_event
from app.services.data_validation import SCHEMAS as VALIDATION_SCHEMAS, validate_dataset
from app.services.notifications import build_dedup_key, create_notification_idempotent
from app.services.realtime import broker, sanitize_payload

logger = logging.getLogger("franchiseops.workflows")

MAX_STEPS_PER_RUN = 50

ALLOWED_STEP_TYPES = frozenset({
    "agent_execution",
    "recommendation_update",
    "internal_notification",
    "condition",
    "data_validation",
    "approval_required",
    "action_execution",
})

ALLOWED_CONDITION_OPS = frozenset({"eq", "ne", "gt", "gte", "lt", "lte", "in", "exists", "truthy"})

ALLOWED_RECOMMENDATION_AUTO_STATUSES = frozenset({"open", "proposed", "in_progress", "dismissed"})

INSTANCE_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"pending", "running", "cancelled", "expired"}),
    "pending": frozenset({"running", "paused", "cancelled", "expired"}),
    "running": frozenset({"paused", "completed", "failed", "cancelled", "expired"}),
    "paused": frozenset({"pending", "running", "completed", "failed", "cancelled", "expired"}),
    "failed": frozenset({"pending", "running", "cancelled"}),
    "completed": frozenset(),
    "cancelled": frozenset(),
    "expired": frozenset(),
}

STEP_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"running", "skipped", "cancelled", "failed"}),
    "running": frozenset({"completed", "failed", "retrying", "cancelled"}),
    "retrying": frozenset({"running", "failed", "cancelled"}),
    "completed": frozenset(),
    "failed": frozenset({"retrying", "running"}),
    "skipped": frozenset(),
    "cancelled": frozenset(),
}


class WorkflowError(RuntimeError):
    """Base error for workflow validation/execution issues."""


class WorkflowTransitionError(WorkflowError):
    """Raised on illegal workflow or step state transitions (maps to HTTP 409)."""


class WorkflowCancelledError(WorkflowError):
    """Raised when a workflow step observes cancellation before committing."""


def _validate_instance_transition(current: str, target: str) -> None:
    if target not in INSTANCE_TRANSITIONS.get(current, frozenset()):
        raise WorkflowTransitionError(f"Invalid workflow transition: '{current}' -> '{target}'.")


def _resolve_field(data: dict[str, Any], path: str) -> tuple[bool, Any]:
    """Safely walks a dot-separated dictionary path without eval/getattr."""
    cur: Any = data
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return False, None
    return True, cur


def validate_step_definitions(steps: list[dict[str, Any]]) -> None:
    """Validates workflow definition step configs safely before persistence."""
    if not steps:
        raise WorkflowError("Workflow definition must contain at least one step.")

    keys = set()
    for s in steps:
        sk = s.get("step_key", "").strip()
        if not sk or sk in keys:
            raise WorkflowError(f"Duplicate or empty step_key '{sk}'.")
        keys.add(sk)

    for s in steps:
        st = s.get("step_type")
        cfg = s.get("configuration") or {}
        if st not in ALLOWED_STEP_TYPES:
            raise WorkflowError(f"Unsupported step_type '{st}'. Allowed: {sorted(ALLOWED_STEP_TYPES)}")
        if not isinstance(cfg, dict):
            raise WorkflowError(f"Step '{s['step_key']}' configuration must be a JSON object.")

        if st == "agent_execution":
            ak = cfg.get("agent_key")
            if ak not in AGENT_REGISTRY:
                raise WorkflowError(f"Unknown agent_key '{ak}' in step '{s['step_key']}'.")
        elif st == "data_validation":
            dt = cfg.get("dataset_type")
            if dt not in VALIDATION_SCHEMAS:
                raise WorkflowError(f"Unknown dataset_type '{dt}' in step '{s['step_key']}'.")
        elif st == "condition":
            op = cfg.get("op")
            if op not in ALLOWED_CONDITION_OPS:
                raise WorkflowError(f"Unsupported condition op '{op}' in step '{s['step_key']}'.")
            if not isinstance(cfg.get("field"), str) or not cfg.get("field"):
                raise WorkflowError(f"Condition step '{s['step_key']}' requires a non-empty 'field' string.")
            for branch in ("on_true", "on_false"):
                target = cfg.get(branch)
                if target is not None and target not in keys:
                    raise WorkflowError(f"Condition branch '{branch}' references unknown step_key '{target}'.")
        elif st == "recommendation_update":
            new_st = cfg.get("status")
            if new_st not in ALLOWED_RECOMMENDATION_AUTO_STATUSES:
                raise WorkflowError(
                    f"Step '{s['step_key']}' cannot set recommendation status to '{new_st}'. "
                    f"Allowed automated statuses: {sorted(ALLOWED_RECOMMENDATION_AUTO_STATUSES)}"
                )
        elif st == "internal_notification":
            if not cfg.get("title"):
                raise WorkflowError(f"Notification step '{s['step_key']}' requires a 'title'.")
        elif st == "action_execution":
            from app.services.action_registry import ACTION_REGISTRY, ActionValidationError, validate_action_payload
            at = cfg.get("action_type")
            if at not in ACTION_REGISTRY:
                raise WorkflowError(f"Unknown action_type '{at}' in step '{s['step_key']}'.")
            raw_payload = cfg.get("payload")
            if not isinstance(raw_payload, dict):
                raise WorkflowError(f"action_execution step '{s['step_key']}' requires a JSON object 'payload'.")
            try:
                validate_action_payload(at, raw_payload)
            except ActionValidationError as exc:
                raise WorkflowError(f"Invalid payload in step '{s['step_key']}': {exc}") from exc

        nxt = s.get("next_step_key")
        if nxt is not None and nxt not in keys:
            raise WorkflowError(f"Step '{s['step_key']}' next_step_key '{nxt}' does not exist.")


# ---------------------------------------------------------------------------
# Step Execution Context & Safe Handler Registry
# ---------------------------------------------------------------------------

@dataclass
class StepContext:
    db: Session
    instance_id: int
    correlation_id: str
    outlet_id: Optional[int]
    recommendation_id: Optional[int]
    step_key: str
    step_config: dict[str, Any]
    workflow_context: dict[str, Any]
    cancelled: threading.Event = field(default_factory=threading.Event)
    pending_ws_events: list[dict[str, Any]] = field(default_factory=list)

    def check_cancelled(self) -> None:
        if self.cancelled.is_set():
            raise WorkflowCancelledError("Step cancelled after timeout or workflow cancellation.")

    def queue_event(self, event_type: str, payload: dict[str, Any], target_user_id: Optional[int] = None) -> None:
        self.pending_ws_events.append({
            "event_type": event_type,
            "payload": payload,
            "outlet_id": self.outlet_id,
            "source": f"workflow:{self.instance_id}",
            "correlation_id": self.correlation_id,
            "target_user_id": target_user_id,
        })


def _handle_agent_execution(ctx: StepContext) -> dict[str, Any]:
    ctx.check_cancelled()
    agent_key = ctx.step_config["agent_key"]
    ensure_agents_seeded(ctx.db)
    ex = run_agent(
        ctx.db,
        agent_key,
        trigger_type="event",
        outlet_id=ctx.outlet_id,
        correlation_id=ctx.correlation_id,
        timeout_seconds=ctx.step_config.get("agent_timeout_seconds"),
        max_retries=ctx.step_config.get("agent_max_retries"),
    )
    if ex.status == "failed":
        raise WorkflowError(f"Agent '{agent_key}' failed: {ex.error_message}")
    return {
        "agent_key": agent_key,
        "execution_id": ex.id,
        "status": ex.status,
        "summary": ex.summary,
        "alerts_created": ex.alerts_created,
        "recommendations_created": ex.recommendations_created,
    }


def _handle_recommendation_update(ctx: StepContext) -> dict[str, Any]:
    ctx.check_cancelled()
    rec_id = ctx.step_config.get("recommendation_id") or ctx.recommendation_id
    if not rec_id:
        raise WorkflowError("No recommendation_id linked to update.")
    rec = ctx.db.query(Recommendation).filter(Recommendation.id == int(rec_id)).first()
    if not rec:
        raise WorkflowError(f"Recommendation #{rec_id} not found.")
    if ctx.outlet_id is not None and rec.outlet_id is not None and rec.outlet_id != ctx.outlet_id:
        raise WorkflowError("Recommendation outlet does not match workflow outlet.")
    new_status = ctx.step_config["status"]
    if new_status not in ALLOWED_RECOMMENDATION_AUTO_STATUSES:
        raise WorkflowError(f"Disallowed automated recommendation status '{new_status}'.")
    prev = rec.status
    rec.status = new_status
    ctx.db.flush()
    record_audit_event(
        ctx.db,
        entity_type="recommendation",
        entity_id=rec.id,
        event_name="recommendation.status_changed",
        actor_type="system",
        actor_label=f"workflow:{ctx.instance_id}",
        outlet_id=rec.outlet_id,
        correlation_id=ctx.correlation_id,
        from_state=prev,
        to_state=new_status,
        reason=ctx.step_config.get("reason") or f"Updated by workflow step '{ctx.step_key}'",
    )
    ctx.queue_event(
        "recommendation.updated",
        {"id": rec.id, "title": rec.title, "status": rec.status, "previous_status": prev},
    )
    return {"recommendation_id": rec.id, "from_state": prev, "to_state": new_status}


def _handle_internal_notification(ctx: StepContext) -> dict[str, Any]:
    ctx.check_cancelled()
    title = str(ctx.step_config["title"])[:255]
    message = str(ctx.step_config.get("message") or f"Workflow #{ctx.instance_id} step '{ctx.step_key}' notification.")
    severity = str(ctx.step_config.get("severity") or "medium")
    role_filter = ctx.step_config.get("target_role")

    query = ctx.db.query(User).join(Role).filter(User.is_active.is_(True))
    if role_filter:
        query = query.filter(Role.name == role_filter)
    else:
        query = query.filter(Role.name == "admin")
    targets = query.all()

    if ctx.outlet_id is not None and not role_filter:
        outlet = ctx.db.query(Outlet).filter(Outlet.id == ctx.outlet_id).first()
        if outlet:
            rms = ctx.db.query(User).join(Role).filter(
                Role.name == "regional_manager", User.region == outlet.region, User.is_active.is_(True),
            ).all()
            oms = ctx.db.query(User).join(Role).filter(
                Role.name == "outlet_manager", User.outlet_id == outlet.id, User.is_active.is_(True),
            ).all()
            targets.extend(rms + oms)

    seen_ids: set[int] = set()
    created_count = 0
    for user in targets:
        if user.id in seen_ids:
            continue
        seen_ids.add(user.id)
        dk = build_dedup_key(
            user_id=user.id,
            event_type=f"wf.{ctx.instance_id}.{ctx.step_key}",
            outlet_id=ctx.outlet_id,
            window_seconds=3600,
        )
        notif, created = create_notification_idempotent(
            ctx.db,
            user_id=user.id,
            outlet_id=ctx.outlet_id,
            severity=severity,
            dedup_key=dk,
            title=title,
            message=message,
        )
        if created and notif is not None:
            created_count += 1
            ctx.queue_event(
                "notification.created",
                {"id": notif.id, "title": title, "severity": severity, "message": message},
                target_user_id=user.id,
            )
    return {"notifications_created": created_count, "recipients_evaluated": len(seen_ids)}


def _handle_condition(ctx: StepContext) -> dict[str, Any]:
    ctx.check_cancelled()
    field_path = ctx.step_config["field"]
    op = ctx.step_config["op"]
    expected = ctx.step_config.get("value")
    exists, actual = _resolve_field(ctx.workflow_context, field_path)

    matched = False
    if op == "exists":
        matched = exists and actual is not None
    elif op == "truthy":
        matched = bool(actual)
    elif op == "eq":
        matched = exists and actual == expected
    elif op == "ne":
        matched = (not exists) or (actual != expected)
    elif op == "in":
        matched = exists and isinstance(expected, (list, tuple, set)) and actual in expected
    elif exists and actual is not None and expected is not None:
        if op == "gt":
            matched = actual > expected
        elif op == "gte":
            matched = actual >= expected
        elif op == "lt":
            matched = actual < expected
        elif op == "lte":
            matched = actual <= expected

    next_key = ctx.step_config.get("on_true") if matched else ctx.step_config.get("on_false")
    return {"field": field_path, "op": op, "actual": actual, "matched": bool(matched), "next_step_key": next_key}


def _handle_data_validation(ctx: StepContext) -> dict[str, Any]:
    ctx.check_cancelled()
    dataset_type = ctx.step_config["dataset_type"]
    rows = ctx.step_config.get("rows")
    if rows is None:
        _, rows = _resolve_field(ctx.workflow_context, "input.rows")
    if not isinstance(rows, list) or len(rows) == 0:
        raise WorkflowError("data_validation step requires non-empty 'rows' in config or input.rows.")
    df = pd.DataFrame(rows)
    res = validate_dataset(df, dataset_type)
    # Remove any non-JSON-serializable pandas artifacts defensively
    return sanitize_payload(res)


STEP_HANDLERS: dict[str, Callable[[StepContext], dict[str, Any]]] = {
    "agent_execution": _handle_agent_execution,
    "recommendation_update": _handle_recommendation_update,
    "internal_notification": _handle_internal_notification,
    "condition": _handle_condition,
    "data_validation": _handle_data_validation,
    # 'approval_required' is handled directly by the orchestrator loop (pauses cleanly).
}


# ---------------------------------------------------------------------------
# Lifecycle Operations
# ---------------------------------------------------------------------------

def create_workflow_instance(
    db: Session,
    *,
    definition: WorkflowDefinition,
    initiated_by: Optional[int],
    outlet_id: Optional[int] = None,
    recommendation_id: Optional[int] = None,
    input_data: Optional[dict[str, Any]] = None,
    idempotency_key: Optional[str] = None,
    expires_at: Optional[datetime] = None,
) -> tuple[WorkflowInstance, bool]:
    """
    Creates a persistent WorkflowInstance (or returns existing when
    `idempotency_key` matches). Returns `(instance, created)`.
    """
    if not definition.is_active:
        raise WorkflowError(f"Workflow definition '{definition.key}' v{definition.version} is inactive.")

    if idempotency_key:
        existing = db.query(WorkflowInstance).filter(
            WorkflowInstance.idempotency_key == idempotency_key,
        ).first()
        if existing:
            return existing, False

    corr_id = uuid.uuid4().hex
    rec: Optional[Recommendation] = None
    if recommendation_id is not None:
        rec = db.query(Recommendation).filter(Recommendation.id == recommendation_id).first()
        if not rec:
            raise WorkflowError(f"Recommendation #{recommendation_id} not found.")
        if outlet_id is not None and rec.outlet_id is not None and rec.outlet_id != outlet_id:
            raise WorkflowError("outlet_id does not match the linked recommendation's outlet.")
        outlet_id = outlet_id if outlet_id is not None else rec.outlet_id
        corr_id = rec.correlation_id or corr_id

    first_step = definition.steps[0].step_key if definition.steps else None
    inst = WorkflowInstance(
        workflow_definition_id=definition.id,
        recommendation_id=recommendation_id,
        outlet_id=outlet_id,
        correlation_id=corr_id,
        idempotency_key=idempotency_key,
        initiated_by=initiated_by,
        status="draft",
        current_step=first_step,
        input_data_json=sanitize_payload(input_data or {}),
        result_data_json={"steps": {}},
        expires_at=expires_at,
        version=1,
    )
    try:
        db.add(inst)
        db.flush()
    except IntegrityError:
        db.rollback()
        if idempotency_key:
            existing = db.query(WorkflowInstance).filter(
                WorkflowInstance.idempotency_key == idempotency_key,
            ).first()
            if existing:
                return existing, False
        raise

    if rec is not None and rec.status == "open":
        rec.status = "proposed"
        record_audit_event(
            db,
            entity_type="recommendation",
            entity_id=rec.id,
            event_name="recommendation.proposed",
            actor_type="user" if initiated_by else "system",
            actor_label=f"user:{initiated_by}" if initiated_by else "system",
            actor_user_id=initiated_by,
            outlet_id=rec.outlet_id,
            correlation_id=corr_id,
            from_state="open",
            to_state="proposed",
            metadata={"workflow_instance_id": inst.id},
        )

    record_audit_event(
        db,
        entity_type="workflow",
        entity_id=inst.id,
        event_name="workflow.created",
        actor_type="user" if initiated_by else "system",
        actor_label=f"user:{initiated_by}" if initiated_by else "system",
        actor_user_id=initiated_by,
        outlet_id=outlet_id,
        correlation_id=corr_id,
        from_state=None,
        to_state="draft",
        metadata={
            "definition_key": definition.key,
            "definition_version": definition.version,
            "recommendation_id": recommendation_id,
        },
    )
    db.commit()
    db.refresh(inst)

    broker.publish(
        "workflow.created",
        {
            "id": inst.id,
            "definition_key": definition.key,
            "definition_version": definition.version,
            "status": inst.status,
            "recommendation_id": recommendation_id,
            "current_step": inst.current_step,
        },
        outlet_id=inst.outlet_id,
        source=f"workflow:{inst.id}",
        correlation_id=inst.correlation_id,
    )
    return inst, True


def _claim_running(db: Session, inst: WorkflowInstance, actor_user_id: Optional[int], event_name: str) -> None:
    """Atomically transitions instance -> running via optimistic version check."""
    _validate_instance_transition(inst.status, "running")
    prev_status = inst.status
    expected_ver = inst.version
    now = datetime.now(timezone.utc)
    updated = (
        db.query(WorkflowInstance)
        .filter(WorkflowInstance.id == inst.id, WorkflowInstance.version == expected_ver)
        .update(
            {
                WorkflowInstance.status: "running",
                WorkflowInstance.started_at: inst.started_at or now,
                WorkflowInstance.error_details: None,
                WorkflowInstance.version: expected_ver + 1,
            },
            synchronize_session=False,
        )
    )
    if updated != 1:
        db.rollback()
        raise WorkflowTransitionError("Workflow state changed concurrently; reload and retry.")

    record_audit_event(
        db,
        entity_type="workflow",
        entity_id=inst.id,
        event_name=event_name,
        actor_type="user" if actor_user_id else "system",
        actor_label=f"user:{actor_user_id}" if actor_user_id else "system",
        actor_user_id=actor_user_id,
        outlet_id=inst.outlet_id,
        correlation_id=inst.correlation_id,
        from_state=prev_status,
        to_state="running",
    )
    db.commit()
    db.refresh(inst)

    broker.publish(
        event_name,
        {"id": inst.id, "status": "running", "current_step": inst.current_step, "previous_status": prev_status},
        outlet_id=inst.outlet_id,
        source=f"workflow:{inst.id}",
        correlation_id=inst.correlation_id,
    )


def _execute_step_isolated(
    worker_session_factory: sessionmaker,
    instance_id: int,
    correlation_id: str,
    outlet_id: Optional[int],
    recommendation_id: Optional[int],
    step: WorkflowStep,
    wf_context: dict[str, Any],
) -> tuple[bool, Optional[dict[str, Any]], list[dict[str, Any]], Optional[str]]:
    """
    Runs a single workflow step inside an independent worker SQLAlchemy Session
    with timeout enforcement and atomic commit-vs-timeout coordination.
    """
    handler = STEP_HANDLERS.get(step.step_type)
    if handler is None:
        return False, None, [], f"Unsupported step_type '{step.step_type}'."

    cancel_event = threading.Event()
    state_lock = threading.Lock()
    state = {"timed_out": False, "committed": False}

    def _worker():
        worker_db = worker_session_factory()
        sctx = StepContext(
            db=worker_db,
            instance_id=instance_id,
            correlation_id=correlation_id,
            outlet_id=outlet_id,
            recommendation_id=recommendation_id,
            step_key=step.step_key,
            step_config=dict(step.configuration_json or {}),
            workflow_context=dict(wf_context),
            cancelled=cancel_event,
        )
        try:
            output = handler(sctx)
            sctx.check_cancelled()
            with state_lock:
                if state["timed_out"] or cancel_event.is_set():
                    worker_db.rollback()
                    return False, None, [], "Step cancelled after timeout."
                worker_db.commit()
                state["committed"] = True
            return True, output, list(sctx.pending_ws_events), None
        except WorkflowCancelledError as exc:
            worker_db.rollback()
            return False, None, [], str(exc)
        except Exception as exc:
            worker_db.rollback()
            logger.exception("Workflow %s step %s failed", instance_id, step.step_key)
            return False, None, [], str(exc)
        finally:
            worker_db.close()

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    timeout_s = max(1.0, float(step.timeout_seconds or 30))
    try:
        future = executor.submit(_worker)
        try:
            return future.result(timeout=timeout_s)
        except concurrent.futures.TimeoutError:
            cancel_event.set()
            with state_lock:
                already_committed = state["committed"]
                if not already_committed:
                    state["timed_out"] = True
            if already_committed:
                return future.result(timeout=5.0)
            executor.shutdown(wait=False, cancel_futures=True)
            return False, None, [], f"Step '{step.step_key}' exceeded timeout of {timeout_s}s."
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def run_workflow_instance(
    db: Session,
    instance_id: int,
    *,
    actor_user_id: Optional[int] = None,
    resume_from_step: Optional[str] = None,
) -> WorkflowInstance:
    inst = db.query(WorkflowInstance).filter(WorkflowInstance.id == instance_id).first()
    if not inst:
        raise WorkflowError(f"Workflow instance #{instance_id} not found.")

    event_name = "workflow.resumed" if inst.status == "paused" else "workflow.started"
    _claim_running(db, inst, actor_user_id, event_name)

    definition = db.query(WorkflowDefinition).filter(WorkflowDefinition.id == inst.workflow_definition_id).one()
    steps_ordered = sorted(definition.steps, key=lambda s: (s.sequence, s.id))
    step_by_key = {s.step_key: s for s in steps_ordered}

    result_data = dict(inst.result_data_json or {})
    step_outputs: dict[str, Any] = dict(result_data.get("steps") or {})
    wf_context = {"input": dict(inst.input_data_json or {}), "steps": step_outputs}

    if resume_from_step and resume_from_step in step_by_key:
        current_key: Optional[str] = resume_from_step
    elif inst.current_step and inst.current_step in step_by_key:
        current_key = inst.current_step
    else:
        current_key = steps_ordered[0].step_key if steps_ordered else None

    worker_session_factory = sessionmaker(bind=db.get_bind(), autocommit=False, autoflush=False)
    steps_executed = 0

    while current_key is not None:
        if steps_executed >= MAX_STEPS_PER_RUN:
            _finalize_instance(db, inst, "failed", error_details="Exceeded maximum step executions per run (loop guard).")
            return inst

        # Check cancellation/expiry between steps
        db.refresh(inst)
        if inst.status == "cancelled":
            return inst
        if inst.expires_at and datetime.now(timezone.utc) >= _as_utc(inst.expires_at):
            _finalize_instance(db, inst, "expired", error_details="Workflow expired before completing.")
            return inst

        step = step_by_key.get(current_key)
        if step is None:
            _finalize_instance(db, inst, "failed", error_details=f"Referenced step '{current_key}' not found.")
            return inst

        inst.current_step = step.step_key
        db.commit()

        # Phase 4.4 integration point: declarative `action_execution` step
        if step.step_type == "action_execution":
            from app.services.action_engine import create_action_record, execute_action
            from app.services.action_registry import get_action_spec

            cfg = step.configuration_json or {}
            action_type = cfg["action_type"]
            spec = get_action_spec(action_type)
            action_payload = dict(cfg.get("payload") or {})

            step_exec = WorkflowStepExecution(
                workflow_instance_id=inst.id,
                workflow_step_id=step.id,
                step_key=step.step_key,
                status="running",
                attempt_number=1,
                input_data_json=sanitize_payload({"action_type": action_type, "payload": action_payload}),
                started_at=datetime.now(timezone.utc),
            )
            db.add(step_exec)
            db.flush()

            action, _ = create_action_record(
                db,
                action_type=action_type,
                title=str(cfg.get("title") or f"{definition.name}: {step.name}"),
                description=str(cfg.get("description") or spec.description),
                payload=action_payload,
                requester_id=inst.initiated_by,
                outlet_id=inst.outlet_id,
                source_recommendation_id=inst.recommendation_id,
                source_workflow_instance_id=inst.id,
                source_workflow_step_execution_id=step_exec.id,
                correlation_id=inst.correlation_id,
                idempotency_key=f"wf:{inst.id}:step:{step.step_key}",
                auto_submit=True,
            )

            if action.status == "pending_approval":
                inst.status = "paused"
                inst.paused_at = datetime.now(timezone.utc)
                inst.result_data_json = {"steps": step_outputs}
                inst.version += 1
                step_exec.status = "pending"
                step_exec.output_data_json = {
                    "awaiting_approval": True,
                    "action_record_id": action.id,
                    "approval_request_id": action.approval_request_id,
                }
                record_audit_event(
                    db,
                    entity_type="workflow",
                    entity_id=inst.id,
                    event_name="workflow.paused",
                    actor_type="system",
                    actor_label="workflow_engine",
                    outlet_id=inst.outlet_id,
                    correlation_id=inst.correlation_id,
                    from_state="running",
                    to_state="paused",
                    reason=f"Action #{action.id} ('{action_type}') awaiting human approval.",
                    metadata={"action_record_id": action.id, "approval_request_id": action.approval_request_id},
                )
                db.commit()
                db.refresh(inst)
                broker.publish(
                    "workflow.paused",
                    {"id": inst.id, "status": "paused", "current_step": step.step_key, "action_record_id": action.id},
                    outlet_id=inst.outlet_id, source=f"workflow:{inst.id}", correlation_id=inst.correlation_id,
                )
                return inst

            # Low-risk auto-eligible action: execute & verify now
            done_action = execute_action(db, action.id, user=None)
            step_exec.completed_at = datetime.now(timezone.utc)
            if done_action.status == "completed":
                step_exec.status = "completed"
                step_exec.output_data_json = {"action_record_id": done_action.id, "status": done_action.status}
                step_outputs[step.step_key] = step_exec.output_data_json
                wf_context["steps"] = step_outputs
                inst.result_data_json = {"steps": step_outputs}
                db.commit()
                steps_executed += 1
                if step.next_step_key:
                    current_key = step.next_step_key
                else:
                    idx = next((i for i, s in enumerate(steps_ordered) if s.step_key == step.step_key), -1)
                    current_key = steps_ordered[idx + 1].step_key if (idx >= 0 and idx + 1 < len(steps_ordered)) else None
                continue
            else:
                step_exec.status = "failed"
                step_exec.error_details = f"Action #{done_action.id} failed ({done_action.status})."
                inst.result_data_json = {"steps": step_outputs}
                _finalize_instance(db, inst, "failed", error_details=step_exec.error_details)
                return inst

        # Phase 4.3 integration point: pause cleanly at approval_required steps
        # and create a policy-driven ApprovalRequest automatically.
        if step.step_type == "approval_required":
            step_exec = WorkflowStepExecution(
                workflow_instance_id=inst.id,
                workflow_step_id=step.id,
                step_key=step.step_key,
                status="pending",
                attempt_number=1,
                input_data_json=sanitize_payload(dict(wf_context)),
                output_data_json={"awaiting_approval": True},
                started_at=datetime.now(timezone.utc),
            )
            db.add(step_exec)
            db.flush()
            inst.status = "paused"
            inst.paused_at = datetime.now(timezone.utc)
            inst.result_data_json = {"steps": step_outputs}
            inst.version += 1
            record_audit_event(
                db,
                entity_type="workflow",
                entity_id=inst.id,
                event_name="workflow.paused",
                actor_type="system",
                actor_label="workflow_engine",
                outlet_id=inst.outlet_id,
                correlation_id=inst.correlation_id,
                from_state="running",
                to_state="paused",
                reason=f"Awaiting human approval at step '{step.step_key}'.",
                metadata={"step_key": step.step_key},
            )
            db.commit()
            db.refresh(inst)
            broker.publish(
                "workflow.paused",
                {"id": inst.id, "status": "paused", "current_step": step.step_key, "reason": "approval_required"},
                outlet_id=inst.outlet_id, source=f"workflow:{inst.id}", correlation_id=inst.correlation_id,
            )

            # Create & submit linked ApprovalRequest idempotently (does NOT auto-approve or resume)
            from decimal import Decimal
            from app.services.approval_engine import create_approval_request
            cfg = step.configuration_json or {}
            req_type = str(cfg.get("request_type") or definition.category or "default")
            est_cost_raw = cfg.get("estimated_cost")
            if est_cost_raw is None:
                _, est_cost_raw = _resolve_field(wf_context, "input.estimated_cost")
            est_cost = Decimal(str(est_cost_raw)) if est_cost_raw is not None else None
            approval_req, _ = create_approval_request(
                db,
                title=str(cfg.get("title") or f"{definition.name}: {step.name}"),
                description=str(cfg.get("description") or f"Workflow #{inst.id} paused at approval checkpoint '{step.step_key}'."),
                request_type=req_type,
                requested_by=inst.initiated_by,
                outlet_id=inst.outlet_id,
                recommendation_id=inst.recommendation_id,
                workflow_instance_id=inst.id,
                workflow_step_execution_id=step_exec.id,
                correlation_id=inst.correlation_id,
                risk_class=str(cfg.get("risk_class") or "approval_required"),
                severity=str(cfg.get("severity") or "medium"),
                estimated_cost=est_cost,
                payload_snapshot={"step_key": step.step_key, "input": wf_context.get("input", {})},
                idempotency_key=f"wf:{inst.id}:step:{step.step_key}",
                auto_submit=True,
            )
            step_exec.output_data_json = {
                "awaiting_approval": True,
                "approval_request_id": approval_req.id,
                "approval_request_number": approval_req.request_number,
            }
            db.commit()
            return inst

        # Execute step with retry policy inside isolated worker session
        max_attempts = max(1, int(step.retry_limit or 0) + 1)
        succeeded = False
        output: Optional[dict[str, Any]] = None
        buffered_events: list[dict[str, Any]] = []
        last_err: Optional[str] = None

        for attempt in range(1, max_attempts + 1):
            db.refresh(inst)
            if inst.status == "cancelled":
                return inst

            step_exec = WorkflowStepExecution(
                workflow_instance_id=inst.id,
                workflow_step_id=step.id,
                step_key=step.step_key,
                status="running" if attempt == 1 else "retrying",
                attempt_number=attempt,
                input_data_json=sanitize_payload(dict(wf_context)),
                started_at=datetime.now(timezone.utc),
            )
            db.add(step_exec)
            db.commit()
            db.refresh(step_exec)

            broker.publish(
                "workflow.step.started",
                {"workflow_id": inst.id, "step_key": step.step_key, "step_type": step.step_type, "attempt": attempt},
                outlet_id=inst.outlet_id, source=f"workflow:{inst.id}", correlation_id=inst.correlation_id,
            )

            ok, out, evts, err = _execute_step_isolated(
                worker_session_factory,
                inst.id, inst.correlation_id, inst.outlet_id, inst.recommendation_id,
                step, wf_context,
            )
            step_exec.completed_at = datetime.now(timezone.utc)
            if ok:
                step_exec.status = "completed"
                step_exec.output_data_json = sanitize_payload(out or {})
                record_audit_event(
                    db,
                    entity_type="workflow",
                    entity_id=inst.id,
                    event_name="workflow.step.completed",
                    actor_type="system",
                    actor_label="workflow_engine",
                    outlet_id=inst.outlet_id,
                    correlation_id=inst.correlation_id,
                    from_state="running",
                    to_state="completed",
                    metadata={"step_key": step.step_key, "attempt": attempt},
                )
                db.commit()
                if evts:
                    broker.publish_batch(evts)
                broker.publish(
                    "workflow.step.completed",
                    {"workflow_id": inst.id, "step_key": step.step_key, "attempt": attempt},
                    outlet_id=inst.outlet_id, source=f"workflow:{inst.id}", correlation_id=inst.correlation_id,
                )
                succeeded = True
                output = out or {}
                buffered_events = evts
                break
            else:
                step_exec.status = "failed"
                step_exec.error_details = (err or "Step failed")[:2000]
                last_err = step_exec.error_details
                record_audit_event(
                    db,
                    entity_type="workflow",
                    entity_id=inst.id,
                    event_name="workflow.step.failed",
                    actor_type="system",
                    actor_label="workflow_engine",
                    outlet_id=inst.outlet_id,
                    correlation_id=inst.correlation_id,
                    from_state="running",
                    to_state="failed",
                    reason=last_err,
                    metadata={"step_key": step.step_key, "attempt": attempt},
                )
                db.commit()
                broker.publish(
                    "workflow.step.failed",
                    {"workflow_id": inst.id, "step_key": step.step_key, "attempt": attempt, "error": last_err},
                    outlet_id=inst.outlet_id, source=f"workflow:{inst.id}", correlation_id=inst.correlation_id,
                )

        if not succeeded:
            inst.result_data_json = {"steps": step_outputs}
            _finalize_instance(db, inst, "failed", error_details=last_err or f"Step '{step.step_key}' failed.")
            return inst

        step_outputs[step.step_key] = output
        wf_context["steps"] = step_outputs
        inst.result_data_json = {"steps": step_outputs}
        db.commit()
        steps_executed += 1

        # Determine next step (condition branch -> explicit next_step_key -> sequential)
        if step.step_type == "condition" and isinstance(output, dict) and output.get("next_step_key") is not None:
            current_key = output["next_step_key"]
        elif step.next_step_key:
            current_key = step.next_step_key
        else:
            idx = next((i for i, s in enumerate(steps_ordered) if s.step_key == step.step_key), -1)
            current_key = steps_ordered[idx + 1].step_key if (idx >= 0 and idx + 1 < len(steps_ordered)) else None

    _finalize_instance(db, inst, "completed", result_data={"steps": step_outputs})
    return inst


def _finalize_instance(
    db: Session,
    inst: WorkflowInstance,
    target_status: str,
    *,
    result_data: Optional[dict[str, Any]] = None,
    error_details: Optional[str] = None,
    actor_user_id: Optional[int] = None,
    reason: Optional[str] = None,
) -> WorkflowInstance:
    _validate_instance_transition(inst.status, target_status)
    prev = inst.status
    now = datetime.now(timezone.utc)
    inst.status = target_status
    inst.version += 1
    if result_data is not None:
        inst.result_data_json = sanitize_payload(result_data)
    if error_details is not None:
        inst.error_details = error_details[:2000]
    if target_status in ("completed", "failed", "cancelled", "expired"):
        inst.completed_at = now

    event_name = f"workflow.{target_status}"
    record_audit_event(
        db,
        entity_type="workflow",
        entity_id=inst.id,
        event_name=event_name,
        actor_type="user" if actor_user_id else "system",
        actor_label=f"user:{actor_user_id}" if actor_user_id else "workflow_engine",
        actor_user_id=actor_user_id,
        outlet_id=inst.outlet_id,
        correlation_id=inst.correlation_id,
        from_state=prev,
        to_state=target_status,
        reason=reason or error_details,
    )
    db.commit()
    db.refresh(inst)

    broker.publish(
        event_name,
        {"id": inst.id, "status": inst.status, "current_step": inst.current_step, "error": inst.error_details},
        outlet_id=inst.outlet_id, source=f"workflow:{inst.id}", correlation_id=inst.correlation_id,
    )
    return inst


def cancel_workflow_instance(
    db: Session,
    inst: WorkflowInstance,
    *,
    actor_user_id: Optional[int],
    reason: Optional[str] = None,
) -> WorkflowInstance:
    _validate_instance_transition(inst.status, "cancelled")
    # Mark any open running/retrying step executions as cancelled too
    db.query(WorkflowStepExecution).filter(
        WorkflowStepExecution.workflow_instance_id == inst.id,
        WorkflowStepExecution.status.in_(["pending", "running", "retrying"]),
    ).update(
        {"status": "cancelled", "completed_at": datetime.now(timezone.utc)},
        synchronize_session=False,
    )
    return _finalize_instance(
        db, inst, "cancelled",
        actor_user_id=actor_user_id,
        reason=reason or "Cancelled by authorized user.",
    )


def recover_interrupted_workflows(db: Session) -> int:
    """
    Called on server startup to mark any WorkflowInstance/WorkflowStepExecution
    stranded in 'running' (e.g. from an unexpected process crash) as 'failed'
    so authorized users can inspect logs and retry safely.
    """
    now = datetime.now(timezone.utc)
    stranded = db.query(WorkflowInstance).filter(WorkflowInstance.status == "running").all()
    count = 0
    for inst in stranded:
        db.query(WorkflowStepExecution).filter(
            WorkflowStepExecution.workflow_instance_id == inst.id,
            WorkflowStepExecution.status.in_(["running", "retrying"]),
        ).update(
            {
                "status": "failed",
                "error_details": "Interrupted by server restart.",
                "completed_at": now,
            },
            synchronize_session=False,
        )
        inst.status = "failed"
        inst.error_details = "Interrupted by server restart."
        inst.completed_at = now
        inst.version += 1
        record_audit_event(
            db,
            entity_type="workflow",
            entity_id=inst.id,
            event_name="workflow.failed",
            actor_type="system",
            actor_label="startup_recovery",
            outlet_id=inst.outlet_id,
            correlation_id=inst.correlation_id,
            from_state="running",
            to_state="failed",
            reason="Recovered stranded running workflow after restart.",
        )
        count += 1
    if count:
        db.commit()
        for inst in stranded:
            broker.publish(
                "workflow.failed",
                {"id": inst.id, "status": "failed", "error": "Interrupted by server restart."},
                outlet_id=inst.outlet_id, source="startup_recovery", correlation_id=inst.correlation_id,
            )
    return count


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt
