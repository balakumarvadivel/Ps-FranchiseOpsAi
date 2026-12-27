"""
Module 5, Phase 5.5 — Prescriptive Intelligence & Scenario Planning Engine
--------------------------------------------------------------------------
Strictly advisory decision-support:
- NEVER modifies `inventory`, `sales`, `products`, or forecasts.
- NEVER creates `PurchaseOrderDraft` or triggers Phase 4.4 actions.
- Enforces Phase 5.4 forecast governance gating before emitting forecast-based
  recommendations; discloses active drift warnings explicitly.
- Separates observed_facts, forecast_evidence, rule_inferences, and
  scenario_assumptions inside every recommendation's evidence payload.
"""
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.core.scoping import apply_outlet_scope
from app.models.predictive import (
    ForecastActualEvaluation,
    ForecastDriftEvent,
    ForecastGovernanceDecision,
    InventoryDemandForecastPoint,
    InventoryDemandForecastRun,
    InventoryRiskAssessment,
    PrescriptiveRecommendation,
    RecommendationFeedback,
    SalesForecastPoint,
    SalesForecastRun,
    ScenarioSimulation,
)
from app.models.user import User
from app.services.audit_trail import record_audit_event

PRIORITY_CONFIG: dict[str, Any] = {
    "critical_min": 80.0,
    "high_min": 60.0,
    "medium_min": 40.0,
    "low_min": 20.0,
    "uncertain_score_cap": 69.0,  # never assign critical solely on uncertain/degraded forecast!
}

RECOMMENDATION_TRANSITIONS: dict[str, frozenset[str]] = {
    "generated": frozenset({"pending_review", "accepted", "rejected", "expired"}),
    "pending_review": frozenset({"accepted", "rejected", "expired"}),
    "accepted": frozenset({"in_progress", "completed", "rejected", "expired"}),
    "in_progress": frozenset({"completed", "rejected", "expired"}),
    "rejected": frozenset({"pending_review"}),
    "completed": frozenset(),
    "expired": frozenset(),
}

INVENTORY_MISSING_INPUTS = [
    "supplier_lead_time_days",
    "procurement_cost_terms",
    "historical_stock_movements",
]


class RecommendationTransitionError(ValueError):
    """Raised on illegal prescriptive recommendation lifecycle transition."""


def compute_priority(
    *,
    urgency: float,
    impact_magnitude: float,
    confidence_level: str,
    data_completeness: float,
    duration_weight: float,
    governance_status: str,
) -> tuple[str, float, str]:
    """
    Explainable 0..100 scoring formula:
      raw = clamp(urgency[0..35] + impact[0..25] + confidence[0..20] + completeness[0..10] + duration[0..10])
    Safety cap: when governance_status != 'healthy', caps score at 69 (cannot reach 'critical').
    """
    conf_map = {"high": 20.0, "medium": 12.0, "low": 5.0}
    conf_pts = conf_map.get(confidence_level, 5.0)
    raw = (
        max(0.0, min(35.0, urgency))
        + max(0.0, min(25.0, impact_magnitude))
        + conf_pts
        + max(0.0, min(10.0, data_completeness))
        + max(0.0, min(10.0, duration_weight))
    )
    capped = False
    score = raw
    if governance_status != "healthy" and score > PRIORITY_CONFIG["uncertain_score_cap"]:
        score = PRIORITY_CONFIG["uncertain_score_cap"]
        capped = True

    if score >= PRIORITY_CONFIG["critical_min"]:
        prio = "critical"
    elif score >= PRIORITY_CONFIG["high_min"]:
        prio = "high"
    elif score >= PRIORITY_CONFIG["medium_min"]:
        prio = "medium"
    elif score >= PRIORITY_CONFIG["low_min"]:
        prio = "low"
    else:
        prio = "informational"

    explanation = (
        f"Score {score:.1f}/100 (urgency={urgency:.1f}, impact={impact_magnitude:.1f}, "
        f"confidence={conf_pts:.1f} [{confidence_level}], completeness={data_completeness:.1f}, "
        f"duration={duration_weight:.1f})"
        + (f"; capped at {PRIORITY_CONFIG['uncertain_score_cap']:.0f} because governance='{governance_status}'." if capped else ".")
    )
    return prio, round(score, 2), explanation


