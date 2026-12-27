"""
Phase 4.8.5 Decision Intelligence, Impact Scenarios & Outcome Evaluation
-------------------------------------------------------------------------
- Synthesizes structured `DecisionReport` records from persisted investigations.
- Generates low / base / high scenario estimates with explicit assumptions &
  uncertainty disclaimers (never guaranteed savings or revenue).
- Tracks `RecommendationOutcome` across 7/14/30-day horizons with causal
  attribution safeguards (confounders checked; never falsely claims causation).
- Computes versioned deterministic learning weights (never alters permissions/RBAC).
"""
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.ai import Recommendation
from app.models.intelligence import (
    AgentFinding,
    AgentInvestigation,
    DecisionReport,
    InvestigationConflict,
    InvestigationEvidence,
    RecommendationOutcome,
)
from app.models.inventory import Inventory
from app.models.marketing_audit import MarketingCampaign
from app.models.sales import Sale
from app.services.action_registry import ACTION_REGISTRY
from app.services.audit_trail import record_audit_event
from app.services.intelligence.context import publish_intelligence_event


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def generate_decision_report(
    db: Session,
    inv: AgentInvestigation,
    *,
    created_by: Optional[int] = None,
) -> DecisionReport:
    findings = db.query(AgentFinding).filter(AgentFinding.investigation_id == inv.id).all()
    conflicts = db.query(InvestigationConflict).filter(InvestigationConflict.investigation_id == inv.id).all()
    evidence = db.query(InvestigationEvidence).filter(InvestigationEvidence.investigation_id == inv.id).all()

    by_agent: dict[str, list[dict[str, Any]]] = {}
    rev_baseline = 0.0
    for f in findings:
        by_agent.setdefault(f.agent_key, []).append({
            "finding_id": f.finding_id,
            "domain": f.domain,
            "finding_type": f.finding_type,
            "severity": f.severity,
            "summary": f.summary,
            "metrics": f.metrics_json,
            "confidence": float(f.confidence) if f.confidence is not None else None,
            "confidence_kind": f.confidence_kind,
            "data_completeness": float(f.data_completeness) if f.data_completeness is not None else None,
        })
        if f.finding_type in ("outlet_performance_deterioration", "outlet_performance_baseline"):
            val = (f.metrics_json or {}).get("revenue_current")
            if isinstance(val, (int, float)):
                rev_baseline = max(rev_baseline, float(val))

    blocked_actions = {c.blocked_action_type for c in conflicts if c.blocked_action_type}
    proposed_decisions: list[dict[str, Any]] = []
    required_approvals: list[dict[str, Any]] = []
    alternatives: list[dict[str, Any]] = []
    risks: list[str] = []

    for f in findings:
        if f.finding_type == "stock_availability_insufficient":
            spec = ACTION_REGISTRY["purchase_order_draft"]
            proposed_decisions.append({
                "decision": "Prepare approval-gated purchase order draft for stock-constrained SKUs",
                "action_type": "purchase_order_draft",
                "risk_class": spec.risk_class,
                "requires_approval": spec.requires_approval,
                "blocked_by_conflict": False,
                "supporting_finding_id": f.finding_id,
            })
            required_approvals.append({
                "action_type": "purchase_order_draft",
                "approval_request_type": spec.approval_request_type,
                "allowed_roles": sorted(spec.allowed_roles),
            })
            alternatives.append({"option": "Inter-outlet stock transfer from overstock location before issuing external PO."})
        elif f.finding_type == "workforce_shortage_risk":
            spec = ACTION_REGISTRY["staff_shift_assignment"]
            proposed_decisions.append({
                "decision": "Rebalance outlet shift assignments to cover attendance gaps",
                "action_type": "staff_shift_assignment",
                "risk_class": spec.risk_class,
                "requires_approval": spec.requires_approval,
                "blocked_by_conflict": False,
                "supporting_finding_id": f.finding_id,
            })
            required_approvals.append({
                "action_type": "staff_shift_assignment",
                "approval_request_type": spec.approval_request_type,
                "allowed_roles": sorted(spec.allowed_roles),
            })
        elif f.finding_type == "promotion_expansion_candidate":
            is_blocked = "promotion_spend_increase" in blocked_actions
            proposed_decisions.append({
                "decision": (
                    "Defer promotion expansion until stock/capacity/compliance constraints clear"
                    if is_blocked else "Review promotion budget adjustment via human approval"
                ),
                "action_type": "promotion_spend_increase",
                "risk_class": "high",
                "requires_approval": True,
                "blocked_by_conflict": is_blocked,
                "supporting_finding_id": f.finding_id,
            })
            if is_blocked:
                risks.append("Immediate promotion expansion blocked by deterministic cross-agent conflict rule.")
        elif f.finding_type == "negative_roi_campaign":
            proposed_decisions.append({
                "decision": "Review and pause or reallocate negative-ROI campaign budget",
                "action_type": "campaign_review",
                "risk_class": "medium",
                "requires_approval": True,
                "blocked_by_conflict": False,
                "supporting_finding_id": f.finding_id,
            })
        elif f.finding_type == "compliance_risk_detected":
            proposed_decisions.append({
                "decision": "Prioritize audit corrective action closure with verified evidence",
                "action_type": "audit_corrective_action",
                "risk_class": "high",
                "requires_approval": True,
                "blocked_by_conflict": False,
                "supporting_finding_id": f.finding_id,
            })

    if not proposed_decisions:
        alternatives.append({"option": "Maintain current operational posture and continue scheduled monitoring."})

    # Transparent, non-guaranteed scenario ranges grounded in observed revenue (when available)
    if rev_baseline > 0:
        scenarios = {
            "time_horizon_days": 30,
            "baseline_revenue_30d": round(rev_baseline, 2),
            "disclaimer": "Illustrative scenario ranges only — NOT guaranteed savings or revenue forecasts.",
            "low": {
                "assumed_delta_pct": 1.0,
                "estimated_delta": round(rev_baseline * 0.01, 2),
                "assumptions": "Conservative partial remediation of stockouts/gaps with unchanged external demand.",
                "method": "baseline_revenue_30d * 0.01",
                "uncertainty": "high",
            },
            "base": {
                "assumed_delta_pct": 3.5,
                "estimated_delta": round(rev_baseline * 0.035, 2),
                "assumptions": "Timely replenishment and balanced shifts with no major external demand shocks.",
                "method": "baseline_revenue_30d * 0.035",
                "uncertainty": "high",
            },
            "high": {
                "assumed_delta_pct": 6.0,
                "estimated_delta": round(rev_baseline * 0.06, 2),
                "assumptions": "Full constraint resolution plus favorable campaign conversion recovery.",
                "method": "baseline_revenue_30d * 0.06",
                "uncertainty": "very_high",
            },
        }
    else:
        scenarios = {
            "time_horizon_days": 30,
            "baseline_revenue_30d": None,
            "disclaimer": "Insufficient baseline revenue history in investigation to compute numeric impact scenarios.",
            "low": None,
            "base": None,
            "high": None,
        }

    dc_vals = [float(f.data_completeness) for f in findings if f.data_completeness is not None]
    ev_quality = round(sum(dc_vals) / len(dc_vals), 2) if dc_vals else 0.0
    if ev_quality < 60:
        risks.append(f"Evidence data completeness is {ev_quality}% — validate missing source feeds before high-impact decisions.")

    report = DecisionReport(
        report_id=uuid.uuid4().hex,
        investigation_id=inv.id,
        outlet_id=inv.outlet_id,
        correlation_id=inv.correlation_id,
        business_problem=inv.objective,
        supporting_evidence_json=[
            {
                "evidence_id": e.evidence_id,
                "source_table": e.source_table,
                "metric_name": e.metric_name,
                "metric_value": e.metric_value_json,
                "calculation_method": e.calculation_method,
                "producing_agent": e.producing_agent,
            }
            for e in evidence[:50]
        ],
        findings_by_agent_json=by_agent,
        conflicts_json=[
            {
                "conflict_id": c.conflict_id,
                "conflict_type": c.conflict_type,
                "severity": c.severity,
                "agent_a": c.agent_a,
                "agent_b": c.agent_b,
                "description": c.description,
                "resolution_rule": c.resolution_rule,
                "resolution_rationale": c.resolution_rationale,
                "blocked_action_type": c.blocked_action_type,
                "suggested_alternative": c.suggested_alternative,
            }
            for c in conflicts
        ],
        proposed_decisions_json=proposed_decisions,
        alternatives_json=alternatives,
        impact_scenarios_json=scenarios,
        assumptions_json=[
            "Derived solely from deterministic internal DB records within the investigation time window.",
            "Cross-agent co-occurrence indicates correlated operational risk, not confirmed causation.",
            "All medium/high-risk actions remain gated by Phase 4.3 human approval policies.",
        ],
        risks_json=risks,
        uncertainty_notes=(
            f"Evidence quality score: {ev_quality}/100 across {len(evidence)} provenance record(s). "
            f"External market demand, weather, and competitor pricing are unobserved."
        ),
        evidence_quality_score=Decimal(str(ev_quality)),
        required_approvals_json=required_approvals,
        reasoning_mode=inv.reasoning_mode or "deterministic",
        status="generated",
        created_by=created_by,
    )
    db.add(report)
    db.flush()
    record_audit_event(
        db,
        entity_type="decision_report",
        entity_id=report.id,
        event_name="decision_report.generated",
        actor_type="user" if created_by else "agent",
        actor_label=f"user:{created_by}" if created_by else "intelligence_orchestrator",
        actor_user_id=created_by,
        outlet_id=inv.outlet_id,
        correlation_id=inv.correlation_id,
        from_state=None,
        to_state="generated",
        metadata={"report_id": report.report_id, "evidence_quality_score": ev_quality, "conflicts": len(conflicts)},
    )
    db.commit()
    db.refresh(report)
    publish_intelligence_event(
        "decision.generated",
        {"report_id": report.report_id, "investigation_id": inv.investigation_id, "evidence_quality_score": ev_quality},
        outlet_id=inv.outlet_id, source="decision_intelligence", correlation_id=inv.correlation_id,
    )
    return report


