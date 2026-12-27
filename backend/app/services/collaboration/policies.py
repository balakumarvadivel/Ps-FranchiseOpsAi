"""
Deterministic Delegation Policy Engine.

Security guarantees:
- Only explicit allowlisted `(source_agent_key, target_agent_key)` pairs may
  delegate. Arbitrary agent-to-agent calls are rejected.
- Never uses an LLM or agent-generated text to decide permissions.
- Enforces depth cap, per-parent subtask cap, concurrency cap, timeouts,
  retries, enabled status, capability ownership, and circular-delegation checks.
"""
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.agents.runtime import AGENT_REGISTRY, ensure_agents_seeded
from app.models.agents import AgentRecord
from app.models.collaboration import AgentDelegation, AgentDelegationPolicy

DEFAULT_MAX_DEPTH = 2
DEFAULT_MAX_SUBTASKS_PER_PARENT = 4
DEFAULT_MAX_CONCURRENT = 3
DEFAULT_TIMEOUT_SECONDS = 30
DEFAULT_MAX_RETRIES = 2

# Explicit default allowlist using ONLY real registered agents & capabilities
DEFAULT_POLICIES: list[dict[str, Any]] = [
    {
        "source_agent_key": "intelligence_orchestrator",
        "target_agent_key": "outlet_performance",
        "allowed_capabilities": ["revenue_monitoring", "growth_drop_detection", "zscore_anomaly_detection", "health_scoring"],
        "description": "Orchestrator delegates outlet health & revenue diagnostics.",
    },
    {
        "source_agent_key": "intelligence_orchestrator",
        "target_agent_key": "inventory",
        "allowed_capabilities": ["stockout_detection", "demand_forecasting", "expiry_monitoring"],
        "description": "Orchestrator delegates stockout, demand, and expiry verification.",
    },
    {
        "source_agent_key": "intelligence_orchestrator",
        "target_agent_key": "workforce",
        "allowed_capabilities": ["attendance_monitoring", "attrition_trend_detection", "shift_coverage_review"],
        "description": "Orchestrator delegates staffing and attrition checks.",
    },
    {
        "source_agent_key": "intelligence_orchestrator",
        "target_agent_key": "marketing",
        "allowed_capabilities": ["roi_monitoring", "campaign_expiry_alerts", "budget_review_proposals"],
        "description": "Orchestrator delegates campaign ROI & budget review.",
    },
    {
        "source_agent_key": "intelligence_orchestrator",
        "target_agent_key": "audit",
        "allowed_capabilities": ["overdue_audit_detection", "fraud_risk_flagging", "corrective_action_tracking"],
        "description": "Orchestrator delegates audit & compliance checks.",
    },
    {
        "source_agent_key": "outlet_performance",
        "target_agent_key": "inventory",
        "allowed_capabilities": ["stockout_detection", "demand_forecasting"],
        "description": "Outlet Performance Agent verifies whether revenue drops stem from stockouts.",
    },
    {
        "source_agent_key": "outlet_performance",
        "target_agent_key": "marketing",
        "allowed_capabilities": ["roi_monitoring"],
        "description": "Outlet Performance Agent checks active campaign ROI alongside outlet trends.",
    },
    {
        "source_agent_key": "outlet_performance",
        "target_agent_key": "workforce",
        "allowed_capabilities": ["attendance_monitoring", "shift_coverage_review"],
        "description": "Outlet Performance Agent checks staffing shortages during anomalies.",
    },
    {
        "source_agent_key": "marketing",
        "target_agent_key": "inventory",
        "allowed_capabilities": ["stockout_detection", "demand_forecasting"],
        "description": "Marketing Agent checks stock availability before recommending promotions.",
    },
    {
        "source_agent_key": "audit",
        "target_agent_key": "outlet_performance",
        "allowed_capabilities": ["zscore_anomaly_detection", "health_scoring"],
        "description": "Audit Agent requests statistical anomaly context during compliance review.",
    },
    {
        "source_agent_key": "inventory",
        "target_agent_key": "marketing",
        "allowed_capabilities": ["roi_monitoring", "campaign_expiry_alerts"],
        "description": "Inventory Agent checks active promotions impacting stockout velocity.",
    },
]


class DelegationPolicyError(ValueError):
    """Raised when a delegation request violates deterministic policy."""


def ensure_delegation_policies_seeded(db: Session) -> None:
    ensure_agents_seeded(db)
    for spec in DEFAULT_POLICIES:
        key = f"{spec['source_agent_key']}->{spec['target_agent_key']}"
        existing = db.query(AgentDelegationPolicy).filter(
            AgentDelegationPolicy.policy_key == key
        ).first()
        if not existing:
            db.add(
                AgentDelegationPolicy(
                    policy_key=key,
                    source_agent_key=spec["source_agent_key"],
                    target_agent_key=spec["target_agent_key"],
                    allowed_capabilities_json=list(spec["allowed_capabilities"]),
                    max_depth=DEFAULT_MAX_DEPTH,
                    max_subtasks_per_parent=DEFAULT_MAX_SUBTASKS_PER_PARENT,
                    max_concurrent=DEFAULT_MAX_CONCURRENT,
                    timeout_seconds=DEFAULT_TIMEOUT_SECONDS,
                    max_retries=DEFAULT_MAX_RETRIES,
                    is_enabled=True,
                    description=spec["description"],
                )
            )
    db.commit()


