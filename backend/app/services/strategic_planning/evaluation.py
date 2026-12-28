"""
Module 8.3 — Deterministic Strategic Planning Evaluation, Conflicts & Strategy Generator
---------------------------------------------------------------------------------------
Pure, reproducible, zero-side-effect functions for:
1. Configurable, versioned weighted scoring (`weights_v1.0`) with proportional
   renormalization over available dimensions (missing data never becomes 0).
2. Explicit 6-category multi-agent conflict detection (never discards conflicts).
3. Hard-constraint validation BEFORE strategy ranking/selection.
4. Candidate strategy synthesis grounded strictly in collected agent signals.
"""
from typing import Any, Optional

METHODOLOGY_VERSION = "v1.0"
DEFAULT_WEIGHTS_VERSION = "weights_v1.0"

DEFAULT_WEIGHTS: dict[str, float] = {
    "expected_business_impact": 0.25,
    "evidence_strength": 0.20,
    "feasibility": 0.15,
    "resource_availability": 0.10,
    "operational_risk": 0.15,
    "execution_complexity": 0.05,
    "strategic_alignment": 0.10,
}

OBJECTIVE_LABELS: dict[str, str] = {
    "revenue_recovery": "Revenue Recovery",
    "operational_efficiency": "Operational Efficiency",
    "inventory_workforce_alignment": "Inventory & Workforce Alignment",
    "marketing_strategy": "Marketing Strategy",
    "cross_outlet_improvement": "Cross-Outlet Strategic Improvement",
    "risk_reduction": "Risk Reduction",
    "balanced": "Balanced Multi-Objective Strategy",
}


def normalize_weights(override: Optional[dict[str, float]] = None) -> tuple[dict[str, float], str]:
    raw = {k: float((override or {}).get(k, DEFAULT_WEIGHTS[k])) for k in DEFAULT_WEIGHTS}
    total = sum(raw.values())
    if total <= 0:
        raise ValueError("Evaluation weights must sum to a positive number.")
    norm = {k: round(v / total, 4) for k, v in raw.items()}
    ver = DEFAULT_WEIGHTS_VERSION if not override else f"{DEFAULT_WEIGHTS_VERSION}-custom"
    return norm, ver


def score_strategy_dimensions(
    dimensions: dict[str, Optional[float]],
    weights: dict[str, float],
) -> tuple[Optional[float], dict[str, Any]]:
    """
    Computes weighted score (0..100) renormalizing over non-None dimensions ONLY.
    Missing dimensions are explicitly recorded and NEVER converted to 0.
    """
    available = {k: float(v) for k, v in dimensions.items() if v is not None and k in weights}
    missing = [k for k in weights if dimensions.get(k) is None]
    avail_w = sum(weights[k] for k in available)
    total_w = sum(weights.values())
    if not available or avail_w <= 0:
        return None, {
            "dimension_scores": dimensions,
            "weights_applied": weights,
            "missing_dimensions": missing,
            "coverage_pct": 0.0,
            "renormalized": False,
        }
    weighted = sum(available[k] * weights[k] for k in available) / avail_w
    coverage = round((avail_w / total_w) * 100.0, 2) if total_w > 0 else 0.0
    return round(weighted, 2), {
        "dimension_scores": {k: (round(float(v), 2) if v is not None else None) for k, v in dimensions.items()},
        "weights_applied": weights,
        "missing_dimensions": missing,
        "coverage_pct": coverage,
        "renormalized": len(missing) > 0,
    }


def confidence_from_coverage(coverage_pct: float, available_agents: int, total_agents: int) -> str:
    agent_ratio = (available_agents / total_agents) if total_agents > 0 else 0.0
    if coverage_pct >= 80.0 and agent_ratio >= 0.8:
        return "HIGH"
    if coverage_pct >= 55.0 and agent_ratio >= 0.5:
        return "MEDIUM"
    if coverage_pct > 0 and available_agents >= 1:
        return "LOW"
    return "INSUFFICIENT"


