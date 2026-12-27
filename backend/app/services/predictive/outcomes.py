"""
Module 5, Phase 5.6 — Recommendation Outcome Tracking & Business Impact Engine
-----------------------------------------------------------------------------
Strictly observational, non-causal, advisory decision-support:
- Measures baseline vs follow-up periods using real database records ONLY.
- Never invents profit margins, operating costs, procurement costs, campaign ROI,
  customer retention, supplier savings, labor productivity, or causal uplift.
- Never treats missing sales or missing inventory snapshots as confirmed zero.
- Never executes autonomous actions, modifies operational tables, or silently
  alters Phase 5.5 priority rules / Phase 5.4 governance thresholds.
- Always separates: accepted, completed, outcome measured, positive observed
  outcome, and proven causal impact (is_causal_claim is ALWAYS False).
"""
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.core.scoping import apply_outlet_scope
from app.models.inventory import Inventory, Product
from app.models.predictive import (
    ForecastActualEvaluation,
    InventoryRiskAssessment,
    PrescriptiveImpactAssessment,
    PrescriptiveOutcome,
    PrescriptiveOutcomeObservation,
    PrescriptiveRecommendation,
)
from app.models.user import Outlet, User
from app.services.audit_trail import record_audit_event
from app.services.predictive.data_extraction import extract_sales_history

# Configurable operational thresholds (never hardcoded across call sites)
OUTCOME_THRESHOLDS: dict[str, Any] = {
    "material_change_pct": 5.0,
    "wape_material_change_pts": 2.0,
    "min_obs_daily": 3,
    "min_obs_weekly": 2,
    "min_completeness_for_confident_pct": 75.0,
    "window_days": {
        "initial": 7,
        "intermediate": 14,
        "long_term": 30,
    },
    "high_coverage_gap_pct_pts": 25.0,
    "repeated_weak_threshold": 2,
}

MEASURABLE_STATUSES = frozenset({
    "positive_observed_outcome",
    "negative_observed_outcome",
    "no_material_change",
})

ATTRIBUTION_LIMITATION_TEXT = (
    "Observed pre/post comparison ONLY — NOT proven causal impact. "
    "External factors (seasonality, weather, holidays, promotions, pricing, or unlogged "
    "operational changes) are not controlled."
)

VALID_OUTCOME_TYPES = frozenset({
    "sales_revenue",
    "inventory_demand_and_stock",
    "forecast_error_reduction",
    "outlet_performance",
    "manual_observation",
})

VALID_WINDOWS = frozenset({"initial", "intermediate", "long_term", "custom"})
VALID_FREQUENCIES = frozenset({"daily", "weekly"})

OUTCOME_DATA_AUDIT: list[dict[str, str]] = [
    {"source": "prescriptive_recommendations", "status": "available", "note": "Lifecycle, category, outlet/product scope, expected impact JSON."},
    {"source": "recommendation_feedback", "status": "available", "note": "Qualitative ratings and user comments."},
    {"source": "sales", "status": "available", "note": "Observed net-sales revenue and quantity per outlet/product/date."},
    {"source": "products", "status": "available", "note": "SKU, category, reorder_level, unit_price, cost_price."},
    {"source": "inventory / inventory_batches", "status": "partial", "note": "Point-in-time stock snapshot only; NO historical stock_movements ledger."},
    {"source": "forecast_actual_evaluations / governance / drift", "status": "available", "note": "Realized WAPE, bias, and operational drift records."},
    {"source": "inventory_risk_assessments", "status": "available", "note": "Historical snapshot risk assessments and days of cover."},
    {"source": "scenario_simulations", "status": "available", "note": "Baseline-vs-scenario assumptions (simulation-only)."},
    {"source": "profit_margin / operating_cost / procurement_cost", "status": "unavailable", "note": "Not present in schema; never invented."},
    {"source": "customer_retention / campaign_roi / supplier_savings / labor_productivity", "status": "unavailable", "note": "Not present in schema; never invented."},
    {"source": "causal_revenue_uplift", "status": "unavailable", "note": "No experimental/control-group causal methodology implemented."},
]


def _default_outcome_type_for_rec(rec: PrescriptiveRecommendation) -> str:
    if rec.category == "inventory":
        return "inventory_demand_and_stock"
    if rec.category == "operational" and rec.supporting_forecast_type == "sales":
        return "forecast_error_reduction"
    if rec.category == "sales":
        return "sales_revenue"
    return "outlet_performance"


def _metric_spec_for_type(outcome_type: str) -> tuple[str, str, str]:
    """Returns (metric_name, metric_unit, direction_hint)."""
    if outcome_type in ("sales_revenue", "outlet_performance"):
        return "total_net_sales", "currency", "higher_is_better"
    if outcome_type == "inventory_demand_and_stock":
        return "observed_sales_units", "units", "higher_is_better"
    if outcome_type == "forecast_error_reduction":
        return "wape_pct", "wape_pct", "lower_is_better"
    return "manual_metric", "custom", "higher_is_better"


def _expected_periods(start_d: date, end_d: date, frequency: str) -> list[tuple[date, date]]:
    periods: list[tuple[date, date]] = []
    if frequency == "weekly":
        cur = start_d - timedelta(days=start_d.weekday())
        while cur <= end_d:
            periods.append((cur, cur + timedelta(days=6)))
            cur += timedelta(days=7)
    else:
        cur = start_d
        while cur <= end_d:
            periods.append((cur, cur))
            cur += timedelta(days=1)
    return periods


