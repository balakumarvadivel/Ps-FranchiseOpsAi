"""
Agent Registry, Execution Engine & Event Dispatcher
-----------------------------------------------------
Coordinates registration, safe execution with retries & error capture,
event deduplication, loop-depth protection, and live WebSocket broadcasting.
"""
import concurrent.futures
import logging
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.agents.base import AgentCancelledError, AgentContext, AgentResult, BaseAgent
from app.agents.specialized import (
    OutletPerformanceAgent,
    InventoryAgent,
    WorkforceAgent,
    MarketingIntelligenceAgent,
    AuditComplianceAgent,
    FranchiseIntelligenceOrchestrator,
    NotificationActionAgent,
)
from app.models.agents import AgentRecord, AgentEvent, AgentExecution, IntegrationSource
from app.services.realtime import broker

logger = logging.getLogger("franchiseops.agents")

MAX_EVENT_DEPTH = 3
MAX_RETRIES = 2
DEFAULT_TIMEOUT_SECONDS = 30

ALLOWED_EVENT_TYPES: frozenset[str] = frozenset({
    "sale.recorded",
    "inventory.updated",
    "inventory.low_stock",
    "attendance.marked",
    "leave.decided",
    "shift.updated",
    "campaign.updated",
    "audit.completed",
    "audit.finding_added",
    "audit.deadline_missed",
    "data.imported",
})

_AGENT_INSTANCES: list[BaseAgent] = [
    OutletPerformanceAgent(),
    InventoryAgent(),
    WorkforceAgent(),
    MarketingIntelligenceAgent(),
    AuditComplianceAgent(),
    FranchiseIntelligenceOrchestrator(),
    NotificationActionAgent(),
]

AGENT_REGISTRY: dict[str, BaseAgent] = {a.key: a for a in _AGENT_INSTANCES}

INTEGRATION_DEFAULTS: list[dict[str, str]] = [
    {
        "key": "pos",
        "name": "POS / Billing System",
        "category": "sales",
        "config_hint": "Configure POS webhook URL/API key to stream live transactions.",
    },
    {
        "key": "inventory_erp",
        "name": "Inventory / ERP Connector",
        "category": "inventory",
        "config_hint": "Connect ERP API credentials to sync stock counts & PO statuses.",
    },
    {
        "key": "hr_attendance",
        "name": "HR & Biometric Attendance",
        "category": "workforce",
        "config_hint": "Connect HRIS/biometric webhook for real-time check-in/out logs.",
    },
    {
        "key": "marketing_ads",
        "name": "Marketing Ad Platforms",
        "category": "marketing",
        "config_hint": "Connect Meta/Google Ads OAuth tokens for live spend & conversion sync.",
    },
    {
        "key": "smtp_email",
        "name": "SMTP Email Gateway",
        "category": "notifications",
        "config_hint": "Set SMTP_HOST, SMTP_USERNAME, and SMTP_PASSWORD in backend/.env.",
    },
]


def ensure_agents_seeded(db: Session) -> None:
    """Idempotently creates missing AgentRecord and IntegrationSource rows."""
    now = datetime.now(timezone.utc)
    for agent in _AGENT_INSTANCES:
        row = db.query(AgentRecord).filter(AgentRecord.key == agent.key).first()
        if not row:
            db.add(AgentRecord(
                key=agent.key,
                name=agent.name,
                responsibility=agent.responsibility,
                analysis_method=agent.analysis_method,
                capabilities_json=list(agent.capabilities),
                schedule_minutes=agent.schedule_minutes,
                timeout_seconds=agent.timeout_seconds,
                max_retries=agent.max_retries,
                config_json={"subscribed_events": list(agent.subscribed_events)},
                is_enabled=True,
                status="idle",
                next_run_at=now + timedelta(minutes=agent.schedule_minutes),
            ))
        elif not row.capabilities_json:
            row.capabilities_json = list(agent.capabilities)
            row.config_json = {"subscribed_events": list(agent.subscribed_events)}

    from app.config import settings
    for src in INTEGRATION_DEFAULTS:
        row = db.query(IntegrationSource).filter(IntegrationSource.key == src["key"]).first()
        desired_status = "connected" if (src["key"] == "smtp_email" and settings.email_configured) else "not_connected"
        if not row:
            db.add(IntegrationSource(
                key=src["key"],
                name=src["name"],
                category=src["category"],
                status=desired_status,
                config_hint=src["config_hint"],
            ))
        elif src["key"] == "smtp_email":
            row.status = desired_status
    try:
        db.commit()
    except IntegrityError:
        # Safe under concurrent cold-start seeding (e.g., /health + /agents in parallel)
        db.rollback()


