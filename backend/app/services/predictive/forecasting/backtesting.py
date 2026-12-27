"""
Phase 5.2 Chronological Expanding-Window Backtesting & Model Selection
----------------------------------------------------------------------
Never randomly splits time-series data. Every fold strictly trains on
`series[:cutoff]` and evaluates on `series[cutoff : cutoff + fold_horizon]`.
Per-model exception isolation ensures one unstable candidate never crashes
the entire forecasting pipeline.
"""
import math
from typing import Any, Optional

from app.services.predictive.evaluation import compute_forecast_metrics
from app.services.predictive.forecasting.models import CANDIDATE_MODELS, ModelSpec


def _expanding_cutoffs(n: int, min_train: int, fold_horizon: int, max_folds: int = 4) -> list[int]:
    """Selects up to `max_folds` strictly chronological cutoffs inside history."""
    if n < min_train + 1:
        return []
    last_cutoff = n - fold_horizon
    if last_cutoff < min_train:
        # Shrink horizon to 1 step so short series still get real out-of-sample evaluation
        last_cutoff = n - 1
    if last_cutoff < min_train:
        return []
    possible = list(range(min_train, last_cutoff + 1))
    if len(possible) <= max_folds:
        return possible
    # Spread evenly up to the most recent cutoff
    step = (len(possible) - 1) / float(max_folds - 1)
    idxs = sorted({round(i * step) for i in range(max_folds)})
    return [possible[i] for i in idxs]


