"""
Versioned Autonomy Policy Management Service.

REUSES existing Phase 4.8.6 `autonomy_policies` table (zero duplicate table).
Stores immutable snapshots in `autonomy_policy_versions` on every create/update.
Enforces strict invariants:
- `NEVER_AUTONOMOUS_ACTIONS` and `high`/`critical` risk actions CANNOT be
  configured with `autonomy_level='restricted_low_risk_auto'` or `requires_approval=False`.
- Only `admin` may create/update/toggle autonomy policies.
- Agents cannot modify their own policies.
"""
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.intelligence import AutonomyPolicy
from app.models.risk_autonomy import AutonomyPolicyVersion
from app.models.user import User
from app.services.action_registry import ActionValidationError, get_action_spec
from app.services.intelligence.autonomy import (
    ALLOWED_AUTONOMY_LEVELS,
    NEVER_AUTONOMOUS_ACTIONS,
)
from app.services.risk_autonomy.controls import (
    RiskConflictError,
    RiskError,
    RiskPermissionError,
    log_risk_audit,
)
from app.services.realtime import broker

RISK_RANK = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}


def _snapshot(p: AutonomyPolicy, version: int) -> dict[str, Any]:
    return {
        "policy_key": p.policy_key,
        "name": p.name,
        "action_type": p.action_type,
        "outlet_id": p.outlet_id,
        "risk_category": p.risk_category,
        "autonomy_level": p.autonomy_level,
        "requires_approval": bool(p.requires_approval),
        "is_enabled": bool(p.is_enabled),
        "conditions": dict(p.conditions_json or {}),
        "limits": dict(p.limits_json or {}),
        "expires_at": p.expires_at.isoformat() if p.expires_at else None,
        "version": version,
    }


def current_policy_version(db: Session, policy_id: int) -> int:
    v = (
        db.query(func.coalesce(func.max(AutonomyPolicyVersion.version_number), 1))
        .filter(AutonomyPolicyVersion.policy_id == policy_id)
        .scalar()
    )
    return int(v or 1)


def _validate_policy_safety(
    *,
    action_type: str,
    autonomy_level: str,
    requires_approval: bool,
    risk_category: str,
    limits: dict[str, Any],
) -> None:
    try:
        spec = get_action_spec(action_type)
    except ActionValidationError as exc:
        raise RiskError(str(exc)) from exc

    if autonomy_level not in ALLOWED_AUTONOMY_LEVELS:
        raise RiskError(f"Invalid autonomy_level '{autonomy_level}'.")

    rk = risk_category.upper()
    if rk not in RISK_RANK:
        raise RiskError(f"Invalid risk_category '{risk_category}'.")

    # Never permit autonomous mode for forbidden, high/critical, or approval-mandated actions
    if autonomy_level == "restricted_low_risk_auto" or not requires_approval:
        if action_type in NEVER_AUTONOMOUS_ACTIONS:
            raise RiskError(
                f"Policy safety violation: action '{action_type}' is permanently forbidden from autonomous execution."
            )
        if spec.risk_class in ("high", "critical") or spec.requires_approval:
            raise RiskError(
                f"Policy safety violation: action '{action_type}' (risk={spec.risk_class}, requires_approval={spec.requires_approval}) cannot be made autonomous."
            )
        if rk in ("HIGH", "CRITICAL"):
            raise RiskError("Autonomous policy max risk_category cannot be HIGH or CRITICAL.")

    max_cost = limits.get("max_financial_impact")
    if max_cost is not None:
        if isinstance(max_cost, bool) or not isinstance(max_cost, (int, float)) or max_cost < 0:
            raise RiskError("limits.max_financial_impact must be a non-negative number.")

    min_conf = limits.get("min_evidence_confidence")
    if min_conf is not None:
        if isinstance(min_conf, bool) or not isinstance(min_conf, (int, float)) or min_conf < 0 or min_conf > 100:
            raise RiskError("limits.min_evidence_confidence must be in [0, 100].")

    max_per_day = limits.get("max_per_day")
    if max_per_day is not None:
        if isinstance(max_per_day, bool) or not isinstance(max_per_day, int) or max_per_day < 0:
            raise RiskError("limits.max_per_day must be a non-negative integer.")