def run_agent(
    db: Session,
    agent_key: str,
    trigger_type: str = "manual",
    outlet_id: Optional[int] = None,
    correlation_id: Optional[str] = None,
    event_db_id: Optional[int] = None,
    event_type: Optional[str] = None,
    event_payload: Optional[dict[str, Any]] = None,
    max_retries: Optional[int] = None,
    timeout_seconds: Optional[float] = None,
) -> AgentExecution:
    ensure_agents_seeded(db)
    agent = AGENT_REGISTRY.get(agent_key)
    if not agent:
        raise ValueError(f"Unknown agent '{agent_key}'")

    rec = db.query(AgentRecord).filter(AgentRecord.key == agent_key).first()
    corr_id = correlation_id or uuid.uuid4().hex
    effective_retries = rec.max_retries if max_retries is None else max_retries
    effective_timeout = float(rec.timeout_seconds if timeout_seconds is None else timeout_seconds)

    if not rec.is_enabled:
        ex = AgentExecution(
            agent_key=agent_key, trigger_type=trigger_type, correlation_id=corr_id,
            event_id=event_db_id, outlet_id=outlet_id, status="failed", attempt=1,
            finished_at=datetime.now(timezone.utc), duration_ms=0,
            error_message="Agent is disabled by administrator.", analysis_method=agent.analysis_method,
            logs_json=["Agent skipped because it is currently disabled."],
        )
        db.add(ex)
        db.commit()
        db.refresh(ex)
        return ex

    # Enforce Phase 7.6 governance lifecycle across manual, event, and scheduled runs
    from app.services.governance_eval.lifecycle import is_agent_governance_allowed
    gov_ok, gov_reason = is_agent_governance_allowed(db, agent_key)
    if not gov_ok:
        ex = AgentExecution(
            agent_key=agent_key, trigger_type=trigger_type, correlation_id=corr_id,
            event_id=event_db_id, outlet_id=outlet_id, status="failed", attempt=1,
            finished_at=datetime.now(timezone.utc), duration_ms=0,
            error_message=gov_reason, analysis_method=agent.analysis_method,
            logs_json=[gov_reason or "Agent blocked by governance policy."],
        )
        db.add(ex)
        db.commit()
        db.refresh(ex)
        return ex

    rec.status = "running"
    rec.current_task = f"{trigger_type}:{event_type or 'scan'}"
    # Create the AgentExecution row upfront so Recommendations/Sources created
    # inside the worker thread carry a valid committed source_execution_id FK.
    ex_record = AgentExecution(
        agent_key=agent_key, trigger_type=trigger_type, correlation_id=corr_id,
        event_id=event_db_id, outlet_id=outlet_id, status="running", attempt=1,
        analysis_method=agent.analysis_method,
    )
    db.add(ex_record)
    db.commit()
    db.refresh(ex_record)
    execution_id = ex_record.id

    broker.publish(
        "agent.started",
        {"agent_key": agent_key, "name": agent.name, "execution_id": execution_id, "trigger_type": trigger_type, "task": rec.current_task},
        outlet_id=outlet_id, source=agent_key, correlation_id=corr_id,
    )

    last_exc: Optional[Exception] = None
    all_logs: list[str] = []
    worker_session_factory = sessionmaker(bind=db.get_bind(), autocommit=False, autoflush=False)
    t0 = time.perf_counter()

    def _run_attempt(
        attempt_num: int,
        cancel_event: threading.Event,
        state_lock: threading.Lock,
        attempt_state: dict[str, bool],
    ) -> tuple[str, Optional[AgentResult], list[str], list[dict[str, Any]]]:
        """Executes agent.analyze inside an isolated worker SQLAlchemy Session."""
        worker_db = worker_session_factory()
        worker_ctx = AgentContext(
            db=worker_db,
            correlation_id=corr_id,
            trigger_type=trigger_type,
            outlet_id=outlet_id,
            event_type=event_type,
            event_payload=dict(event_payload or {}),
            cancelled=cancel_event,
            execution_id=execution_id,
        )
        try:
            worker_ctx.log(
                f"Starting {agent.name} (attempt {attempt_num}, trigger={trigger_type}, timeout={effective_timeout}s)."
            )
            result = agent.analyze(worker_ctx)
            worker_ctx.check_cancelled()

            # Atomically coordinate commit vs. caller timeout so a late worker
            # can NEVER persist writes after its execution has been marked failed.
            with state_lock:
                if attempt_state["timed_out"] or cancel_event.is_set():
                    worker_db.rollback()
                    worker_ctx.discard_events()
                    worker_ctx.log("Worker finished after timeout; transaction rolled back and events discarded.")
                    return ("cancelled", None, list(worker_ctx.logs), [])
                worker_db.commit()
                attempt_state["committed"] = True

            buffered_events = list(worker_ctx.pending_ws_events)
            worker_ctx.discard_events()
            return ("succeeded", result, list(worker_ctx.logs), buffered_events)
        except AgentCancelledError:
            worker_db.rollback()
            worker_ctx.discard_events()
            worker_ctx.log("Worker cancelled before commit; transaction rolled back.")
            return ("cancelled", None, list(worker_ctx.logs), [])
        except Exception:
            worker_db.rollback()
            worker_ctx.discard_events()
            raise
        finally:
            worker_db.close()

    for attempt in range(1, effective_retries + 2):
        cancel_event = threading.Event()
        state_lock = threading.Lock()
        attempt_state = {"timed_out": False, "committed": False}
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            future = executor.submit(_run_attempt, attempt, cancel_event, state_lock, attempt_state)
            try:
                outcome, result, attempt_logs, buffered_events = future.result(timeout=effective_timeout)
            except concurrent.futures.TimeoutError as tex:
                cancel_event.set()
                with state_lock:
                    already_committed = attempt_state["committed"]
                    if not already_committed:
                        attempt_state["timed_out"] = True
                if already_committed:
                    # Worker committed atomically right at the deadline — retrieve its
                    # result rather than falsely reporting a committed run as failed.
                    outcome, result, attempt_logs, buffered_events = future.result(timeout=5.0)
                    executor.shutdown(wait=True)
                else:
                    executor.shutdown(wait=False, cancel_futures=True)
                    raise TimeoutError(f"Agent exceeded timeout of {effective_timeout}s") from tex
            else:
                executor.shutdown(wait=True)

            all_logs.extend(attempt_logs)
            if outcome != "succeeded" or result is None:
                raise TimeoutError(f"Agent exceeded timeout of {effective_timeout}s")

            duration_ms = round((time.perf_counter() - t0) * 1000, 2)
            now = datetime.now(timezone.utc)

            ex = db.query(AgentExecution).filter(AgentExecution.id == execution_id).one()
            ex.status = "succeeded"
            ex.attempt = attempt
            ex.finished_at = now
            ex.duration_ms = duration_ms
            ex.summary = result.summary
            ex.alerts_created = result.alerts_created
            ex.recommendations_created = result.recommendations_created
            ex.messages_sent = result.messages_sent
            ex.logs_json = all_logs

            # Atomic SQL counter increments prevent lost updates under concurrency.
            # Use 'idle' (never a misleading 'active') when execution completes;
            # health is reported separately via rec.health.
            db.query(AgentRecord).filter(AgentRecord.key == agent_key).update(
                {
                    AgentRecord.status: "idle",
                    AgentRecord.current_task: None,
                    AgentRecord.last_run_at: now,
                    AgentRecord.next_run_at: now + timedelta(minutes=rec.schedule_minutes),
                    AgentRecord.last_error: None,
                    AgentRecord.total_runs: AgentRecord.total_runs + 1,
                    AgentRecord.successful_runs: AgentRecord.successful_runs + 1,
                    AgentRecord.alerts_generated: AgentRecord.alerts_generated + result.alerts_created,
                    AgentRecord.recommendations_generated: AgentRecord.recommendations_generated + result.recommendations_created,
                    AgentRecord.total_duration_ms: AgentRecord.total_duration_ms + duration_ms,
                },
                synchronize_session=False,
            )
            db.commit()
            db.refresh(ex)

            # Commit-before-broadcast: publish buffered agent events ONLY after
            # both worker_db.commit() AND execution record db.commit() succeeded.
            if buffered_events:
                broker.publish_batch(buffered_events)

            broker.publish(
                "agent.completed",
                {
                    "agent_key": agent_key, "name": agent.name, "execution_id": ex.id,
                    "duration_ms": duration_ms, "summary": result.summary,
                    "alerts_created": result.alerts_created,
                    "recommendations_created": result.recommendations_created,
                    "messages_sent": result.messages_sent,
                    "workflows_created": result.workflows_created,
                },
                outlet_id=outlet_id, source=agent_key, correlation_id=corr_id,
            )
            return ex
        except Exception as exc:
            cancel_event.set()
            with state_lock:
                if not attempt_state["committed"]:
                    attempt_state["timed_out"] = True
            executor.shutdown(wait=False, cancel_futures=True)
            last_exc = exc
            logger.exception("Agent %s failed on attempt %d", agent_key, attempt)
            ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
            all_logs.append(f"[{ts}] Attempt {attempt} failed: {exc}")

    # Exhausted retries
    duration_ms = round((time.perf_counter() - t0) * 1000, 2)
    now = datetime.now(timezone.utc)
    ex = db.query(AgentExecution).filter(AgentExecution.id == execution_id).one()
    ex.status = "failed"
    ex.attempt = effective_retries + 1
    ex.finished_at = now
    ex.duration_ms = duration_ms
    ex.error_message = str(last_exc)
    ex.logs_json = all_logs
    db.query(AgentRecord).filter(AgentRecord.key == agent_key).update(
        {
            AgentRecord.status: "failed",
            AgentRecord.current_task: None,
            AgentRecord.last_run_at: now,
            AgentRecord.next_run_at: now + timedelta(minutes=rec.schedule_minutes),
            AgentRecord.last_error: str(last_exc),
            AgentRecord.total_runs: AgentRecord.total_runs + 1,
            AgentRecord.failed_runs: AgentRecord.failed_runs + 1,
            AgentRecord.total_duration_ms: AgentRecord.total_duration_ms + duration_ms,
        },
        synchronize_session=False,
    )
    db.commit()
    db.refresh(ex)

    broker.publish(
        "agent.failed",
        {"agent_key": agent_key, "name": agent.name, "execution_id": ex.id, "error": str(last_exc)},
        outlet_id=outlet_id, source=agent_key, correlation_id=corr_id,
    )
    return ex


