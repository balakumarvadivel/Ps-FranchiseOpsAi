"""
Module 8.2 — Predictive Business Optimization Engine
----------------------------------------------------
Synthesizes:
- Module 5 authoritative sales/demand forecasts, inventory risks, governance,
  drift events, prescriptive recommendations, scenarios, and outcome tracking
- Module 8.1 cross-outlet benchmark scores & comparability checks
- Module 8.2 workforce attendance forecasts, composite risk & marketing outlook
- Module 7 OrchestrationCoordinator & append-only DecisionAuditLog

STRICTLY ADVISORY & ISOLATED:
- Simulations persist to existing `scenario_simulations` (`is_simulation_only=True`)
  and NEVER modify `inventory`, `sales`, `employees`, `shifts`, or campaigns.
- Materialized recommendations persist to existing `prescriptive_recommendations`
  (`is_advisory_only=True`) with full evidence, assumptions, uncertainty & expiry.
"""
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.benchmarking import BenchmarkOutletScore, BenchmarkRun
from app.models.governance_eval import AgentEvaluationRun
from app.models.inventory import Inventory, Product
from app.models.marketing_audit import MarketingCampaign
from app.models.optimization import BusinessOptimizationRun
from app.models.predictive import (
    ForecastActualEvaluation,
    ForecastDriftEvent,
    ForecastGovernanceDecision,
    InventoryRiskAssessment,
    PrescriptiveOutcome,
    PrescriptiveRecommendation,
    SalesForecastPoint,
    SalesForecastRun,
    ScenarioSimulation,
)
from app.models.staff import Employee
from app.models.user import Outlet, User
from app.services.audit_trail import record_audit_event
from app.services.benchmarking.engine import (
    BenchmarkingForbiddenError,
    resolve_authorized_outlets,
)
from app.services.optimization.workforce_risk import (
    compute_operational_risk,
    forecast_workforce_for_outlet,
    predict_marketing_outlook,
)
from app.services.orchestration.coordinator import OrchestrationCoordinator

METHODOLOGY_VERSION = "v1.0"


class OptimizationError(ValueError):
    """Domain validation error (HTTP 400)."""


class OptimizationForbiddenError(PermissionError):
    """Outlet-scope authorization error (HTTP 403)."""


def _uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _ensure_outlets(
    db: Session,
    allowed: Optional[list[int]],
    requested: Optional[list[int]] = None,
    region: Optional[str] = None,
) -> list[Outlet]:
    try:
        return resolve_authorized_outlets(db, allowed, requested_outlet_ids=requested, region=region, include_inactive=False)
    except BenchmarkingForbiddenError as exc:
        raise OptimizationForbiddenError(str(exc))


def ensure_run_accessible(run: BusinessOptimizationRun, allowed: Optional[list[int]]) -> None:
    if allowed is None:
        return
    allowed_set = set(allowed)
    run_outlets = set(run.outlet_ids_json or [])
    if not run_outlets or not run_outlets.issubset(allowed_set):
        raise OptimizationForbiddenError("You are not authorized to access this optimization run")


def _sales_outlook(db: Session, outlet_id: int) -> dict[str, Any]:
    sf = (
        db.query(SalesForecastRun)
        .filter(SalesForecastRun.outlet_id == outlet_id, SalesForecastRun.status == "completed")
        .order_by(SalesForecastRun.created_at.desc(), SalesForecastRun.id.desc())
        .first()
    )
    if not sf:
        return {"availability": "unavailable", "reason": "no_completed_sales_forecast"}
    pts = (
        db.query(SalesForecastPoint)
        .filter(SalesForecastPoint.forecast_run_id == sf.id)
        .order_by(SalesForecastPoint.step_index.asc())
        .all()
    )
    if not pts:
        return {"availability": "unavailable", "reason": "forecast_has_no_points", "forecast_run_id": sf.id}
    vals = [float(p.predicted_sales) for p in pts]
    return {
        "availability": "available",
        "observation_kind": "predicted",
        "forecast_run_id": sf.id,
        "model_name": sf.selected_model_name,
        "frequency": sf.frequency,
        "horizon": len(vals),
        "total_predicted_sales": round(sum(vals), 2),
        "avg_period_sales": round(sum(vals) / len(vals), 2),
        "points": [
            {
                "date": p.target_period_date.isoformat(),
                "predicted_sales": float(p.predicted_sales),
                "lower_bound": float(p.lower_bound) if p.lower_bound is not None else None,
                "upper_bound": float(p.upper_bound) if p.upper_bound is not None else None,
            }
            for p in pts
        ],
    }


