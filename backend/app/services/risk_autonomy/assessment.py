"""
Deterministic, Explainable Risk Assessment Engine.

Safety rules:
- Missing metrics NEVER count as zero risk — they explicitly add uncertainty penalty
  and are recorded in `missing_metrics_json`.
- Reuses `ACTION_REGISTRY` server-side risk class & cost calculation.
- Reads Phase 7.4 `AgentLearningEvaluation` / `AgentLearningProfile` read-only
  to inform agent reliability (never overrides policy or authorization).
"""
import uuid
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.intelligence import AutonomyPolicy
from app.models.learning import AgentLearningEvaluation, AgentLearningProfile
from app.models.risk_autonomy import RiskAssessment
from app.models.user import User
from app.services.action_registry import (
    ActionValidationError,
    get_action_spec,
    validate_action_payload,
)
from app.services.intelligence.context import redact_intelligence_data
from app.services.risk_autonomy.controls import log_risk_audit
from app.services.risk_autonomy.policies import current_policy_version, find_matching_policy

BASE_RISK_BY_CLASS = {
    "low": 10.0,
    "medium": 30.0,
    "high": 50.0,
    "critical": 80.0,
}

DOMAIN_IMPACT_SCORES = {
    "recommendation_status_update": {"operational": 2.0, "inventory": 0.0, "workforce": 0.0, "customer": 0.0},
    "internal_notification": {"operational": 2.0, "inventory": 0.0, "workforce": 0.0, "customer": 0.0},
    "inventory_status_update": {"operational": 4.0, "inventory": 6.0, "workforce": 0.0, "customer": 0.0},
    "staff_shift_assignment": {"operational": 4.0, "inventory": 0.0, "workforce": 6.0, "customer": 0.0},
    "email_notification": {"operational": 4.0, "inventory": 0.0, "workforce": 0.0, "customer": 8.0},
    "purchase_order_draft": {"operational": 4.0, "inventory": 6.0, "workforce": 0.0, "customer": 0.0},
}


def classify_risk_level(score: float) -> str:
    if score >= 75.0:
        return "CRITICAL"
    if score >= 50.0:
        return "HIGH"
    if score >= 25.0:
        return "MEDIUM"
    return "LOW"


def _financial_penalty(action_type: str, estimated_cost: Optional[Decimal]) -> tuple[float, Optional[str], Optional[str]]:
    if estimated_cost is None:
        if action_type == "purchase_order_draft":
            return 25.0, "estimated_cost", "Missing financial estimate for purchase_order_draft (+25 risk)."
        return 0.0, None, None
    val = float(estimated_cost)
    if val >= 50000:
        return 30.0, None, f"High financial impact ({val:.2f} >= 50000; +30 risk)."
    if val >= 10000:
        return 18.0, None, f"Elevated financial impact ({val:.2f} >= 10000; +18 risk)."
    if val >= 1000:
        return 8.0, None, f"Moderate financial impact ({val:.2f} >= 1000; +8 risk)."
    return 2.0, None, f"Low financial impact ({val:.2f}; +2 risk)."


