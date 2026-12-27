"""
Explicit 11-state orchestration lifecycle and transition enforcement.
"""
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.orchestration import OrchestrationRun, OrchestrationStateTransition
from app.services.audit_trail import record_audit_event
from app.services.realtime import sanitize_payload

ORCHESTRATION_STATES: frozenset[str] = frozenset({
    "CREATED",
    "PLANNING",
    "PLANNED",
    "RUNNING",
    "PARTIALLY_COMPLETED",
    "VALIDATING",
    "CONFLICT_DETECTED",
    "NEEDS_HUMAN_REVIEW",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
})

TERMINAL_STATES: frozenset[str] = frozenset({
    "COMPLETED",
    "FAILED",
    "CANCELLED",
})

EXECUTABLE_STATES: frozenset[str] = frozenset({
    "PLANNED",
})

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "CREATED": frozenset({"PLANNING", "FAILED", "CANCELLED"}),
    "PLANNING": frozenset({"PLANNED", "FAILED", "CANCELLED"}),
    "PLANNED": frozenset({"RUNNING", "FAILED", "CANCELLED"}),
    "RUNNING": frozenset({"PARTIALLY_COMPLETED", "VALIDATING", "FAILED", "CANCELLED"}),
    "PARTIALLY_COMPLETED": frozenset({"VALIDATING", "NEEDS_HUMAN_REVIEW", "FAILED", "CANCELLED"}),
    "VALIDATING": frozenset({"CONFLICT_DETECTED", "COMPLETED", "PARTIALLY_COMPLETED", "NEEDS_HUMAN_REVIEW", "FAILED", "CANCELLED"}),
    "CONFLICT_DETECTED": frozenset({"COMPLETED", "NEEDS_HUMAN_REVIEW", "FAILED", "CANCELLED"}),
    "NEEDS_HUMAN_REVIEW": frozenset({"COMPLETED", "CANCELLED", "FAILED"}),
    "COMPLETED": frozenset(),
    "FAILED": frozenset(),
    "CANCELLED": frozenset(),
}


class IllegalStateTransitionError(ValueError):
    """Raised when an orchestration run attempts an illegal state transition."""


def can_transition(from_state: str, to_state: str) -> bool:
    return to_state in ALLOWED_TRANSITIONS.get(from_state, frozenset())


def transition_run(
    db: Session,
    run: OrchestrationRun,
    to_state: str,
    *,
    actor_type: str = "system",
    actor_label: str = "orchestration_coordinator",
    actor_user_id: Optional[int] = None,
    reason: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
    pending_events: Optional[list[dict[str, Any]]] = None,
) -> OrchestrationStateTransition:
    from_state = run.status
    if to_state not in ORCHESTRATION_STATES:
        raise IllegalStateTransitionError(f"Unknown orchestration state '{to_state}'.")
    if from_state == to_state:
        raise IllegalStateTransitionError(f"Redundant self-transition '{from_state}' -> '{to_state}'.")
    if not can_transition(from_state, to_state):
        raise IllegalStateTransitionError(
            f"Illegal orchestration transition: '{from_state}' -> '{to_state}'."
        )

    now = datetime.now(timezone.utc)
    run.status = to_state
    run.version = int(run.version or 1) + 1
    if to_state == "RUNNING" and run.started_at is None:
        run.started_at = now
    if to_state in ("COMPLETED", "FAILED", "NEEDS_HUMAN_REVIEW") and run.completed_at is None:
        run.completed_at = now
    if to_state == "CANCELLED":
        run.cancelled_at = now
        if run.completed_at is None:
            run.completed_at = now

    safe_meta = sanitize_payload(metadata or {})
    tr = OrchestrationStateTransition(
        run_id=run.id,
        from_state=from_state,
        to_state=to_state,
        actor_type=actor_type,
        actor_label=actor_label[:150],
        actor_user_id=actor_user_id,
        reason=reason,
        metadata_json=safe_meta,
        transitioned_at=now,
    )
    db.add(tr)
    db.flush()

    record_audit_event(
        db,
        entity_type="orchestration_run",
        entity_id=run.id,
        event_name=f"orchestration.state.{to_state.lower()}",
        actor_type=actor_type,
        actor_label=actor_label,
        actor_user_id=actor_user_id,
        outlet_id=run.outlet_id,
        correlation_id=run.correlation_id,
        from_state=from_state,
        to_state=to_state,
        reason=reason,
        metadata={"run_uid": run.run_uid, **safe_meta},
    )

    if pending_events is not None:
        event_map = {
            "PLANNED": "orchestration.planned",
            "RUNNING": "orchestration.started",
            "CONFLICT_DETECTED": "conflict.detected",
            "COMPLETED": "orchestration.completed",
            "NEEDS_HUMAN_REVIEW": "orchestration.completed",
            "FAILED": "orchestration.completed",
            "CANCELLED": "orchestration.cancelled",
        }
        ev_type = event_map.get(to_state)
        if ev_type:
            pending_events.append({
                "event_type": ev_type,
                "outlet_id": run.outlet_id,
                "source": "orchestration_coordinator",
                "correlation_id": run.correlation_id,
                "payload": {
                    "run_uid": run.run_uid,
                    "title": run.title,
                    "from_state": from_state,
                    "to_state": to_state,
                    "requires_human_review": bool(run.requires_human_review),
                },
            })
    return tr
