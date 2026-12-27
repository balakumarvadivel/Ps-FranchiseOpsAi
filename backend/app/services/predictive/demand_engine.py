"""
Module 5, Phase 5.3 — Inventory Demand Prediction & Stockout Risk Engine
------------------------------------------------------------------------
Strictly advisory-only:
- NEVER modifies `inventory.quantity`.
- NEVER creates `PurchaseOrderDraft` or triggers Phase 4.4 actions.
- Explicitly sets `possible_censored_demand=True` because historical daily
  stockouts are not logged in the existing schema.
- NEVER invents supplier lead times (`lead_time_days_used = None`).
- Reuses Phase 5.1 extraction/features and Phase 5.2 chronological backtester.
"""
import math
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.inventory import Inventory, Product
from app.models.predictive import (
    InventoryDemandForecastPoint,
    InventoryDemandForecastRun,
    InventoryRiskAssessment,
)
from app.services.predictive.data_extraction import extract_sales_history
from app.services.predictive.feature_engineering import build_feature_matrix
from app.services.predictive.forecasting.backtesting import backtest_candidates
from app.services.predictive.forecasting.models import CANDIDATE_MODELS, ModelSpec

MAX_DAILY_HORIZON = 90
MAX_WEEKLY_HORIZON = 12
MIN_DAILY_PERIODS = 7
MIN_WEEKLY_PERIODS = 3
MIN_ACTIVE_DAILY_PERIODS = 4
MIN_ACTIVE_WEEKLY_PERIODS = 2
MAX_LOOKBACK_DAYS = 365
INTERMITTENT_ZERO_THRESHOLD = 0.30

CENSORED_DEMAND_NOTE = (
    "Historical stock movement and daily stockout logs are unavailable; sales quantities are used as "
    "a demand proxy and may understate true customer demand during historical stockout periods."
)


def _croston_sba(history: list[float], horizon: int, frequency: str) -> tuple[list[float], dict[str, Any]]:
    """
    Syntetos-Boylan Approximation (Croston-style intermittent demand forecast).
    Requires >= 3 non-zero demand events.
    """
    alpha = 0.2
    nonzero = [(idx, float(v)) for idx, v in enumerate(history) if v > 0]
    if len(nonzero) < 3:
        raise ValueError("Croston-SBA requires at least 3 non-zero demand periods.")
    z_hat = nonzero[0][1]
    p_hat = float(nonzero[1][0] - nonzero[0][0]) if nonzero[1][0] > nonzero[0][0] else 1.0
    prev_idx = nonzero[0][0]
    for idx, val in nonzero[1:]:
        interval = float(max(1, idx - prev_idx))
        z_hat = alpha * val + (1.0 - alpha) * z_hat
        p_hat = alpha * interval + (1.0 - alpha) * p_hat
        prev_idx = idx
    rate = (1.0 - alpha / 2.0) * (z_hat / max(1e-6, p_hat))
    return [rate] * horizon, {"alpha": alpha, "avg_demand_size": round(z_hat, 4), "avg_interval": round(p_hat, 4)}


CROSTON_SBA_SPEC = ModelSpec(
    name="croston_sba",
    version="v1.0",
    family="statistical",
    is_baseline=False,
    min_history_fn=lambda freq: 6,
    fit_predict=_croston_sba,
)

# Reuse Phase 5.2 explainable baselines + SES (exclude damped Holt trend for sparse unit counts)
BASE_DEMAND_MODELS: list[ModelSpec] = [
    m for m in CANDIDATE_MODELS
    if m.name in ("naive_last_period", "moving_average", "seasonal_naive", "simple_exponential_smoothing")
]


def _future_dates(last_date: date, frequency: str, horizon: int) -> list[date]:
    step = timedelta(days=7 if frequency == "weekly" else 1)
    return [last_date + step * i for i in range(1, horizon + 1)]


def _classify_stockout_risk(
    *,
    current_stock: int,
    reorder_level: int,
    avg_daily_demand: Optional[float],
    has_forecast: bool,
) -> tuple[str, Optional[float]]:
    if current_stock <= 0:
        return "critical", 0.0
    if not has_forecast or avg_daily_demand is None:
        return ("high" if current_stock <= reorder_level else "unknown"), None
    if avg_daily_demand <= 0:
        return "low", None
    days_cover = round(current_stock / avg_daily_demand, 2)
    if days_cover < 3.0 or (reorder_level > 0 and current_stock <= reorder_level * 0.5):
        return "critical", days_cover
    if days_cover < 7.0 or current_stock <= reorder_level:
        return "high", days_cover
    if days_cover < 14.0:
        return "medium", days_cover
    return "low", days_cover


