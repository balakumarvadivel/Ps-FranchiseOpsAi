"""
Phase 5.2 Sales Forecasting Engine
----------------------------------
Integrates directly with Phase 5.1 data extraction, feature engineering,
quality validation, dataset versioning, and evaluation metrics.

Key invariants:
- Monetary definition: `net_sales_total_amount_utc` (`SUM(sales.total_amount)`
  after discount; no tax/refund columns exist on `sales`).
- Never uses future data beyond `as_of_date` (UTC).
- Never borrows another outlet's data on insufficient history.
- Returns structured `insufficient_data` (0 points, no fake intervals) when
  minimum history is not met.
- Persists immutable forecast runs with optional `idempotency_key`.
"""
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.predictive import (
    SalesForecastModelResult,
    SalesForecastPoint,
    SalesForecastRun,
)
from app.services.predictive.data_extraction import extract_sales_history, normalize_to_utc_date
from app.services.predictive.dataset_manager import create_dataset_version
from app.services.predictive.evaluation import record_model_evaluation
from app.services.predictive.feature_engineering import build_feature_matrix
from app.services.predictive.forecasting.backtesting import backtest_candidates
from app.services.predictive.forecasting.intervals import estimate_prediction_intervals
from app.services.predictive.forecasting.models import CANDIDATE_MODELS

MONETARY_DEFINITION = "net_sales_total_amount_utc"
MAX_DAILY_HORIZON = 90
MAX_WEEKLY_HORIZON = 12
MIN_DAILY_PERIODS = 7
MIN_WEEKLY_PERIODS = 3
MAX_LOOKBACK_DAYS = 365


def validate_horizon(frequency: str, horizon: int) -> None:
    if frequency not in ("daily", "weekly"):
        raise ValueError("frequency must be 'daily' or 'weekly'.")
    max_h = MAX_DAILY_HORIZON if frequency == "daily" else MAX_WEEKLY_HORIZON
    if horizon < 1 or horizon > max_h:
        raise ValueError(f"horizon for '{frequency}' forecasts must be between 1 and {max_h}.")


def _future_dates(last_date: date, frequency: str, horizon: int) -> list[date]:
    step = timedelta(days=7 if frequency == "weekly" else 1)
    return [last_date + step * i for i in range(1, horizon + 1)]


def _prepare_series(
    db: Session,
    *,
    frequency: str,
    date_start: Optional[date],
    date_end: Optional[date],
    allowed_outlet_ids: Optional[list[int]],
    outlet_id: Optional[int],
) -> dict[str, Any]:
    """
    Extracts deduplicated historical sales via Phase 5.1, excludes invalid
    negative/corrupt rows from model fitting (tracking exact count!), and
    builds a continuous chronological series.
    """
    end_d = date_end or datetime.now(timezone.utc).date()
    start_d = date_start or (end_d - timedelta(days=MAX_LOOKBACK_DAYS))

    # Extract actual window; if user didn't pass date_start, trim leading empty days to earliest sale
    raw_bundle = extract_sales_history(
        db,
        date_start=start_d,
        date_end=end_d,
        granularity=frequency,
        allowed_outlet_ids=allowed_outlet_ids,
        outlet_id=outlet_id,
    )

    valid_records = []
    invalid_excluded = 0
    for r in raw_bundle.deduped_records:
        q, p, tot = r["quantity"], r["unit_price"], r["total_amount"]
        if q is None or p is None or tot is None or q <= 0 or p < 0 or tot < 0 or r["sale_date_utc"] is None:
            invalid_excluded += 1
        else:
            valid_records.append(r)

    if not valid_records:
        return {
            "empty": True,
            "date_start": start_d,
            "date_end": end_d,
            "dates": [],
            "values": [],
            "rows": [],
            "observed_active_periods": 0,
            "zero_sales_periods": 0,
            "invalid_rows_excluded": invalid_excluded,
            "duplicate_rows_excluded": raw_bundle.duplicate_count,
        }

    # Trim leading empty days when caller didn't force date_start
    if date_start is None:
        earliest_sale = min(r["sale_date_utc"] for r in valid_records)
        start_d = earliest_sale
    if date_end is None:
        latest_sale = max(r["sale_date_utc"] for r in valid_records)
        end_d = latest_sale

    # Reuse raw_bundle with valid_records only for clean arithmetic
    raw_bundle.deduped_records = valid_records
    raw_bundle.date_start = start_d
    raw_bundle.date_end = end_d

    matrix = build_feature_matrix(raw_bundle)
    rows = matrix["rows"]
    dates = [r["period_date"] for r in rows]
    values = [float(r["sales_total"]) for r in rows]
    active = sum(1 for r in rows if r["has_sales_observation"])
    zeros = len(values) - active

    return {
        "empty": False,
        "date_start": start_d,
        "date_end": end_d,
        "dates": dates,
        "values": values,
        "rows": rows,
        "observed_active_periods": active,
        "zero_sales_periods": zeros,
        "invalid_rows_excluded": invalid_excluded,
        "duplicate_rows_excluded": raw_bundle.duplicate_count,
    }