def validate_measurement_windows(
    *,
    baseline_start: date,
    baseline_end: date,
    followup_start: date,
    followup_end: date,
    frequency: str,
) -> None:
    if frequency not in VALID_FREQUENCIES:
        raise ValueError(f"Unsupported frequency '{frequency}'. Expected daily or weekly.")
    if baseline_end < baseline_start:
        raise ValueError("baseline_end must be on or after baseline_start.")
    if followup_end < followup_start:
        raise ValueError("followup_end must be on or after followup_start.")
    if followup_start <= baseline_end:
        raise ValueError("Follow-up window must start strictly after baseline_end (overlapping windows are not allowed).")
    b_days = (baseline_end - baseline_start).days + 1
    f_days = (followup_end - followup_start).days + 1
    if b_days > 366 or f_days > 366:
        raise ValueError("Measurement windows may not exceed 366 days.")
    if frequency == "weekly" and (b_days < 7 or f_days < 7):
        raise ValueError("Weekly frequency requires at least a 7-day baseline and follow-up window.")


def _derive_default_windows(
    rec: PrescriptiveRecommendation,
    window_label: str,
    frequency: str,
) -> tuple[date, date, date, date]:
    span = OUTCOME_THRESHOLDS["window_days"].get(window_label, 7)
    if frequency == "weekly" and span < 14:
        span = 14
    anchor = (rec.reviewed_at or rec.created_at or datetime.now(timezone.utc)).date()
    baseline_end = anchor - timedelta(days=1)
    baseline_start = baseline_end - timedelta(days=span - 1)
    followup_start = anchor
    followup_end = followup_start + timedelta(days=span - 1)
    return baseline_start, baseline_end, followup_start, followup_end


def _load_sales_period_map(
    db: Session,
    *,
    date_start: date,
    date_end: date,
    frequency: str,
    outlet_id: Optional[int],
    product_id: Optional[int],
    allowed_outlet_ids: Optional[list[int]],
    use_units: bool,
) -> dict[date, tuple[float, int]]:
    """
    Reuses Phase 5.1 `extract_sales_history` net-sales semantics.
    Returns {period_start_date: (sum_value, row_count)}.
    Missing periods are intentionally NOT zero-filled.
    """
    bundle = extract_sales_history(
        db,
        date_start=date_start,
        date_end=date_end,
        granularity=frequency,
        allowed_outlet_ids=allowed_outlet_ids,
        outlet_id=outlet_id,
        product_id=product_id,
    )
    out: dict[date, tuple[float, int]] = {}
    for r in bundle.deduped_records:
        q, p, tot, d = r["quantity"], r["unit_price"], r["total_amount"], r["sale_date_utc"]
        if q is None or p is None or tot is None or q <= 0 or p < 0 or tot < 0 or d is None:
            continue
        p_key = d - timedelta(days=d.weekday()) if frequency == "weekly" else d
        val = float(q) if use_units else float(tot)
        prev_v, prev_c = out.get(p_key, (0.0, 0))
        out[p_key] = (prev_v + val, prev_c + 1)
    return {k: (round(v, 4), c) for k, (v, c) in out.items()}


def compare_expected_vs_observed(
    expected_impact: Optional[dict[str, Any]],
    *,
    metric_unit: str,
    absolute_change: Optional[float],
    pct_change: Optional[float],
) -> dict[str, Any]:
    """
    Strictly prevents comparing incompatible units (e.g. % vs currency).
    Reports 'unavailable' when Phase 5.5 did not supply a numeric expected impact.
    """
    if not expected_impact or not isinstance(expected_impact, dict):
        return {
            "status": "unavailable",
            "compatible": False,
            "expected_value": None,
            "expected_unit": None,
            "observed_value": absolute_change,
            "observed_unit": metric_unit,
            "difference": None,
            "explanation": "Phase 5.5 recommendation did not provide a structured numeric expected impact.",
        }

    exp_val = expected_impact.get("expected_value")
    exp_unit = expected_impact.get("expected_unit")
    if exp_val is None or not isinstance(exp_val, (int, float)) or not exp_unit:
        return {
            "status": "unavailable",
            "compatible": False,
            "expected_value": None,
            "expected_unit": None,
            "observed_value": absolute_change,
            "observed_unit": metric_unit,
            "difference": None,
            "explanation": "Expected impact is qualitative only (no numeric target with explicit unit to compare).",
        }

    exp_f = float(exp_val)
    if exp_unit == "pct":
        if pct_change is None:
            return {
                "status": "insufficient_observed_data",
                "compatible": True,
                "expected_value": exp_f,
                "expected_unit": exp_unit,
                "observed_value": None,
                "observed_unit": "pct",
                "difference": None,
                "explanation": "Percentage change is unavailable (missing follow-up data or zero baseline).",
            }
        diff = round(pct_change - exp_f, 4)
        return {
            "status": "compared",
            "compatible": True,
            "expected_value": exp_f,
            "expected_unit": "pct",
            "observed_value": round(pct_change, 4),
            "observed_unit": "pct",
            "difference": diff,
            "met_or_exceeded": diff >= 0.0,
            "explanation": f"Expected {exp_f:+.2f}% vs observed {pct_change:+.2f}% (difference {diff:+.2f} pct pts).",
        }

    if exp_unit != metric_unit:
        return {
            "status": "incompatible_units",
            "compatible": False,
            "expected_value": exp_f,
            "expected_unit": exp_unit,
            "observed_value": absolute_change,
            "observed_unit": metric_unit,
            "difference": None,
            "explanation": (
                f"Cannot compare expected unit '{exp_unit}' against observed unit '{metric_unit}' "
                "without an explicit validated conversion."
            ),
        }

    if absolute_change is None:
        return {
            "status": "insufficient_observed_data",
            "compatible": True,
            "expected_value": exp_f,
            "expected_unit": exp_unit,
            "observed_value": None,
            "observed_unit": metric_unit,
            "difference": None,
            "explanation": "Follow-up metric is not yet available for comparison.",
        }

    diff = round(absolute_change - exp_f, 4)
    return {
        "status": "compared",
        "compatible": True,
        "expected_value": exp_f,
        "expected_unit": exp_unit,
        "observed_value": round(absolute_change, 4),
        "observed_unit": metric_unit,
        "difference": diff,
        "met_or_exceeded": diff >= 0.0 if metric_unit != "wape_pct" else diff <= 0.0,
        "explanation": f"Expected {exp_f:+.2f} {exp_unit} vs observed {absolute_change:+.2f} {metric_unit} (difference {diff:+.2f}).",
    }