def _inventory_risk_summary(db: Session, outlet_id: int) -> dict[str, Any]:
    rows = db.query(InventoryRiskAssessment).filter(InventoryRiskAssessment.outlet_id == outlet_id).all()
    if not rows:
        return {"availability": "unavailable", "reason": "no_inventory_risk_assessments", "total": 0}
    counts: dict[str, int] = {}
    for r in rows:
        counts[r.stockout_risk_category] = counts.get(r.stockout_risk_category, 0) + 1
    return {
        "availability": "available",
        "observation_kind": "predicted",
        "total": len(rows),
        "counts_by_category": counts,
        "critical_or_high": counts.get("critical", 0) + counts.get("high", 0),
    }


def _synthesize_opportunities(
    outlet: Outlet,
    sales_out: dict[str, Any],
    inv_out: dict[str, Any],
    workforce: dict[str, Any],
    risk: dict[str, Any],
    marketing: dict[str, Any],
    bm_score: Optional[BenchmarkOutletScore],
    as_of: date,
) -> list[dict[str, Any]]:
    opps: list[dict[str, Any]] = []
    expires = (as_of + timedelta(days=14)).isoformat()

    # 1. Stockout prevention
    if inv_out.get("availability") == "available" and inv_out.get("critical_or_high", 0) > 0:
        cnt = inv_out["critical_or_high"]
        opps.append({
            "opportunity_key": f"inv_stockout_{outlet.id}_{as_of.isoformat()}",
            "outlet_id": outlet.id,
            "outlet_name": outlet.name,
            "category": "inventory",
            "priority": "high" if cnt >= 2 else "medium",
            "priority_score": min(85.0, 55.0 + cnt * 10.0),
            "title": f"Mitigate {cnt} critical/high stockout risk SKU(s) at {outlet.name}",
            "problem": f"Inventory risk assessments flag {cnt} SKU(s) at elevated stockout risk.",
            "proposed_intervention": "Review replenishment quantities and reorder thresholds through standard approval workflow.",
            "expected_outcome": "Reduced probability of near-term stockout disruption (exact revenue recovery depends on true unmet demand).",
            "estimated_benefit_range": {"kind": "qualitative_range", "note": "Avoids lost sales on at-risk SKUs; not quantified without supplier lead times."},
            "observed_evidence": inv_out["counts_by_category"],
            "assumptions": ["Sales quantity approximates demand; historical stockouts may censor true demand."],
            "uncertainty_note": "Supplier lead times and unit procurement costs are unavailable in the current schema.",
            "risk_class": "approval_required",
            "validation_method": "Track post-replenishment stockout rate via Module 5 outcomes over 14 days.",
            "expires_at": expires,
            "confidence_level": "medium",
            "supporting_forecast_type": "inventory_demand",
            "supporting_forecast_id": None,
        })

    # 2. Workforce attendance / staffing risk
    pred_att = workforce.get("predicted_avg_attendance_pct")
    if pred_att is not None and pred_att < 80.0:
        opps.append({
            "opportunity_key": f"wf_att_{outlet.id}_{as_of.isoformat()}",
            "outlet_id": outlet.id,
            "outlet_name": outlet.name,
            "category": "operational",
            "priority": "high" if pred_att < 65.0 else "medium",
            "priority_score": round(min(90.0, 45.0 + (80.0 - pred_att) * 1.5), 2),
            "title": f"Address projected attendance dip ({pred_att:.1f}%) at {outlet.name}",
            "problem": f"Attendance forecast projects {pred_att:.1f}% average attendance over the next horizon.",
            "proposed_intervention": "Review shift scheduling backups, leave overlaps, and cross-outlet temporary float coverage.",
            "expected_outcome": "Improved shift fulfillment reliability and reduced service disruption risk.",
            "estimated_benefit_range": {"kind": "range_pct", "metric": "shift_completion_pct", "note": "+5% to +12% shift stability if backup roster covers absences."},
            "observed_evidence": {"observed_avg_attendance_pct": workforce.get("observed_avg_attendance_pct"), "predicted_avg_attendance_pct": pred_att, "model": workforce.get("selected_model")},
            "assumptions": ["Historical daily attendance pattern persists over the forecast horizon."],
            "uncertainty_note": workforce.get("uncertainty_note", "Empirical residual interval only."),
            "risk_class": "approval_required",
            "validation_method": "Compare actual attendance and shift completion rate against forecast over 14 days.",
            "expires_at": expires,
            "confidence_level": "medium" if (workforce.get("observed_days") or 0) >= 14 else "low",
            "supporting_forecast_type": "workforce_attendance",
            "supporting_forecast_id": None,
        })

    # 3. Revenue deterioration / high composite risk
    if risk["risk_level"] in ("HIGH", "CRITICAL"):
        opps.append({
            "opportunity_key": f"ops_risk_{outlet.id}_{as_of.isoformat()}",
            "outlet_id": outlet.id,
            "outlet_name": outlet.name,
            "category": "sales" if any(s["signal"] == "predicted_revenue_decline" and (s.get("risk_score") or 0) >= 50 for s in risk["signals"]) else "operational",
            "priority": "high",
            "priority_score": risk["composite_risk_score"],
            "title": f"Intervention needed: {risk['risk_level']} operational risk ({risk['composite_risk_score']}/100) at {outlet.name}",
            "problem": f"Composite operational risk reached {risk['composite_risk_score']}/100 across {risk['data_completeness']}% available signals.",
            "proposed_intervention": "Launch Module 7 multi-agent diagnostic review covering sales trend, stockout risks, and attendance.",
            "expected_outcome": "Early mitigation of performance deterioration before SLA or revenue impact escalates.",
            "estimated_benefit_range": {"kind": "qualitative_range", "note": "Risk reduction target; no guaranteed revenue uplift promised."},
            "observed_evidence": risk["signals"],
            "assumptions": ["Signal weights reflect operational priority; missing signals excluded via proportional renormalization."],
            "uncertainty_note": f"Risk score uses {risk['data_completeness']}% of signal weight; missing domains may alter true risk.",
            "risk_class": "approval_required",
            "validation_method": "Re-score composite risk after 14 days and compare against baseline.",
            "expires_at": expires,
            "confidence_level": "high" if risk["data_completeness"] >= 80 else ("medium" if risk["data_completeness"] >= 50 else "low"),
            "supporting_forecast_type": "sales" if sales_out.get("availability") == "available" else None,
            "supporting_forecast_id": sales_out.get("forecast_run_id"),
        })

    # 4. Cross-outlet benchmark lagging opportunity
    if bm_score is not None and bm_score.tier == "LAGGING":
        opps.append({
            "opportunity_key": f"bm_lag_{outlet.id}_{as_of.isoformat()}",
            "outlet_id": outlet.id,
            "outlet_name": outlet.name,
            "category": "operational",
            "priority": "medium",
            "priority_score": 58.0,
            "title": f"Benchmark peer-practice review for lagging outlet {outlet.name}",
            "problem": f"Latest comparable benchmark ranked {outlet.name} as LAGGING (composite {bm_score.composite_score}).",
            "proposed_intervention": "Compare operational practices against comparable LEADER outlets in the same region before adapting changes.",
            "expected_outcome": "Targeted gap closure on weakest normalized metrics; outcomes depend on local business conditions.",
            "estimated_benefit_range": {"kind": "qualitative_range", "note": "Peer gap closure only; never assumes identical transferability."},
            "observed_evidence": {"benchmark_run_id": bm_score.run_id, "composite_score": float(bm_score.composite_score) if bm_score.composite_score is not None else None, "confidence": bm_score.confidence_level},
            "assumptions": ["Comparable outlets share similar operating conditions."],
            "uncertainty_note": "Outlet size/format controls are not yet modeled in the schema.",
            "risk_class": "approval_required",
            "validation_method": "Re-benchmark after 30 days using identical weights.",
            "expires_at": expires,
            "confidence_level": bm_score.confidence_level.lower() if bm_score.confidence_level in ("HIGH", "MEDIUM", "LOW") else "low",
            "supporting_forecast_type": None,
            "supporting_forecast_id": None,
        })

    # 5. Marketing inefficiency (only when outlet-specific campaigns exist & blended ROI <= 20%)
    if marketing.get("availability") == "available" and marketing.get("blended_roi_pct") is not None and marketing["blended_roi_pct"] <= 20.0:
        opps.append({
            "opportunity_key": f"mkt_roi_{outlet.id}_{as_of.isoformat()}",
            "outlet_id": outlet.id,
            "outlet_name": outlet.name,
            "category": "operational",
            "priority": "medium",
            "priority_score": 52.0,
            "title": f"Review low-efficiency marketing spend (ROI {marketing['blended_roi_pct']}%) at {outlet.name}",
            "problem": f"Outlet-specific campaigns averaged {marketing['blended_roi_pct']}% ROI across {marketing['campaign_count']} campaigns.",
            "proposed_intervention": "Simulate budget reallocation using What-If Campaign Budget Scenario before pausing or shifting spend.",
            "expected_outcome": "Improved spend efficiency; causal lift requires controlled holdout testing.",
            "estimated_benefit_range": {"kind": "range_pct", "metric": "blended_roi_pct", "note": f"Observed range: {marketing['roi_range_pct']['min']}% to {marketing['roi_range_pct']['max']}%."},
            "observed_evidence": marketing,
            "assumptions": ["Only outlet-specific campaigns included; network-wide campaigns excluded."],
            "uncertainty_note": marketing["uncertainty_note"],
            "risk_class": "approval_required",
            "validation_method": "Track post-adjustment campaign ROI over next campaign cycle.",
            "expires_at": expires,
            "confidence_level": "low",
            "supporting_forecast_type": None,
            "supporting_forecast_id": None,
        })

    return opps


