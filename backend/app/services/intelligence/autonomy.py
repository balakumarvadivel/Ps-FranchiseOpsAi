"""
Phase 4.8.6 Controlled Autonomy Policy Framework & Dry-Run Simulation
---------------------------------------------------------------------
- Default deployment mode: `AUTONOMY_MODE=advisory` (never auto-executes).
- Hardcoded forbidden autonomous action types (financial, PO, payments,
  payroll, termination, email, irreversible or high/critical risk).
- Reuses `ACTION_REGISTRY` server-side risk classifications & validators;
  NEVER accepts risk classes, approval bypass flags, or permissions from callers/LLMs.
- Emergency kill switch (`autonomy_emergency_switches`, key='global').
- Zero-mutation dry-run simulator (`simulate_action_dry_run`).
"""
from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.models.actions import ActionRecord
from app.models.intelligence import AutonomyEmergencySwitch, AutonomyPolicy
from app.models.inventory import Inventory
from app.models.staff import Employee, Shift
from app.models.user import User
from app.services.action_registry import (
    ActionValidationError,
    compute_payload_hash,
    get_action_spec,
    validate_action_payload,
)
from app.services.audit_trail import record_audit_event

# Strictly forbidden from level-3 autonomous execution regardless of policy rows.
NEVER_AUTONOMOUS_ACTIONS: frozenset[str] = frozenset({
    "purchase_order_draft",
    "purchase_order_submission",
    "email_notification",
    "inventory_status_update",
    "staff_shift_assignment",
    "payment",
    "payroll_change",
    "employee_termination",
    "financial_transaction",
})

ALLOWED_AUTONOMY_LEVELS: frozenset[str] = frozenset({
    "advisory_only",
    "approval_required",
    "restricted_low_risk_auto",
})


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def get_emergency_switch(db: Session) -> AutonomyEmergencySwitch:
    sw = db.query(AutonomyEmergencySwitch).filter(AutonomyEmergencySwitch.switch_key == "global").first()
    if not sw:
        sw = AutonomyEmergencySwitch(
            switch_key="global",
            is_halted=False,
            reason="Default inactive emergency stop switch (AUTONOMY_MODE remains advisory).",
        )
        db.add(sw)
        db.commit()
        db.refresh(sw)
    return sw


def set_emergency_switch(db: Session, *, is_halted: bool, reason: str, user: User) -> AutonomyEmergencySwitch:
    sw = get_emergency_switch(db)
    prev = sw.is_halted
    sw.is_halted = bool(is_halted)
    sw.reason = (reason or "")[:500]
    sw.updated_by = user.id
    record_audit_event(
        db,
        entity_type="autonomy_switch",
        entity_id=sw.id,
        event_name="autonomy.emergency_halted" if is_halted else "autonomy.emergency_resumed",
        actor_type="user",
        actor_label=user.full_name,
        actor_user_id=user.id,
        from_state="halted" if prev else "active",
        to_state="halted" if is_halted else "active",
        reason=sw.reason,
    )
    db.commit()
    db.refresh(sw)
    return sw