def _classify_outcome(
    *,
    followup_started: bool,
    followup_complete: bool,
    baseline_val: Optional[float],
    followup_val: Optional[float],
    baseline_obs: int,
    followup_obs: int,
    min_obs: int,
    metric_unit: str,
    direction: str,
    completeness_pct: float,
) -> tuple[str, str, Optional[float], Optional[float], str]:
    """
    Returns (outcome_status, confidence_level, abs_change, pct_change, explanation).
    """
    if not followup_started:
        return (
            "awaiting_follow_up",
            "none",
            None,
            None,
            "Follow-up observation window has not started yet.",
        )

    if not followup_complete:
        return (
            "measuring",
            "low" if followup_obs > 0 else "none",
            None,
            None,
            f"Follow-up window is still open ({followup_obs} completed period observation(s) recorded so far).",
        )

    if baseline_obs == 0 or followup_obs == 0 or baseline_val is None or followup_val is None:
        return (
            "insufficient_data",
            "none",
            None,
            None,
            f"Missing comparable observations (baseline_obs={baseline_obs}, followup_obs={followup_obs}); missing data is NOT treated as zero.",
        )

    if baseline_obs < min_obs or followup_obs < min_obs:
        abs_c = round(followup_val - baseline_val, 4)
        pct_c = round((abs_c / abs(baseline_val)) * 100.0, 4) if baseline_val != 0 else None
        return (
            "inconclusive",
            "low",
            abs_c,
            pct_c,
            f"Too few observations for a reliable classification (baseline_obs={baseline_obs}, followup_obs={followup_obs}, required>={min_obs} each).",
        )

    abs_c = round(followup_val - baseline_val, 4)
    if metric_unit == "wape_pct":
        # Lower WAPE is better; compare percentage points directly
        pct_c = None
        delta_eval = -abs_c  # positive means error decreased
        thr = float(OUTCOME_THRESHOLDS["wape_material_change_pts"])
        if abs(delta_eval) < thr:
            status = "no_material_change"
        elif delta_eval > 0:
            status = "positive_observed_outcome"
        else:
            status = "negative_observed_outcome"
        conf = "high" if completeness_pct >= OUTCOME_THRESHOLDS["min_completeness_for_confident_pct"] else "medium"
        return (
            status,
            conf,
            abs_c,
            pct_c,
            f"WAPE moved from {baseline_val:.2f}% to {followup_val:.2f}% ({abs_c:+.2f} pct pts; threshold ±{thr:.1f} pts).",
        )

    if baseline_val == 0:
        return (
            "inconclusive",
            "low",
            abs_c,
            None,
            f"Baseline metric is 0 ({followup_val:.2f} observed in follow-up); percentage change is mathematically undefined.",
        )

    pct_c = round((abs_c / abs(baseline_val)) * 100.0, 4)
    signed_pct = pct_c if direction == "higher_is_better" else -pct_c
    thr_pct = float(OUTCOME_THRESHOLDS["material_change_pct"])
    if abs(signed_pct) < thr_pct:
        status = "no_material_change"
    elif signed_pct > 0:
        status = "positive_observed_outcome"
    else:
        status = "negative_observed_outcome"

    conf = (
        "high" if completeness_pct >= OUTCOME_THRESHOLDS["min_completeness_for_confident_pct"]
        else ("medium" if completeness_pct >= 50.0 else "low")
    )
    return (
        status,
        conf,
        abs_c,
        pct_c,
        f"Observed {baseline_val:.2f} -> {followup_val:.2f} ({abs_c:+.2f}, {pct_c:+.2f}%; material threshold ±{thr_pct:.1f}%).",
    )


def _upsert_observation(
    db: Session,
    *,
    outcome: PrescriptiveOutcome,
    observation_source: str,
    period_start: date,
    period_end: date,
    metric_name: str,
    metric_value: Optional[float],
    metric_unit: str,
    is_complete_period: bool,
    possible_censored_demand: bool,
    source_ref_type: Optional[str],
    source_ref_id: Optional[int],
    note: Optional[str],
    recorded_by: Optional[int],
) -> tuple[PrescriptiveOutcomeObservation, bool]:
    existing = db.query(PrescriptiveOutcomeObservation).filter(
        PrescriptiveOutcomeObservation.outcome_id == outcome.id,
        PrescriptiveOutcomeObservation.period_start == period_start,
        PrescriptiveOutcomeObservation.observation_source == observation_source,
        PrescriptiveOutcomeObservation.metric_name == metric_name,
    ).first()
    if existing:
        existing.metric_value = metric_value
        existing.is_complete_period = is_complete_period
        existing.possible_censored_demand = possible_censored_demand
        if note:
            existing.note = note
        return existing, False

    obs = PrescriptiveOutcomeObservation(
        outcome_id=outcome.id,
        outlet_id=outcome.outlet_id,
        observation_source=observation_source,
        period_start=period_start,
        period_end=period_end,
        metric_name=metric_name,
        metric_value=metric_value,
        metric_unit=metric_unit,
        is_complete_period=is_complete_period,
        possible_censored_demand=possible_censored_demand,
        source_ref_type=source_ref_type,
        source_ref_id=source_ref_id,
        note=note,
        recorded_by=recorded_by,
    )
    db.add(obs)
    db.flush()
    return obs, True


