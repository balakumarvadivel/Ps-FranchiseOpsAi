"""
Phase 4.9.6 Operational Observability, Monitoring, Resilience & Incident Router
--------------------------------------------------------------------------------
Mounted at `/api/v1/operations`. Enforces JWT, RBAC (admin-only incident and
recovery controls), strict pagination/window bounds, safe non-secret health
responses, and outlet isolation via `scoped_outlet_ids()` / `apply_outlet_scope()`.
"""
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings
from app.core.deps import get_current_user, require_role, scoped_outlet_ids
from app.core.scoping import apply_outlet_scope
from app.database import get_db
from app.models.agents import AgentExecution
from app.models.operations import (
    CircuitBreakerState,
    OperationalIncident,
    OperationalTelemetryEvent,
    RecoveryAttempt,
)
from app.models.user import User
from app.services.audit_trail import record_audit_event
from app.services.intelligence.reasoning_provider import ProviderFactory
from app.services.operations.incidents import (
    IncidentTransitionError,
    evaluate_platform_incidents,
    transition_incident,
)
from app.services.operations.monitoring import (
    get_agent_monitoring_report,
    get_operations_overview,
)
from app.services.operations.resilience import reset_breaker, run_safe_recovery_cycle
from app.services.realtime import broker
from app.services.scheduler import get_scheduler_status

router = APIRouter(prefix="/api/v1/operations", tags=["Operations & Reliability (Phase 4.9)"])


class IncidentNoteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    notes: Optional[str] = Field(None, max_length=1000)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt else None


def _ser_incident(i: OperationalIncident) -> dict[str, Any]:
    return {
        "id": i.id,
        "incident_key": i.incident_key,
        "dedup_key": i.dedup_key,
        "title": i.title,
        "description": i.description,
        "category": i.category,
        "severity": i.severity,
        "status": i.status,
        "outlet_id": i.outlet_id,
        "agent_key": i.agent_key,
        "related_entity_type": i.related_entity_type,
        "related_entity_id": i.related_entity_id,
        "correlation_id": i.correlation_id,
        "occurrence_count": i.occurrence_count,
        "first_seen_at": _iso(i.first_seen_at),
        "last_seen_at": _iso(i.last_seen_at),
        "acknowledged_by": i.acknowledged_by,
        "acknowledged_at": _iso(i.acknowledged_at),
        "resolved_by": i.resolved_by,
        "resolved_at": _iso(i.resolved_at),
        "resolution_notes": i.resolution_notes,
        "evidence": i.evidence_json or {},
        "version": i.version,
    }


def _ser_event(e: OperationalTelemetryEvent) -> dict[str, Any]:
    return {
        "id": e.id,
        "event_uid": e.event_uid,
        "correlation_id": e.correlation_id,
        "parent_event_uid": e.parent_event_uid,
        "source_component": e.source_component,
        "event_type": e.event_type,
        "category": e.category,
        "severity": e.severity,
        "status": e.status,
        "agent_key": e.agent_key,
        "outlet_id": e.outlet_id,
        "entity_type": e.entity_type,
        "entity_id": e.entity_id,
        "attempt": e.attempt,
        "retry_count": e.retry_count,
        "duration_ms": float(e.duration_ms) if e.duration_ms is not None else None,
        "failure_category": e.failure_category,
        "error_summary": e.error_summary,
        "provider_name": e.provider_name,
        "model_name": e.model_name,
        "prompt_tokens": e.prompt_tokens,
        "completion_tokens": e.completion_tokens,
        "estimated_cost_usd": float(e.estimated_cost_usd) if e.estimated_cost_usd is not None else None,
        "metadata": e.metadata_json or {},
        "occurred_at": _iso(e.occurred_at),
    }


def _get_scoped_incident(db: Session, ref: str, current_user: User) -> OperationalIncident:
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(OperationalIncident), OperationalIncident, allowed)
    inc = (
        q.filter(OperationalIncident.id == int(ref)).first()
        if ref.isdigit()
        else q.filter(OperationalIncident.incident_key == ref).first()
    )
    if not inc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Incident not found")
    return inc