def run_optimization_assessment(
    db: Session,
    *,
    current_user: User,
    allowed_outlet_ids: Optional[list[int]],
    horizon_days: int = 14,
    lookback_days: int = 30,
    requested_outlet_ids: Optional[list[int]] = None,
    region: Optional[str] = None,
    title: Optional[str] = None,
) -> BusinessOptimizationRun:
    if current_user.role.name == "regional_manager" and region and region != current_user.region:
        raise OptimizationForbiddenError("Regional managers cannot run optimizations outside their region")

    outlets = _ensure_outlets(db, allowed_outlet_ids, requested=requested_outlet_ids, region=region)
    if not outlets:
        raise OptimizationError("No authorized active outlets found")

    as_of = date.today()
    # Find latest compatible M8.1 benchmark run covering ONLY caller's authorized scope
    bm_run: Optional[BenchmarkRun] = None
    bm_scores_by_outlet: dict[int, BenchmarkOutletScore] = {}
    cand_bm_runs = db.query(BenchmarkRun).order_by(BenchmarkRun.created_at.desc(), BenchmarkRun.id.desc()).limit(10).all()
    outlet_id_set = {o.id for o in outlets}
    for br in cand_bm_runs:
        br_set = set(br.outlet_ids_json or [])
        if allowed_outlet_ids is not None and not br_set.issubset(set(allowed_outlet_ids)):
            continue
        if br_set & outlet_id_set:
            bm_run = br
            for s in db.query(BenchmarkOutletScore).filter(BenchmarkOutletScore.run_id == br.id).all():
                if s.outlet_id in outlet_id_set:
                    bm_scores_by_outlet[s.outlet_id] = s
            break

    assessments: list[dict[str, Any]] = []
    all_opps: list[dict[str, Any]] = []
    completeness_vals: list[float] = []
    high_risk_cnt = 0

    for o in outlets:
        sales_out = _sales_outlook(db, o.id)
        inv_out = _inventory_risk_summary(db, o.id)
        workforce = forecast_workforce_for_outlet(db, o.id, lookback_days=lookback_days, horizon_days=horizon_days, as_of=as_of)
        risk = compute_operational_risk(db, o.id, workforce=workforce, lookback_days=lookback_days, as_of=as_of)
        marketing = predict_marketing_outlook(db, o.id, lookback_days=max(lookback_days, 90), as_of=as_of)
        bm_score = bm_scores_by_outlet.get(o.id)

        if risk["risk_level"] in ("HIGH", "CRITICAL"):
            high_risk_cnt += 1
        completeness_vals.append(risk["data_completeness"])

        opps = _synthesize_opportunities(o, sales_out, inv_out, workforce, risk, marketing, bm_score, as_of)
        all_opps.extend(opps)

        assessments.append({
            "outlet_id": o.id,
            "outlet_name": o.name,
            "outlet_code": o.code,
            "region": o.region,
            "sales_outlook": sales_out,
            "inventory_risk": inv_out,
            "workforce_forecast": {
                "status": workforce["status"],
                "model_identifier": workforce["model_identifier"],
                "selected_model": workforce.get("selected_model"),
                "active_headcount": workforce["active_headcount"],
                "observed_days": workforce["observed_days"],
                "observed_avg_attendance_pct": workforce.get("observed_avg_attendance_pct"),
                "predicted_avg_attendance_pct": workforce.get("predicted_avg_attendance_pct"),
                "backtest": workforce.get("backtest"),
                "staffing_gap": workforce.get("staffing_gap"),
                "shift_risk": workforce.get("shift_risk"),
            },
            "operational_risk": risk,
            "marketing_outlook": marketing,
            "benchmark": {
                "benchmark_run_id": bm_score.run_id if bm_score else None,
                "rank": bm_score.rank if bm_score else None,
                "tier": bm_score.tier if bm_score else None,
                "composite_score": float(bm_score.composite_score) if bm_score and bm_score.composite_score is not None else None,
                "confidence_level": bm_score.confidence_level if bm_score else None,
            } if bm_score else {"availability": "unavailable", "reason": "no_compatible_benchmark_run"},
        })

    all_opps.sort(key=lambda x: (-x["priority_score"], x["outlet_id"]))

    if len(outlets) == 1:
        scope_type = "single_outlet"
    elif requested_outlet_ids:
        scope_type = "custom"
    elif region or current_user.role.name == "regional_manager":
        scope_type = "region"
    else:
        scope_type = "network"

    eff_region = region or (current_user.region if current_user.role.name == "regional_manager" else None)
    limitations = [
        "Sales & inventory forecasts reuse Module 5 outputs; outlets without completed M5 forecasts show explicit 'unavailable'.",
        "Marketing outlook is descriptive only (network-wide campaigns excluded); no causal lift claimed.",
        "Supplier lead times, procurement costs, and GL operating expenses are absent from schema.",
        "All optimization opportunities are strictly advisory and never execute business mutations directly.",
    ]

    run = BusinessOptimizationRun(
        run_uid=_uid("bopt"),
        title=title or f"Predictive Optimization ({as_of.isoformat()}, {horizon_days}d horizon)",
        scope_type=scope_type,
        region=eff_region,
        outlet_ids_json=[o.id for o in outlets],
        horizon_days=horizon_days,
        lookback_days=lookback_days,
        as_of_date=as_of,
        methodology_version=METHODOLOGY_VERSION,
        status="COMPLETED",
        outlet_count=len(outlets),
        high_risk_count=high_risk_cnt,
        opportunity_count=len(all_opps),
        data_completeness_avg=round(sum(completeness_vals) / len(completeness_vals), 2) if completeness_vals else 0.0,
        summary_json={
            "risk_distribution": {
                lvl: sum(1 for a in assessments if a["operational_risk"]["risk_level"] == lvl)
                for lvl in ("CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN")
            },
            "outlets_with_sales_forecast": sum(1 for a in assessments if a["sales_outlook"]["availability"] == "available"),
            "outlets_with_workforce_forecast": sum(1 for a in assessments if a["workforce_forecast"]["status"] == "forecasted"),
            "outlets_with_marketing_outlook": sum(1 for a in assessments if a["marketing_outlook"]["availability"] == "available"),
        },
        outlet_assessments_json=assessments,
        opportunities_json=all_opps,
        limitations_json=limitations,
        benchmark_run_id=bm_run.id if bm_run else None,
        created_by_user_id=current_user.id,
    )
    db.add(run)
    db.flush()

    record_audit_event(
        db,
        entity_type="business_optimization_run",
        entity_id=run.id,
        event_name="optimization.run_completed",
        actor_type="user",
        actor_label=current_user.email,
        actor_user_id=current_user.id,
        outlet_id=outlets[0].id if len(outlets) == 1 else None,
        reason=f"Completed predictive optimization across {len(outlets)} outlet(s) (high_risk={high_risk_cnt}, opportunities={len(all_opps)}).",
        metadata={"run_uid": run.run_uid, "scope_type": scope_type},
    )
    db.commit()
    db.refresh(run)
    return run