def evaluate_outcome(
    db: Session,
    outcome: PrescriptiveOutcome,
    *,
    allowed_outlet_ids: Optional[list[int]] = None,
    as_of_date: Optional[date] = None,
    evaluated_by: Optional[int] = None,
) -> PrescriptiveOutcome:
    """
    Re-computes an outcome from actual DB records without mutating operational tables.
    Excludes incomplete periods (period_end >= today) and never zero-fills missing data.
    """
    rec = db.query(PrescriptiveRecommendation).filter(PrescriptiveRecommendation.id == outcome.recommendation_id).first()
    if not rec:
        outcome.outcome_status = "measurement_error"
        outcome.missing_data_note = "Linked prescriptive recommendation no longer exists."
        outcome.last_evaluated_at = datetime.now(timezone.utc)
        db.commit()
        return outcome

    today = as_of_date or datetime.now(timezone.utc).date()
    followup_started = outcome.followup_start < today
    followup_complete = outcome.followup_end < today
    min_obs = OUTCOME_THRESHOLDS["min_obs_weekly"] if outcome.frequency == "weekly" else OUTCOME_THRESHOLDS["min_obs_daily"]
    _, _, direction = _metric_spec_for_type(outcome.outcome_type)
    b_periods = _expected_periods(outcome.baseline_start, outcome.baseline_end, outcome.frequency)
    f_periods = _expected_periods(outcome.followup_start, outcome.followup_end, outcome.frequency)
    total_expected = max(1, len(b_periods) + len(f_periods))

    baseline_vals: list[float] = []
    followup_vals: list[float] = []
    source_refs: dict[str, Any] = {"outcome_type": outcome.outcome_type}
    missing_notes: list[str] = []
    censored = outcome.outcome_type == "inventory_demand_and_stock"

    try:
        if outcome.outcome_type in ("sales_revenue", "outlet_performance", "inventory_demand_and_stock"):
            use_units = outcome.outcome_type == "inventory_demand_and_stock"
            b_map = _load_sales_period_map(
                db,
                date_start=outcome.baseline_start,
                date_end=outcome.baseline_end,
                frequency=outcome.frequency,
                outlet_id=outcome.outlet_id,
                product_id=outcome.product_id if use_units or outcome.product_id else None,
                allowed_outlet_ids=allowed_outlet_ids,
                use_units=use_units,
            )
            f_map = _load_sales_period_map(
                db,
                date_start=outcome.followup_start,
                date_end=min(outcome.followup_end, today - timedelta(days=1)),
                frequency=outcome.frequency,
                outlet_id=outcome.outlet_id,
                product_id=outcome.product_id if use_units or outcome.product_id else None,
                allowed_outlet_ids=allowed_outlet_ids,
                use_units=use_units,
            ) if followup_started else {}

            for ps, pe in b_periods:
                if ps in b_map and pe < today:
                    val, _ = b_map[ps]
                    baseline_vals.append(val)
                    _upsert_observation(
                        db,
                        outcome=outcome,
                        observation_source="automated_sales",
                        period_start=ps,
                        period_end=pe,
                        metric_name=outcome.metric_name,
                        metric_value=val,
                        metric_unit=outcome.metric_unit,
                        is_complete_period=True,
                        possible_censored_demand=censored,
                        source_ref_type="sales",
                        source_ref_id=None,
                        note="baseline_period",
                        recorded_by=evaluated_by,
                    )
            for ps, pe in f_periods:
                if pe < today and ps in f_map:
                    val, _ = f_map[ps]
                    followup_vals.append(val)
                    _upsert_observation(
                        db,
                        outcome=outcome,
                        observation_source="automated_sales",
                        period_start=ps,
                        period_end=pe,
                        metric_name=outcome.metric_name,
                        metric_value=val,
                        metric_unit=outcome.metric_unit,
                        is_complete_period=True,
                        possible_censored_demand=censored,
                        source_ref_type="sales",
                        source_ref_id=None,
                        note="followup_period",
                        recorded_by=evaluated_by,
                    )

            if use_units:
                # Attach real point-in-time inventory risk snapshot info if available (never fabricate history)
                rk_q = apply_outlet_scope(db.query(InventoryRiskAssessment), InventoryRiskAssessment, allowed_outlet_ids)
                if outcome.outlet_id is not None:
                    rk_q = rk_q.filter(InventoryRiskAssessment.outlet_id == outcome.outlet_id)
                if outcome.product_id is not None:
                    rk_q = rk_q.filter(InventoryRiskAssessment.product_id == outcome.product_id)
                risks = rk_q.order_by(InventoryRiskAssessment.created_at.asc()).limit(50).all()
                inv_row = None
                if outcome.outlet_id is not None and outcome.product_id is not None:
                    inv_row = db.query(Inventory).filter(
                        Inventory.outlet_id == outcome.outlet_id,
                        Inventory.product_id == outcome.product_id,
                    ).first()
                source_refs["inventory_risk_snapshots"] = len(risks)
                source_refs["current_inventory_snapshot_qty"] = inv_row.quantity if inv_row else None
                if inv_row is None:
                    missing_notes.append("No inventory snapshot record exists for this outlet/product (NOT assumed zero).")
                if len(risks) < 2:
                    missing_notes.append("Fewer than 2 comparable inventory risk snapshots exist; stock-risk delta unavailable.")
                missing_notes.append("Possible censored demand: no historical stock_movements ledger exists.")

        elif outcome.outcome_type == "forecast_error_reduction":
            ev_q = apply_outlet_scope(db.query(ForecastActualEvaluation), ForecastActualEvaluation, allowed_outlet_ids)
            ev_q = ev_q.filter(
                ForecastActualEvaluation.forecast_type == "sales",
                ForecastActualEvaluation.wape_pct.isnot(None),
            )
            if outcome.outlet_id is not None:
                ev_q = ev_q.filter(ForecastActualEvaluation.outlet_id == outcome.outlet_id)
            evals = ev_q.order_by(ForecastActualEvaluation.evaluated_at.asc()).all()
            b_eval_ids: list[int] = []
            f_eval_ids: list[int] = []
            for ev in evals:
                ev_d = ev.evaluated_at.date() if ev.evaluated_at else None
                if ev_d is None:
                    continue
                if outcome.baseline_start <= ev_d <= outcome.baseline_end:
                    baseline_vals.append(float(ev.wape_pct))
                    b_eval_ids.append(ev.id)
                    _upsert_observation(
                        db,
                        outcome=outcome,
                        observation_source="automated_forecast_eval",
                        period_start=ev_d,
                        period_end=ev_d,
                        metric_name="wape_pct",
                        metric_value=float(ev.wape_pct),
                        metric_unit="wape_pct",
                        is_complete_period=True,
                        possible_censored_demand=False,
                        source_ref_type="forecast_actual_evaluation",
                        source_ref_id=ev.id,
                        note="baseline_eval",
                        recorded_by=evaluated_by,
                    )
                elif outcome.followup_start <= ev_d <= outcome.followup_end and ev_d < today:
                    followup_vals.append(float(ev.wape_pct))
                    f_eval_ids.append(ev.id)
                    _upsert_observation(
                        db,
                        outcome=outcome,
                        observation_source="automated_forecast_eval",
                        period_start=ev_d,
                        period_end=ev_d,
                        metric_name="wape_pct",
                        metric_value=float(ev.wape_pct),
                        metric_unit="wape_pct",
                        is_complete_period=True,
                        possible_censored_demand=False,
                        source_ref_type="forecast_actual_evaluation",
                        source_ref_id=ev.id,
                        note="followup_eval",
                        recorded_by=evaluated_by,
                    )
            source_refs["baseline_evaluation_ids"] = b_eval_ids
            source_refs["followup_evaluation_ids"] = f_eval_ids
            min_obs = 1  # each evaluation already aggregates multiple actualized periods

        elif outcome.outcome_type == "manual_observation":
            obs_rows = db.query(PrescriptiveOutcomeObservation).filter(
                PrescriptiveOutcomeObservation.outcome_id == outcome.id,
                PrescriptiveOutcomeObservation.observation_source == "manual",
                PrescriptiveOutcomeObservation.metric_value.isnot(None),
            ).all()
            for o in obs_rows:
                if outcome.baseline_start <= o.period_start <= outcome.baseline_end:
                    baseline_vals.append(float(o.metric_value))
                elif outcome.followup_start <= o.period_start <= outcome.followup_end:
                    followup_vals.append(float(o.metric_value))
            source_refs["manual_observation_count"] = len(obs_rows)
            min_obs = 1

        b_obs = len(baseline_vals)
        f_obs = len(followup_vals)
        b_mean = round(sum(baseline_vals) / b_obs, 4) if b_obs > 0 else None
        f_mean = round(sum(followup_vals) / f_obs, 4) if f_obs > 0 else None
        if outcome.outcome_type in ("forecast_error_reduction", "manual_observation"):
            completeness = round(min(100.0, ((1.0 if b_obs > 0 else 0.0) + (1.0 if f_obs > 0 else 0.0)) * 50.0), 2)
        else:
            completeness = round(min(100.0, ((b_obs + f_obs) / total_expected) * 100.0), 2)

        status_val, conf, abs_c, pct_c, expl = _classify_outcome(
            followup_started=followup_started,
            followup_complete=followup_complete,
            baseline_val=b_mean,
            followup_val=f_mean,
            baseline_obs=b_obs,
            followup_obs=f_obs,
            min_obs=min_obs,
            metric_unit=outcome.metric_unit,
            direction=direction,
            completeness_pct=completeness,
        )

        outcome.baseline_metric = b_mean
        outcome.followup_metric = f_mean
        outcome.baseline_obs_count = b_obs
        outcome.followup_obs_count = f_obs
        outcome.absolute_change = abs_c
        outcome.pct_change = pct_c
        outcome.data_completeness_pct = completeness
        outcome.outcome_status = status_val
        outcome.confidence_level = conf
        outcome.is_causal_claim = False
        outcome.observed_impact_json = {
            "metric_name": outcome.metric_name,
            "metric_unit": outcome.metric_unit,
            "aggregation": "mean_per_completed_period",
            "baseline_mean": b_mean,
            "followup_mean": f_mean,
            "absolute_change": abs_c,
            "pct_change": pct_c,
            "explanation": expl,
            "is_causal_claim": False,
        }
        outcome.impact_comparison_json = compare_expected_vs_observed(
            rec.expected_impact_json,
            metric_unit=outcome.metric_unit,
            absolute_change=abs_c,
            pct_change=pct_c,
        )
        if b_obs < len(b_periods) or (followup_complete and f_obs < len(f_periods)):
            missing_notes.append(
                f"Observed {b_obs}/{len(b_periods)} baseline and {f_obs}/{len(f_periods)} follow-up completed {outcome.frequency} period(s)."
            )
        outcome.missing_data_note = " ".join(missing_notes) if missing_notes else None
        outcome.attribution_limitation = ATTRIBUTION_LIMITATION_TEXT
        outcome.calculation_basis = (
            f"Mean {outcome.metric_name} ({outcome.metric_unit}) across completed {outcome.frequency} periods: "
            f"baseline [{outcome.baseline_start}..{outcome.baseline_end}] vs follow-up [{outcome.followup_start}..{outcome.followup_end}]. "
            f"Missing periods excluded (never treated as zero)."
        )
        outcome.source_record_refs_json = source_refs
        outcome.last_evaluated_at = datetime.now(timezone.utc)

        record_audit_event(
            db,
            entity_type="prescriptive_outcome",
            entity_id=outcome.id,
            event_name="prescriptive_outcome.evaluated",
            actor_type="user" if evaluated_by else "system",
            actor_label=f"user:{evaluated_by}" if evaluated_by else "outcome_engine",
            outlet_id=outcome.outlet_id,
            from_state=None,
            to_state=outcome.outcome_status,
            metadata={
                "recommendation_id": outcome.recommendation_id,
                "window_label": outcome.window_label,
                "baseline_obs": b_obs,
                "followup_obs": f_obs,
                "is_causal_claim": False,
            },
        )
        db.commit()
        db.refresh(outcome)
        return outcome
    except Exception:
        db.rollback()
        outcome.outcome_status = "measurement_error"
        outcome.missing_data_note = "Outcome measurement failed due to an unexpected internal error."
        outcome.last_evaluated_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(outcome)
        return outcome


