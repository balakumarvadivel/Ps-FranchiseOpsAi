"""
Deterministic Learning Governance Rules & Immutable Audit Helper.

Security guarantees:
- Agents/proposals can NEVER modify security policies, roles, permissions,
  approval flags, timeouts, retries, or autonomous execution settings.
- Minimum verified independent sample size & confidence thresholds enforced.
- Single-user dominance protection downgrades skewed feedback to EVALUATION_ONLY.
- Human approval required for every consequential profile change; self-approval blocked.
"""
import uuid
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.learning import AgentLearningAuditEvent
from app.models.user import User
from app.services.audit_trail import record_audit_event
from app.services.intelligence.context import redact_intelligence_data

MIN_VERIFIED_SAMPLES = 3
MIN_CONFIDENCE_THRESHOLD = 60.0
MAX_SINGLE_USER_RATIO = 0.65
DEGRADATION_DROP_THRESHOLD = 15.0

# Hard-blocked keys: learning profiles may NEVER alter these!
FORBIDDEN_PROFILE_KEYS: frozenset[str] = frozenset({
    "allowed_roles",
    "permissions",
    "roles",
    "is_enabled",
    "requires_approval",
    "approval_required",
    "bypass_approval",
    "auto_execute",
    "execute_actions",
    "max_retries",
    "timeout_seconds",
    "max_depth",
    "max_concurrent",
    "allowed_capabilities",
    "secret_key",
    "policy",
})

# Allowlisted safe advisory tuning parameters ONLY
ALLOWED_PROFILE_KEYS: frozenset[str] = frozenset({
    "ranking_weight",
    "freshness_bias",
    "min_confidence_hint",
    "advisory_mode",
    "conflict_priority_adjustment",
    "notes",
})


class LearningError(ValueError):
    """Validation or governance error (HTTP 400)."""


class LearningPermissionError(LearningError):
    """Authorization or segregation-of-duties violation (HTTP 403)."""


class LearningConflictError(LearningError):
    """State or concurrency conflict (HTTP 409)."""


def validate_profile_parameters(params: dict[str, Any]) -> dict[str, Any]:
    """Strictly validates that profile parameters contain only safe advisory keys."""
    if not isinstance(params, dict) or not params:
        raise LearningError("Profile parameters must be a non-empty JSON object.")

    for key in params:
        k_low = str(key).strip().lower()
        if k_low in FORBIDDEN_PROFILE_KEYS:
            raise LearningError(
                f"Learning governance violation: parameter '{key}' is forbidden. "
                "Agents cannot alter policies, permissions, approval rules, or execution limits."
            )
        if k_low not in ALLOWED_PROFILE_KEYS:
            raise LearningError(
                f"Unsupported learning parameter '{key}'. Allowed: {sorted(ALLOWED_PROFILE_KEYS)}."
            )

    cleaned = dict(params)
    for num_key, lo, hi in (
        ("ranking_weight", 0.5, 1.5),
        ("freshness_bias", 0.5, 1.5),
        ("min_confidence_hint", 0.0, 100.0),
        ("conflict_priority_adjustment", -10.0, 10.0),
    ):
        if num_key in cleaned:
            val = cleaned[num_key]
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise LearningError(f"Parameter '{num_key}' must be numeric.")
            if val < lo or val > hi:
                raise LearningError(f"Parameter '{num_key}' ({val}) out of safe bounds [{lo}, {hi}].")
            cleaned[num_key] = round(float(val), 4)

    if "advisory_mode" in cleaned and cleaned["advisory_mode"] not in ("normal", "conservative", "evaluation_only"):
        raise LearningError("advisory_mode must be 'normal', 'conservative', or 'evaluation_only'.")

    return redact_intelligence_data(cleaned)


def log_learning_audit(
    db: Session,
    *,
    agent_key: str,
    outlet_id: Optional[int],
    entity_type: str,
    entity_uid: str,
    event_type: str,
    actor: User,
    from_state: Optional[str] = None,
    to_state: Optional[str] = None,
    reason: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
    mirror_entity_id: Optional[int] = None,
) -> AgentLearningAuditEvent:
    safe_meta = redact_intelligence_data(metadata or {})
    ev = AgentLearningAuditEvent(
        event_uid=uuid.uuid4().hex,
        agent_key=agent_key,
        outlet_id=outlet_id,
        entity_type=entity_type,
        entity_uid=entity_uid,
        event_type=event_type,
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
            entity_type=f"learning_{entity_type}",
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