def _measure_outlet_metric(db: Session, outlet_id: Optional[int], metric_name: str, start: date, end: date) -> Optional[float]:
    if outlet_id is None:
        return None
    if metric_name == "revenue":
        val = db.query(func.coalesce(func.sum(Sale.total_amount), 0)).filter(
            Sale.outlet_id == outlet_id, Sale.sale_date >= start, Sale.sale_date < end,
        ).scalar()
        return round(float(val or 0), 4)
    if metric_name == "stock_healthy_pct":
        total = db.query(func.count(Inventory.id)).filter(Inventory.outlet_id == outlet_id).scalar() or 0
        if not total:
            return None
        healthy = db.query(func.count(Inventory.id)).filter(
            Inventory.outlet_id == outlet_id, Inventory.warehouse_status == "in_stock",
        ).scalar() or 0
        return round((healthy / total) * 100.0, 4)
    return None


def create_outcome_tracker(
    db: Session,
    *,
    recommendation_id: int,
    metric_name: str = "revenue",
    evaluation_horizon_days: int = 14,
    investigation_id: Optional[int] = None,
    decision_report_id: Optional[int] = None,
    action_record_id: Optional[int] = None,
    baseline_value: Optional[float] = None,
    implemented_at: Optional[datetime] = None,
) -> RecommendationOutcome:
    rec = db.query(Recommendation).filter(Recommendation.id == recommendation_id).first()
    if not rec:
        raise ValueError(f"Recommendation #{recommendation_id} not found.")
    horizon = evaluation_horizon_days if evaluation_horizon_days in (7, 14, 30) else max(1, min(90, int(evaluation_horizon_days)))

    now = datetime.now(timezone.utc)
    if baseline_value is None and rec.outlet_id is not None:
        end_d = date.today()
        start_d = end_d - timedelta(days=horizon)
        baseline_value = _measure_outlet_metric(db, rec.outlet_id, metric_name, start_d, end_d + timedelta(days=1))

    impl_dt = _as_utc(implemented_at)
    due_dt = (impl_dt + timedelta(days=horizon)) if impl_dt else None
    status = "observing" if impl_dt else "pending_implementation"

    outcome = RecommendationOutcome(
        recommendation_id=rec.id,
        investigation_id=investigation_id,
        decision_report_id=decision_report_id,
        action_record_id=action_record_id,
        outlet_id=rec.outlet_id,
        metric_name=metric_name,
        evaluation_horizon_days=horizon,
        outcome_status=status,
        implemented_at=impl_dt,
        evaluation_due_at=due_dt,
        baseline_value=Decimal(str(round(baseline_value, 4))) if baseline_value is not None else None,
        attribution_label="insufficient_evidence_for_attribution",
        confounders_json={},
        rule_version="v1.0",
    )
    db.add(outcome)
    db.commit()
    db.refresh(outcome)
    return outcome