def detect_strategic_conflicts(
    *,
    outlet_id: Optional[int],
    outlet_label: str,
    signals: dict[str, dict[str, Any]],
    horizon_days: int,
) -> list[dict[str, Any]]:
    """
    Detects 6 explicit categories of inter-agent strategic conflict:
    - resource_conflict
    - financial_constraint
    - operational_conflict
    - forecast_disagreement
    - timeline_conflict
    - evidence_conflict
    """
    conflicts: list[dict[str, Any]] = []
    perf = signals.get("outlet_performance") or {}
    inv = signals.get("inventory") or {}
    wf = signals.get("workforce") or {}
    mkt = signals.get("marketing") or {}
    aud = signals.get("audit") or {}

    crit_high_skus = int(inv.get("critical_or_high_skus", 0))
    has_stockout_risk = crit_high_skus > 0
    low_att = wf.get("predicted_avg_attendance_pct")
    if low_att is None:
        low_att = wf.get("observed_avg_attendance_pct")
    staffing_shortage = low_att is not None and float(low_att) < 75.0
    risk_level = aud.get("risk_level", "UNKNOWN")
    open_drifts = int(aud.get("active_drift_count", 0))
    rev_trend_pct = perf.get("revenue_trend_pct")
    pred_change_pct = perf.get("forecast_change_pct")
    mkt_roi = mkt.get("blended_roi_pct")
    mkt_avail = mkt.get("availability") == "available"
    bm_tier = perf.get("benchmark_tier")

    # 1. Resource conflict: growth / promotion vs stockout risk
    if has_stockout_risk and (mkt_avail or (rev_trend_pct is not None and rev_trend_pct < 0)):
        conflicts.append({
            "outlet_id": outlet_id,
            "conflict_category": "resource_conflict",
            "severity": "critical" if crit_high_skus >= 2 else "high",
            "status": "NEEDS_HUMAN_REVIEW",
            "involved_agents": ["inventory", "marketing" if mkt_avail else "outlet_performance"],
            "conflicting_recommendations": [
                {"agent_key": "marketing" if mkt_avail else "outlet_performance", "position": "Drive demand/revenue recovery"},
                {"agent_key": "inventory", "position": f"Restrict promotion until {crit_high_skus} critical/high stockout SKU(s) replenished"},
            ],
            "evidence_refs": [f"inventory:stockout_risk_skus={crit_high_skus}"],
            "title": f"Inventory stockout risk conflicts with demand expansion at {outlet_label}",
            "description": f"{crit_high_skus} SKU(s) are at critical/high stockout risk; promoting demand before replenishment amplifies lost-sales and customer-experience risk.",
            "requires_human_intervention": True,
        })

    # 2. Resource conflict: growth vs workforce capacity shortage
    if staffing_shortage and (rev_trend_pct is not None and rev_trend_pct < 0 or mkt_avail):
        conflicts.append({
            "outlet_id": outlet_id,
            "conflict_category": "resource_conflict",
            "severity": "high",
            "status": "NEEDS_HUMAN_REVIEW",
            "involved_agents": ["workforce", "outlet_performance"],
            "conflicting_recommendations": [
                {"agent_key": "outlet_performance", "position": "Launch revenue recovery initiatives"},
                {"agent_key": "workforce", "position": f"Stabilize staffing first (projected attendance {low_att:.1f}%)"},
            ],
            "evidence_refs": [f"workforce:attendance_pct={low_att:.1f}"],
            "title": f"Workforce shortage ({low_att:.1f}%) conflicts with demand push at {outlet_label}",
            "description": "Projected attendance is below 75%; increasing order volume without shift coverage risks SLA degradation.",
            "requires_human_intervention": True,
        })

    # 3. Financial constraint conflict: low/negative marketing ROI
    if mkt_avail and mkt_roi is not None and float(mkt_roi) <= 20.0:
        conflicts.append({
            "outlet_id": outlet_id,
            "conflict_category": "financial_constraint",
            "severity": "medium",
            "status": "DETECTED",
            "involved_agents": ["marketing", "outlet_performance"],
            "conflicting_recommendations": [
                {"agent_key": "marketing", "position": f"Historical campaign ROI is low ({mkt_roi}%) — avoid blind budget expansion"},
                {"agent_key": "outlet_performance", "position": "Seek revenue recovery levers"},
            ],
            "evidence_refs": [f"marketing:blended_roi_pct={mkt_roi}"],
            "title": f"Low historical marketing ROI ({mkt_roi}%) constrains spend expansion at {outlet_label}",
            "description": "Descriptive historical campaigns show limited return; budget increases require isolated scenario check and approval. Causal lift is unverified.",
            "requires_human_intervention": True,
        })

    # 4. Operational conflict: HIGH/CRITICAL risk vs expansion
    if risk_level in ("HIGH", "CRITICAL"):
        conflicts.append({
            "outlet_id": outlet_id,
            "conflict_category": "operational_conflict",
            "severity": "critical" if risk_level == "CRITICAL" else "high",
            "status": "NEEDS_HUMAN_REVIEW",
            "involved_agents": ["audit", "outlet_performance"],
            "conflicting_recommendations": [
                {"agent_key": "audit", "position": f"Halt aggressive changes; composite operational risk is {risk_level}"},
                {"agent_key": "outlet_performance", "position": "Accelerate recovery initiatives"},
            ],
            "evidence_refs": [f"composite_risk:{risk_level}"],
            "title": f"{risk_level} operational risk conflicts with aggressive expansion at {outlet_label}",
            "description": "Elevated composite operational risk requires stabilization and risk mitigation before scaling initiatives.",
            "requires_human_intervention": True,
        })

    # 5. Forecast disagreement: sales trend vs M5 forecast OR active drift
    if open_drifts > 0 or (
        rev_trend_pct is not None and pred_change_pct is not None
        and ((rev_trend_pct > 5.0 and pred_change_pct < -5.0) or (rev_trend_pct < -5.0 and pred_change_pct > 5.0))
    ):
        conflicts.append({
            "outlet_id": outlet_id,
            "conflict_category": "forecast_disagreement",
            "severity": "high" if open_drifts > 0 else "medium",
            "status": "DETECTED",
            "involved_agents": ["outlet_performance", "audit"],
            "conflicting_recommendations": [
                {"agent_key": "outlet_performance", "position": f"Observed trend {rev_trend_pct}%, M5 forecast delta {pred_change_pct}%"},
                {"agent_key": "audit", "position": f"{open_drifts} active forecast drift event(s) reduce forecast reliability"},
            ],
            "evidence_refs": [f"forecast_drift:active={open_drifts}"],
            "title": f"Forecast disagreement / active drift detected at {outlet_label}",
            "description": "Divergence between observed sales trajectory, M5 forecast projection, or active drift events requires conservative planning bounds.",
            "requires_human_intervention": open_drifts > 0,
        })

    # 6. Timeline conflict: short horizon with unresolved supply lead time / stockout
    if horizon_days <= 14 and has_stockout_risk:
        conflicts.append({
            "outlet_id": outlet_id,
            "conflict_category": "timeline_conflict",
            "severity": "medium",
            "status": "DETECTED",
            "involved_agents": ["inventory", "outlet_performance"],
            "conflicting_recommendations": [
                {"agent_key": "inventory", "position": "Supplier lead times are unknown in schema; replenishment may exceed 14-day horizon"},
                {"agent_key": "outlet_performance", "position": f"Target recovery inside {horizon_days}-day window"},
            ],
            "evidence_refs": ["schema:missing_supplier_lead_time"],
            "title": f"Short {horizon_days}-day horizon conflicts with unknown replenishment lead time at {outlet_label}",
            "description": "Cannot verify stock replenishment arrives before demand initiatives begin because supplier lead time is unavailable.",
            "requires_human_intervention": False,
        })

    # 7. Evidence conflict: lagging benchmark vs positive trend or missing core data
    if bm_tier == "LAGGING" and rev_trend_pct is not None and rev_trend_pct > 5.0:
        conflicts.append({
            "outlet_id": outlet_id,
            "conflict_category": "evidence_conflict",
            "severity": "low",
            "status": "DETECTED",
            "involved_agents": ["outlet_performance"],
            "conflicting_recommendations": [
                {"agent_key": "outlet_performance", "position": f"Recent sales trending up ({rev_trend_pct:+.1f}%) while M8.1 benchmark tier remains LAGGING"},
            ],
            "evidence_refs": ["benchmark:tier=LAGGING"],
            "title": f"Improving trend contrasts with LAGGING benchmark at {outlet_label}",
            "description": "Recent recovery may not yet be reflected in the prior benchmark window; re-check comparability window before pivoting strategy.",
            "requires_human_intervention": False,
        })

    return conflicts