def backtest_candidates(
    dates: list[str],
    values: list[float],
    *,
    frequency: str,
    requested_horizon: int,
    candidates: Optional[list[ModelSpec]] = None,
) -> dict[str, Any]:
    models = candidates if candidates is not None else CANDIDATE_MODELS
    n = len(values)
    fold_horizon = min(requested_horizon, 7 if frequency == "daily" else 4)
    if n < 10:
        fold_horizon = 1

    results: list[dict[str, Any]] = []
    residuals_by_model: dict[str, list[float]] = {}

    for spec in models:
        min_req = spec.min_history_fn(frequency)
        if n < min_req + 1:
            results.append({
                "model_name": spec.name,
                "model_version": spec.version,
                "model_family": spec.family,
                "is_baseline": spec.is_baseline,
                "status": "skipped_insufficient_history",
                "skip_reason": f"Requires at least {min_req + 1} periods for backtest (have {n}).",
                "is_selected": False,
                "params": {},
                "backtest_folds": 0,
                "backtest_samples": 0,
                "training_window": None,
                "validation_window": None,
                "metrics": None,
            })
            continue

        cutoffs = _expanding_cutoffs(n, min_req, fold_horizon, max_folds=4)
        if not cutoffs:
            results.append({
                "model_name": spec.name,
                "model_version": spec.version,
                "model_family": spec.family,
                "is_baseline": spec.is_baseline,
                "status": "skipped_insufficient_history",
                "skip_reason": f"No valid chronological folds for {n} periods.",
                "is_selected": False,
                "params": {},
                "backtest_folds": 0,
                "backtest_samples": 0,
                "training_window": None,
                "validation_window": None,
                "metrics": None,
            })
            continue

        all_actuals: list[float] = []
        all_preds: list[float] = []
        all_resids: list[float] = []
        last_params: dict[str, Any] = {}
        val_start_idx = cutoffs[0]
        val_end_idx = cutoffs[0]
        try:
            for c in cutoffs:
                train_vals = values[:c]
                actual_slice = values[c:min(n, c + fold_horizon)]
                if not actual_slice:
                    continue
                raw_pred, params = spec.fit_predict(train_vals, len(actual_slice), frequency)
                # Guard non-finite outputs
                if any(not math.isfinite(p) for p in raw_pred):
                    raise ValueError("Model produced non-finite forecast output.")
                clipped = [max(0.0, float(p)) for p in raw_pred]
                all_actuals.extend(actual_slice)
                all_preds.extend(clipped)
                all_resids.extend([a - p for a, p in zip(actual_slice, clipped)])
                last_params = params
                val_end_idx = max(val_end_idx, min(n - 1, c + len(actual_slice) - 1))

            metrics = compute_forecast_metrics(all_actuals, all_preds)
            residuals_by_model[spec.name] = all_resids
            results.append({
                "model_name": spec.name,
                "model_version": spec.version,
                "model_family": spec.family,
                "is_baseline": spec.is_baseline,
                "status": "evaluated",
                "skip_reason": None,
                "is_selected": False,
                "params": last_params,
                "backtest_folds": len(cutoffs),
                "backtest_samples": len(all_actuals),
                "training_window": {"start": dates[0], "end": dates[cutoffs[-1] - 1]},
                "validation_window": {"start": dates[val_start_idx], "end": dates[val_end_idx]},
                "metrics": metrics,
            })
        except Exception as exc:
            results.append({
                "model_name": spec.name,
                "model_version": spec.version,
                "model_family": spec.family,
                "is_baseline": spec.is_baseline,
                "status": "failed",
                "skip_reason": f"{type(exc).__name__}: {str(exc)[:200]}",
                "is_selected": False,
                "params": {},
                "backtest_folds": 0,
                "backtest_samples": 0,
                "training_window": None,
                "validation_window": None,
                "metrics": None,
            })

    # Selection: lowest out-of-sample RMSE; tie-break by lower MAE, then prefer simpler baseline
    evaluated = [r for r in results if r["status"] == "evaluated" and r["metrics"] is not None]
    baselines = [r for r in evaluated if r["is_baseline"]]
    statistical = [r for r in evaluated if not r["is_baseline"]]

    def _rank_key(r: dict[str, Any]) -> tuple:
        return (r["metrics"]["rmse"], r["metrics"]["mae"], 0 if r["is_baseline"] else 1, r["model_name"])

    best_baseline = min(baselines, key=_rank_key) if baselines else None
    best_stat = min(statistical, key=_rank_key) if statistical else None

    selected = None
    is_baseline_fallback = False
    selection_reason = ""

    if not evaluated:
        selection_reason = "No candidate model could be evaluated on the available history."
    elif best_stat and best_baseline:
        # Select statistical model only if it strictly improves on best baseline RMSE
        if best_stat["metrics"]["rmse"] < best_baseline["metrics"]["rmse"]:
            selected = best_stat
            is_baseline_fallback = False
            selection_reason = (
                f"Selected '{best_stat['model_name']}' (RMSE {best_stat['metrics']['rmse']:.2f} < "
                f"best baseline '{best_baseline['model_name']}' RMSE {best_baseline['metrics']['rmse']:.2f})."
            )
        else:
            selected = best_baseline
            is_baseline_fallback = True
            selection_reason = (
                f"Fell back to baseline '{best_baseline['model_name']}' "
                f"(RMSE {best_baseline['metrics']['rmse']:.2f} <= best statistical "
                f"'{best_stat['model_name']}' RMSE {best_stat['metrics']['rmse']:.2f})."
            )
    elif best_baseline:
        selected = best_baseline
        is_baseline_fallback = True
        selection_reason = f"Selected baseline '{best_baseline['model_name']}' (no statistical candidates eligible)."
    else:
        selected = best_stat
        is_baseline_fallback = False
        selection_reason = f"Selected '{best_stat['model_name']}'."

    if selected:
        selected["is_selected"] = True

    return {
        "results": results,
        "selected": selected,
        "best_baseline": best_baseline,
        "is_baseline_fallback": is_baseline_fallback,
        "selection_reason": selection_reason,
        "selection_method": "baseline_fallback" if is_baseline_fallback else "expanding_window_backtest",
        "selected_residuals": residuals_by_model.get(selected["model_name"], []) if selected else [],
    }