def evaluate_recommendation_outcome(
    db: Session,
    outcome: RecommendationOutcome,
    *,
    followup_value: Optional[float] = None,
    external_events: Optional[list[str]] = None,
) -> RecommendationOutcome:
    """
    Evaluates expected vs observed metric movement while enforcing causal safeguards:
    NEVER asserts proven causation from a before/after delta alone.
    """
    horizon = int(outcome.evaluation_horizon_days or 14)
    now = datetime.now(timezone.utc)
    impl_dt = _as_utc(outcome.implemented_at)
    if impl_dt is None and followup_value is None:
        outcome.outcome_status = "not_implemented"
        outcome.attribution_label = "insufficient_evidence_for_attribution"
        outcome.notes = "Recommendation not yet marked as implemented."
        outcome.evaluated_at = now
        db.commit()
        db.refresh(outcome)
        return outcome

    if followup_value is None and outcome.outlet_id is not None and impl_dt is not None:
        f_start = impl_dt.date()
        f_end = min(date.today() + timedelta(days=1), f_start + timedelta(days=horizon + 1))
        followup_value = _measure_outlet_metric(db, outcome.outlet_id, outcome.metric_name, f_start, f_end)

    # Check confounders in the observation window
    active_campaigns = 0
    oos_count = 0
    if outcome.outlet_id is not None:
        active_campaigns = db.query(func.count(MarketingCampaign.id)).filter(
            (MarketingCampaign.outlet_id == outcome.outlet_id) | MarketingCampaign.outlet_id.is_(None),
            MarketingCampaign.status == "active",
        ).scalar() or 0
        oos_count = db.query(func.count(Inventory.id)).filter(
            Inventory.outlet_id == outcome.outlet_id,
            Inventory.warehouse_status == "out_of_stock",
        ).scalar() or 0

    confounders = {
        "simultaneous_active_campaigns": int(active_campaigns),
        "current_out_of_stock_skus": int(oos_count),
        "external_events_noted": list(external_events or []),
        "seasonality_adjusted": False,
        "evaluation_design": "observational_before_after",
    }
    outcome.confounders_json = confounders
    outcome.evaluated_at = now

    if outcome.baseline_value is None or followup_value is None:
        outcome.outcome_status = "insufficient_evidence"
        outcome.attribution_label = "insufficient_evidence_for_attribution"
        outcome.notes = "Baseline or follow-up measurement unavailable; cannot evaluate outcome."
        db.commit()
        db.refresh(outcome)
        return outcome

    base_v = float(outcome.baseline_value)
    fol_v = float(followup_value)
    delta = round(fol_v - base_v, 4)
    delta_pct = round(((fol_v - base_v) / abs(base_v)) * 100.0, 2) if base_v != 0 else None

    outcome.followup_value = Decimal(str(round(fol_v, 4)))
    outcome.observed_delta = Decimal(str(delta))
    outcome.observed_delta_pct = Decimal(str(delta_pct)) if delta_pct is not None else None
    outcome.outcome_status = "evaluated"

    has_major_confounders = active_campaigns > 0 or oos_count > 0 or bool(external_events)
    if delta > 0:
        outcome.attribution_label = "possible_contribution" if has_major_confounders else "observed_improvement"
    elif delta < 0:
        outcome.attribution_label = "associated_change" if has_major_confounders else "observed_decline"
    else:
        outcome.attribution_label = "associated_change"

    outcome.notes = (
        f"Before/after {outcome.metric_name}: {base_v} -> {fol_v} (delta={delta}"
        f"{f', {delta_pct}%' if delta_pct is not None else ''}). "
        f"Label='{outcome.attribution_label}' — observational change does NOT prove direct causation."
    )
    db.commit()
    db.refresh(outcome)
    return outcome