def materialize_recommendations(
    db: Session,
    run: BusinessOptimizationRun,
    current_user: User,
) -> dict[str, Any]:
    """Routes opportunities into existing M5 `prescriptive_recommendations` (deduped, advisory-only)."""
    created_ids: list[int] = []
    reused_ids: list[int] = []
    for opp in (run.opportunities_json or []):
        dedup_key = f"m82:{opp['opportunity_key']}"
        existing = db.query(PrescriptiveRecommendation).filter(PrescriptiveRecommendation.dedup_key == dedup_key).first()
        if existing:
            reused_ids.append(existing.id)
            continue
        rec = PrescriptiveRecommendation(
            recommendation_uid=_uid("prec"),
            dedup_key=dedup_key,
            category=opp["category"],
            outlet_id=opp["outlet_id"],
            title=opp["title"][:250],
            description=opp["problem"],
            recommended_action=opp["proposed_intervention"],
            status="pending_review",
            priority=opp["priority"],
            priority_score=opp["priority_score"],
            priority_explanation=f"Module 8.2 optimization priority score {opp['priority_score']}/100 ({opp['confidence_level']} confidence).",
            confidence_level=opp["confidence_level"],
            governance_status="advisory_review",
            drift_detected=False,
            expected_impact_json=opp.get("estimated_benefit_range"),
            impact_basis=opp.get("expected_outcome"),
            evidence_json={"observed_evidence": opp.get("observed_evidence"), "optimization_run_uid": run.run_uid},
            assumptions_json=opp.get("assumptions") or [],
            uncertainty_note=opp["uncertainty_note"],
            missing_inputs_json=[],
            supporting_forecast_type=opp.get("supporting_forecast_type"),
            supporting_forecast_id=opp.get("supporting_forecast_id"),
            is_advisory_only=True,
            expires_at=datetime.now(timezone.utc) + timedelta(days=14),
            created_by=current_user.id,
        )
        db.add(rec)
        db.flush()
        created_ids.append(rec.id)

    record_audit_event(
        db,
        entity_type="business_optimization_run",
        entity_id=run.id,
        event_name="optimization.recommendations_materialized",
        actor_type="user",
        actor_label=current_user.email,
        actor_user_id=current_user.id,
        reason=f"Materialized {len(created_ids)} new, {len(reused_ids)} existing PrescriptiveRecommendation rows.",
        metadata={"created_ids": created_ids, "reused_ids": reused_ids},
    )
    db.commit()
    return {"created_ids": created_ids, "reused_ids": reused_ids, "total": len(created_ids) + len(reused_ids)}


