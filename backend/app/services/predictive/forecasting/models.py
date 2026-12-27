"""
Phase 5.2 Forecasting Candidate Models (Pure Python, Zero Heavy Deps)
---------------------------------------------------------------------
Implements 6 explainable, deterministic forecasting models:
- Baselines:
    1. `naive_last_period`         (min history: 1)
    2. `seasonal_naive`            (min history: 2 * season_length)
    3. `moving_average`            (min history: 3)
- Statistical:
    4. `simple_exponential_smoothing` (SES, grid-search alpha, min history: 6)
    5. `holt_linear_trend`            (damped additive Holt, min history: 10)
    6. `holt_winters_additive`        (triple ES, min history: 2 * season_length)

All models return RAW unclipped floats so diagnostics can inspect negative
extrapolations before applying non-negative business clipping.
"""
from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class ModelSpec:
    name: str
    version: str
    family: str  # baseline | statistical
    is_baseline: bool
    min_history_fn: Callable[[str], int]
    fit_predict: Callable[[list[float], int, str], tuple[list[float], dict[str, Any]]]


def _season_length(frequency: str) -> int:
    return 7 if frequency == "daily" else 4


def _naive_last_period(history: list[float], horizon: int, frequency: str) -> tuple[list[float], dict[str, Any]]:
    last = float(history[-1])
    return [last] * horizon, {"last_value": round(last, 4)}


def _seasonal_naive(history: list[float], horizon: int, frequency: str) -> tuple[list[float], dict[str, Any]]:
    s = _season_length(frequency)
    tail = history[-s:]
    preds = [float(tail[i % s]) for i in range(horizon)]
    return preds, {"season_length": s}


def _moving_average(history: list[float], horizon: int, frequency: str) -> tuple[list[float], dict[str, Any]]:
    s = _season_length(frequency)
    w = min(s, len(history))
    avg = sum(history[-w:]) / float(w)
    return [avg] * horizon, {"window": w}


def _ses_eval(history: list[float], alpha: float) -> tuple[float, float]:
    level = history[0]
    sse = 0.0
    for y in history[1:]:
        err = y - level
        sse += err * err
        level = alpha * y + (1.0 - alpha) * level
    return level, sse


def _simple_exponential_smoothing(history: list[float], horizon: int, frequency: str) -> tuple[list[float], dict[str, Any]]:
    best_alpha, best_level, best_sse = 0.3, history[-1], float("inf")
    for alpha in (0.1, 0.2, 0.3, 0.5, 0.7, 0.9):
        level, sse = _ses_eval(history, alpha)
        if sse < best_sse:
            best_alpha, best_level, best_sse = alpha, level, sse
    return [best_level] * horizon, {"alpha": best_alpha}


def _holt_eval(history: list[float], alpha: float, beta: float, phi: float) -> tuple[float, float, float]:
    level = history[0]
    trend = history[1] - history[0]
    sse = 0.0
    for y in history[1:]:
        f = level + phi * trend
        err = y - f
        sse += err * err
        new_level = alpha * y + (1.0 - alpha) * (level + phi * trend)
        trend = beta * (new_level - level) + (1.0 - beta) * phi * trend
        level = new_level
    return level, trend, sse


def _holt_linear_trend(history: list[float], horizon: int, frequency: str) -> tuple[list[float], dict[str, Any]]:
    phi = 0.9  # damped trend prevents runaway extrapolation on noisy franchise series
    best_sse = float("inf")
    best_params = (0.4, 0.1)
    best_state = (history[-1], 0.0)
    for alpha in (0.2, 0.4, 0.6, 0.8):
        for beta in (0.05, 0.1, 0.2, 0.4):
            level, trend, sse = _holt_eval(history, alpha, beta, phi)
            if sse < best_sse:
                best_sse = sse
                best_params = (alpha, beta)
                best_state = (level, trend)
    level, trend = best_state
    preds = []
    damp_sum = 0.0
    for h in range(1, horizon + 1):
        damp_sum += phi ** h
        preds.append(level + damp_sum * trend)
    return preds, {"alpha": best_params[0], "beta": best_params[1], "phi": phi}