def assess_action_risk(
    db: Session,
    *,
    actor: User,
    action_type: str,
    payload: Optional[dict[str, Any]],
    outlet_id: Optional[int],
    agent_key: Optional[str] = None,
    evidence_confidence: Optional[float] = None,
    evidence_freshness_hours: Optional[float] = None,
    evidence_refs: Optional[list[dict[str, Any]]] = None,
    has_conflict: bool = False,
    action_record_id: Optional[int] = None,
    is_reassessment: bool = False,
    policy: Optional[AutonomyPolicy] = None,
) -> RiskAssessment:
    factors: dict[str, float] = {}
    reasons: list[str] = []
    missing_metrics: list[str] = []

    estimated_cost: Optional[Decimal] = None
    try:
        spec = get_action_spec(action_type)
        base_score = BASE_RISK_BY_CLASS.get(spec.risk_class, 50.0)
        reasons.append(f"Registered action '{action_type}' base risk class '{spec.risk_class}' (+{base_score:.0f}).")
        if payload is not None:
            try:
                _, estimated_cost = validate_action_payload(action_type, payload)
            except ActionValidationError as exc:
                base_score = max(base_score, 80.0)
                reasons.append(f"Payload validation failed ({exc}); elevated to CRITICAL baseline.")
        if spec.requires_approval:
            reasons.append("Action spec requires human approval (enforced by decision gate).")
    except ActionValidationError:
        spec = None
        base_score = 95.0
        reasons.append(f"Unregistered action_type '{action_type}' (+95 CRITICAL risk).")

    factors["base_action_risk"] = base_score

    # Domain impacts
    dom = DOMAIN_IMPACT_SCORES.get(action_type, {"operational": 10.0, "inventory": 0.0, "workforce": 0.0, "customer": 0.0})
    dom_sum = sum(dom.values())
    if dom_sum > 0:
        factors["domain_impact"] = dom_sum
        reasons.append(f"Domain impact (ops/inv/wf/cust) (+{dom_sum:.0f}).")

    # Financial impact
    fin_pen, fin_miss, fin_reason = _financial_penalty(action_type, estimated_cost)
    if fin_pen > 0:
        factors["financial_impact"] = fin_pen
    if fin_miss:
        missing_metrics.append(fin_miss)
    if fin_reason:
        reasons.append(fin_reason)

    # Scope impact
    if outlet_id is None:
        factors["network_wide_scope"] = 15.0
        reasons.append("Network-wide scope (no single outlet_id) (+15 risk).")

    # Evidence confidence (MISSING is NEVER zero risk!)
    if evidence_confidence is None:
        missing_metrics.append("evidence_confidence")
        factors["evidence_confidence"] = 20.0
        reasons.append("Missing evidence confidence metric (+20 uncertainty penalty).")
    elif evidence_confidence < 60.0:
        factors["evidence_confidence"] = 25.0
        reasons.append(f"Low evidence confidence ({evidence_confidence:.1f}% < 60%; +25 risk).")
    elif evidence_confidence < 80.0:
        factors["evidence_confidence"] = 10.0
        reasons.append(f"Moderate evidence confidence ({evidence_confidence:.1f}% < 80%; +10 risk).")
    else:
        factors["evidence_confidence"] = 0.0

    # Evidence freshness (MISSING is NEVER zero risk!)
    if evidence_freshness_hours is None:
        missing_metrics.append("evidence_freshness_hours")
        factors["evidence_freshness"] = 15.0
        reasons.append("Missing evidence freshness metric (+15 uncertainty penalty).")
    elif evidence_freshness_hours > 48.0:
        factors["evidence_freshness"] = 20.0
        reasons.append(f"Stale evidence ({evidence_freshness_hours:.1f}h > 48h; +20 risk).")
    elif evidence_freshness_hours > 24.0:
        factors["evidence_freshness"] = 10.0
        reasons.append(f"Aging evidence ({evidence_freshness_hours:.1f}h > 24h; +10 risk).")
    else:
        factors["evidence_freshness"] = 0.0

    # Conflict signal
    if has_conflict:
        factors["conflict_penalty"] = 25.0
        reasons.append("Conflicting agent/human evidence detected (+25 risk).")

    # Phase 7.4 Adaptive Learning reliability signal (read-only!)
    learning_status: Optional[str] = None
    if agent_key:
        ev = (
            db.query(AgentLearningEvaluation)
            .filter(AgentLearningEvaluation.agent_key == agent_key)
            .order_by(AgentLearningEvaluation.created_at.desc(), AgentLearningEvaluation.id.desc())
            .first()
        )
        prof = (
            db.query(AgentLearningProfile)
            .filter(AgentLearningProfile.agent_key == agent_key, AgentLearningProfile.status == "ACTIVE")
            .order_by(AgentLearningProfile.version.desc())
            .first()
        )
        if ev:
            learning_status = "DEGRADED" if ev.degradation_detected else ev.evidence_quality_status
            if ev.degradation_detected:
                factors["agent_reliability"] = 20.0
                reasons.append(f"Agent '{agent_key}' shows recent learning degradation (+20 risk).")
            elif ev.evidence_quality_status != "SUFFICIENT":
                factors["agent_reliability"] = 10.0
                reasons.append(f"Agent '{agent_key}' learning status is '{ev.evidence_quality_status}' (+10 risk).")
            elif prof and ev.performance_score is not None and float(ev.performance_score) >= 80.0:
                factors["agent_reliability"] = -5.0
                reasons.append(f"Agent '{agent_key}' has SUFFICIENT verified performance & active profile (-5 risk).")
        else:
            learning_status = "NO_EVALUATION"
            missing_metrics.append("agent_learning_evaluation")
            factors["agent_reliability"] = 5.0
            reasons.append(f"No Phase 7.4 evaluation available for '{agent_key}' (+5 uncertainty).")

    raw_score = sum(factors.values())
    final_score = round(max(0.0, min(100.0, raw_score)), 2)
    risk_level = classify_risk_level(final_score)

    matched_pol = policy if policy is not None else find_matching_policy(db, action_type=action_type, outlet_id=outlet_id)
    pol_ver = current_policy_version(db, matched_pol.id) if matched_pol else None

    ra = RiskAssessment(
        assessment_uid=uuid.uuid4().hex,
        action_record_id=action_record_id,
        action_type=action_type,
        agent_key=agent_key,
        outlet_id=outlet_id,
        policy_id=matched_pol.id if matched_pol else None,
        policy_version=pol_ver,
        risk_score=final_score,
        risk_level=risk_level,
        estimated_cost=estimated_cost,
        evidence_confidence=round(float(evidence_confidence), 2) if evidence_confidence is not None else None,
        evidence_freshness_hours=round(float(evidence_freshness_hours), 2) if evidence_freshness_hours is not None else None,
        has_conflict=bool(has_conflict),
        missing_metrics_json=missing_metrics,
        learning_status=learning_status,
        factor_scores_json=factors,
        reasons_json=reasons,
        evidence_refs_json=redact_intelligence_data(evidence_refs or []),
        is_reassessment=bool(is_reassessment),
        assessed_by_user_id=actor.id,
    )
    db.add(ra)
    db.flush()

    log_risk_audit(
        db,
        event_type="risk.reassessed" if is_reassessment else "risk.assessed",
        entity_type="assessment",
        entity_uid=ra.assessment_uid,
        actor=actor,
        action_type=action_type,
        agent_key=agent_key,
        outlet_id=outlet_id,
        from_state=None,
        to_state=risk_level,
        reason=f"Risk score {final_score} ({risk_level})",
        metadata={"risk_score": final_score, "missing_metrics": missing_metrics, "has_conflict": bool(has_conflict)},
        mirror_entity_id=ra.id,
    )
    db.commit()
    db.refresh(ra)
    return ra