def evaluate_candidate_models(
    db: Session,
    *,
    frequency: str = "daily",
    horizon: int = 7,
    outlet_id: Optional[int] = None,
    date_start: Optional[date] = None,
    date_end: Optional[date] = None,
    allowed_outlet_ids: Optional[list[int]] = None,
) -> dict[str, Any]:
    validate_horizon(frequency, horizon)
    series = _prepare_series(
        db,
        frequency=frequency,
        date_start=date_start,
        date_end=date_end,
        allowed_outlet_ids=allowed_outlet_ids,
        outlet_id=outlet_id,
    )
    min_req = MIN_DAILY_PERIODS if frequency == "daily" else MIN_WEEKLY_PERIODS
    if series["empty"] or len(series["values"]) < min_req or series["observed_active_periods"] == 0:
        return {
            "status": "insufficient_data",
            "status_reason": (
                f"Requires at least {min_req} {frequency} periods with active sales "
                f"(found {len(series['values'])} period(s), {series['observed_active_periods']} active)."
            ),
            "outlet_id": outlet_id,
            "frequency": frequency,
            "horizon": horizon,
            "monetary_definition": MONETARY_DEFINITION,
            "selected_model": None,
            "is_baseline_fallback": False,
            "selection_reason": "Insufficient historical data for backtesting.",
            "invalid_rows_excluded": series["invalid_rows_excluded"],
            "duplicate_rows_excluded": series["duplicate_rows_excluded"],
            "models": [],
        }

    bt = backtest_candidates(series["dates"], series["values"], frequency=frequency, requested_horizon=horizon)
    return {
        "status": "baseline_fallback" if bt["is_baseline_fallback"] else "completed",
        "outlet_id": outlet_id,
        "frequency": frequency,
        "horizon": horizon,
        "monetary_definition": MONETARY_DEFINITION,
        "training_start": series["dates"][0],
        "training_end": series["dates"][-1],
        "training_periods": len(series["values"]),
        "observed_active_periods": series["observed_active_periods"],
        "zero_sales_periods": series["zero_sales_periods"],
        "invalid_rows_excluded": series["invalid_rows_excluded"],
        "duplicate_rows_excluded": series["duplicate_rows_excluded"],
        "selected_model": bt["selected"]["model_name"] if bt["selected"] else None,
        "is_baseline_fallback": bt["is_baseline_fallback"],
        "selection_reason": bt["selection_reason"],
        "models": bt["results"],
    }


