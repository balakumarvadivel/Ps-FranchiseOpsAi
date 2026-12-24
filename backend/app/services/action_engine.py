"""
Phase 4.4 Safe Action Execution Engine
----------------------------------------
Executes allowlisted internal franchise actions with:
- Strict state machine validation.
- Independent 14-point approval & payload-hash verification before every run.
- Atomic optimistic claim (+ PostgreSQL FOR UPDATE) preventing double execution.
- Independent worker SQLAlchemy Session + timeout/late-commit isolation.
- Atomic commit of domain side effect + verification check (never marks
  `completed` without `verified=True`).
- Safe drift-checked compensation (records a separate execution row; flags
  `manual_intervention_required` when state drifted).
- Commit-before-broadcast WebSocket events & append-only DecisionAuditLog.
"""
import concurrent.futures
import logging
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.deps import scoped_outlet_ids
from app.models.actions import (
    ActionExecution, ActionExecutionLog, ActionRecord,
)
from app.models.approvals import ApprovalDecision, ApprovalRequest
from app.models.user import User
from app.services.action_registry import (
    ActionSpec,
    ActionValidationError,
    CompensationConflictError,
    TransientActionError,
    compute_payload_hash,
    get_action_spec,
    validate_action_payload,
)
from app.services.approval_engine import create_approval_request
from app.services.audit_trail import record_audit_event
from app.services.realtime import broker, sanitize_payload

logger = logging.getLogger("franchiseops.actions")

ACTION_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"pending_approval", "ready", "cancelled", "expired"}),
    "pending_approval": frozenset({"approved", "cancelled", "expired"}),
    "approved": frozenset({"ready", "executing", "cancelled", "expired"}),
    "ready": frozenset({"executing", "failed", "cancelled", "expired"}),
    "executing": frozenset({"completed", "failed", "partially_completed", "compensation_pending"}),
    "failed": frozenset({"ready", "executing", "cancelled", "compensation_pending"}),
    "partially_completed": frozenset({"compensation_pending", "failed", "cancelled"}),
    "compensation_pending": frozenset({"compensated", "failed"}),
    "completed": frozenset({"compensation_pending"}),
    "compensated": frozenset(),
    "cancelled": frozenset(),
    "expired": frozenset(),
}

TERMINAL_ACTION_STATES = frozenset({"compensated", "cancelled", "expired"})


class ActionError(RuntimeError):
    """Validation or execution configuration error (HTTP 400)."""


class ActionPermissionError(ActionError):
    """Authorization or approval-policy violation (HTTP 403)."""


class ActionConflictError(ActionError):
    """Invalid transition, payload tamper, duplicate claim, or concurrency conflict (HTTP 409)."""


def _as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _validate_transition(current: str, target: str) -> None:
    if target not in ACTION_TRANSITIONS.get(current, frozenset()):
        raise ActionConflictError(f"Invalid action transition: '{current}' -> '{target}'.")