def _hw_additive_eval(
    history: list[float], m: int, alpha: float, beta: float, gamma: float
) -> tuple[float, float, list[float], float]:
    n_seasons = len(history) // m
    season_avgs = [sum(history[i * m:(i + 1) * m]) / m for i in range(n_seasons)]
    level = season_avgs[0]
    trend = (season_avgs[1] - season_avgs[0]) / m if n_seasons >= 2 else 0.0
    seasonals = [history[i] - season_avgs[0] for i in range(m)]
    sse = 0.0
    for t, y in enumerate(history):
        s_idx = t % m
        f = level + trend + seasonals[s_idx]
        if t >= m:  # score after initial seasonal cycle
            err = y - f
            sse += err * err
        prev_level = level
        level = alpha * (y - seasonals[s_idx]) + (1.0 - alpha) * (level + trend)
        trend = beta * (level - prev_level) + (1.0 - beta) * trend
        seasonals[s_idx] = gamma * (y - level) + (1.0 - gamma) * seasonals[s_idx]
    return level, trend, seasonals, sse


def _holt_winters_additive(history: list[float], horizon: int, frequency: str) -> tuple[list[float], dict[str, Any]]:
    m = _season_length(frequency)
    # Check constant series -> avoid degenerate fitting
    if len(set(history)) <= 1:
        val = float(history[-1])
        return [val] * horizon, {"season_length": m, "constant_series": True}
    best_sse = float("inf")
    best_params = (0.3, 0.05, 0.2)
    best_state = (history[-1], 0.0, [0.0] * m)
    for alpha in (0.2, 0.4, 0.6):
        for beta in (0.01, 0.05, 0.15):
            for gamma in (0.1, 0.3, 0.5):
                lvl, tr, seas, sse = _hw_additive_eval(history, m, alpha, beta, gamma)
                if sse < best_sse:
                    best_sse = sse
                    best_params = (alpha, beta, gamma)
                    best_state = (lvl, tr, seas)
    lvl, tr, seas = best_state
    n = len(history)
    preds = [lvl + h * tr + seas[(n + h - 1) % m] for h in range(1, horizon + 1)]
    return preds, {
        "season_length": m,
        "alpha": best_params[0],
        "beta": best_params[1],
        "gamma": best_params[2],
    }


CANDIDATE_MODELS: list[ModelSpec] = [
    ModelSpec(
        name="naive_last_period",
        version="v1.0",
        family="baseline",
        is_baseline=True,
        min_history_fn=lambda freq: 1,
        fit_predict=_naive_last_period,
    ),
    ModelSpec(
        name="seasonal_naive",
        version="v1.0",
        family="baseline",
        is_baseline=True,
        min_history_fn=lambda freq: 2 * _season_length(freq),
        fit_predict=_seasonal_naive,
    ),
    ModelSpec(
        name="moving_average",
        version="v1.0",
        family="baseline",
        is_baseline=True,
        min_history_fn=lambda freq: 3,
        fit_predict=_moving_average,
    ),
    ModelSpec(
        name="simple_exponential_smoothing",
        version="v1.0",
        family="statistical",
        is_baseline=False,
        min_history_fn=lambda freq: 6,
        fit_predict=_simple_exponential_smoothing,
    ),
    ModelSpec(
        name="holt_linear_trend",
        version="v1.0",
        family="statistical",
        is_baseline=False,
        min_history_fn=lambda freq: 10,
        fit_predict=_holt_linear_trend,
    ),
    ModelSpec(
        name="holt_winters_additive",
        version="v1.0",
        family="statistical",
        is_baseline=False,
        min_history_fn=lambda freq: 2 * _season_length(freq),
        fit_predict=_holt_winters_additive,
    ),
]