def start_outcome_measurement(
    db: Session,
    *,
    rec: PrescriptiveRecommendation,
    outcome_type: Optional[str] = None,
    window_label: str = "initial",
    frequency: str = "daily",
    baseline_start: Optional[date] = None,
    baseline_end: Optional[date] = None,
    followup_start: Optional[date] = None,
    followup_end: Optional[date] = None,
    metric_name: Optional[str] = None,
    metric_unit: Optional[str] = None,
    allowed_outlet_ids: Optional[list[int]] = None,
    created_by: Optional[int] = None,
    as_of_date: Optional[date] = None,
) -> tuple[PrescriptiveOutcome, bool]:
    if window_label not in VALID_WINDOWS:
        raise ValueError(f"Invalid window_label '{window_label}'.")
    o_type = outcome_type or _default_outcome_type_for_rec(rec)
    if o_type not in VALID_OUTCOME_TYPES:
        raise ValueError(f"Invalid outcome_type '{o_type}'.")

    # Prevent duplicates for (recommendation_id, window_label)
    existing = db.query(PrescriptiveOutcome).filter(
        PrescriptiveOutcome.recommendation_id == rec.id,
        PrescriptiveOutcome.window_label == window_label,
    ).first()
    if existing:
        return existing, False

    if None in (baseline_start, baseline_end, followup_start, followup_end):
        b_s, b_e, f_s, f_e = _derive_default_windows(rec, window_label, frequency)
        baseline_start = baseline_start or b_s
        baseline_end = baseline_end or b_e
        followup_start = followup_start or f_s
        followup_end = followup_end or f_e

    validate_measurement_windows(
        baseline_start=baseline_start,
        baseline_end=baseline_end,
        followup_start=followup_start,
        followup_end=followup_end,
        frequency=frequency,
    )

    def_name, def_unit, _ = _metric_spec_for_type(o_type)
    region_val = "network"
    if rec.outlet_id is not None:
        outlet = db.query(Outlet).filter(Outlet.id == rec.outlet_id).first()
        region_val = outlet.region if outlet else None

    outcome = PrescriptiveOutcome(
        outcome_uid=uuid.uuid4().hex,
        recommendation_id=rec.id,
        network_region=region_val,
        outlet_id=rec.outlet_id,
        product_id=rec.product_id,
        outcome_type=o_type,
        window_label=window_label,
        frequency=frequency,
        baseline_start=baseline_start,
        baseline_end=baseline_end,
        followup_start=followup_start,
        followup_end=followup_end,
        metric_name=metric_name or def_name,
        metric_unit=metric_unit or def_unit,
        expected_impact_json=rec.expected_impact_json,
        outcome_status="awaiting_follow_up",
        attribution_limitation=ATTRIBUTION_LIMITATION_TEXT,
        calculation_basis=f"Initialized {o_type} ({frequency}) measurement for window '{window_label}'.",
        is_causal_claim=False,
        created_by=created_by,
    )
    db.add(outcome)
    db.flush()
    record_audit_event(
        db,
        entity_type="prescriptive_outcome",
        entity_id=outcome.id,
        event_name="prescriptive_outcome.created",
        actor_type="user" if created_by else "system",
        actor_label=f"user:{created_by}" if created_by else "outcome_engine",
        outlet_id=outcome.outlet_id,
        from_state=None,
        to_state="awaiting_follow_up",
        metadata={"recommendation_id": rec.id, "window_label": window_label, "outcome_type": o_type},
    )
    db.commit()
    db.refresh(outcome)

    evaluate_outcome(db, outcome, allowed_outlet_ids=allowed_outlet_ids, as_of_date=as_of_date, evaluated_by=created_by)
    return outcome, True