def compute_outcome_learning_summary(db: Session, *, allowed_outlet_ids: Optional[list[int]] = None) -> dict[str, Any]:
    """
    Versioned, explainable deterministic ranking feedback derived from evaluated outcomes.
    Strictly read-only — NEVER modifies RBAC, approval policies, or autonomy levels.
    """
    q = db.query(RecommendationOutcome)
    if allowed_outlet_ids is not None:
        q = q.filter(RecommendationOutcome.outlet_id.in_(allowed_outlet_ids) | RecommendationOutcome.outlet_id.is_(None))
    rows = q.all()
    evaluated = [r for r in rows if r.outcome_status == "evaluated"]
    improved = sum(1 for r in evaluated if r.observed_delta is not None and float(r.observed_delta) > 0)
    declined = sum(1 for r in evaluated if r.observed_delta is not None and float(r.observed_delta) < 0)
    insufficient = sum(1 for r in rows if r.outcome_status == "insufficient_evidence")
    return {
        "rule_version": "v1.0",
        "total_tracked": len(rows),
        "evaluated_count": len(evaluated),
        "observed_improvement_count": improved,
        "observed_decline_count": declined,
        "insufficient_evidence_count": insufficient,
        "improvement_rate_pct": round((improved / len(evaluated)) * 100.0, 1) if evaluated else None,
        "causal_warning": "Rates reflect observational before/after changes and do not establish causal attribution.",
        "modifies_permissions_or_approvals": False,
    }