def generate_sales_forecast(
    db: Session,
    *,
    frequency: str = "daily",
    horizon: int = 7,
    outlet_id: Optional[int] = None,
    date_start: Optional[date] = None,
    date_end: Optional[date] = None,
    idempotency_key: Optional[str] = None,
    allowed_outlet_ids: Optional[list[int]] = None,
    created_by: Optional[int] = None,
) -> tuple[SalesForecastRun, bool]:
    """
    Generates & persists an immutable `SalesForecastRun` with `SalesForecastPoint`s
    and `SalesForecastModelResult`s. Returns `(run, created_flag)`.
    """
    validate_horizon(frequency, horizon)

    if idempotency_key:
        existing = db.query(SalesForecastRun).filter(SalesForecastRun.idempotency_key == idempotency_key).first()
        if existing:
            return existing, False

    series = _prepare_series(
        db,
        frequency=frequency,
        date_start=date_start,
        date_end=date_end,
        allowed_outlet_ids=allowed_outlet_ids,
        outlet_id=outlet_id,
    )
    min_req = MIN_DAILY_PERIODS if frequency == "daily" else MIN_WEEKLY_PERIODS

    # Insufficient data -> structured record, ZERO fake points, ZERO fake intervals!
    if series["empty"] or len(series["values"]) < min_req or series["observed_active_periods"] == 0:
        run = SalesForecastRun(
            forecast_uid=uuid.uuid4().hex,
            idempotency_key=idempotency_key,
            outlet_id=outlet_id,
            frequency=frequency,
            horizon=horizon,
            status="insufficient_data",
            status_reason=(
                f"Insufficient historical data for {frequency} forecasting: requires at least {min_req} "
                f"periods with active sales (found {len(series['values'])} period(s), "
                f"{series['observed_active_periods']} active)."
            ),
            selection_method="none",
            training_periods=len(series["values"]),
            observed_active_periods=series["observed_active_periods"],
            zero_sales_periods=series["zero_sales_periods"],
            invalid_rows_excluded=series["invalid_rows_excluded"],
            duplicate_rows_excluded=series["duplicate_rows_excluded"],
            monetary_definition=MONETARY_DEFINITION,
            historical_tail_json=[
                {"period_date": d, "actual_sales": v}
                for d, v in zip(series["dates"][-30:], series["values"][-30:])
            ],
            created_by=created_by,
        )
        db.add(run)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            if idempotency_key:
                existing = db.query(SalesForecastRun).filter(SalesForecastRun.idempotency_key == idempotency_key).first()
                if existing:
                    return existing, False
            raise
        db.refresh(run)
        return run, True

    # Link to reproducible Phase 5.1 dataset version
    scope_tag = f"outlet_{outlet_id}" if outlet_id is not None else "network"
    ds_key = f"forecast_sales_{scope_tag}_{frequency}"
    _, ds_ver, _ = create_dataset_version(
        db,
        dataset_key=ds_key,
        name=f"Sales Forecast Dataset ({scope_tag}, {frequency})",
        date_start=date.fromisoformat(series["dates"][0]),
        date_end=date.fromisoformat(series["dates"][-1]),
        granularity=frequency,
        scope_type="outlet" if outlet_id is not None else "network",
        outlet_id=outlet_id,
        allowed_outlet_ids=allowed_outlet_ids,
        created_by=created_by,
    )

    # Chronological expanding-window backtest across all candidate models
    bt = backtest_candidates(series["dates"], series["values"], frequency=frequency, requested_horizon=horizon)
    selected = bt["selected"]
    if selected is None:
        run = SalesForecastRun(
            forecast_uid=uuid.uuid4().hex,
            idempotency_key=idempotency_key,
            outlet_id=outlet_id,
            dataset_version_id=ds_ver.id,
            frequency=frequency,
            horizon=horizon,
            status="failed",
            status_reason=bt["selection_reason"],
            selection_method="none",
            training_start=date.fromisoformat(series["dates"][0]),
            training_end=date.fromisoformat(series["dates"][-1]),
            training_periods=len(series["values"]),
            observed_active_periods=series["observed_active_periods"],
            zero_sales_periods=series["zero_sales_periods"],
            invalid_rows_excluded=series["invalid_rows_excluded"],
            duplicate_rows_excluded=series["duplicate_rows_excluded"],
            monetary_definition=MONETARY_DEFINITION,
            created_by=created_by,
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return run, True

    # Refit winning model on ALL available history up to training_end (no future leakage)
    spec = next(m for m in CANDIDATE_MODELS if m.name == selected["model_name"])
    raw_preds, final_params = spec.fit_predict(series["values"], horizon, frequency)
    intervals = estimate_prediction_intervals(raw_preds, bt["selected_residuals"])
    last_d = date.fromisoformat(series["dates"][-1])
    target_dates = _future_dates(last_d, frequency, horizon)
    any_clipped = any(p < 0 for p in raw_preds)

    sel_metrics = selected["metrics"]
    tail_len = 30 if frequency == "daily" else 16
    run = SalesForecastRun(
        forecast_uid=uuid.uuid4().hex,
        idempotency_key=idempotency_key,
        outlet_id=outlet_id,
        dataset_version_id=ds_ver.id,
        frequency=frequency,
        horizon=horizon,
        status="baseline_fallback" if bt["is_baseline_fallback"] else "completed",
        status_reason=bt["selection_reason"],
        selected_model=selected["model_name"],
        selected_model_version=selected["model_version"],
        selection_method=bt["selection_method"],
        is_baseline_fallback=bt["is_baseline_fallback"],
        training_start=date.fromisoformat(series["dates"][0]),
        training_end=last_d,
        training_periods=len(series["values"]),
        observed_active_periods=series["observed_active_periods"],
        zero_sales_periods=series["zero_sales_periods"],
        invalid_rows_excluded=series["invalid_rows_excluded"],
        duplicate_rows_excluded=series["duplicate_rows_excluded"],
        monetary_definition=MONETARY_DEFINITION,
        interval_coverage_pct=intervals["coverage_pct"],
        interval_method=intervals["method"],
        interval_assumptions=intervals["assumptions"],
        clipping_applied=any_clipped,
        mae=sel_metrics["mae"],
        rmse=sel_metrics["rmse"],
        mape_pct=sel_metrics["mape_pct"],
        smape_pct=sel_metrics["smape_pct"],
        forecast_bias=sel_metrics["forecast_bias"],
        historical_tail_json=[
            {"period_date": d, "actual_sales": round(v, 2)}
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
            existing = db.query(SalesForecastRun).filter(SalesForecastRun.idempotency_key == idempotency_key).first()
            if existing:
                return existing, False
        raise

    for idx, (t_date, raw_p, lo, hi) in enumerate(
        zip(target_dates, raw_preds, intervals["lower_bounds"], intervals["upper_bounds"]),
        start=1,
    ):
        clipped = max(0.0, float(raw_p))
        db.add(SalesForecastPoint(
            forecast_run_id=run.id,
            outlet_id=outlet_id,
            step_index=idx,
            target_period_date=t_date,
            predicted_sales=round(clipped, 4),
            raw_predicted_sales=round(float(raw_p), 4),
            was_clipped=raw_p < 0,
            lower_bound=lo,
            upper_bound=hi,
            interval_coverage_pct=intervals["coverage_pct"],
        ))

    for mr in bt["results"]:
        m_met = mr["metrics"] or {}
        db.add(SalesForecastModelResult(
            forecast_run_id=run.id,
            outlet_id=outlet_id,
            model_name=mr["model_name"],
            model_version=mr["model_version"],
            model_family=mr["model_family"],
            status=mr["status"],
            skip_reason=mr["skip_reason"],
            is_selected=mr["is_selected"],
            is_baseline=mr["is_baseline"],
            params_json=final_params if mr["is_selected"] else (mr["params"] or {}),
            backtest_folds=mr["backtest_folds"],
            backtest_samples=mr["backtest_samples"],
            training_window_json=mr["training_window"],
            validation_window_json=mr["validation_window"],
            mae=m_met.get("mae"),
            rmse=m_met.get("rmse"),
            mape_pct=m_met.get("mape_pct"),
            mape_zero_actuals_skipped=m_met.get("mape_zero_actuals_skipped", 0),
            smape_pct=m_met.get("smape_pct"),
            smape_zero_pairs_skipped=m_met.get("smape_zero_pairs_skipped", 0),
            forecast_bias=m_met.get("forecast_bias"),
        ))

    db.commit()
    db.refresh(run)
    return run, True