def dispatch_event(
    db: Session,
    event_type: str,
    source: str,
    outlet_id: Optional[int] = None,
    payload: Optional[dict[str, Any]] = None,
    severity: str = "medium",
    dedup_key: Optional[str] = None,
    correlation_id: Optional[str] = None,
    depth: int = 0,
    run_orchestrator: bool = True,
) -> dict[str, Any]:
    """
    Persists a business/system event, enforces deduplication & loop depth
    limits, broadcasts it over WebSocket, and executes subscribed agents
    followed by the Orchestrator and NotificationActionAgent.
    """
    ensure_agents_seeded(db)
    corr_id = correlation_id or uuid.uuid4().hex

    if event_type not in ALLOWED_EVENT_TYPES:
        raise ValueError(f"Unsupported event_type '{event_type}'. Allowed: {sorted(ALLOWED_EVENT_TYPES)}")
    if payload is not None and not isinstance(payload, dict):
        raise ValueError("Event payload must be a JSON object")

    if depth > MAX_EVENT_DEPTH:
        logger.warning("Dropping event %s (depth=%d > MAX_EVENT_DEPTH)", event_type, depth)
        return {"status": "dropped_max_depth", "correlation_id": corr_id, "executions": []}

    if dedup_key:
        since = datetime.now(timezone.utc) - timedelta(seconds=60)
        dup = db.query(AgentEvent).filter(
            AgentEvent.dedup_key == dedup_key, AgentEvent.created_at >= since,
        ).first()
        if dup:
            return {"status": "deduplicated", "event_id": dup.event_id, "correlation_id": dup.correlation_id, "executions": []}

    ev = AgentEvent(
        event_id=uuid.uuid4().hex,
        dedup_key=dedup_key,
        event_type=event_type,
        source=source,
        outlet_id=outlet_id,
        correlation_id=corr_id,
        depth=depth,
        severity=severity,
        payload_json=payload or {},
        status="pending",
    )
    db.add(ev)
    db.commit()
    db.refresh(ev)

    broker.publish(
        event_type,
        payload or {},
        outlet_id=outlet_id, source=source, correlation_id=corr_id,
        event_id=ev.event_id,
    )

    subscribers = [a.key for a in _AGENT_INSTANCES if event_type in a.subscribed_events]
    executions: list[AgentExecution] = []
    any_failed = False

    for key in subscribers:
        ex = run_agent(
            db, key, trigger_type="event", outlet_id=outlet_id,
            correlation_id=corr_id, event_db_id=ev.id,
            event_type=event_type, event_payload=payload,
        )
        executions.append(ex)
        if ex.status == "failed":
            any_failed = True

    if run_orchestrator and subscribers:
        orch_ex = run_agent(
            db, "intelligence_orchestrator", trigger_type="event", outlet_id=outlet_id,
            correlation_id=corr_id, event_db_id=ev.id, event_type=event_type,
        )
        executions.append(orch_ex)
        notif_ex = run_agent(
            db, "notification_action", trigger_type="event", outlet_id=outlet_id,
            correlation_id=corr_id, event_db_id=ev.id, event_type=event_type,
        )
        executions.append(notif_ex)

    ev.status = "failed" if any_failed else "processed"
    db.commit()

    return {
        "status": ev.status,
        "event_id": ev.event_id,
        "correlation_id": corr_id,
        "triggered_agents": [e.agent_key for e in executions],
        "executions": [e.id for e in executions],
    }