def record_manual_observation(
    db: Session,
    *,
    outcome: PrescriptiveOutcome,
    period_start: date,
    period_end: date,
    metric_name: str,
    metric_value: float,
    metric_unit: str,
    note: Optional[str],
    user: User,
    allowed_outlet_ids: Optional[list[int]] = None,
    as_of_date: Optional[date] = None,
) -> tuple[PrescriptiveOutcomeObservation, bool]:
    if period_end < period_start:
        raise ValueError("period_end must be on or after period_start.")
    existing = db.query(PrescriptiveOutcomeObservation).filter(
        PrescriptiveOutcomeObservation.outcome_id == outcome.id,
        PrescriptiveOutcomeObservation.period_start == period_start,
        PrescriptiveOutcomeObservation.observation_source == "manual",
        PrescriptiveOutcomeObservation.metric_name == metric_name,
    ).first()
    if existing:
        return existing, False

    obs, created = _upsert_observation(
        db,
        outcome=outcome,
        observation_source="manual",
        period_start=period_start,
        period_end=period_end,
        metric_name=metric_name,
        metric_value=metric_value,
        metric_unit=metric_unit,
        is_complete_period=True,
        possible_censored_demand=False,
        source_ref_type="manual_entry",
        source_ref_id=user.id,
        note=(note or "").strip()[:500] or None,
        recorded_by=user.id,
    )
    record_audit_event(
        db,
        entity_type="prescriptive_outcome",
        entity_id=outcome.id,
        event_name="prescriptive_outcome.manual_observation_recorded",
        actor_type="user",
        actor_label=f"user:{user.id}",
        outlet_id=outcome.outlet_id,
        metadata={"period_start": period_start.isoformat(), "metric_name": metric_name, "metric_value": metric_value},
    )
    db.commit()
    db.refresh(obs)

    if outcome.outcome_type == "manual_observation":
        evaluate_outcome(db, outcome, allowed_outlet_ids=allowed_outlet_ids, as_of_date=as_of_date, evaluated_by=user.id)
    return obs, created