def run_isolated_simulation(
    db: Session,
    *,
    current_user: User,
    allowed_outlet_ids: Optional[list[int]],
    outlet_id: int,
    scenario_type: str,
    scenario_name: str,
    inputs: dict[str, Any],
) -> ScenarioSimulation:
    """
    Strictly isolated what-if scenario persisted to existing `scenario_simulations`
    (`is_simulation_only=True`). NEVER modifies production business tables!
    """
    outlets = _ensure_outlets(db, allowed_outlet_ids, requested=[outlet_id])
    if not outlets:
        raise OptimizationError("Outlet not found or inactive")

    if scenario_type == "workforce":
        hc_delta = int(inputs.get("headcount_delta", 0))
        att_target = float(inputs.get("attendance_target_pct", 90.0))
        if abs(hc_delta) > 50 or not (0.0 <= att_target <= 100.0):
            raise OptimizationError("headcount_delta must be in [-50, 50] and attendance_target_pct in [0, 100]")
        wf = forecast_workforce_for_outlet(db, outlet_id, lookback_days=30, horizon_days=14)
        base_hc = wf["active_headcount"]
        base_att = wf.get("predicted_avg_attendance_pct") or wf.get("observed_avg_attendance_pct") or 0.0
        sim_hc = max(0, base_hc + hc_delta)
        base_eff = round(base_hc * (base_att / 100.0), 2)
        sim_eff = round(sim_hc * (att_target / 100.0), 2)
        base_metrics = {"active_headcount": base_hc, "attendance_pct": base_att, "effective_staff_days": base_eff}
        sim_metrics = {
            "active_headcount": sim_hc,
            "attendance_pct": att_target,
            "effective_staff_days": sim_eff,
            "effective_staff_delta": round(sim_eff - base_eff, 2),
        }
        assumptions = {
            "linear_capacity_model": "Effective capacity = active_headcount * (attendance_pct / 100).",
            "hypothetical_inputs": {"headcount_delta": hc_delta, "attendance_target_pct": att_target},
        }
        uncertainty = "Simulation only. Does not model overtime costs, onboarding ramp, or skill mix."
        ref_type = "workforce_baseline"

    elif scenario_type == "inventory_reorder":
        stock_adj = int(inputs.get("stock_adjustment_qty", 0))
        reorder_delta_pct = float(inputs.get("reorder_threshold_delta_pct", 0.0))
        if abs(stock_adj) > 100000 or abs(reorder_delta_pct) > 200.0:
            raise OptimizationError("Simulation inputs out of safe bounds")
        rows = (
            db.query(Inventory, Product)
            .join(Product, Product.id == Inventory.product_id)
            .filter(Inventory.outlet_id == outlet_id)
            .all()
        )
        if not rows:
            raise OptimizationError("No inventory rows available for this outlet")
        base_below = sum(1 for inv, prod in rows if inv.quantity <= (prod.reorder_level or 0))
        sim_below = sum(
            1 for inv, prod in rows
            if max(0, inv.quantity + stock_adj) <= max(0, (prod.reorder_level or 0) * (1.0 + reorder_delta_pct / 100.0))
        )
        base_qty = sum(int(inv.quantity) for inv, _ in rows)
        sim_qty = sum(max(0, int(inv.quantity) + stock_adj) for inv, _ in rows)
        base_metrics = {"sku_count": len(rows), "total_units": base_qty, "skus_at_or_below_reorder": base_below}
        sim_metrics = {
            "sku_count": len(rows),
            "total_units": sim_qty,
            "skus_at_or_below_reorder": sim_below,
            "reorder_alert_delta": sim_below - base_below,
        }
        assumptions = {
            "uniform_adjustment": "Applies stock_adjustment_qty and reorder_threshold_delta_pct uniformly across outlet SKUs.",
            "hypothetical_inputs": {"stock_adjustment_qty": stock_adj, "reorder_threshold_delta_pct": reorder_delta_pct},
        }
        uncertainty = "Simulation only. Does not modify inventory, create POs, or model supplier lead times."
        ref_type = "inventory_baseline"

    elif scenario_type == "campaign_budget":
        mult = float(inputs.get("budget_multiplier", 1.0))
        if not (0.0 <= mult <= 5.0):
            raise OptimizationError("budget_multiplier must be in [0.0, 5.0]")
        mkt = predict_marketing_outlook(db, outlet_id, lookback_days=90)
        if mkt["availability"] != "available":
            raise OptimizationError(mkt["reason"])
        base_spend = mkt["total_ad_cost"]
        base_rev = mkt["total_revenue_attributed"]
        # Conservative diminishing-returns exponent 0.75 (explicitly disclosed!)
        sim_spend = round(base_spend * mult, 2)
        sim_rev = round(base_rev * (mult ** 0.75), 2) if mult > 0 else 0.0
        sim_roi = round(((sim_rev - sim_spend) / sim_spend) * 100.0, 2) if sim_spend > 0 else None
        base_metrics = {"ad_cost": base_spend, "attributed_revenue": base_rev, "blended_roi_pct": mkt["blended_roi_pct"]}
        sim_metrics = {"ad_cost": sim_spend, "projected_revenue": sim_rev, "projected_roi_pct": sim_roi, "revenue_delta": round(sim_rev - base_rev, 2)}
        assumptions = {
            "diminishing_returns_exponent": 0.75,
            "hypothetical_inputs": {"budget_multiplier": mult},
        }
        uncertainty = "Simulation only. Uses illustrative diminishing-returns scaling (alpha=0.75); not a causal lift estimate."
        ref_type = "marketing_baseline"
    else:
        raise OptimizationError("scenario_type must be one of: workforce, inventory_reorder, campaign_budget")

    sim = ScenarioSimulation(
        simulation_uid=_uid("sim"),
        scenario_type=scenario_type,
        scenario_name=scenario_name[:60],
        outlet_id=outlet_id,
        product_id=None,
        baseline_ref_type=ref_type,
        baseline_ref_id=outlet_id,
        assumptions_json=assumptions,
        changed_inputs_json=inputs,
        baseline_metrics_json=base_metrics,
        scenario_metrics_json=sim_metrics,
        points_comparison_json=[{"metric": k, "baseline": base_metrics.get(k), "scenario": sim_metrics.get(k)} for k in set(base_metrics) | set(sim_metrics)],
        uncertainty_note=uncertainty,
        is_simulation_only=True,
        created_by=current_user.id,
    )
    db.add(sim)
    db.flush()
    record_audit_event(
        db,
        entity_type="scenario_simulation",
        entity_id=sim.id,
        event_name="optimization.scenario_simulated",
        actor_type="user",
        actor_label=current_user.email,
        actor_user_id=current_user.id,
        outlet_id=outlet_id,
        reason=f"Simulated isolated '{scenario_type}' scenario '{scenario_name}' (zero production mutation).",
        metadata={"simulation_uid": sim.simulation_uid},
    )
    db.commit()
    db.refresh(sim)
    return sim