def _prepare_demand_series(
    db: Session,
    *,
    outlet_id: int,
    product_id: int,
    frequency: str,
    date_start: Optional[date],
    date_end: Optional[date],
    allowed_outlet_ids: Optional[list[int]],
) -> dict[str, Any]:
    end_d = date_end or datetime.now(timezone.utc).date()
    start_d = date_start or (end_d - timedelta(days=MAX_LOOKBACK_DAYS))
    bundle = extract_sales_history(
        db,
        date_start=start_d,
        date_end=end_d,
        granularity=frequency,
        allowed_outlet_ids=allowed_outlet_ids,
        outlet_id=outlet_id,
        product_id=product_id,
    )

    valid_records = []
    invalid_excluded = 0
    for r in bundle.deduped_records:
        q, p, tot = r["quantity"], r["unit_price"], r["total_amount"]
        if q is None or p is None or tot is None or q <= 0 or p < 0 or tot < 0 or r["sale_date_utc"] is None:
            invalid_excluded += 1
        else:
            valid_records.append(r)

    if not valid_records:
        return {
            "empty": True,
            "dates": [],
            "values": [],
            "observed_active_periods": 0,
            "zero_demand_periods": 0,
            "missing_calendar_periods": 0,
            "invalid_rows_excluded": invalid_excluded,
            "duplicate_rows_excluded": bundle.duplicate_count,
            "zero_demand_ratio": 0.0,
            "is_intermittent": False,
        }

    if date_start is None:
        start_d = min(r["sale_date_utc"] for r in valid_records)
    if date_end is None:
        end_d = max(r["sale_date_utc"] for r in valid_records)

    bundle.deduped_records = valid_records
    bundle.date_start = start_d
    bundle.date_end = end_d
    matrix = build_feature_matrix(bundle)
    rows = matrix["rows"]
    dates = [r["period_date"] for r in rows]
    values = [float(r["units_sold"]) for r in rows]
    active = sum(1 for r in rows if r["has_sales_observation"])
    zero_periods = sum(1 for v in values if v <= 0.0)
    missing_cal = int(matrix["missing_date_count"])
    zero_ratio = round(zero_periods / len(values), 4) if values else 0.0

    return {
        "empty": False,
        "dates": dates,
        "values": values,
        "observed_active_periods": active,
        "zero_demand_periods": zero_periods,
        "missing_calendar_periods": missing_cal,
        "invalid_rows_excluded": invalid_excluded,
        "duplicate_rows_excluded": bundle.duplicate_count,
        "zero_demand_ratio": zero_ratio,
        "is_intermittent": zero_ratio >= INTERMITTENT_ZERO_THRESHOLD,
    }


def _build_risk_assessment(
    db: Session,
    *,
    run: InventoryDemandForecastRun,
    product: Product,
    inv_row: Optional[Inventory],
    created_by: Optional[int],
) -> InventoryRiskAssessment:
    current_stock = int(inv_row.quantity) if inv_row is not None else 0
    reorder_level = int(product.reorder_level or 0)
    has_fc = run.status in ("completed", "baseline_fallback") and run.total_forecast_demand is not None
    fc_total = float(run.total_forecast_demand) if has_fc else None
    horizon_days = run.horizon * (7 if run.frequency == "weekly" else 1)
    avg_daily = round(fc_total / horizon_days, 4) if (fc_total is not None and horizon_days > 0) else None

    risk_cat, days_cover = _classify_stockout_risk(
        current_stock=current_stock,
        reorder_level=reorder_level,
        avg_daily_demand=avg_daily,
        has_forecast=has_fc,
    )
    depletion_date = (
        (date.today() + timedelta(days=int(math.floor(days_cover))))
        if (days_cover is not None and days_cover >= 0 and has_fc and (avg_daily or 0) > 0)
        else None
    )

    if has_fc and fc_total is not None:
        target = int(math.ceil(fc_total)) + reorder_level
        suggested = max(0, target - current_stock)
        basis = (
            f"Advisory only: max(0, ceil(forecast_demand={fc_total:.2f}) + "
            f"reorder_level={reorder_level} - current_stock={current_stock}) = {suggested}. "
            "Supplier lead time is NOT included (no lead_time column exists on suppliers)."
        )
    else:
        suggested = None
        basis = (
            "Replenishment quantity withheld because historical demand data is insufficient for "
            f"a reliable forecast (current_stock={current_stock}, reorder_level={reorder_level})."
        )

    risk = InventoryRiskAssessment(
        assessment_uid=uuid.uuid4().hex,
        demand_run_id=run.id,
        outlet_id=run.outlet_id,
        product_id=run.product_id,
        current_stock=current_stock,
        reorder_level=reorder_level,
        forecast_horizon_demand=round(fc_total, 4) if fc_total is not None else None,
        avg_daily_demand=avg_daily,
        estimated_days_of_cover=days_cover,
        expected_depletion_date=depletion_date,
        stockout_risk_category=risk_cat,
        suggested_replenishment_qty=suggested,
        replenishment_basis=basis,
        lead_time_days_used=None,  # NEVER fabricated!
        safety_stock_used=reorder_level,
        is_advisory_only=True,
        assumptions_json={
            "lead_time_included": False,
            "lead_time_note": "suppliers table has no lead_time_days field.",
            "safety_stock_proxy": "products.reorder_level",
            "possible_censored_demand": True,
            "inventory_snapshot_found": inv_row is not None,
        },
        created_by=created_by,
    )
    db.add(risk)
    return risk