def assess_sustained_impact(
    db: Session,
    *,
    rec: PrescriptiveRecommendation,
    evaluated_by: Optional[int] = None,
) -> PrescriptiveImpactAssessment:
    """
    Evaluates persistence vs reversal across ordered follow-up windows
    (`initial` -> `intermediate` -> `long_term`).
    Never claims long-term success unless intermediate/long_term windows are actually measured.
    """
    order = {"initial": 0, "intermediate": 1, "long_term": 2, "custom": 3}
    outcomes = db.query(PrescriptiveOutcome).filter(
        PrescriptiveOutcome.recommendation_id == rec.id,
    ).all()
    outcomes.sort(key=lambda o: (order.get(o.window_label, 9), o.followup_start, o.id))

    measured = [o for o in outcomes if o.outcome_status in MEASURABLE_STATUSES]
    windows_summary = [
        {
            "outcome_id": o.id,
            "window_label": o.window_label,
            "followup_start": o.followup_start.isoformat(),
            "followup_end": o.followup_end.isoformat(),
            "outcome_status": o.outcome_status,
            "pct_change": float(o.pct_change) if o.pct_change is not None else None,
            "absolute_change": float(o.absolute_change) if o.absolute_change is not None else None,
            "data_completeness_pct": float(o.data_completeness_pct),
        }
        for o in outcomes
    ]

    reversal = False
    missing_hist = None
    if len(measured) < 2:
        sustained = "insufficient_history"
        missing_hist = (
            f"Only {len(measured)} measurable follow-up window(s) available; at least 2 elapsed non-overlapping "
            "windows are required before evaluating sustained impact."
        )
        note = "Cannot claim sustained improvement yet — awaiting additional completed follow-up windows."
    else:
        statuses = [o.outcome_status for o in measured]
        if statuses[0] == "positive_observed_outcome" and any(s in ("negative_observed_outcome", "no_material_change") for s in statuses[1:]):
            sustained = "reversed_improvement"
            reversal = True
            note = "Initial positive observed outcome was NOT sustained in subsequent follow-up window(s)."
        elif all(s == "positive_observed_outcome" for s in statuses):
            has_long = any(o.window_label == "long_term" for o in measured)
            sustained = "sustained_improvement"
            note = (
                "Positive observed outcome persisted across measured windows"
                + (" including long_term." if has_long else " (long_term window not yet elapsed).")
            )
            if not has_long:
                missing_hist = "Long-term follow-up window has not elapsed yet."
        elif all(s == "negative_observed_outcome" for s in statuses):
            sustained = "persistent_decline"
            note = "Negative observed outcome persisted across multiple follow-up windows — advisory review recommended."
        else:
            sustained = "mixed_or_flat"
            note = "Observed outcomes varied or showed no material change across follow-up windows."

    repeated_weak = sum(1 for o in measured if o.outcome_status == "negative_observed_outcome") >= OUTCOME_THRESHOLDS["repeated_weak_threshold"]

    existing = db.query(PrescriptiveImpactAssessment).filter(
        PrescriptiveImpactAssessment.recommendation_id == rec.id,
    ).first()
    if existing:
        existing.windows_evaluated = len(measured)
        existing.windows_json = windows_summary
        existing.sustained_status = sustained
        existing.reversal_detected = reversal
        existing.repeated_weak_pattern = repeated_weak
        existing.advisory_feedback_note = note
        existing.missing_history_note = missing_hist
        existing.evaluated_by = evaluated_by
        existing.evaluated_at = datetime.now(timezone.utc)
        assessment = existing
    else:
        assessment = PrescriptiveImpactAssessment(
            assessment_uid=uuid.uuid4().hex,
            recommendation_id=rec.id,
            outlet_id=rec.outlet_id,
            windows_evaluated=len(measured),
            windows_json=windows_summary,
            sustained_status=sustained,
            reversal_detected=reversal,
            repeated_weak_pattern=repeated_weak,
            advisory_feedback_note=note,
            missing_history_note=missing_hist,
            evaluated_by=evaluated_by,
        )
        db.add(assessment)

    db.flush()
    record_audit_event(
        db,
        entity_type="prescriptive_impact_assessment",
        entity_id=assessment.id,
        event_name="prescriptive_impact.assessed",
        actor_type="user" if evaluated_by else "system",
        actor_label=f"user:{evaluated_by}" if evaluated_by else "outcome_engine",
        outlet_id=rec.outlet_id,
        to_state=sustained,
        metadata={"recommendation_id": rec.id, "windows_evaluated": len(measured), "reversal_detected": reversal},
    )
    db.commit()
    db.refresh(assessment)
    return assessment