@router.get("/health")
def operations_health(db: Session = Depends(get_db)):
    """Safe operational health check — NEVER exposes secrets, DSNs, or credentials."""
    db_ok = False
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False
    rt = broker.status() if hasattr(broker, "status") else {"active_connections": broker.active_count(), "degraded": False}
    return {
        "status": "healthy" if (db_ok and not rt.get("degraded")) else "degraded" if db_ok else "unavailable",
        "database_connected": db_ok,
        "realtime_mode": rt.get("mode", "memory"),
        "realtime_degraded": bool(rt.get("degraded", False)),
        "active_ws_connections": rt.get("active_connections", 0),
        "llm_provider_mode": (settings.LLM_PROVIDER_MODE or "disabled").lower(),
        "autonomy_mode": (settings.AUTONOMY_MODE or "advisory").lower(),
        "scheduler_running": bool(get_scheduler_status().get("running", False)),
    }


@router.get("/overview")
def operations_overview(
    window_hours: int = Query(24, ge=1, le=720),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    return get_operations_overview(db, allowed_outlet_ids=allowed, window_hours=window_hours)


@router.get("/agents")
def operations_agents(
    window_hours: int = Query(24, ge=1, le=720),
    agent_key: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    return {
        "window_hours": window_hours,
        "provider_status": ProviderFactory.status(),
        "items": get_agent_monitoring_report(
            db, allowed_outlet_ids=allowed, window_hours=window_hours, agent_key=agent_key,
        ),
    }


@router.get("/executions")
def operations_executions(
    window_hours: int = Query(24, ge=1, le=720),
    agent_key: Optional[str] = None,
    status_filter: Optional[str] = Query(None, alias="status"),
    correlation_id: Optional[str] = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    since = datetime.now(timezone.utc) - timedelta(hours=window_hours)
    q = db.query(AgentExecution).filter(AgentExecution.started_at >= since)
    if allowed is not None:
        q = q.filter(AgentExecution.outlet_id.in_(allowed) | AgentExecution.outlet_id.is_(None))
    if agent_key:
        q = q.filter(AgentExecution.agent_key == agent_key)
    if status_filter:
        q = q.filter(AgentExecution.status == status_filter)
    if correlation_id:
        q = q.filter(AgentExecution.correlation_id == correlation_id)
    total = q.count()
    rows = q.order_by(AgentExecution.started_at.desc(), AgentExecution.id.desc()).offset(offset).limit(limit).all()
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [
            {
                "id": r.id,
                "agent_key": r.agent_key,
                "trigger_type": r.trigger_type,
                "correlation_id": r.correlation_id,
                "outlet_id": r.outlet_id,
                "status": r.status,
                "attempt": r.attempt,
                "started_at": _iso(r.started_at),
                "finished_at": _iso(r.finished_at),
                "duration_ms": float(r.duration_ms) if r.duration_ms is not None else None,
                "summary": r.summary,
                "error_message": (r.error_message or "")[:300] if r.error_message else None,
            }
            for r in rows
        ],
    }


@router.get("/incidents")
def list_incidents(
    status_filter: Optional[str] = Query(None, alias="status"),
    severity: Optional[str] = None,
    category: Optional[str] = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(OperationalIncident), OperationalIncident, allowed)
    if status_filter:
        q = q.filter(OperationalIncident.status == status_filter)
    if severity:
        q = q.filter(OperationalIncident.severity == severity)
    if category:
        q = q.filter(OperationalIncident.category == category)
    total = q.count()
    rows = q.order_by(OperationalIncident.last_seen_at.desc(), OperationalIncident.id.desc()).offset(offset).limit(limit).all()
    return {"total": total, "limit": limit, "offset": offset, "items": [_ser_incident(i) for i in rows]}


@router.post("/incidents/evaluate")
def trigger_incident_evaluation(
    window_hours: int = Query(24, ge=1, le=720),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    results = evaluate_platform_incidents(db, window_hours=window_hours)
    return {"evaluated": len(results), "incidents": results}


@router.get("/incidents/{incident_ref}")
def get_incident(
    incident_ref: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return _ser_incident(_get_scoped_incident(db, incident_ref, current_user))


@router.post("/incidents/{incident_ref}/acknowledge")
def acknowledge_incident(
    incident_ref: str,
    body: IncidentNoteIn = IncidentNoteIn(),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    inc = _get_scoped_incident(db, incident_ref, current_user)
    try:
        updated = transition_incident(db, inc, "acknowledged", user=current_user, notes=body.notes)
    except IncidentTransitionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return _ser_incident(updated)


@router.post("/incidents/{incident_ref}/resolve")
def resolve_incident(
    incident_ref: str,
    body: IncidentNoteIn = IncidentNoteIn(),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    inc = _get_scoped_incident(db, incident_ref, current_user)
    try:
        updated = transition_incident(db, inc, "resolved", user=current_user, notes=body.notes)
    except IncidentTransitionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return _ser_incident(updated)


@router.post("/incidents/{incident_ref}/suppress")
def suppress_incident(
    incident_ref: str,
    body: IncidentNoteIn = IncidentNoteIn(),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    inc = _get_scoped_incident(db, incident_ref, current_user)
    try:
        updated = transition_incident(db, inc, "suppressed", user=current_user, notes=body.notes)
    except IncidentTransitionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return _ser_incident(updated)


@router.get("/recovery")
def get_recovery_status(
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    breakers = db.query(CircuitBreakerState).order_by(CircuitBreakerState.breaker_key.asc()).all()
    rec_q = apply_outlet_scope(db.query(RecoveryAttempt), RecoveryAttempt, allowed)
    attempts = rec_q.order_by(RecoveryAttempt.created_at.desc(), RecoveryAttempt.id.desc()).limit(limit).all()
    dead_letters = sum(1 for a in attempts if a.status == "dead_lettered")
    return {
        "autonomy_mode": (settings.AUTONOMY_MODE or "advisory").lower(),
        "dead_letter_count": dead_letters,
        "idempotency_protection_enabled": True,
        "circuit_breakers": [
            {
                "breaker_key": b.breaker_key,
                "dependency_name": b.dependency_name,
                "state": b.state,
                "failure_count": b.failure_count,
                "success_count": b.success_count,
                "failure_threshold": b.failure_threshold,
                "recovery_timeout_seconds": b.recovery_timeout_seconds,
                "last_failure_at": _iso(b.last_failure_at),
                "last_success_at": _iso(b.last_success_at),
                "last_error_category": b.last_error_category,
            }
            for b in breakers
        ],
        "attempts": [
            {
                "id": a.id,
                "attempt_uid": a.attempt_uid,
                "operation_type": a.operation_type,
                "entity_type": a.entity_type,
                "entity_id": a.entity_id,
                "outlet_id": a.outlet_id,
                "correlation_id": a.correlation_id,
                "attempt_number": a.attempt_number,
                "max_attempts": a.max_attempts,
                "backoff_ms": a.backoff_ms,
                "failure_category": a.failure_category,
                "status": a.status,
                "error_summary": a.error_summary,
                "idempotency_protected": bool(a.idempotency_key),
                "created_at": _iso(a.created_at),
                "completed_at": _iso(a.completed_at),
            }
            for a in attempts
        ],
    }


@router.post("/recovery/run")
def trigger_safe_recovery(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    result = run_safe_recovery_cycle(db)
    record_audit_event(
        db,
        entity_type="operations_recovery",
        entity_id=0,
        event_name="recovery.cycle_executed",
        actor_type="user",
        actor_label=current_user.full_name,
        actor_user_id=current_user.id,
        correlation_id=result["correlation_id"],
        metadata=result,
    )
    db.commit()
    return result


@router.post("/recovery/breakers/{breaker_key}/reset")
def reset_circuit_breaker(
    breaker_key: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    cb = reset_breaker(db, breaker_key)
    record_audit_event(
        db,
        entity_type="circuit_breaker",
        entity_id=cb.id,
        event_name="circuit_breaker.reset",
        actor_type="user",
        actor_label=current_user.full_name,
        actor_user_id=current_user.id,
        metadata={"breaker_key": breaker_key, "state": cb.state},
    )
    db.commit()
    return {"breaker_key": cb.breaker_key, "state": cb.state, "failure_count": cb.failure_count}


@router.get("/events")
def list_telemetry_events(
    correlation_id: Optional[str] = None,
    agent_key: Optional[str] = None,
    category: Optional[str] = None,
    severity: Optional[str] = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(OperationalTelemetryEvent), OperationalTelemetryEvent, allowed)
    if correlation_id:
        q = q.filter(OperationalTelemetryEvent.correlation_id == correlation_id)
    if agent_key:
        q = q.filter(OperationalTelemetryEvent.agent_key == agent_key)
    if category:
        q = q.filter(OperationalTelemetryEvent.category == category)
    if severity:
        q = q.filter(OperationalTelemetryEvent.severity == severity)
    total = q.count()
    rows = q.order_by(OperationalTelemetryEvent.occurred_at.desc(), OperationalTelemetryEvent.id.desc()).offset(offset).limit(limit).all()
    return {"total": total, "limit": limit, "offset": offset, "items": [_ser_event(e) for e in rows]}