def generate_inventory_demand_forecast(
    db: Session,
    *,
    outlet_id: int,
    product_id: int,
    frequency: str = "daily",
    horizon: int = 14,
    date_start: Optional[date] = None,
    date_end: Optional[date] = None,
    idempotency_key: Optional[str] = None,
    allowed_outlet_ids: Optional[list[int]] = None,
    created_by: Optional[int] = None,
) -> tuple[InventoryDemandForecastRun, list[InventoryDemandForecastPoint], InventoryRiskAssessment, bool]:
    if frequency not in ("daily", "weekly"):
        raise ValueError("frequency must be 'daily' or 'weekly'.")
    max_h = MAX_DAILY_HORIZON if frequency == "daily" else MAX_WEEKLY_HORIZON
    if horizon < 1 or horizon > max_h:
        raise ValueError(f"horizon for '{frequency}' demand forecasts must be between 1 and {max_h}.")

    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise LookupError(f"Product {product_id} not found.")

    if idempotency_key:
        existing = db.query(InventoryDemandForecastRun).filter(
            InventoryDemandForecastRun.idempotency_key == idempotency_key,
        ).first()
        if existing:
            pts = db.query(InventoryDemandForecastPoint).filter(
                InventoryDemandForecastPoint.demand_run_id == existing.id,
            ).order_by(InventoryDemandForecastPoint.step_index.asc()).all()
            risk = db.query(InventoryRiskAssessment).filter(
                InventoryRiskAssessment.demand_run_id == existing.id,
            ).first()
            return existing, pts, risk, False

    series = _prepare_demand_series(
        db,
        outlet_id=outlet_id,
        product_id=product_id,
        frequency=frequency,
        date_start=date_start,
        date_end=date_end,
        allowed_outlet_ids=allowed_outlet_ids,
    )
    inv_row = db.query(Inventory).filter(
        Inventory.outlet_id == outlet_id,
        Inventory.product_id == product_id,
    ).first()

    min_req = MIN_DAILY_PERIODS if frequency == "daily" else MIN_WEEKLY_PERIODS
    min_active = MIN_ACTIVE_DAILY_PERIODS if frequency == "daily" else MIN_ACTIVE_WEEKLY_PERIODS
    if series["empty"] or len(series["values"]) < min_req or series["observed_active_periods"] < min_active:
        run = InventoryDemandForecastRun(
            demand_uid=uuid.uuid4().hex,
            idempotency_key=idempotency_key,
            outlet_id=outlet_id,
            product_id=product_id,
            frequency=frequency,
            horizon=horizon,
            status="insufficient_data",
            status_reason=(
                f"Insufficient historical demand for product #{product_id} at outlet #{outlet_id}: "
                f"requires at least {min_req} {frequency} periods and {min_active} active demand period(s) "
                f"(found {len(series['values'])} period(s), {series['observed_active_periods']} active)."
            ),
            selection_method="none",
            is_intermittent=series["is_intermittent"],
            zero_demand_ratio=series["zero_demand_ratio"],
            possible_censored_demand=True,
            censored_demand_note=CENSORED_DEMAND_NOTE,
            training_periods=len(series["values"]),
            observed_active_periods=series["observed_active_periods"],
            zero_demand_periods=series["zero_demand_periods"],
            missing_calendar_periods=series["missing_calendar_periods"],
            invalid_rows_excluded=series["invalid_rows_excluded"],
            duplicate_rows_excluded=series["duplicate_rows_excluded"],
            historical_tail_json=[
                {"period_date": d, "actual_demand": v}
                for d, v in zip(series["dates"][-30:], series["values"][-30:])
            ],
            created_by=created_by,
        )
        db.add(run)
        db.flush()
        risk = _build_risk_assessment(db, run=run, product=product, inv_row=inv_row, created_by=created_by)
        db.commit()
        db.refresh(run)
        db.refresh(risk)
        return run, [], risk, True

    candidates = list(BASE_DEMAND_MODELS)
    if series["is_intermittent"]:
        candidates.append(CROSTON_SBA_SPEC)

    bt = backtest_candidates(
        series["dates"], series["values"], frequency=frequency, requested_horizon=horizon, candidates=candidates,
    )
    selected = bt["selected"]
    if not selected:
        raise RuntimeError("No demand forecasting candidate could be evaluated.")

    spec = next(m for m in candidates if m.name == selected["model_name"])
    raw_preds, _ = spec.fit_predict(series["values"], horizon, frequency)
    clipped_preds = [max(0.0, float(p)) for p in raw_preds]
    total_demand = round(sum(clipped_preds), 4)
    last_d = date.fromisoformat(series["dates"][-1])
    target_dates = _future_dates(last_d, frequency, horizon)
    sel_met = selected["metrics"]
    tail_len = 30 if frequency == "daily" else 16

    run = InventoryDemandForecastRun(
        demand_uid=uuid.uuid4().hex,
        idempotency_key=idempotency_key,
        outlet_id=outlet_id,
        product_id=product_id,
        frequency=frequency,
        horizon=horizon,
        status="baseline_fallback" if bt["is_baseline_fallback"] else "completed",
        status_reason=bt["selection_reason"],
        selected_model=selected["model_name"],
        selected_model_version=selected["model_version"],
        selection_method=bt["selection_method"],
        is_baseline_fallback=bt["is_baseline_fallback"],
        is_intermittent=series["is_intermittent"],
        zero_demand_ratio=series["zero_demand_ratio"],
        possible_censored_demand=True,
        censored_demand_note=CENSORED_DEMAND_NOTE,
        training_start=date.fromisoformat(series["dates"][0]),
        training_end=last_d,
        training_periods=len(series["values"]),
        observed_active_periods=series["observed_active_periods"],
        zero_demand_periods=series["zero_demand_periods"],
        missing_calendar_periods=series["missing_calendar_periods"],
        invalid_rows_excluded=series["invalid_rows_excluded"],
        duplicate_rows_excluded=series["duplicate_rows_excluded"],
        total_forecast_demand=total_demand,
        mae=sel_met["mae"],
        rmse=sel_met["rmse"],
        mape_pct=sel_met["mape_pct"],
        smape_pct=sel_met["smape_pct"],
        forecast_bias=sel_met["forecast_bias"],
        model_comparison_json=bt["results"],
        historical_tail_json=[
            {"period_date": d, "actual_demand": v}
            for d, v in zip(series["dates"][-tail_len:], series["values"][-tail_len:])
        ],
        created_by=created_by,
    )
    db.add(run)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        if idempotency_key:
            existing = db.query(InventoryDemandForecastRun).filter(
                InventoryDemandForecastRun.idempotency_key == idempotency_key,
            ).first()
            if existing:
                pts = db.query(InventoryDemandForecastPoint).filter(
                    InventoryDemandForecastPoint.demand_run_id == existing.id,
                ).order_by(InventoryDemandForecastPoint.step_index.asc()).all()
                risk = db.query(InventoryRiskAssessment).filter(
                    InventoryRiskAssessment.demand_run_id == existing.id,
                ).first()
                return existing, pts, risk, False
        raise

    pts: list[InventoryDemandForecastPoint] = []
    for idx, (t_date, raw_p, clip_p) in enumerate(zip(target_dates, raw_preds, clipped_preds), start=1):
        pt = InventoryDemandForecastPoint(
            demand_run_id=run.id,
            outlet_id=outlet_id,
            product_id=product_id,
            step_index=idx,
            target_period_date=t_date,
            predicted_demand=round(clip_p, 4),
            raw_predicted_demand=round(float(raw_p), 4),
            was_clipped=raw_p < 0,
        )
        db.add(pt)
        pts.append(pt)

    risk = _build_risk_assessment(db, run=run, product=product, inv_row=inv_row, created_by=created_by)
    db.commit()
    db.refresh(run)
    db.refresh(risk)
    return run, pts, risk, True