def _log(
    db: Session,
    action: ActionRecord,
    event_name: str,
    message: str,
    *,
    actor_type: str = "system",
    actor_label: str = "action_engine",
    execution_id: Optional[int] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> None:
    db.add(ActionExecutionLog(
        action_id=action.id,
        execution_id=execution_id,
        event_name=event_name,
        actor_type=actor_type,
        actor_label=actor_label[:150],
        message=message,
        metadata_json=sanitize_payload(metadata) if metadata is not None else None,
    ))


def _broadcast(action: ActionRecord, event_name: str, extra: Optional[dict[str, Any]] = None) -> None:
    payload = {
        "id": action.id,
        "action_type": action.action_type,
        "title": action.title,
        "status": action.status,
        "risk_class": action.risk_class,
        "requires_approval": action.requires_approval,
        "approval_request_id": action.approval_request_id,
        "manual_intervention_required": action.manual_intervention_required,
    }
    if extra:
        payload.update(sanitize_payload(extra))
    broker.publish(
        event_name,
        payload,
        outlet_id=action.outlet_id,
        source="action_engine",
        correlation_id=action.correlation_id,
    )


def _lock_action(db: Session, action_id: int) -> ActionRecord:
    q = db.query(ActionRecord).filter(ActionRecord.id == action_id)
    if db.get_bind().dialect.name == "postgresql":
        q = q.with_for_update()
    action = q.first()
    if not action:
        raise ActionError(f"Action #{action_id} not found.")
    return action


# ---------------------------------------------------------------------------
# Create & Submit
# ---------------------------------------------------------------------------

def create_action_record(
    db: Session,
    *,
    action_type: str,
    title: str,
    payload: dict[str, Any],
    requester_id: Optional[int],
    outlet_id: Optional[int] = None,
    description: Optional[str] = None,
    source_recommendation_id: Optional[int] = None,
    source_workflow_instance_id: Optional[int] = None,
    source_workflow_step_execution_id: Optional[int] = None,
    correlation_id: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    expires_at: Optional[datetime] = None,
    auto_submit: bool = False,
) -> tuple[ActionRecord, bool]:
    """Creates a validated ActionRecord (never accepts client-supplied risk or approved flag)."""
    if idempotency_key:
        existing = db.query(ActionRecord).filter(ActionRecord.idempotency_key == idempotency_key).first()
        if existing:
            return existing, False

    try:
        spec = get_action_spec(action_type)
        validated_payload, computed_cost = validate_action_payload(action_type, payload)
    except ActionValidationError as exc:
        raise ActionError(str(exc)) from exc

    p_hash = compute_payload_hash(spec.action_type, outlet_id, validated_payload)
    action = ActionRecord(
        outlet_id=outlet_id,
        action_type=spec.action_type,
        title=title[:255],
        description=description,
        source_recommendation_id=source_recommendation_id,
        source_workflow_instance_id=source_workflow_instance_id,
        source_workflow_step_execution_id=source_workflow_step_execution_id,
        requester_id=requester_id,
        correlation_id=correlation_id or uuid.uuid4().hex,
        status="draft",
        risk_class=spec.risk_class,  # ALWAYS server-assigned!
        requires_approval=spec.requires_approval,  # ALWAYS server-assigned!
        estimated_cost=computed_cost,
        payload_json=validated_payload,
        payload_hash=p_hash,
        idempotency_key=idempotency_key,
        expires_at=expires_at or (datetime.now(timezone.utc) + timedelta(days=7)),
        version=1,
    )
    try:
        db.add(action)
        db.flush()
    except IntegrityError:
        db.rollback()
        if idempotency_key:
            existing = db.query(ActionRecord).filter(ActionRecord.idempotency_key == idempotency_key).first()
            if existing:
                return existing, False
        raise

    _log(
        db, action, "action.created",
        f"Created action '{spec.action_type}' (risk={spec.risk_class}, requires_approval={spec.requires_approval}).",
        actor_type="user" if requester_id else "system",
        actor_label=f"user:{requester_id}" if requester_id else "system",
        metadata={"payload_hash": p_hash},
    )
    record_audit_event(
        db, entity_type="action", entity_id=action.id, event_name="action.created",
        actor_type="user" if requester_id else "system",
        actor_label=f"user:{requester_id}" if requester_id else "system",
        actor_user_id=requester_id, outlet_id=action.outlet_id,
        correlation_id=action.correlation_id, from_state=None, to_state="draft",
        metadata={"action_type": spec.action_type, "risk_class": spec.risk_class, "payload_hash": p_hash},
    )
    db.commit()
    db.refresh(action)
    _broadcast(action, "action.created")

    if auto_submit:
        action = submit_action(db, action.id, actor_user_id=requester_id)
    return action, True


def submit_action(
    db: Session,
    action_id: int,
    *,
    actor_user_id: Optional[int] = None,
) -> ActionRecord:
    """
    Submits a draft action:
    - If `requires_approval=True`: creates/submits a linked Phase 4.3 ApprovalRequest
      and sets action to `pending_approval`.
    - If low-risk `requires_approval=False`: transitions directly to `ready`.
    """
    action = _lock_action(db, action_id)
    if action.status != "draft":
        raise ActionConflictError(f"Only draft actions can be submitted (current: '{action.status}').")

    spec = get_action_spec(action.action_type)
    # Re-verify hash integrity before submitting
    recomputed = compute_payload_hash(action.action_type, action.outlet_id, action.payload_json or {})
    if recomputed != action.payload_hash:
        raise ActionConflictError("Action payload hash mismatch detected before submission.")

    if action.requires_approval:
        _validate_transition(action.status, "pending_approval")
        apr, _ = create_approval_request(
            db,
            title=f"Action Approval: {action.title}",
            description=action.description or spec.description,
            request_type=spec.approval_request_type,
            requested_by=action.requester_id or actor_user_id,
            outlet_id=action.outlet_id,
            recommendation_id=action.source_recommendation_id,
            workflow_instance_id=action.source_workflow_instance_id,
            workflow_step_execution_id=action.source_workflow_step_execution_id,
            correlation_id=action.correlation_id,
            risk_class="approval_required",
            severity="high" if spec.risk_class in ("high", "critical") else "medium",
            estimated_cost=action.estimated_cost,
            payload_snapshot={
                "action_record_id": action.id,
                "action_type": action.action_type,
                "payload_hash": action.payload_hash,
                "payload": action.payload_json,
            },
            idempotency_key=f"action:{action.id}:approval:v{action.version}",
            auto_submit=True,
        )
        action.approval_request_id = apr.id
        action.policy_snapshot_json = apr.policy_snapshot_json
        action.status = "pending_approval"
        action.version += 1
        _log(
            db, action, "action.pending_approval",
            f"Submitted to approval request {apr.request_number}.",
            actor_type="user" if actor_user_id else "system",
            actor_label=f"user:{actor_user_id}" if actor_user_id else "system",
            metadata={"approval_request_id": apr.id, "request_number": apr.request_number},
        )
        record_audit_event(
            db, entity_type="action", entity_id=action.id, event_name="action.pending_approval",
            actor_type="user" if actor_user_id else "system",
            actor_label=f"user:{actor_user_id}" if actor_user_id else "system",
            actor_user_id=actor_user_id, outlet_id=action.outlet_id,
            correlation_id=action.correlation_id, from_state="draft", to_state="pending_approval",
            metadata={"approval_request_id": apr.id},
        )
        db.commit()
        db.refresh(action)
        _broadcast(action, "action.pending_approval")
    else:
        _validate_transition(action.status, "ready")
        action.status = "ready"
        action.version += 1
        _log(
            db, action, "action.ready",
            f"Low-risk action '{action.action_type}' validated and marked ready for execution.",
            actor_type="user" if actor_user_id else "system",
            actor_label=f"user:{actor_user_id}" if actor_user_id else "system",
        )
        record_audit_event(
            db, entity_type="action", entity_id=action.id, event_name="action.ready",
            actor_type="user" if actor_user_id else "system",
            actor_label=f"user:{actor_user_id}" if actor_user_id else "system",
            actor_user_id=actor_user_id, outlet_id=action.outlet_id,
            correlation_id=action.correlation_id, from_state="draft", to_state="ready",
        )
        db.commit()
        db.refresh(action)
        _broadcast(action, "action.ready")
    return action


def sync_action_with_approval(db: Session, approval_request: ApprovalRequest, outcome: str) -> Optional[ActionRecord]:
    """
    Called by `approval_engine.py` when a linked ApprovalRequest reaches a
    terminal state (`approved`, `rejected`, or `expired`).
    Does NOT execute the action automatically unless the caller explicitly invokes execution.
    """
    action = db.query(ActionRecord).filter(
        ActionRecord.approval_request_id == approval_request.id,
    ).first()
    if not action or action.status in TERMINAL_ACTION_STATES or action.status == "completed":
        return None

    now = datetime.now(timezone.utc)
    prev = action.status
    if outcome == "approved":
        if action.status != "pending_approval":
            return action
        approvers = [
            {"level": d.approval_level, "decided_by": d.decided_by, "decision": d.decision}
            for d in approval_request.decisions
        ]
        # Verify payload hash stored in approval snapshot matches current action
        apr_snap = approval_request.payload_snapshot_json or {}
        if apr_snap.get("payload_hash") and apr_snap["payload_hash"] != action.payload_hash:
            action.status = "cancelled"
            action.manual_intervention_required = True
            action.manual_intervention_reason = "Payload hash mismatch between action and approved snapshot."
            action.version += 1
            _log(db, action, "action.approval_invalidated", action.manual_intervention_reason)
            db.commit()
            _broadcast(action, "action.manual_intervention_required")
            return action

        action.status = "approved"
        action.approved_at = now
        action.approval_snapshot_json = {
            "approval_request_id": approval_request.id,
            "request_number": approval_request.request_number,
            "action_type": action.action_type,
            "payload_hash": action.payload_hash,
            "policy_snapshot": approval_request.policy_snapshot_json or {},
            "approvers": approvers,
            "approved_at": now.isoformat(),
        }
        action.version += 1
        _log(
            db, action, "action.approved",
            f"Approval {approval_request.request_number} granted; ready for execution-time validation.",
            metadata={"approval_request_id": approval_request.id},
        )
        record_audit_event(
            db, entity_type="action", entity_id=action.id, event_name="action.approved",
            actor_type="system", actor_label="approval_engine",
            outlet_id=action.outlet_id, correlation_id=action.correlation_id,
            from_state=prev, to_state="approved",
            metadata={"approval_request_id": approval_request.id},
        )
        db.commit()
        db.refresh(action)
        _broadcast(action, "action.approved")
        return action

    if outcome == "rejected":
        action.status = "cancelled"
        action.version += 1
        _log(db, action, "action.cancelled", f"Approval {approval_request.request_number} was rejected.")
        record_audit_event(
            db, entity_type="action", entity_id=action.id, event_name="action.cancelled",
            actor_type="system", actor_label="approval_engine",
            outlet_id=action.outlet_id, correlation_id=action.correlation_id,
            from_state=prev, to_state="cancelled", reason="Linked approval rejected.",
        )
        db.commit()
        db.refresh(action)
        _broadcast(action, "action.cancelled")
        return action

    if outcome == "expired":
        action.status = "expired"
        action.version += 1
        _log(db, action, "action.expired", f"Approval {approval_request.request_number} expired.")
        record_audit_event(
            db, entity_type="action", entity_id=action.id, event_name="action.expired",
            actor_type="system", actor_label="approval_engine",
            outlet_id=action.outlet_id, correlation_id=action.correlation_id,
            from_state=prev, to_state="expired", reason="Linked approval expired.",
        )
        db.commit()
        db.refresh(action)
        _broadcast(action, "action.cancelled", {"reason": "expired"})
        return action
    return None


# ---------------------------------------------------------------------------
# 14-Point Independent Execution-Time Verification
# ---------------------------------------------------------------------------

def verify_execution_authorization(
    db: Session,
    action: ActionRecord,
    user: Optional[User],
    *,
    allow_retry: bool = False,
) -> ActionSpec:
    """
    Independently enforces ALL 14 execution preconditions — NEVER trusts
    frontend state or caller-supplied `approved=true`.
    """
    # 1. Registry lookup (never execute unregistered actions)
    try:
        spec = get_action_spec(action.action_type)
    except ActionValidationError as exc:
        raise ActionError(str(exc)) from exc

    # 2 & 3. User role & outlet scope
    if user is not None:
        if user.role.name not in spec.allowed_roles:
            raise ActionPermissionError(
                f"Role '{user.role.name}' is not authorized to execute '{action.action_type}'."
            )
        allowed = scoped_outlet_ids(user, db)
        if action.outlet_id is None:
            if allowed is not None:
                raise ActionPermissionError("Only admins can execute network-wide actions.")
        elif allowed is not None and action.outlet_id not in allowed:
            raise ActionPermissionError("Not authorized for this action's outlet.")

    # 4, 13, 14. Executable state & no completed/active claim
    if action.status == "completed":
        raise ActionConflictError("Action has already completed and cannot be executed again.")
    if action.status == "executing":
        raise ActionConflictError("Action is already being executed by another worker.")
    if action.status in TERMINAL_ACTION_STATES:
        raise ActionConflictError(f"Action is in terminal state '{action.status}'.")
    if action.expires_at and datetime.now(timezone.utc) >= _as_utc(action.expires_at):
        raise ActionConflictError("Action has expired and cannot be executed.")

    allowed_states = {"approved", "ready"} | ({"failed"} if allow_retry else set())
    if action.status not in allowed_states:
        raise ActionConflictError(f"Action cannot execute from status '{action.status}'.")

    # 10. Current payload schema & hash integrity check
    validated_payload, computed_cost = validate_action_payload(action.action_type, action.payload_json or {})
    recomputed_hash = compute_payload_hash(action.action_type, action.outlet_id, validated_payload)
    if recomputed_hash != action.payload_hash:
        raise ActionConflictError("Payload integrity check failed (payload modified since creation).")

    # 5–9, 11–12. Approval verification when required
    if action.requires_approval or spec.requires_approval:
        if not action.approval_request_id:
            raise ActionPermissionError("Action requires human approval, but no approval request is linked.")
        apr = db.query(ApprovalRequest).filter(ApprovalRequest.id == action.approval_request_id).first()
        if not apr:
            raise ActionPermissionError("Linked approval request no longer exists.")
        if apr.status != "approved":
            raise ActionPermissionError(
                f"Linked approval request {apr.request_number} is '{apr.status}' (must be 'approved')."
            )
        if apr.expires_at and datetime.now(timezone.utc) >= _as_utc(apr.expires_at):
            raise ActionPermissionError("Linked approval request has expired.")

        apr_payload_snap = apr.payload_snapshot_json or {}
        if apr_payload_snap.get("action_type") and apr_payload_snap["action_type"] != action.action_type:
            raise ActionConflictError("Approved action_type does not match current action.")
        if apr_payload_snap.get("payload_hash") and apr_payload_snap["payload_hash"] != recomputed_hash:
            raise ActionConflictError(
                "Payload has changed since approval was granted; a new approval request is required."
            )

        action_apr_snap = action.approval_snapshot_json or {}
        if action_apr_snap.get("payload_hash") and action_apr_snap["payload_hash"] != recomputed_hash:
            raise ActionConflictError("Approval snapshot payload_hash mismatch; re-approval required.")

        # Confirm requester did not self-approve
        if action.requester_id is not None:
            for dec in db.query(ApprovalDecision).filter(
                ApprovalDecision.approval_request_id == apr.id,
                ApprovalDecision.decision == "approved",
            ).all():
                if dec.decided_by == action.requester_id:
                    raise ActionPermissionError("Self-approval violation detected; execution blocked.")

        # Confirm approved amount boundary unchanged
        if computed_cost is not None and apr.estimated_cost is not None:
            if Decimal(str(computed_cost)) != Decimal(str(apr.estimated_cost)):
                raise ActionConflictError("Action estimated cost changed since approval; re-approval required.")

    return spec


# ---------------------------------------------------------------------------
# Atomic Execution with Isolated Worker Session + Verification
# ---------------------------------------------------------------------------

def _run_in_isolated_worker(
    worker_session_factory: sessionmaker,
    action_id: int,
    spec: ActionSpec,
    payload: dict[str, Any],
) -> tuple[str, Optional[dict[str, Any]], Optional[dict[str, Any]], Optional[dict[str, Any]], Optional[str], Optional[str]]:
    """
    Executes domain side effect + verification inside ONE isolated worker
    SQLAlchemy Session. Returns:
      (status, result, verification, compensation_data, error_code, error_details)
    where status is one of: 'succeeded' | 'verification_failed' | 'transient_error' | 'permanent_error' | 'timed_out'
    """
    cancel_event = threading.Event()
    state_lock = threading.Lock()
    state = {"timed_out": False, "committed": False}

    def _worker():
        wdb = worker_session_factory()
        try:
            w_action = wdb.query(ActionRecord).filter(ActionRecord.id == action_id).one()
            result, comp_data = spec.executor(wdb, w_action, payload)
            verification = spec.verifier(wdb, w_action, payload, result)
            if not verification.get("verified"):
                wdb.rollback()
                return "verification_failed", result, verification, None, "verification_failed", "Post-execution verification did not match expected state."
            if cancel_event.is_set():
                wdb.rollback()
                return "timed_out", None, None, None, "timeout", "Worker cancelled after timeout."
            with state_lock:
                if state["timed_out"] or cancel_event.is_set():
                    wdb.rollback()
                    return "timed_out", None, None, None, "timeout", "Worker finished after timeout; rolled back."
                wdb.commit()
                state["committed"] = True
            return "succeeded", result, verification, comp_data, None, None
        except ActionValidationError as exc:
            wdb.rollback()
            return "permanent_error", None, None, None, "validation_error", str(exc)
        except TransientActionError as exc:
            wdb.rollback()
            return "transient_error", None, None, None, "transient_error", str(exc)
        except Exception as exc:
            wdb.rollback()
            logger.exception("Action #%s (%s) execution error", action_id, spec.action_type)
            return "permanent_error", None, None, None, "execution_error", str(exc)
        finally:
            wdb.close()

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    timeout_s = max(1.0, float(spec.timeout_seconds or 15))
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
            return "timed_out", None, None, None, "timeout", f"Action exceeded timeout of {timeout_s}s."
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def execute_action(
    db: Session,
    action_id: int,
    *,
    user: Optional[User] = None,
    allow_retry: bool = False,
) -> ActionRecord:
    action = _lock_action(db, action_id)
    try:
        spec = verify_execution_authorization(db, action, user, allow_retry=allow_retry)
    except (ActionError, ActionPermissionError, ActionConflictError) as exc:
        _log(
            db, action, "action.validation_failed", str(exc),
            actor_type="user" if user else "system",
            actor_label=user.full_name if user else "action_engine",
        )
        db.commit()
        raise

    # Atomic optimistic claim (prevents concurrent workers running the same action)
    prev_status = action.status
    expected_ver = action.version
    now = datetime.now(timezone.utc)
    updated = db.query(ActionRecord).filter(
        ActionRecord.id == action.id,
        ActionRecord.version == expected_ver,
    ).update(
        {
            ActionRecord.status: "executing",
            ActionRecord.started_at: action.started_at or now,
            ActionRecord.version: expected_ver + 1,
        },
        synchronize_session=False,
    )
    if updated != 1:
        db.rollback()
        raise ActionConflictError("Concurrent execution claim detected; reload and check status.")

    worker_id = f"worker-{uuid.uuid4().hex[:8]}"
    prev_attempts = db.query(ActionExecution).filter(
        ActionExecution.action_id == action.id,
        ActionExecution.executor_type == "execute",
    ).count()

    _log(
        db, action, "action.execution_claimed",
        f"Claimed action for execution by {worker_id}.",
        actor_type="user" if user else "system",
        actor_label=user.full_name if user else worker_id,
    )
    record_audit_event(
        db, entity_type="action", entity_id=action.id, event_name="action.execution_started",
        actor_type="user" if user else "system",
        actor_label=user.full_name if user else worker_id,
        actor_user_id=user.id if user else None,
        outlet_id=action.outlet_id, correlation_id=action.correlation_id,
        from_state=prev_status, to_state="executing",
    )
    db.commit()
    db.refresh(action)
    _broadcast(action, "action.execution_started", {"worker_id": worker_id})

    worker_session_factory = sessionmaker(bind=db.get_bind(), autocommit=False, autoflush=False)
    max_attempts = max(1, int(spec.max_retries or 0) + 1)
    attempt_num = prev_attempts
    last_err_code: Optional[str] = None
    last_err_msg: Optional[str] = None
    final_status = "failed"
    final_result: Optional[dict[str, Any]] = None
    final_verification: Optional[dict[str, Any]] = None
    final_comp_data: Optional[dict[str, Any]] = None

    for local_try in range(1, max_attempts + 1):
        attempt_num += 1
        t0 = time.perf_counter()
        exec_row = ActionExecution(
            action_id=action.id,
            attempt_number=attempt_num,
            executor_type="execute",
            execution_status="running",
            input_snapshot_json=sanitize_payload(action.payload_json or {}),
            worker_id=worker_id,
            idempotency_ref=f"{action.idempotency_key or action.id}:try:{attempt_num}",
        )
        db.add(exec_row)
        db.commit()
        db.refresh(exec_row)

        if local_try > 1:
            _broadcast(action, "action.retrying", {"attempt": attempt_num})

        outcome, result, verification, comp_data, err_code, err_msg = _run_in_isolated_worker(
            worker_session_factory, action.id, spec, dict(action.payload_json or {}),
        )
        duration_ms = round((time.perf_counter() - t0) * 1000, 2)
        exec_row.duration_ms = duration_ms
        exec_row.completed_at = datetime.now(timezone.utc)
        exec_row.result_json = sanitize_payload(result) if result is not None else None
        exec_row.verification_result_json = sanitize_payload(verification) if verification is not None else None
        exec_row.error_code = err_code
        exec_row.error_details = (err_msg or "")[:2000] if err_msg else None

        if outcome == "succeeded":
            exec_row.execution_status = "succeeded"
            final_status = "completed"
            final_result = result
            final_verification = verification
            final_comp_data = comp_data
            _log(
                db, action, "action.execution_completed",
                f"Execution succeeded and verified on attempt {attempt_num}.",
                execution_id=exec_row.id, metadata={"verification": verification},
            )
            db.commit()
            break

        exec_row.execution_status = "timed_out" if outcome == "timed_out" else (
            "verification_failed" if outcome == "verification_failed" else "failed"
        )
        last_err_code = err_code
        last_err_msg = err_msg
        _log(
            db, action, "action.execution_failed",
            f"Attempt {attempt_num} failed ({err_code}): {err_msg}",
            execution_id=exec_row.id,
        )
        db.commit()

        # Retry ONLY transient failures or timeouts; never permanent validation/verification errors
        if outcome not in ("transient_error", "timed_out"):
            break

    now_done = datetime.now(timezone.utc)
    action.status = final_status
    action.version += 1
    if final_status == "completed":
        action.completed_at = now_done
        action.compensation_data_json = final_comp_data
    record_audit_event(
        db, entity_type="action", entity_id=action.id,
        event_name="action.execution_completed" if final_status == "completed" else "action.execution_failed",
        actor_type="user" if user else "system",
        actor_label=user.full_name if user else worker_id,
        actor_user_id=user.id if user else None,
        outlet_id=action.outlet_id, correlation_id=action.correlation_id,
        from_state="executing", to_state=final_status,
        reason=None if final_status == "completed" else last_err_msg,
        metadata={"verification": final_verification, "error_code": last_err_code},
    )
    db.commit()
    db.refresh(action)
    _broadcast(
        action,
        "action.execution_completed" if final_status == "completed" else "action.execution_failed",
        {"result": final_result, "verification": final_verification, "error_code": last_err_code},
    )
    return action


# ---------------------------------------------------------------------------
# Cancel, Compensate & Crash Recovery
# ---------------------------------------------------------------------------

def cancel_action(db: Session, action: ActionRecord, *, user: User, reason: Optional[str] = None) -> ActionRecord:
    _validate_transition(action.status, "cancelled")
    prev = action.status
    action.status = "cancelled"
    action.version += 1
    _log(db, action, "action.cancelled", reason or "Cancelled by authorized user.",
         actor_type="user", actor_label=user.full_name)
    record_audit_event(
        db, entity_type="action", entity_id=action.id, event_name="action.cancelled",
        actor_type="user", actor_label=user.full_name, actor_user_id=user.id,
        outlet_id=action.outlet_id, correlation_id=action.correlation_id,
        from_state=prev, to_state="cancelled", reason=reason,
    )
    db.commit()
    db.refresh(action)
    _broadcast(action, "action.cancelled", {"reason": reason})
    return action


def compensate_action(db: Session, action_id: int, *, user: User, reason: Optional[str] = None) -> ActionRecord:
    action = _lock_action(db, action_id)
    spec = get_action_spec(action.action_type)
    if not spec.reversible or spec.compensator is None:
        raise ActionError(f"Action type '{action.action_type}' does not support automatic compensation.")
    if action.status != "completed":
        raise ActionConflictError(f"Only completed actions can be compensated (current: '{action.status}').")
    if not action.compensation_data_json:
        raise ActionConflictError("No compensation snapshot available for this action.")

    prev_attempts = db.query(ActionExecution).filter(
        ActionExecution.action_id == action.id,
        ActionExecution.executor_type == "compensation",
    ).count()

    action.status = "compensation_pending"
    action.version += 1
    _log(db, action, "action.compensation_started", reason or "Compensation started.",
         actor_type="user", actor_label=user.full_name)
    db.commit()
    db.refresh(action)
    _broadcast(action, "action.compensation_started")

    t0 = time.perf_counter()
    comp_exec = ActionExecution(
        action_id=action.id,
        attempt_number=prev_attempts + 1,
        executor_type="compensation",
        execution_status="running",
        input_snapshot_json=sanitize_payload(action.compensation_data_json or {}),
        worker_id=f"comp-{uuid.uuid4().hex[:8]}",
    )
    db.add(comp_exec)
    db.commit()
    db.refresh(comp_exec)

    worker_session_factory = sessionmaker(bind=db.get_bind(), autocommit=False, autoflush=False)
    wdb = worker_session_factory()
    try:
        w_action = wdb.query(ActionRecord).filter(ActionRecord.id == action.id).one()
        comp_result = spec.compensator(wdb, w_action, dict(action.compensation_data_json or {}))
        wdb.commit()
        comp_exec.execution_status = "compensated"
        comp_exec.result_json = sanitize_payload(comp_result)
        comp_exec.duration_ms = round((time.perf_counter() - t0) * 1000, 2)
        comp_exec.completed_at = datetime.now(timezone.utc)
        action.status = "compensated"
        action.version += 1
        _log(db, action, "action.compensated", "Compensation completed safely.",
             execution_id=comp_exec.id, actor_type="user", actor_label=user.full_name)
        record_audit_event(
            db, entity_type="action", entity_id=action.id, event_name="action.compensated",
            actor_type="user", actor_label=user.full_name, actor_user_id=user.id,
            outlet_id=action.outlet_id, correlation_id=action.correlation_id,
            from_state="compensation_pending", to_state="compensated", reason=reason,
            metadata={"compensation_result": comp_result},
        )
        db.commit()
        db.refresh(action)
        _broadcast(action, "action.compensated", {"compensation_result": comp_result})
        return action
    except CompensationConflictError as exc:
        wdb.rollback()
        comp_exec.execution_status = "failed"
        comp_exec.error_code = "compensation_conflict"
        comp_exec.error_details = str(exc)
        comp_exec.duration_ms = round((time.perf_counter() - t0) * 1000, 2)
        comp_exec.completed_at = datetime.now(timezone.utc)
        action.status = "failed"
        action.manual_intervention_required = True
        action.manual_intervention_reason = str(exc)
        action.version += 1
        _log(db, action, "action.manual_intervention_required", str(exc), execution_id=comp_exec.id)
        record_audit_event(
            db, entity_type="action", entity_id=action.id, event_name="action.manual_intervention_required",
            actor_type="user", actor_label=user.full_name, actor_user_id=user.id,
            outlet_id=action.outlet_id, correlation_id=action.correlation_id,
            from_state="compensation_pending", to_state="failed", reason=str(exc),
        )
        db.commit()
        db.refresh(action)
        _broadcast(action, "action.manual_intervention_required", {"reason": str(exc)})
        return action
    except Exception as exc:
        wdb.rollback()
        comp_exec.execution_status = "failed"
        comp_exec.error_code = "compensation_error"
        comp_exec.error_details = str(exc)
        comp_exec.duration_ms = round((time.perf_counter() - t0) * 1000, 2)
        comp_exec.completed_at = datetime.now(timezone.utc)
        action.status = "failed"
        action.manual_intervention_required = True
        action.manual_intervention_reason = str(exc)
        action.version += 1
        db.commit()
        db.refresh(action)
        _broadcast(action, "action.manual_intervention_required", {"reason": str(exc)})
        return action
    finally:
        wdb.close()


def recover_interrupted_actions(db: Session) -> int:
    """Marks stranded `executing` actions as failed requiring manual verification on startup."""
    now = datetime.now(timezone.utc)
    stranded = db.query(ActionRecord).filter(ActionRecord.status == "executing").all()
    count = 0
    for action in stranded:
        db.query(ActionExecution).filter(
            ActionExecution.action_id == action.id,
            ActionExecution.execution_status == "running",
        ).update(
            {
                "execution_status": "failed",
                "error_code": "interrupted_restart",
                "error_details": "Interrupted by server restart; inspect target state before retrying.",
                "completed_at": now,
            },
            synchronize_session=False,
        )
        action.status = "failed"
        action.manual_intervention_required = True
        action.manual_intervention_reason = "Execution interrupted by server restart; verify state before retry."
        action.version += 1
        _log(db, action, "action.manual_intervention_required", action.manual_intervention_reason)
        record_audit_event(
            db, entity_type="action", entity_id=action.id, event_name="action.manual_intervention_required",
            actor_type="system", actor_label="startup_recovery",
            outlet_id=action.outlet_id, correlation_id=action.correlation_id,
            from_state="executing", to_state="failed", reason=action.manual_intervention_reason,
        )
        count += 1
    if count:
        db.commit()
        for action in stranded:
            _broadcast(action, "action.manual_intervention_required", {"reason": action.manual_intervention_reason})
    return count