def evaluate_autonomy_policy(
    db: Session,
    *,
    action_type: str,
    outlet_id: Optional[int] = None,
    estimated_cost: Optional[Decimal] = None,
) -> dict[str, Any]:
    """
    Server-controlled policy evaluation. Never trusts caller/LLM risk labels.
    """
    global_mode = (settings.AUTONOMY_MODE or "advisory").lower()
    sw = get_emergency_switch(db)

    try:
        spec = get_action_spec(action_type)
    except ActionValidationError as exc:
        return {
            "action_type": action_type,
            "global_autonomy_mode": global_mode,
            "emergency_halted": sw.is_halted,
            "decision": "blocked_unregistered_action",
            "requires_approval": True,
            "auto_execution_permitted": False,
            "risk_category": "critical",
            "reason": str(exc),
        }

    if sw.is_halted:
        return {
            "action_type": action_type,
            "global_autonomy_mode": global_mode,
            "emergency_halted": True,
            "decision": "blocked_emergency_halt",
            "requires_approval": True,
            "auto_execution_permitted": False,
            "risk_category": spec.risk_class,
            "reason": f"Emergency disable switch is active: {sw.reason or 'halted by administrator'}.",
        }

    if action_type in NEVER_AUTONOMOUS_ACTIONS or spec.risk_class in ("high", "critical") or spec.requires_approval:
        return {
            "action_type": action_type,
            "global_autonomy_mode": global_mode,
            "emergency_halted": False,
            "decision": "approval_required",
            "requires_approval": True,
            "auto_execution_permitted": False,
            "risk_category": spec.risk_class,
            "reason": "Server policy mandates human approval for this action type and risk classification.",
        }

    # Global advisory default keeps everything non-autonomous
    if global_mode != "restricted_low_risk_auto":
        return {
            "action_type": action_type,
            "global_autonomy_mode": global_mode,
            "emergency_halted": False,
            "decision": "advisory_only",
            "requires_approval": True,
            "auto_execution_permitted": False,
            "risk_category": spec.risk_class,
            "reason": f"Global AUTONOMY_MODE is '{global_mode}'; autonomous execution is disabled by default.",
        }

    # Even if global mode were explicitly switched, require an active, unexpired, matching policy
    now = datetime.now(timezone.utc)
    pol_q = db.query(AutonomyPolicy).filter(
        AutonomyPolicy.action_type == action_type,
        AutonomyPolicy.is_enabled.is_(True),
        (AutonomyPolicy.outlet_id == outlet_id) | AutonomyPolicy.outlet_id.is_(None),
    )
    policy = pol_q.order_by(AutonomyPolicy.outlet_id.desc()).first()
    if not policy or policy.autonomy_level != "restricted_low_risk_auto" or policy.requires_approval:
        return {
            "action_type": action_type,
            "global_autonomy_mode": global_mode,
            "emergency_halted": False,
            "decision": "approval_required",
            "requires_approval": True,
            "auto_execution_permitted": False,
            "risk_category": spec.risk_class,
            "reason": "No active unrestricted low-risk policy matched; human approval required.",
        }
    if policy.expires_at and now >= _as_utc(policy.expires_at):
        return {
            "action_type": action_type,
            "global_autonomy_mode": global_mode,
            "emergency_halted": False,
            "decision": "approval_required",
            "requires_approval": True,
            "auto_execution_permitted": False,
            "risk_category": spec.risk_class,
            "reason": f"Autonomy policy '{policy.policy_key}' has expired.",
        }

    limits = policy.limits_json or {}
    max_per_day = limits.get("max_per_day")
    if isinstance(max_per_day, int) and max_per_day >= 0:
        since_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
        count_today = db.query(func.count(ActionRecord.id)).filter(
            ActionRecord.action_type == action_type,
            ActionRecord.created_at >= since_day,
        ).scalar() or 0
        if count_today >= max_per_day:
            return {
                "action_type": action_type,
                "global_autonomy_mode": global_mode,
                "emergency_halted": False,
                "decision": "blocked_limit_exceeded",
                "requires_approval": True,
                "auto_execution_permitted": False,
                "risk_category": spec.risk_class,
                "reason": f"Daily execution limit ({max_per_day}) reached for '{action_type}'.",
            }

    return {
        "action_type": action_type,
        "global_autonomy_mode": global_mode,
        "emergency_halted": False,
        "decision": "eligible_restricted_low_risk_auto",
        "requires_approval": False,
        "auto_execution_permitted": True,
        "risk_category": spec.risk_class,
        "policy_key": policy.policy_key,
        "reason": f"Matched active low-risk policy '{policy.policy_key}'.",
    }