def _latest_governance(
    db: Session,
    *,
    forecast_type: str,
    model_name: Optional[str],
    outlet_id: Optional[int],
    product_id: Optional[int] = None,
) -> Optional[ForecastGovernanceDecision]:
    if not model_name:
        return None
    return (
        db.query(ForecastGovernanceDecision)
        .filter(
            ForecastGovernanceDecision.forecast_type == forecast_type,
            ForecastGovernanceDecision.model_name == model_name,
            ForecastGovernanceDecision.outlet_id == outlet_id,
            ForecastGovernanceDecision.product_id == product_id,
        )
        .order_by(ForecastGovernanceDecision.decided_at.desc(), ForecastGovernanceDecision.id.desc())
        .first()
    )


def _has_active_drift(
    db: Session,
    *,
    forecast_type: str,
    model_name: Optional[str],
    outlet_id: Optional[int],
    product_id: Optional[int] = None,
) -> list[ForecastDriftEvent]:
    if not model_name:
        return []
    return (
        db.query(ForecastDriftEvent)
        .filter(
            ForecastDriftEvent.forecast_type == forecast_type,
            ForecastDriftEvent.model_name == model_name,
            ForecastDriftEvent.outlet_id == outlet_id,
            ForecastDriftEvent.product_id == product_id,
            ForecastDriftEvent.status == "active",
        )
        .all()
    )


def _create_or_skip_rec(
    db: Session,
    *,
    dedup_key: str,
    created_by: Optional[int],
    **kwargs,
) -> tuple[PrescriptiveRecommendation, bool]:
    existing = db.query(PrescriptiveRecommendation).filter(
        PrescriptiveRecommendation.dedup_key == dedup_key[:220],
    ).first()
    if existing:
        return existing, False

    now = datetime.now(timezone.utc)
    rec = PrescriptiveRecommendation(
        recommendation_uid=uuid.uuid4().hex,
        dedup_key=dedup_key[:220],
        review_at=now + timedelta(days=7),
        expires_at=now + timedelta(days=30),
        is_advisory_only=True,
        created_by=created_by,
        **kwargs,
    )
    db.add(rec)
    db.flush()
    record_audit_event(
        db,
        entity_type="prescriptive_recommendation",
        entity_id=rec.id,
        event_name="prescriptive.recommendation_generated",
        actor_type="system",
        actor_label="prescriptive_engine",
        outlet_id=rec.outlet_id,
        from_state=None,
        to_state=rec.status,
        metadata={"category": rec.category, "priority": rec.priority, "governance_status": rec.governance_status},
    )
    return rec, True


