"""
Phase 5.2 Prediction Interval Estimator
---------------------------------------
Computes nominal 80% PREDICTION intervals (NOT confidence intervals!) from
out-of-sample backtest residuals using a normal approximation with
horizon-scaled error propagation (`sigma * sqrt(h)`).

Omits intervals (`None`) when fewer than 3 out-of-sample residuals exist.
"""
import math
from typing import Optional

Z_80 = 1.2816
NOMINAL_COVERAGE_PCT = 80.0


def estimate_prediction_intervals(
    raw_forecasts: list[float],
    residuals: list[float],
    *,
    z_value: float = Z_80,
    coverage_pct: float = NOMINAL_COVERAGE_PCT,
) -> dict:
    """
    `residuals`: out-of-sample errors (`actual - predicted`) from chronological backtesting.
    Returns lower/upper bounds clipped to >= 0 for lower_bound (non-negative sales).
    """
    if len(residuals) < 3:
        return {
            "available": False,
            "coverage_pct": None,
            "method": None,
            "assumptions": "Insufficient out-of-sample backtest residuals (<3) to estimate prediction intervals reliably.",
            "lower_bounds": [None] * len(raw_forecasts),
            "upper_bounds": [None] * len(raw_forecasts),
        }

    n = len(residuals)
    mean_r = sum(residuals) / n
    var = sum((r - mean_r) ** 2 for r in residuals) / max(1, n - 1)
    sigma = math.sqrt(max(0.0, var))

    if sigma == 0.0:
        note = (
            "Out-of-sample backtest residuals have zero variance (constant/perfectly repeated series); "
            "prediction interval width collapsed to 0."
        )
    else:
        note = (
            f"Nominal {coverage_pct:.0f}% prediction interval assuming approximately normal, independent, "
            "homoscedastic errors with variance growing linearly in horizon step (sigma * sqrt(h)). "
            "Prediction intervals bound future observations (not parameter confidence intervals). "
            "Lower bounds clipped to >= 0 for non-negative sales."
        )

    lowers: list[Optional[float]] = []
    uppers: list[Optional[float]] = []
    for step_idx, raw_pred in enumerate(raw_forecasts, start=1):
        base = max(0.0, float(raw_pred))
        half_width = z_value * sigma * math.sqrt(step_idx)
        lowers.append(round(max(0.0, base - half_width), 4))
        uppers.append(round(max(0.0, base + half_width), 4))

    return {
        "available": True,
        "coverage_pct": coverage_pct,
        "method": "backtest_residual_normal_sqrt_h",
        "assumptions": note,
        "residual_std": round(sigma, 4),
        "lower_bounds": lowers,
        "upper_bounds": uppers,
    }