def compute_effectiveness_analytics(
    db: Session,
    *,
    allowed_outlet_ids: Optional[list[int]] = None,
    outlet_id: Optional[int] = None,
) -> dict[str, Any]:
    """
    Computes recommendation effectiveness breakdowns with explicit denominators.
    CRITICAL: Unmeasured recommendations are NEVER treated as failures and are
    excluded from positive_rate_of_measurable_pct denominators.
    """
    rec_q = apply_outlet_scope(db.query(PrescriptiveRecommendation), PrescriptiveRecommendation, allowed_outlet_ids)
    out_q = apply_outlet_scope(db.query(PrescriptiveOutcome), PrescriptiveOutcome, allowed_outlet_ids)
    if outlet_id is not None:
        rec_q = rec_q.filter(PrescriptiveRecommendation.outlet_id == outlet_id)
        out_q = out_q.filter(PrescriptiveOutcome.outlet_id == outlet_id)

    recs = rec_q.all()
    outcomes = out_q.all()
    rec_map = {r.id: r for r in recs}

    prod_ids = {r.product_id for r in recs if r.product_id is not None}
    prod_cats = {}
    if prod_ids:
        for p in db.query(Product).filter(Product.id.in_(prod_ids)).all():
            prod_cats[p.id] = p.category

    def _summarize_bucket(b_recs: list[PrescriptiveRecommendation], b_outs: list[PrescriptiveOutcome]) -> dict[str, Any]:
        generated = len(b_recs)
        accepted = sum(1 for r in b_recs if r.status in ("accepted", "in_progress", "completed"))
        completed = sum(1 for r in b_recs if r.status == "completed")
        measurable = [o for o in b_outs if o.outcome_status in MEASURABLE_STATUSES]
        pos = sum(1 for o in measurable if o.outcome_status == "positive_observed_outcome")
        neg = sum(1 for o in measurable if o.outcome_status == "negative_observed_outcome")
        flat = sum(1 for o in measurable if o.outcome_status == "no_material_change")
        inconclusive = sum(1 for o in b_outs if o.outcome_status == "inconclusive")
        insuff = sum(1 for o in b_outs if o.outcome_status == "insufficient_data")
        awaiting = sum(1 for o in b_outs if o.outcome_status in ("awaiting_follow_up", "measuring"))
        pct_vals = [float(o.pct_change) for o in measurable if o.pct_change is not None and o.metric_unit != "wape_pct"]
        return {
            "generated_count": generated,
            "accepted_count": accepted,
            "completed_count": completed,
            "outcome_records_count": len(b_outs),
            "measurable_count": len(measurable),
            "positive_count": pos,
            "negative_count": neg,
            "no_material_change_count": flat,
            "inconclusive_count": inconclusive,
            "insufficient_data_count": insuff,
            "awaiting_or_measuring_count": awaiting,
            "measurement_coverage_pct": round((len(measurable) / generated) * 100.0, 2) if generated > 0 else None,
            "positive_rate_of_measurable_pct": round((pos / len(measurable)) * 100.0, 2) if measurable else None,
            "positive_rate_denominator": f"{len(measurable)} measurable outcome(s) (unmeasured excluded)",
            "avg_observed_pct_change": round(sum(pct_vals) / len(pct_vals), 2) if pct_vals else None,
        }

    overall = _summarize_bucket(recs, outcomes)

    def _breakdown(key_fn_rec, key_fn_out) -> list[dict[str, Any]]:
        r_groups: dict[str, list[PrescriptiveRecommendation]] = {}
        o_groups: dict[str, list[PrescriptiveOutcome]] = {}
        for r in recs:
            k = str(key_fn_rec(r))
            r_groups.setdefault(k, []).append(r)
        for o in outcomes:
            k = str(key_fn_out(o))
            o_groups.setdefault(k, []).append(o)
        keys = sorted(set(r_groups.keys()) | set(o_groups.keys()))
        return [{"key": k, **_summarize_bucket(r_groups.get(k, []), o_groups.get(k, []))} for k in keys]

    by_category = _breakdown(
        lambda r: r.category,
        lambda o: rec_map[o.recommendation_id].category if o.recommendation_id in rec_map else "unknown",
    )
    by_outlet = _breakdown(
        lambda r: r.outlet_id if r.outlet_id is not None else "network",
        lambda o: o.outlet_id if o.outlet_id is not None else "network",
    )
    by_product_category = _breakdown(
        lambda r: prod_cats.get(r.product_id, "none") if r.product_id is not None else "none",
        lambda o: prod_cats.get(o.product_id, "none") if o.product_id is not None else "none",
    )
    by_priority = _breakdown(
        lambda r: r.priority,
        lambda o: rec_map[o.recommendation_id].priority if o.recommendation_id in rec_map else "unknown",
    )
    by_rec_status = _breakdown(
        lambda r: r.status,
        lambda o: rec_map[o.recommendation_id].status if o.recommendation_id in rec_map else "unknown",
    )

    outcome_status_counts: dict[str, int] = {}
    window_counts: dict[str, int] = {}
    for o in outcomes:
        outcome_status_counts[o.outcome_status] = outcome_status_counts.get(o.outcome_status, 0) + 1
        window_counts[o.window_label] = window_counts.get(o.window_label, 0) + 1

    # Advisory learning signals (never mutates Phase 5.5/5.4 rules)
    advisory_signals: list[dict[str, Any]] = []
    covs = [b["measurement_coverage_pct"] for b in by_category if b["measurement_coverage_pct"] is not None]
    if len(covs) >= 2 and (max(covs) - min(covs)) >= OUTCOME_THRESHOLDS["high_coverage_gap_pct_pts"]:
        advisory_signals.append({
            "type": "coverage_gap_warning",
            "message": f"Category measurement coverage varies widely ({min(covs):.1f}% to {max(covs):.1f}%); compare category outcomes cautiously.",
        })
    for b in by_category:
        if b["negative_count"] >= OUTCOME_THRESHOLDS["repeated_weak_threshold"] and b["negative_count"] >= b["positive_count"]:
            advisory_signals.append({
                "type": "weak_category_pattern",
                "category": b["key"],
                "message": f"Category '{b['key']}' has {b['negative_count']} negative vs {b['positive_count']} positive observed outcome(s) (advisory only).",
            })
    unsupported_expected = sum(
        1 for o in outcomes
        if isinstance(o.impact_comparison_json, dict) and o.impact_comparison_json.get("status") in ("unavailable", "incompatible_units")
    )
    if unsupported_expected > 0:
        advisory_signals.append({
            "type": "unsupported_expected_impact",
            "count": unsupported_expected,
            "message": f"{unsupported_expected} outcome(s) lack a unit-compatible numeric expected impact from Phase 5.5.",
        })
    for b in by_outlet:
        if b["negative_count"] >= OUTCOME_THRESHOLDS["repeated_weak_threshold"]:
            advisory_signals.append({
                "type": "recurring_outlet_negative",
                "outlet_key": b["key"],
                "message": f"Outlet '{b['key']}' has {b['negative_count']} negative observed outcome(s) requiring manual review.",
            })

    return {
        "overall": overall,
        "outcome_status_counts": outcome_status_counts,
        "window_counts": window_counts,
        "by_category": by_category,
        "by_outlet": by_outlet,
        "by_product_category": by_product_category,
        "by_priority": by_priority,
        "by_recommendation_status": by_rec_status,
        "advisory_learning_signals": advisory_signals,
        "attribution_limitation": ATTRIBUTION_LIMITATION_TEXT,
        "is_causal_claim": False,
        "thresholds": OUTCOME_THRESHOLDS,
        "data_audit": OUTCOME_DATA_AUDIT,
    }