def generate_prescriptive_recommendations(
    db: Session,
    *,
    allowed_outlet_ids: Optional[list[int]] = None,
    outlet_id: Optional[int] = None,
    created_by: Optional[int] = None,
) -> dict[str, Any]:
    """
    Deterministically derives evidence-backed, governance-gated recommendations
    from real Phase 5.2–5.4 records without inventing unavailable business inputs.
    """
    created: list[PrescriptiveRecommendation] = []
    skipped_dups = 0
    suppressed_degraded = 0

    # --- 1. Inventory Stockout-Risk Recommendations (from Phase 5.3 risk assessments) ---
    rk_q = apply_outlet_scope(db.query(InventoryRiskAssessment), InventoryRiskAssessment, allowed_outlet_ids)
    if outlet_id is not None:
        rk_q = rk_q.filter(InventoryRiskAssessment.outlet_id == outlet_id)
    risks = rk_q.order_by(InventoryRiskAssessment.created_at.desc(), InventoryRiskAssessment.id.desc()).limit(100).all()

    seen_prod_outlet: set[tuple[int, int]] = set()
    for rk in risks:
        pair = (rk.outlet_id, rk.product_id)
        if pair in seen_prod_outlet:
            continue
        seen_prod_outlet.add(pair)
        if rk.stockout_risk_category not in ("critical", "high"):
            continue

        dem_run = db.query(InventoryDemandForecastRun).filter(InventoryDemandForecastRun.id == rk.demand_run_id).first()
        m_name = dem_run.selected_model if dem_run else None
        gov = _latest_governance(db, forecast_type="inventory_demand", model_name=m_name, outlet_id=rk.outlet_id, product_id=rk.product_id)
        gov_status = gov.status_after if gov else "insufficient_evidence"
        drifts = _has_active_drift(db, forecast_type="inventory_demand", model_name=m_name, outlet_id=rk.outlet_id, product_id=rk.product_id)
        drift_flag = len(drifts) > 0

        if gov_status in ("degraded", "unavailable"):
            suppressed_degraded += 1
            conf = "low"
            urgency = 15.0 if rk.current_stock <= 0 else 10.0
            title = f"Manual stock check advised for product #{rk.product_id} (forecast model {gov_status})"
            desc = (
                f"Current stock snapshot is {rk.current_stock} (reorder level {rk.reorder_level}). "
                f"Demand forecast model '{m_name}' is currently '{gov_status}' — forecast-dependent replenishment advice suppressed."
            )
            action = "Inspect physical stock manually and review demand model performance before deciding replenishment."
            expected_impact = None
        else:
            conf = "high" if (gov_status == "healthy" and not drift_flag) else ("medium" if gov_status == "under_review" else "low")
            urgency = 35.0 if rk.current_stock <= 0 else (30.0 if rk.stockout_risk_category == "critical" else 22.0)
            title = f"{rk.stockout_risk_category.title()} stockout risk for product #{rk.product_id} (outlet #{rk.outlet_id})"
            desc = (
                f"Current stock snapshot is {rk.current_stock} vs reorder level {rk.reorder_level}"
                + (f" (est. {rk.estimated_days_of_cover} days cover)." if rk.estimated_days_of_cover is not None else ".")
            )
            action = "Conduct manual replenishment review (do NOT auto-order; supplier lead time & procurement terms unavailable)."
            expected_impact = {
                "stock_risk_mitigation": "Manual stock review reduces risk of unlogged stockout.",
                "precise_optimal_reorder_qty_available": False,
                "reason": "supplier_lead_time_days and procurement_cost_terms are unavailable.",
            }

        prio, score, p_expl = compute_priority(
            urgency=urgency,
            impact_magnitude=20.0 if rk.stockout_risk_category == "critical" else 14.0,
            confidence_level=conf,
            data_completeness=6.0,  # snapshot stock only, no movement history
            duration_weight=5.0,
            governance_status=gov_status,
        )
        unc_note = (
            "Possible censored demand (no stock_movements ledger); missing supplier lead time & procurement cost. "
            + (f"Forecast governance='{gov_status}'. " if gov_status != "healthy" else "")
            + ("Active operational drift detected on demand model." if drift_flag else "")
        ).strip()

        rec, is_new = _create_or_skip_rec(
            db,
            dedup_key=f"inv_risk:{rk.outlet_id}:{rk.product_id}:{rk.stockout_risk_category}",
            created_by=created_by,
            category="inventory",
            outlet_id=rk.outlet_id,
            product_id=rk.product_id,
            title=title,
            description=desc,
            recommended_action=action,
            status="pending_review",
            priority=prio,
            priority_score=score,
            priority_explanation=p_expl,
            confidence_level=conf,
            governance_status=gov_status,
            drift_detected=drift_flag,
            expected_impact_json=expected_impact,
            impact_basis="Current snapshot stock vs product reorder level and forecast cover (no profit margin/cost invented).",
            evidence_json={
                "observed_facts": {
                    "current_stock": rk.current_stock,
                    "reorder_level": rk.reorder_level,
                },
                "forecast_evidence": {
                    "demand_run_id": rk.demand_run_id,
                    "model_name": m_name,
                    "forecast_horizon_demand": float(rk.forecast_horizon_demand) if rk.forecast_horizon_demand is not None else None,
                    "estimated_days_of_cover": float(rk.estimated_days_of_cover) if rk.estimated_days_of_cover is not None else None,
                } if gov_status not in ("degraded", "unavailable") else {"suppressed": True, "reason": f"model_{gov_status}"},
                "rule_inferences": [f"stockout_risk_category={rk.stockout_risk_category}"],
                "scenario_assumptions": ["No supplier lead time or procurement cost assumed."],
            },
            assumptions_json=[
                "Current inventory is a point-in-time snapshot.",
                "Supplier lead time is excluded (not available in suppliers table).",
                "Possible censored demand applies.",
            ],
            uncertainty_note=unc_note,
            missing_inputs_json=INVENTORY_MISSING_INPUTS,
            supporting_forecast_type="inventory_demand",
            supporting_forecast_id=rk.demand_run_id,
            supporting_governance_id=gov.id if gov else None,
            supporting_risk_id=rk.id,
        )
        if is_new:
            created.append(rec)
        else:
            skipped_dups += 1

    # --- 2. Sales Forecast Governance & Drift Operational Recommendations ---
    ev_q = apply_outlet_scope(db.query(ForecastActualEvaluation), ForecastActualEvaluation, allowed_outlet_ids)
    if outlet_id is not None:
        ev_q = ev_q.filter(ForecastActualEvaluation.outlet_id == outlet_id)
    evals = ev_q.filter(
        ForecastActualEvaluation.forecast_type == "sales",
        ForecastActualEvaluation.evaluation_state.in_(["evaluated", "partially_evaluated"]),
    ).order_by(ForecastActualEvaluation.evaluated_at.desc(), ForecastActualEvaluation.id.desc()).limit(50).all()

    seen_sales_outlet: set[Optional[int]] = set()
    for ev in evals:
        if ev.outlet_id in seen_sales_outlet:
            continue
        seen_sales_outlet.add(ev.outlet_id)
        if ev.wape_pct is None:
            continue
        gov = _latest_governance(db, forecast_type="sales", model_name=ev.model_name, outlet_id=ev.outlet_id)
        gov_status = gov.status_after if gov else "insufficient_evidence"
        drifts = _has_active_drift(db, forecast_type="sales", model_name=ev.model_name, outlet_id=ev.outlet_id)
        drift_flag = len(drifts) > 0

        if float(ev.wape_pct) > 20.0 or drift_flag:
            prio, score, p_expl = compute_priority(
                urgency=28.0 if drift_flag else 18.0,
                impact_magnitude=18.0 if float(ev.wape_pct) > 35.0 else 12.0,
                confidence_level="medium" if ev.evaluated_points_count >= 4 else "low",
                data_completeness=8.0,
                duration_weight=7.0 if drift_flag else 4.0,
                governance_status=gov_status,
            )
            label = f"outlet #{ev.outlet_id}" if ev.outlet_id is not None else "network"
            rec, is_new = _create_or_skip_rec(
                db,
                dedup_key=f"sales_gov:{ev.outlet_id}:{ev.model_name}:{'drift' if drift_flag else 'err'}",
                created_by=created_by,
                category="operational",
                outlet_id=ev.outlet_id,
                product_id=None,
                title=f"Investigate sales forecast deviation on {label} ({ev.model_name})",
                description=(
                    f"Real-world WAPE is {float(ev.wape_pct):.2f}% across {ev.evaluated_points_count} evaluated period(s) "
                    f"(bias {float(ev.forecast_bias):.2f}). Governance status: {gov_status}."
                    + (" Active operational drift detected." if drift_flag else "")
                ),
                recommended_action="Review recent sales shifts, check data completeness, and validate before acting on automated forecasts.",
                status="pending_review",
                priority=prio,
                priority_score=score,
                priority_explanation=p_expl,
                confidence_level="medium" if ev.evaluated_points_count >= 4 else "low",
                governance_status=gov_status,
                drift_detected=drift_flag,
                expected_impact_json={"expected_benefit": "Improved decision reliability after investigation (no revenue uplift claimed)."},
                impact_basis="Actualized Phase 5.4 forecast error metrics (WAPE / bias).",
                evidence_json={
                    "observed_facts": {
                        "evaluated_points_count": ev.evaluated_points_count,
                        "wape_pct": float(ev.wape_pct),
                        "forecast_bias": float(ev.forecast_bias) if ev.forecast_bias is not None else None,
                    },
                    "forecast_evidence": {"sales_forecast_run_id": ev.forecast_run_id, "model_name": ev.model_name},
                    "rule_inferences": [f"governance_status={gov_status}", f"drift_detected={drift_flag}"],
                    "scenario_assumptions": ["Operational drift thresholds used (not formal statistical test)."],
                },
                assumptions_json=["Model is advisory only and is NOT auto-replaced."],
                uncertainty_note="Deviation reflects operational observations; causal attribution requires outlet investigation.",
                missing_inputs_json=["external_holidays_and_weather", "campaign_attribution"],
                supporting_forecast_type="sales",
                supporting_forecast_id=ev.forecast_run_id,
                supporting_evaluation_id=ev.id,
                supporting_governance_id=gov.id if gov else None,
            )
            if is_new:
                created.append(rec)
            else:
                skipped_dups += 1

    db.commit()
    return {
        "generated_count": len(created),
        "skipped_duplicates": skipped_dups,
        "suppressed_for_degraded_model": suppressed_degraded,
        "recommendations": created,
    }


