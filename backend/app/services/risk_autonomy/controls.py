"""
Global Autonomy Controls & Immutable Audit Helper.

Reuses existing Phase 4.8.6 `autonomy_emergency_switches` table:
- `switch_key = 'global'`        : Emergency kill switch (halts ALL autonomous execution)
- `switch_key = 'approval_only'` : Global human-approval-only mode
"""
import uuid
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.intelligence import AutonomyEmergencySwitch
from app.models.risk_autonomy import ExecutionRiskAuditEvent
from app.models.user import User
from app.services.audit_trail import record_audit_event
from app.services.intelligence.autonomy import get_emergency_switch
from app.services.intelligence.context import redact_intelligence_data
from app.services.realtime import broker

ADMIN_CONTROL_ROLES = frozenset({"admin", "regional_manager"})


class RiskError(ValueError):
    """Validation or policy error (HTTP 400)."""


class RiskPermissionError(RiskError):
    """Authorization or segregation-of-duties violation (HTTP 403)."""


class RiskConflictError(RiskError):
    """Conflict, duplicate execution, or blocked state (HTTP 409)."""


def _ensure_switch(db: Session, switch_key: str, default_reason: str) -> AutonomyEmergencySwitch:
    sw = (
        db.query(AutonomyEmergencySwitch)
        .filter(AutonomyEmergencySwitch.switch_key == switch_key)
        .first()
    )
    if not sw:
        sw = AutonomyEmergencySwitch(
            switch_key=switch_key,
            is_halted=False,
            reason=default_reason,
        )
        try:
            db.add(sw)
            db.commit()
            db.refresh(sw)
        except IntegrityError:
            db.rollback()
            sw = (
                db.query(AutonomyEmergencySwitch)
                .filter(AutonomyEmergencySwitch.switch_key == switch_key)
                .one()
            )
    return sw


def get_approval_only_switch(db: Session) -> AutonomyEmergencySwitch:
    return _ensure_switch(
        db,
        "approval_only",
        "Global approval-only mode inactive (explicit policy required for any autonomy).",
    )


def get_control_state(db: Session) -> dict[str, Any]:
    g = _ensure_switch(
        db,
        "global",
        "Default inactive emergency stop switch (AUTONOMY_MODE remains advisory).",
    )
    a = get_approval_only_switch(db)
    return {
        "emergency_stop_active": bool(g.is_halted),
        "emergency_stop_reason": g.reason,
        "emergency_stop_updated_at": g.updated_at.isoformat() if g.updated_at else None,
        "approval_only_mode": bool(a.is_halted),
        "approval_only_reason": a.reason,
        "approval_only_updated_at": a.updated_at.isoformat() if a.updated_at else None,
        "effective_mode": (
            "EMERGENCY_STOP"
            if g.is_halted
            else ("APPROVAL_ONLY" if a.is_halted else "POLICY_GOVERNED")
        ),
    }


def log_risk_audit(
    db: Session,
    *,
    event_type: str,
    entity_type: str,
    entity_uid: str,
    actor: User,
    action_type: Optional[str] = None,
    agent_key: Optional[str] = None,
    outlet_id: Optional[int] = None,
    from_state: Optional[str] = None,
    to_state: Optional[str] = None,
    reason: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
    mirror_entity_id: Optional[int] = None,
) -> ExecutionRiskAuditEvent:
    safe_meta = redact_intelligence_data(metadata or {})
    ev = ExecutionRiskAuditEvent(
        event_uid=uuid.uuid4().hex,
        event_type=event_type,
        entity_type=entity_type,
        entity_uid=entity_uid,
        action_type=action_type,
        agent_key=agent_key,
        outlet_id=outlet_id,
        from_state=from_state,
        to_state=to_state,
        actor_user_id=actor.id,
        actor_email=actor.email,
        reason=reason,
        metadata_json=safe_meta,
    )
    db.add(ev)
    db.flush()

    if mirror_entity_id is not None:
        record_audit_event(
            db,
            entity_type=f"risk_{entity_type}",
            entity_id=mirror_entity_id,
            event_name=event_type,
            actor_type="user",
            actor_label=f"user:{actor.email}",
            actor_user_id=actor.id,
            outlet_id=outlet_id,
            from_state=from_state,
            to_state=to_state,
            reason=reason,
            metadata={"entity_uid": entity_uid, **safe_meta},
        )
    return ev


def set_control_switch(
    db: Session,
    *,
    switch_key: str,
    active: bool,
    reason: str,
    actor: User,
) -> dict[str, Any]:
    role_name = actor.role.name if actor.role else ""
    if role_name != "admin":
        raise RiskPermissionError("Only admin may modify global autonomy controls.")
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 5:
        raise RiskError("Control change reason must be at least 5 characters.")

    if switch_key == "global":
        sw = _ensure_switch(
            db,
            "global",
            "Default inactive emergency stop switch (AUTONOMY_MODE remains advisory).",
        )
        event_type = "autonomy.emergency_stop.activated" if active else "autonomy.emergency_stop.resumed"
    elif switch_key == "approval_only":
        sw = get_approval_only_switch(db)
        event_type = "autonomy.approval_only.enabled" if active else "autonomy.approval_only.disabled"
    else:
        raise RiskError(f"Unsupported control switch '{switch_key}'.")

    prev = "active" if sw.is_halted else "inactive"
    sw.is_halted = bool(active)
    sw.reason = clean_reason[:500]
    sw.updated_by = actor.id
    db.flush()

    log_risk_audit(
        db,
        event_type=event_type,
        entity_type="control",
        entity_uid=f"switch:{switch_key}",
        actor=actor,
        from_state=prev,
        to_state="active" if active else "inactive",
        reason=clean_reason,
        metadata={"switch_key": switch_key, "is_halted": bool(active)},
        mirror_entity_id=sw.id,
    )
    db.commit()
    state = get_control_state(db)
    broker.publish(event_type, state, outlet_id=None, source="risk_autonomy")
    return state