def simulate_action_dry_run(
    db: Session,
    *,
    action_type: str,
    outlet_id: Optional[int],
    payload: dict[str, Any],
    allowed_outlet_ids: Optional[list[int]] = None,
) -> dict[str, Any]:
    """
    ZERO-MUTATION dry-run simulation for any proposed action.
    Never writes to business tables or calls external services.
    """
    rejection_reasons: list[str] = []
    preconditions: list[dict[str, Any]] = []
    expected_changes: list[str] = []

    if allowed_outlet_ids is not None:
        if outlet_id is None or outlet_id not in allowed_outlet_ids:
            rejection_reasons.append("Outlet is outside the caller's authorized scope.")

    try:
        spec = get_action_spec(action_type)
        validated_payload, computed_cost = validate_action_payload(action_type, payload)
        preconditions.append({"check": "schema_validation", "passed": True})
    except ActionValidationError as exc:
        rejection_reasons.append(str(exc))
        return {
            "simulated": True,
            "mutated_database": False,
            "action_type": action_type,
            "valid": False,
            "preconditions": [{"check": "schema_validation", "passed": False, "detail": str(exc)}],
            "expected_changes": [],
            "policy_evaluation": evaluate_autonomy_policy(db, action_type=action_type, outlet_id=outlet_id),
            "requires_approval": True,
            "rejection_reasons": rejection_reasons,
            "payload_hash": None,
        }

    # Read-only precondition checks matching action_registry executors
    if action_type == "inventory_status_update":
        inv = db.query(Inventory).filter(Inventory.id == validated_payload["inventory_id"]).first()
        ok = bool(inv and (outlet_id is None or inv.outlet_id == outlet_id))
        preconditions.append({"check": "inventory_exists_in_outlet", "passed": ok})
        if not ok:
            rejection_reasons.append("Inventory record not found in specified outlet.")
        else:
            expected_changes.append(
                f"Inventory #{inv.id} warehouse_status: '{inv.warehouse_status}' -> '{validated_payload['warehouse_status']}'"
            )
    elif action_type == "staff_shift_assignment":
        emp = db.query(Employee).filter(Employee.id == validated_payload["employee_id"], Employee.status == "active").first()
        ok = bool(emp and (outlet_id is None or emp.outlet_id == outlet_id))
        preconditions.append({"check": "active_employee_in_outlet", "passed": ok})
        if not ok:
            rejection_reasons.append("Active employee not found in specified outlet.")
        else:
            s_date = date.fromisoformat(validated_payload["shift_date"])
            t_start = time.fromisoformat(validated_payload["start_time"])
            t_end = time.fromisoformat(validated_payload["end_time"])
            overlap = False
            if t_end <= t_start:
                overlap = True
                rejection_reasons.append("Shift end_time must be after start_time.")
            else:
                existing = db.query(Shift).filter(
                    Shift.employee_id == emp.id, Shift.shift_date == s_date, Shift.status.in_(["scheduled", "completed"]),
                ).all()
                for sh in existing:
                    if t_start < sh.end_time and t_end > sh.start_time:
                        overlap = True
                        rejection_reasons.append(f"Overlaps existing shift #{sh.id}.")
                        break
            preconditions.append({"check": "no_shift_overlap", "passed": not overlap})
            if not overlap:
                expected_changes.append(f"Create scheduled shift for employee #{emp.id} on {s_date} ({t_start}-{t_end})")
    elif action_type == "purchase_order_draft":
        expected_changes.append(
            f"Create INTERNAL PO draft (total={computed_cost}, currency={validated_payload.get('currency', 'INR')}); never submitted externally."
        )
    else:
        expected_changes.append(f"Simulated execution of allowlisted action '{action_type}' (no DB mutation).")

    policy_eval = evaluate_autonomy_policy(
        db, action_type=action_type, outlet_id=outlet_id, estimated_cost=computed_cost,
    )
    p_hash = compute_payload_hash(spec.action_type, outlet_id, validated_payload)

    return {
        "simulated": True,
        "mutated_database": False,
        "action_type": spec.action_type,
        "outlet_id": outlet_id,
        "valid": len(rejection_reasons) == 0,
        "risk_class": spec.risk_class,
        "reversible": spec.reversible,
        "estimated_cost": float(computed_cost) if computed_cost is not None else None,
        "preconditions": preconditions,
        "expected_changes": expected_changes,
        "policy_evaluation": policy_eval,
        "requires_approval": bool(spec.requires_approval or policy_eval["requires_approval"]),
        "rejection_reasons": rejection_reasons,
        "payload_hash": p_hash,
    }