def create_or_update_policy(
    db: Session,
    *,
    actor: User,
    policy_key: str,
    name: str,
    action_type: str,
    risk_category: str = "LOW",
    autonomy_level: str = "approval_required",
    requires_approval: bool = True,
    is_enabled: bool = True,
    outlet_id: Optional[int] = None,
    description: Optional[str] = None,
    conditions: Optional[dict[str, Any]] = None,
    limits: Optional[dict[str, Any]] = None,
    expires_at: Optional[datetime] = None,
    change_reason: str = "Policy configured by admin",
) -> tuple[AutonomyPolicy, int]:
    if (actor.role.name if actor.role else "") != "admin":
        raise RiskPermissionError("Only admin may create or update autonomy policies.")

    clean_key = (policy_key or "").strip().lower()
    if len(clean_key) < 3:
        raise RiskError("policy_key must be at least 3 characters.")

    clean_limits = dict(limits or {})
    clean_conds = dict(conditions or {})
    _validate_policy_safety(
        action_type=action_type,
        autonomy_level=autonomy_level,
        requires_approval=requires_approval,
        risk_category=risk_category,
        limits=clean_limits,
    )

    existing = db.query(AutonomyPolicy).filter(AutonomyPolicy.policy_key == clean_key).first()
    if existing:
        prev_ver = current_policy_version(db, existing.id)
        new_ver = prev_ver + 1
        prev_state = "enabled" if existing.is_enabled else "disabled"
        existing.name = name.strip()[:160]
        existing.description = description
        existing.outlet_id = outlet_id
        existing.action_type = action_type
        existing.risk_category = risk_category.lower()
        existing.autonomy_level = autonomy_level
        existing.requires_approval = bool(requires_approval)
        existing.is_enabled = bool(is_enabled)
        existing.conditions_json = clean_conds
        existing.limits_json = clean_limits
        existing.expires_at = expires_at
        pol = existing
        ev_type = "autonomy.policy.updated"
    else:
        new_ver = 1
        prev_state = None
        pol = AutonomyPolicy(
            policy_key=clean_key,
            name=name.strip()[:160],
            description=description,
            outlet_id=outlet_id,
            action_type=action_type,
            risk_category=risk_category.lower(),
            autonomy_level=autonomy_level,
            requires_approval=bool(requires_approval),
            is_enabled=bool(is_enabled),
            conditions_json=clean_conds,
            limits_json=clean_limits,
            expires_at=expires_at,
            created_by=actor.id,
        )
        db.add(pol)
        db.flush()
        ev_type = "autonomy.policy.created"

    ver = AutonomyPolicyVersion(
        version_uid=uuid.uuid4().hex,
        policy_id=pol.id,
        version_number=new_ver,
        snapshot_json=_snapshot(pol, new_ver),
        change_reason=(change_reason or "Policy updated").strip()[:1000],
        changed_by_user_id=actor.id,
        changed_by_email=actor.email,
    )
    db.add(ver)
    db.flush()

    log_risk_audit(
        db,
        event_type=ev_type,
        entity_type="policy",
        entity_uid=pol.policy_key,
        actor=actor,
        action_type=pol.action_type,
        outlet_id=pol.outlet_id,
        from_state=prev_state,
        to_state="enabled" if pol.is_enabled else "disabled",
        reason=ver.change_reason,
        metadata={"version": new_ver, "autonomy_level": pol.autonomy_level},
        mirror_entity_id=pol.id,
    )
    db.commit()
    db.refresh(pol)
    broker.publish(
        ev_type,
        {"policy_key": pol.policy_key, "version": new_ver, "is_enabled": bool(pol.is_enabled)},
        outlet_id=pol.outlet_id,
        source="risk_autonomy",
    )
    return pol, new_ver


def toggle_policy(
    db: Session,
    *,
    policy_key: str,
    is_enabled: bool,
    reason: str,
    actor: User,
) -> tuple[AutonomyPolicy, int]:
    if (actor.role.name if actor.role else "") != "admin":
        raise RiskPermissionError("Only admin may enable or disable autonomy policies.")
    pol = db.query(AutonomyPolicy).filter(AutonomyPolicy.policy_key == policy_key).first()
    if not pol:
        raise RiskError(f"Autonomy policy '{policy_key}' not found.")

    clean_reason = (reason or "").strip()
    if len(clean_reason) < 5:
        raise RiskError("Reason must be at least 5 characters.")

    prev = "enabled" if pol.is_enabled else "disabled"
    pol.is_enabled = bool(is_enabled)
    new_ver = current_policy_version(db, pol.id) + 1
    db.add(
        AutonomyPolicyVersion(
            version_uid=uuid.uuid4().hex,
            policy_id=pol.id,
            version_number=new_ver,
            snapshot_json=_snapshot(pol, new_ver),
            change_reason=clean_reason[:1000],
            changed_by_user_id=actor.id,
            changed_by_email=actor.email,
        )
    )
    log_risk_audit(
        db,
        event_type="autonomy.policy.enabled" if is_enabled else "autonomy.policy.disabled",
        entity_type="policy",
        entity_uid=pol.policy_key,
        actor=actor,
        action_type=pol.action_type,
        outlet_id=pol.outlet_id,
        from_state=prev,
        to_state="enabled" if is_enabled else "disabled",
        reason=clean_reason,
        metadata={"version": new_ver},
        mirror_entity_id=pol.id,
    )
    db.commit()
    db.refresh(pol)
    broker.publish(
        "autonomy.policy.toggled",
        {"policy_key": pol.policy_key, "version": new_ver, "is_enabled": bool(pol.is_enabled)},
        outlet_id=pol.outlet_id,
        source="risk_autonomy",
    )
    return pol, new_ver


def find_matching_policy(
    db: Session,
    *,
    action_type: str,
    outlet_id: Optional[int],
) -> Optional[AutonomyPolicy]:
    """Outlet-specific policy takes precedence over global (outlet_id=NULL) policy."""
    q = db.query(AutonomyPolicy).filter(
        AutonomyPolicy.action_type == action_type,
        (AutonomyPolicy.outlet_id == outlet_id) | AutonomyPolicy.outlet_id.is_(None),
    )
    rows = q.all()
    if not rows:
        return None
    # Prefer exact outlet match + enabled
    rows.sort(
        key=lambda p: (
            1 if (outlet_id is not None and p.outlet_id == outlet_id) else 0,
            1 if p.is_enabled else 0,
            p.id,
        ),
        reverse=True,
    )
    return rows[0]


def is_policy_expired(pol: AutonomyPolicy, now: Optional[datetime] = None) -> bool:
    if not pol.expires_at:
        return False
    ref = now or datetime.now(timezone.utc)
    exp = pol.expires_at.replace(tzinfo=timezone.utc) if pol.expires_at.tzinfo is None else pol.expires_at
    return ref >= exp