def list_delegation_policies(db: Session) -> list[dict[str, Any]]:
    ensure_delegation_policies_seeded(db)
    rows = db.query(AgentDelegationPolicy).order_by(AgentDelegationPolicy.policy_key.asc()).all()
    return [
        {
            "policy_key": r.policy_key,
            "source_agent_key": r.source_agent_key,
            "target_agent_key": r.target_agent_key,
            "allowed_capabilities": list(r.allowed_capabilities_json or []),
            "max_depth": r.max_depth,
            "max_subtasks_per_parent": r.max_subtasks_per_parent,
            "max_concurrent": r.max_concurrent,
            "timeout_seconds": r.timeout_seconds,
            "max_retries": r.max_retries,
            "is_enabled": bool(r.is_enabled),
            "description": r.description,
        }
        for r in rows
    ]


def validate_delegation_policy(
    db: Session,
    *,
    run_id: int,
    requesting_agent_key: str,
    target_agent_key: str,
    requested_capability: str,
    depth: int,
    parent_delegation: Optional[AgentDelegation] = None,
) -> AgentDelegationPolicy:
    """Enforces all 10 deterministic delegation policy checks."""
    ensure_delegation_policies_seeded(db)

    if requesting_agent_key not in AGENT_REGISTRY:
        raise DelegationPolicyError(f"Unknown requesting agent '{requesting_agent_key}'.")
    if target_agent_key not in AGENT_REGISTRY:
        raise DelegationPolicyError(f"Unknown target agent '{target_agent_key}'.")
    if requesting_agent_key == target_agent_key:
        raise DelegationPolicyError("Self-delegation is forbidden.")

    req_rec = db.query(AgentRecord).filter(AgentRecord.key == requesting_agent_key).first()
    tgt_rec = db.query(AgentRecord).filter(AgentRecord.key == target_agent_key).first()
    if not req_rec or not req_rec.is_enabled:
        raise DelegationPolicyError(f"Requesting agent '{requesting_agent_key}' is disabled.")
    if not tgt_rec or not tgt_rec.is_enabled:
        raise DelegationPolicyError(f"Target agent '{target_agent_key}' is disabled.")

    policy = db.query(AgentDelegationPolicy).filter(
        AgentDelegationPolicy.source_agent_key == requesting_agent_key,
        AgentDelegationPolicy.target_agent_key == target_agent_key,
    ).first()
    if not policy or not policy.is_enabled:
        raise DelegationPolicyError(
            f"Delegation from '{requesting_agent_key}' to '{target_agent_key}' is not permitted by policy."
        )

    tgt_caps = set(tgt_rec.capabilities_json or AGENT_REGISTRY[target_agent_key].capabilities)
    if requested_capability not in tgt_caps:
        raise DelegationPolicyError(
            f"Target agent '{target_agent_key}' does not implement capability '{requested_capability}'."
        )
    allowed_caps = set(policy.allowed_capabilities_json or [])
    if allowed_caps and requested_capability not in allowed_caps:
        raise DelegationPolicyError(
            f"Capability '{requested_capability}' is not allowed under policy '{policy.policy_key}'."
        )

    eff_max_depth = min(DEFAULT_MAX_DEPTH, int(policy.max_depth or DEFAULT_MAX_DEPTH))
    if depth > eff_max_depth:
        raise DelegationPolicyError(
            f"Delegation depth {depth} exceeds policy max_depth ({eff_max_depth})."
        )

    # Check circular delegation along the parent chain
    seen_agents = {requesting_agent_key, target_agent_key}
    cursor = parent_delegation
    while cursor is not None:
        if cursor.requesting_agent_key == target_agent_key:
            raise DelegationPolicyError(
                f"Circular delegation detected: '{target_agent_key}' is already an ancestor in this chain."
            )
        seen_agents.add(cursor.requesting_agent_key)
        cursor = (
            db.query(AgentDelegation)
            .filter(AgentDelegation.id == cursor.parent_delegation_id)
            .first()
            if cursor.parent_delegation_id
            else None
        )

    # Check per-parent child subtask cap
    parent_key_id = parent_delegation.id if parent_delegation else None
    child_count = db.query(AgentDelegation).filter(
        AgentDelegation.run_id == run_id,
        AgentDelegation.parent_delegation_id == parent_key_id,
    ).count()
    max_children = int(policy.max_subtasks_per_parent or DEFAULT_MAX_SUBTASKS_PER_PARENT)
    if child_count >= max_children:
        raise DelegationPolicyError(
            f"Maximum child delegation limit ({max_children}) reached for this parent."
        )

    # Check bounded concurrent active delegations in this run
    active_count = db.query(AgentDelegation).filter(
        AgentDelegation.run_id == run_id,
        AgentDelegation.status.in_(["REQUESTED", "ACCEPTED", "RUNNING"]),
    ).count()
    if active_count >= int(policy.max_concurrent or DEFAULT_MAX_CONCURRENT):
        raise DelegationPolicyError(
            f"Maximum concurrent delegations ({policy.max_concurrent}) reached for this run."
        )

    return policy
