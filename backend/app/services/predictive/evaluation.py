"""
Phase 5.1 Predictive Model Evaluation Framework
-----------------------------------------------
Pure deterministic forecasting evaluation metrics with safe zero-value handling:
- MAE
- RMSE
- MAPE (skips `actual == 0`; returns `None` when ALL actuals are 0)
- sMAPE (skips pairs where `|actual| + |predicted| == 0`; returns `None` if none valid)
- Forecast Bias (`mean(predicted - actual)`; + = over-forecast, - = under-forecast)

NEVER invents model accuracy values — requires real `y_true` and `y_pred` sequences.
"""
import math
import uuid
from typing import Any, Optional, Sequence

from sqlalchemy.orm import Session

from app.models.predictive import PredictiveDatasetVersion, PredictiveModelEvaluation


def compute_forecast_metrics(
    actuals: Sequence[float],
    predictions: Sequence[float],
) -> dict[str, Any]:
    if not actuals or not predictions:
        raise ValueError("actuals and predictions must be non-empty.")
    if len(actuals) != len(predictions):
        raise ValueError("actuals and predictions must have the same length.")

    y_true = [float(a) for a in actuals]
    y_pred = [float(p) for p in predictions]
    for v in y_true + y_pred:
        if not math.isfinite(v):
            raise ValueError("All actual and predicted values must be finite numbers.")

    n = len(y_true)
    abs_errors = [abs(a - p) for a, p in zip(y_true, y_pred)]
    sq_errors = [(a - p) ** 2 for a, p in zip(y_true, y_pred)]
    signed_errors = [p - a for a, p in zip(y_true, y_pred)]

    mae = sum(abs_errors) / n
    rmse = math.sqrt(sum(sq_errors) / n)
    bias = sum(signed_errors) / n

    # MAPE: skip zero actuals safely
    mape_terms: list[float] = []
    mape_skipped = 0
    for a, p in zip(y_true, y_pred):
        if a == 0:
            mape_skipped += 1
        else:
            mape_terms.append(abs(a - p) / abs(a) * 100.0)
    mape = (sum(mape_terms) / len(mape_terms)) if mape_terms else None

    # sMAPE: skip (|a| + |p|) == 0 pairs safely
    smape_terms: list[float] = []
    smape_skipped = 0
    for a, p in zip(y_true, y_pred):
        denom = abs(a) + abs(p)
        if denom == 0:
            smape_skipped += 1
        else:
            smape_terms.append((2.0 * abs(a - p) / denom) * 100.0)
    smape = (sum(smape_terms) / len(smape_terms)) if smape_terms else None

    # WAPE = SUM(|actual - pred|) / SUM(|actual|) * 100
    sum_abs_actual = sum(abs(a) for a in y_true)
    if sum_abs_actual == 0:
        wape = None
        wape_reason = "Sum of absolute actual values is zero; WAPE is undefined."
        accuracy_pct = None
    else:
        wape = (sum(abs_errors) / sum_abs_actual) * 100.0
        wape_reason = None
        accuracy_pct = max(0.0, 100.0 - wape)

    return {
        "sample_count": n,
        "mae": round(mae, 4),
        "rmse": round(rmse, 4),
        "wape_pct": round(wape, 4) if wape is not None else None,
        "wape_unavailable_reason": wape_reason,
        "accuracy_pct": round(accuracy_pct, 4) if accuracy_pct is not None else None,
        "mape_pct": round(mape, 4) if mape is not None else None,
        "mape_zero_actuals_skipped": mape_skipped,
        "smape_pct": round(smape, 4) if smape is not None else None,
        "smape_zero_pairs_skipped": smape_skipped,
        "forecast_bias": round(bias, 4),
    }


def record_model_evaluation(
    db: Session,
    *,
    dataset_version: PredictiveDatasetVersion,
    model_identifier: str,
    model_version: str,
    training_period: dict[str, Any],
    evaluation_period: dict[str, Any],
    actuals: Sequence[float],
    predictions: Sequence[float],
    notes: Optional[str] = None,
    evaluated_by: Optional[int] = None,
) -> PredictiveModelEvaluation:
    metrics = compute_forecast_metrics(actuals, predictions)
    ev = PredictiveModelEvaluation(
        evaluation_uid=uuid.uuid4().hex,
        dataset_version_id=dataset_version.id,
        outlet_id=dataset_version.outlet_id,
        model_identifier=model_identifier[:80],
        model_version=model_version[:40],
        training_period_json=training_period,
        evaluation_period_json=evaluation_period,
        sample_count=metrics["sample_count"],
        mae=metrics["mae"],
        rmse=metrics["rmse"],
        mape_pct=metrics["mape_pct"],
        mape_zero_actuals_skipped=metrics["mape_zero_actuals_skipped"],
        smape_pct=metrics["smape_pct"],
        smape_zero_pairs_skipped=metrics["smape_zero_pairs_skipped"],
        forecast_bias=metrics["forecast_bias"],
        notes=notes[:1000] if notes else None,
        evaluated_by=evaluated_by,
    )
    db.add(ev)
    db.commit()
    db.refresh(ev)
    return ev