def trigger_optimization_orchestration(
    db: Session,
    run: BusinessOptimizationRun,
    current_user: User,
) -> dict[str, Any]:
    if run.orchestration_run_id is not None:
        from app.models.orchestration import OrchestrationRun
        existing = db.query(OrchestrationRun).filter(OrchestrationRun.id == run.orchestration_run_id).first()
        if existing:
            return {
                "optimization_run_uid": run.run_uid,
                "orchestration_run_id": existing.id,
                "orchestration_run_uid": existing.run_uid,
                "orchestration_status": existing.status,
                "reused": True,
            }
    coordinator = OrchestrationCoordinator()
    orch_run, created = coordinator.create_run(
        db,
        title=f"Predictive Optimization Review: {run.run_uid}",
        objective=(
            f"Evaluate Module 8.2 predictive optimization '{run.title}' ({run.run_uid}): "
            f"review {run.high_risk_count} high-risk outlet(s) and {run.opportunity_count} advisory opportunity(ies)."
        ),
        outlet_id=(run.outlet_ids_json[0] if len(run.outlet_ids_json or []) == 1 else None),
        network_region=run.region,
        trigger_type="predictive_optimization",
        priority="high" if run.high_risk_count > 0 else "medium",
        idempotency_key=f"opt_orch_{run.run_uid}",
        requested_by_user_id=current_user.id,
    )
    if created or orch_run.status == "PLANNED":
        executed = coordinator.execute_run(
            db,
            orch_run,
            allowed_outlet_ids=(run.outlet_ids_json if current_user.role.name != "admin" else None),
            actor_user_id=current_user.id,
            actor_label=current_user.email,
        )
    else:
        executed = orch_run
    run.orchestration_run_id = executed.id
    record_audit_event(
        db,
        entity_type="business_optimization_run",
        entity_id=run.id,
        event_name="optimization.orchestration_triggered",
        actor_type="user",
        actor_label=current_user.email,
        actor_user_id=current_user.id,
        reason=f"Triggered Module 7 orchestration {executed.run_uid} for optimization {run.run_uid}.",
        metadata={"orchestration_run_id": executed.id},
    )
    db.commit()
    return {
        "optimization_run_uid": run.run_uid,
        "orchestration_run_id": executed.id,
        "orchestration_run_uid": executed.run_uid,
        "orchestration_status": executed.status,
        "reused": not created,
    }