def build_candidate_strategies(
    *,
    objective_type: str,
    outlet_id: Optional[int],
    outlet_label: str,
    signals: dict[str, dict[str, Any]],
    conflicts: list[dict[str, Any]],
    weights: dict[str, float],
    horizon_days: int,
    available_agents: int,
    total_agents: int,
) -> list[dict[str, Any]]:
    """
    Generates 4 distinct, evidence-grounded candidate strategies, validates
    HARD constraints FIRST, scores dimensions transparently (renormalizing over
    available signals), and selects the best constraint-compliant strategy.
    """
    inv = signals.get("inventory") or {}
    wf = signals.get("workforce") or {}
    mkt = signals.get("marketing") or {}
    aud = signals.get("audit") or {}
    perf = signals.get("outlet_performance") or {}

    crit_high = int(inv.get("critical_or_high_skus", 0))
    inv_avail = inv.get("status") == "AVAILABLE"
    wf_avail = wf.get("status") == "AVAILABLE"
    att_pct = wf.get("predicted_avg_attendance_pct")
    if att_pct is None:
        att_pct = wf.get("observed_avg_attendance_pct")
    active_hc = wf.get("active_headcount")
    risk_level = aud.get("risk_level", "UNKNOWN")
    risk_score = aud.get("composite_risk_score")
    mkt_avail = mkt.get("availability") == "available"
    bm_tier = perf.get("benchmark_tier")
    bm_comparable = perf.get("benchmark_is_comparable")
    has_crit_conflict = any(c["severity"] == "critical" and c["status"] != "RESOLVED" for c in conflicts)
    conflict_uids_all: list[str] = [c["conflict_uid"] for c in conflicts if "conflict_uid" in c]

    # Common base unknowns (never fabricate budget/lead-time!)
    base_unknowns = [
        "budget_limit (no GL/operating-expense budget table in schema)",
        "supplier_lead_time (absent from inventory schema)",
    ]

    # Objective alignment boost
    def align(strategy_key: str) -> float:
        mapping = {
            "stabilize_and_protect": {"risk_reduction": 95, "inventory_workforce_alignment": 85, "operational_efficiency": 80, "balanced": 75, "revenue_recovery": 60, "marketing_strategy": 40, "cross_outlet_improvement": 55},
            "balanced_recovery": {"balanced": 95, "revenue_recovery": 88, "inventory_workforce_alignment": 90, "operational_efficiency": 82, "risk_reduction": 78, "cross_outlet_improvement": 75, "marketing_strategy": 68},
            "growth_and_marketing": {"marketing_strategy": 92, "revenue_recovery": 85, "balanced": 65, "cross_outlet_improvement": 55, "operational_efficiency": 45, "inventory_workforce_alignment": 40, "risk_reduction": 25},
            "peer_benchmark_alignment": {"cross_outlet_improvement": 95, "operational_efficiency": 85, "balanced": 78, "revenue_recovery": 72, "risk_reduction": 65, "inventory_workforce_alignment": 70, "marketing_strategy": 55},
        }
        return float(mapping.get(strategy_key, {}).get(objective_type, 60))

    raw_candidates: list[dict[str, Any]] = []

    # Candidate 1: Stabilize & Protect
    s1_violations: list[str] = []
    s1_constraints = [
        {"name": "inventory_readiness", "status": "SATISFIED", "detail": "Prioritizes replenishment before demand expansion."},
        {"name": "workforce_capacity", "status": "SATISFIED" if wf_avail else "UNKNOWN", "detail": f"Active headcount={active_hc}, attendance={att_pct}%." if wf_avail else "No attendance data available."},
        {"name": "budget_availability", "status": "UNKNOWN", "detail": "Budget cap unavailable in schema; requires human cost review."},
        {"name": "approval_threshold", "status": "APPROVAL_REQUIRED", "detail": "All replenishment, shift, and compliance changes require human approval."},
    ]
    raw_candidates.append({
        "strategy_key": "stabilize_and_protect",
        "title": f"Stabilize & Protect Operations ({outlet_label})",
        "summary": "Sequentially address stockout risk, attendance/shift gaps, and compliance/drift issues before launching growth campaigns.",
        "initiatives": [
            {"seq": 1, "domain": "inventory", "title": "Replenish critical/high stockout SKUs", "approval_required": True, "action_kind": "purchase_order_draft"},
            {"seq": 2, "domain": "workforce", "title": "Close shift coverage gaps with float/backup scheduling", "approval_required": True, "action_kind": "shift_adjustment"},
            {"seq": 3, "domain": "audit", "title": "Resolve open operational incidents & monitor forecast drift", "approval_required": True, "action_kind": "audit_corrective_action"},
        ],
        "expected_outcome": {"focus": "risk_reduction_and_stability", "guaranteed_savings": False, "note": "Reduces stockout and SLA disruption exposure; no guaranteed financial return claimed."},
        "resource_requirements": {"inventory_action": crit_high > 0, "workforce_review": wf_avail, "marketing_spend_increase": False},
        "financial_implications": {"status": "qualitative_only", "reason": "Procurement unit costs and GL budgets are absent from schema."},
        "constraints": s1_constraints,
        "violations": s1_violations,
        "unknowns": base_unknowns + ([] if wf_avail else ["workforce_attendance"]),
        "dimensions": {
            "expected_business_impact": 72.0 if (crit_high > 0 or risk_level in ("HIGH", "CRITICAL")) else 58.0,
            "evidence_strength": round((available_agents / max(1, total_agents)) * 100.0, 2),
            "feasibility": 85.0,
            "resource_availability": 80.0 if inv_avail or wf_avail else None,
            "operational_risk": 88.0,  # higher = lower risk
            "execution_complexity": 80.0,  # higher = simpler
            "strategic_alignment": align("stabilize_and_protect"),
        },
        "execution_complexity": "LOW",
        "operational_risk_level": "LOW",
        "dependencies": ["approval_request_completed"],
    })

    # Candidate 2: Balanced Phased Recovery
    s2_violations: list[str] = []
    if risk_level == "CRITICAL":
        s2_violations.append("operational_risk_ceiling: composite operational risk is CRITICAL; resolve stabilization first.")
    s2_constraints = [
        {"name": "inventory_readiness", "status": "SEQUENCED" if crit_high > 0 else ("SATISFIED" if inv_avail else "UNKNOWN"), "detail": "Growth actions gated behind Phase 1 replenishment." if crit_high > 0 else "No critical/high stockout risks flagged."},
        {"name": "workforce_capacity", "status": "SATISFIED" if (att_pct is not None and att_pct >= 65) else ("VIOLATED" if (att_pct is not None and att_pct < 65) else "UNKNOWN"), "detail": f"Attendance={att_pct}%." if att_pct is not None else "No attendance data."},
        {"name": "operational_risk_ceiling", "status": "VIOLATED" if risk_level == "CRITICAL" else "SATISFIED", "detail": f"Risk level={risk_level} ({risk_score})."},
        {"name": "budget_availability", "status": "UNKNOWN", "detail": "No GL budget limit in schema."},
    ]
    if att_pct is not None and att_pct < 65:
        s2_violations.append(f"workforce_capacity: attendance {att_pct:.1f}% < 65% minimum floor.")
    raw_candidates.append({
        "strategy_key": "balanced_recovery",
        "title": f"Phased Balanced Recovery ({outlet_label})",
        "summary": "Two-phase plan combining immediate operational stabilization with targeted revenue/efficiency improvements once constraints clear.",
        "initiatives": [
            {"seq": 1, "domain": "inventory", "title": "Phase 1: Reorder buffer alignment for priority SKUs", "approval_required": True, "action_kind": "purchase_order_draft"},
            {"seq": 2, "domain": "workforce", "title": "Phase 1: Shift reliability & attendance recovery review", "approval_required": True, "action_kind": "shift_adjustment"},
            {"seq": 3, "domain": "sales", "title": "Phase 2: Reallocate focus to top-margin products after Phase 1 gate", "approval_required": True, "action_kind": "operational_policy_change"},
        ],
        "expected_outcome": {"focus": "balanced_recovery_and_margin", "guaranteed_savings": False, "note": "Targets coordinated improvement across risk, stock availability, and sales; subject to Phase 1 gate."},
        "resource_requirements": {"inventory_action": True, "workforce_review": True, "marketing_spend_increase": False},
        "financial_implications": {"status": "qualitative_only", "reason": "Requires costed POs and verified labor rates before financial projection."},
        "constraints": s2_constraints,
        "violations": s2_violations,
        "unknowns": base_unknowns + ([] if wf_avail else ["workforce_attendance"]),
        "dimensions": {
            "expected_business_impact": 84.0,
            "evidence_strength": round((available_agents / max(1, total_agents)) * 100.0, 2),
            "feasibility": 74.0 if not s2_violations else 42.0,
            "resource_availability": 72.0 if (inv_avail and wf_avail) else (58.0 if (inv_avail or wf_avail) else None),
            "operational_risk": 72.0 if risk_level not in ("HIGH", "CRITICAL") else 45.0,
            "execution_complexity": 62.0,
            "strategic_alignment": align("balanced_recovery"),
        },
        "execution_complexity": "MEDIUM",
        "operational_risk_level": "HIGH" if risk_level in ("HIGH", "CRITICAL") else "MEDIUM",
        "dependencies": ["phase_1_replenishment_gate", "approval_request_completed"],
    })

    # Candidate 3: Growth & Marketing Push (enforces HARD constraints!)
    s3_violations: list[str] = []
    if crit_high > 0:
        s3_violations.append(f"inventory_readiness: {crit_high} critical/high stockout SKU(s) block immediate promotion.")
    if att_pct is not None and att_pct < 70:
        s3_violations.append(f"workforce_capacity: attendance {att_pct:.1f}% < 70% blocks demand surge.")
    if risk_level in ("HIGH", "CRITICAL"):
        s3_violations.append(f"operational_risk_ceiling: composite risk {risk_level} exceeds expansion ceiling.")
    if not mkt_avail:
        s3_violations.append("marketing_evidence: fewer than 2 outlet-specific campaigns with positive ad spend.")
    s3_constraints = [
        {"name": "inventory_readiness", "status": "VIOLATED" if crit_high > 0 else ("SATISFIED" if inv_avail else "UNKNOWN"), "detail": f"{crit_high} critical/high stockout SKU(s)."},
        {"name": "workforce_capacity", "status": "VIOLATED" if (att_pct is not None and att_pct < 70) else ("SATISFIED" if att_pct is not None else "UNKNOWN"), "detail": f"Attendance={att_pct}%."},
        {"name": "operational_risk_ceiling", "status": "VIOLATED" if risk_level in ("HIGH", "CRITICAL") else "SATISFIED", "detail": f"Risk level={risk_level}."},
        {"name": "marketing_evidence", "status": "SATISFIED" if mkt_avail else "VIOLATED", "detail": "Descriptive non-causal ROI only." if mkt_avail else "Insufficient outlet-specific campaigns."},
        {"name": "budget_availability", "status": "UNKNOWN", "detail": "No marketing budget cap verified in schema."},
    ]
    raw_candidates.append({
        "strategy_key": "growth_and_marketing",
        "title": f"Targeted Demand & Marketing Expansion ({outlet_label})",
        "summary": "Prioritize outlet-specific campaign optimization and demand generation (strictly descriptive baseline; non-causal).",
        "initiatives": [
            {"seq": 1, "domain": "marketing", "title": "Simulate campaign budget shift in M8.2 What-If sandbox", "approval_required": False, "action_kind": "simulation_only"},
            {"seq": 2, "domain": "marketing", "title": "Submit approved campaign budget adjustment proposal", "approval_required": True, "action_kind": "campaign_budget_change"},
        ],
        "expected_outcome": {"focus": "demand_generation", "causal_lift_claimed": False, "note": "Descriptive historical range only; causal sales lift requires controlled holdout testing."},
        "resource_requirements": {"inventory_action": False, "workforce_review": False, "marketing_spend_increase": True},
        "financial_implications": {"status": "descriptive_only" if mkt_avail else "unavailable", "blended_roi_pct": mkt.get("blended_roi_pct")},
        "constraints": s3_constraints,
        "violations": s3_violations,
        "unknowns": base_unknowns + (["causal_marketing_lift"] if mkt_avail else ["outlet_campaign_history"]),
        "dimensions": {
            "expected_business_impact": 88.0 if mkt_avail else None,
            "evidence_strength": 45.0 if mkt_avail else 20.0,
            "feasibility": 68.0 if not s3_violations else 25.0,
            "resource_availability": 70.0 if not s3_violations else 30.0,
            "operational_risk": 52.0 if risk_level not in ("HIGH", "CRITICAL") else 20.0,
            "execution_complexity": 60.0,
            "strategic_alignment": align("growth_and_marketing"),
        },
        "execution_complexity": "MEDIUM",
        "operational_risk_level": "CRITICAL" if risk_level == "CRITICAL" else ("HIGH" if s3_violations else "MEDIUM"),
        "dependencies": ["what_if_simulation_reviewed", "approval_request_completed"],
    })

    # Candidate 4: Cross-Outlet Peer Benchmark Alignment
    s4_violations: list[str] = []
    if bm_comparable is False:
        s4_violations.append("comparability_check: M8.1 benchmark marked outlet non-comparable for peer transfer.")
    elif bm_tier is None:
        s4_violations.append("comparability_check: no compatible M8.1 benchmark run covers this outlet.")
    s4_constraints = [
        {"name": "comparability_check", "status": "SATISFIED" if bm_comparable else "VIOLATED", "detail": f"M8.1 tier={bm_tier}, comparable={bm_comparable}."},
        {"name": "budget_availability", "status": "UNKNOWN", "detail": "No GL budget limit verified in schema."},
        {"name": "approval_threshold", "status": "APPROVAL_REQUIRED", "detail": "Practice transfers require regional/admin review before execution."},
    ]
    raw_candidates.append({
        "strategy_key": "peer_benchmark_alignment",
        "title": f"Peer Benchmark Best-Practice Transfer ({outlet_label})",
        "summary": "Adopt validated operational practices from comparable M8.1 LEADER outlets within the same authorized scope.",
        "initiatives": [
            {"seq": 1, "domain": "benchmarking", "title": "Review M8.1 metric gaps against comparable peer leaders", "approval_required": False, "action_kind": "analysis_only"},
            {"seq": 2, "domain": "operations", "title": "Pilot adapted SOPs locally with 30-day re-benchmark", "approval_required": True, "action_kind": "operational_policy_change"},
        ],
        "expected_outcome": {"focus": "peer_gap_closure", "guaranteed_transferability": False, "note": "Local conditions vary; outlet size/format controls are absent from schema."},
        "resource_requirements": {"inventory_action": False, "workforce_review": True, "marketing_spend_increase": False},
        "financial_implications": {"status": "qualitative_only", "reason": "Benchmark transfer savings cannot be pre-quantified."},
        "constraints": s4_constraints,
        "violations": s4_violations,
        "unknowns": base_unknowns + ["outlet_size_format_controls"],
        "dimensions": {
            "expected_business_impact": 76.0 if bm_tier == "LAGGING" else (62.0 if bm_tier else None),
            "evidence_strength": 75.0 if bm_comparable else 25.0,
            "feasibility": 78.0 if not s4_violations else 35.0,
            "resource_availability": 75.0 if bm_comparable else None,
            "operational_risk": 80.0,
            "execution_complexity": 68.0,
            "strategic_alignment": align("peer_benchmark_alignment"),
        },
        "execution_complexity": "MEDIUM",
        "operational_risk_level": "LOW" if bm_comparable else "MEDIUM",
        "dependencies": ["comparable_leader_verified", "approval_request_completed"],
    })

    # Score every candidate transparently & enforce HARD constraints BEFORE selection
    scored: list[dict[str, Any]] = []
    for c in raw_candidates:
        w_score, eval_meta = score_strategy_dimensions(c["dimensions"], weights)
        cov = eval_meta["coverage_pct"]
        hard_ok = len(c["violations"]) == 0
        conf = confidence_from_coverage(cov, available_agents, total_agents)
        if not hard_ok and conf == "HIGH":
            conf = "MEDIUM"
        scored.append({
            **c,
            "objective_type": objective_type,
            "outlet_id": outlet_id,
            "horizon_days": horizon_days,
            "hard_constraints_passed": hard_ok,
            "constraint_violations": c["violations"],
            "unknown_constraints": c["unknowns"],
            "evaluation_scores": eval_meta,
            "weighted_score": w_score,
            "confidence_level": conf,
            "requires_human_intervention": (not hard_ok) or has_crit_conflict,
            "conflict_uids": conflict_uids_all,
            "is_selected": False,
            "rank": None,
        })

    # Rank: compliant candidates FIRST, then descending weighted_score, then deterministic key
    scored.sort(key=lambda x: (0 if x["hard_constraints_passed"] else 1, -(x["weighted_score"] or -1.0), x["strategy_key"]))
    for idx, item in enumerate(scored, start=1):
        item["rank"] = idx

    # Select ONLY if top candidate passes ALL hard constraints (never auto-select a violating strategy!)
    if scored and scored[0]["hard_constraints_passed"]:
        scored[0]["is_selected"] = True

    return scored