def transition_recommendation(
    db: Session,
    rec: PrescriptiveRecommendation,
    target_status: str,
    *,
    user: User,
    reason: Optional[str] = None,
    completion_notes: Optional[str] = None,
) -> PrescriptiveRecommendation:
    allowed = RECOMMENDATION_TRANSITIONS.get(rec.status, frozenset())
    if target_status not in allowed:
        raise RecommendationTransitionError(f"Invalid transition: '{rec.status}' -> '{target_status}'.")
    if target_status == "rejected" and not (reason and reason.strip()):
        raise ValueError("Rejection requires a non-empty reason.")

    prev = rec.status
    now = datetime.now(timezone.utc)
    rec.status = target_status
    rec.reviewed_by = user.id
    rec.reviewed_at = now
    if target_status == "rejected":
        rec.rejection_reason = reason.strip()[:1000]
    if target_status == "completed" and completion_notes:
        rec.completion_notes = completion_notes.strip()[:1000]

    record_audit_event(
        db,
        entity_type="prescriptive_recommendation",
        entity_id=rec.id,
        event_name=f"prescriptive.recommendation_{target_status}",
        actor_type="user",
        actor_label=user.full_name,
        actor_user_id=user.id,
        outlet_id=rec.outlet_id,
        from_state=prev,
        to_state=target_status,
        reason=reason or completion_notes,
    )
    db.commit()
    db.refresh(rec)
    return rec