def get_governance_summary(db: Session, allowed_outlet_ids: Optional[list[int]]) -> dict[str, Any]:
    """Unified read-only view reusing Module 5 & Module 7.6 governance tables."""
    gov_q = db.query(ForecastGovernanceDecision)
    eval_q = db.query(ForecastActualEvaluation)
    drift_q = db.query(ForecastDriftEvent)
    out_q = db.query(PrescriptiveOutcome)
    if allowed_outlet_ids is not None:
        gov_q = gov_q.filter(ForecastGovernanceDecision.outlet_id.in_(allowed_outlet_ids))
        eval_q = eval_q.filter(ForecastActualEvaluation.outlet_id.in_(allowed_outlet_ids))
        drift_q = drift_q.filter(ForecastDriftEvent.outlet_id.in_(allowed_outlet_ids))
        out_q = out_q.filter(PrescriptiveOutcome.outlet_id.in_(allowed_outlet_ids))

    govs = gov_q.order_by(ForecastGovernanceDecision.decided_at.desc()).limit(25).all()
    evals = eval_q.order_by(ForecastActualEvaluation.evaluated_at.desc()).limit(25).all()
    drifts = drift_q.filter(ForecastDriftEvent.status == "active").order_by(ForecastDriftEvent.detected_at.desc()).limit(25).all()
    outcomes = out_q.order_by(PrescriptiveOutcome.created_at.desc()).limit(25).all()

    agent_evals = (
        db.query(AgentEvaluationRun).order_by(AgentEvaluationRun.created_at.desc()).limit(10).all()
        if allowed_outlet_ids is None
        else []
    )
    return {
        "governance_decisions": [
            {
                "id": g.id,
                "forecast_type": g.forecast_type,
                "model_name": g.model_name,
                "outlet_id": g.outlet_id,
                "status": g.status_after,
                "reason": g.reason,
                "created_at": g.decided_at.isoformat() if g.decided_at else None,
            }
            for g in govs
        ],
        "recent_evaluations": [
            {
                "id": e.id,
                "forecast_type": e.forecast_type,
                "model_name": e.model_name,
                "outlet_id": e.outlet_id,
                "state": e.evaluation_state,
                "mae": float(e.mae) if e.mae is not None else None,
                "rmse": float(e.rmse) if e.rmse is not None else None,
                "wape_pct": float(e.wape_pct) if e.wape_pct is not None else None,
                "bias": float(e.forecast_bias) if e.forecast_bias is not None else None,
            }
            for e in evals
        ],
        "active_drift_events": [
            {
                "id": d.id,
                "forecast_type": d.forecast_type,
                "model_name": d.model_name,
                "outlet_id": d.outlet_id,
                "severity": d.severity,
                "summary": d.explanation,
            }
            for d in drifts
        ],
        "outcome_tracking": {
            "total": len(outcomes),
            "by_status": {st: sum(1 for o in outcomes if o.outcome_status == st) for st in {o.outcome_status for o in outcomes}},
        },
        "agent_evaluation_runs": [
            {"id": a.id, "eval_run_uid": a.eval_run_uid, "status": a.status, "degradation_count": a.degradation_count}
            for a in agent_evals
        ],
    }