def run_scenario_simulation(
    db: Session,
    *,
    scenario_type: str,
    scenario_name: str,
    baseline_ref_id: int,
    adjustment_pct: Optional[float] = None,
    hypothetical_replenishment_qty: Optional[int] = None,
    allowed_outlet_ids: Optional[list[int]] = None,
    created_by: Optional[int] = None,
) -> ScenarioSimulation:
    """
    Purely advisory, isolated scenario simulation using real persisted forecasts.
    NEVER modifies inventory, sales, PO drafts, or baseline forecasts!
    """
    if scenario_type not in ("sales", "demand", "inventory"):
        raise ValueError("scenario_type must be 'sales', 'demand', or 'inventory'.")

    preset_adj = {
        "baseline": 0.0,
        "stable": 0.0,
        "optimistic": 15.0,
        "conservative": -15.0,
        "increase": 20.0,
        "decrease": -20.0,
        "volatile": 25.0,
    }
    if scenario_name == "custom":
        if adjustment_pct is None or adjustment_pct < -90.0 or adjustment_pct > 200.0:
            raise ValueError("Custom adjustment_pct must be between -90.0 and 200.0.")
        adj = float(adjustment_pct)
    else:
        adj = preset_adj.get(scenario_name)
        if adj is None:
            raise ValueError(f"Unknown scenario_name '{scenario_name}'.")
        if adjustment_pct is not None:
            if adjustment_pct < -90.0 or adjustment_pct > 200.0:
                raise ValueError("adjustment_pct must be between -90.0 and 200.0.")
            adj = float(adjustment_pct)

    factor = 1.0 + (adj / 100.0)
    changed_inputs: dict[str, Any] = {"adjustment_pct": adj}
    if hypothetical_replenishment_qty is not None:
        if hypothetical_replenishment_qty < 0 or hypothetical_replenishment_qty > 1_000_000:
            raise ValueError("hypothetical_replenishment_qty must be between 0 and 1,000,000.")
        changed_inputs["hypothetical_replenishment_qty"] = int(hypothetical_replenishment_qty)

    if scenario_type == "sales":
        run = (
            apply_outlet_scope(db.query(SalesForecastRun), SalesForecastRun, allowed_outlet_ids)
            .filter(SalesForecastRun.id == baseline_ref_id)
            .first()
        )
        if not run:
            raise LookupError("Baseline sales forecast run not found or outside authorized scope.")
        if run.status in ("insufficient_data", "failed"):
            raise ValueError("Cannot simulate from an insufficient_data or failed sales forecast run.")
        pts = (
            db.query(SalesForecastPoint)
            .filter(SalesForecastPoint.forecast_run_id == run.id)
            .order_by(SalesForecastPoint.step_index.asc())
            .all()
        )
        if not pts:
            raise ValueError("Baseline sales forecast has no forecast points.")
        base_total = round(sum(float(p.predicted_sales) for p in pts), 2)
        comp = []
        scen_total = 0.0
        for p in pts:
            bv = float(p.predicted_sales)
            sv = round(max(0.0, bv * factor), 2)
            scen_total += sv
            comp.append({"period_date": p.target_period_date.isoformat(), "baseline": round(bv, 2), "scenario": sv})
        scen_total = round(scen_total, 2)
        sim = ScenarioSimulation(
            simulation_uid=uuid.uuid4().hex,
            scenario_type=scenario_type,
            scenario_name=scenario_name,
            outlet_id=run.outlet_id,
            product_id=None,
            baseline_ref_type="sales_forecast_run",
            baseline_ref_id=run.id,
            assumptions_json={"user_adjustment_pct": adj, "guaranteed_uplift": False},
            changed_inputs_json=changed_inputs,
            baseline_metrics_json={"total_predicted_sales": base_total, "horizon": run.horizon, "model": run.selected_model},
            scenario_metrics_json={"total_scenario_sales": scen_total, "delta_vs_baseline": round(scen_total - base_total, 2)},
            points_comparison_json=comp,
            uncertainty_note="Hypothetical what-if projection using user-supplied assumptions. Revenue change is NOT guaranteed.",
            is_simulation_only=True,
            created_by=created_by,
        )
    else:
        run = (
            apply_outlet_scope(db.query(InventoryDemandForecastRun), InventoryDemandForecastRun, allowed_outlet_ids)
            .filter(InventoryDemandForecastRun.id == baseline_ref_id)
            .first()
        )
        if not run:
            raise LookupError("Baseline inventory demand forecast run not found or outside authorized scope.")
        if run.status in ("insufficient_data", "failed"):
            raise ValueError("Cannot simulate from an insufficient_data or failed inventory demand run.")
        pts = (
            db.query(InventoryDemandForecastPoint)
            .filter(InventoryDemandForecastPoint.demand_run_id == run.id)
            .order_by(InventoryDemandForecastPoint.step_index.asc())
            .all()
        )
        rk = db.query(InventoryRiskAssessment).filter(InventoryRiskAssessment.demand_run_id == run.id).first()
        cur_stock = int(rk.current_stock) if rk else 0
        hyp_stock = cur_stock + int(hypothetical_replenishment_qty or 0)
        base_dem = round(sum(float(p.predicted_demand) for p in pts), 2)
        scen_dem = 0.0
        comp = []
        for p in pts:
            bv = float(p.predicted_demand)
            sv = round(max(0.0, bv * factor), 2)
            scen_dem += sv
            comp.append({"period_date": p.target_period_date.isoformat(), "baseline": round(bv, 2), "scenario": sv})
        scen_dem = round(scen_dem, 2)
        horizon_days = max(1, run.horizon * (7 if run.frequency == "weekly" else 1))
        base_cover = round(cur_stock / (base_dem / horizon_days), 2) if base_dem > 0 else None
        scen_cover = round(hyp_stock / (scen_dem / horizon_days), 2) if scen_dem > 0 else None
        sim = ScenarioSimulation(
            simulation_uid=uuid.uuid4().hex,
            scenario_type=scenario_type,
            scenario_name=scenario_name,
            outlet_id=run.outlet_id,
            product_id=run.product_id,
            baseline_ref_type="inventory_demand_run",
            baseline_ref_id=run.id,
            assumptions_json={
                "user_adjustment_pct": adj,
                "hypothetical_replenishment_qty": int(hypothetical_replenishment_qty or 0),
                "lead_time_included": False,
            },
            changed_inputs_json=changed_inputs,
            baseline_metrics_json={"total_demand": base_dem, "stock": cur_stock, "est_days_cover": base_cover},
            scenario_metrics_json={"total_demand": scen_dem, "hypothetical_stock": hyp_stock, "est_days_cover": scen_cover},
            points_comparison_json=comp,
            uncertainty_note="Simulation only — inventory is NOT modified and no purchase order is created. Supplier lead time is unavailable.",
            is_simulation_only=True,
            created_by=created_by,
        )

    db.add(sim)
    db.commit()
    db.refresh(sim)
    return sim
