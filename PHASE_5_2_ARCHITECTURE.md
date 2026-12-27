# Module 5, Phase 5.2 — Sales Forecasting Engine Architecture

**Worktree:** `d:\programs\psFranchiseOpsAi-module5`  
**Branch:** `feature/module-5-predictive-intelligence`  
**Base Commit:** `545b0429d8ba8a60986ee7895b6596e8ea8f3a9e`  
**Schema Version:** `72 → 75` tables (additive, idempotent, reversible)

---

## 1. Monetary Semantics & Historical Source

All forecasts model **`net_sales_total_amount_utc`**:
- Source: `sales.total_amount` (net line-item amount after `sales.discount`).
- Taxes/refunds/cancellations: **no** tax, refund, or cancellation status columns exist on `sales`.
- Timestamps: normalized to UTC calendar dates (`normalize_to_utc_date()` from Phase 5.1).
- Duplicates: exact duplicate signatures detected and excluded via Phase 5.1 `extract_sales_history()`, with count persisted on `sales_forecast_runs.duplicate_rows_excluded`.
- Invalid rows: negative/null `quantity`, `unit_price`, or `total_amount` rows are excluded from fitting inside `_prepare_series()` with exact count persisted on `sales_forecast_runs.invalid_rows_excluded`.

---

## 2. Implemented Forecasting Algorithms (`backend/app/services/predictive/forecasting/models.py`)

Pure Python, deterministic, zero heavyweight dependencies (`statsmodels`/`scipy`/`sklearn` not installed and not added; `requirements.txt` unchanged).

| Model | Family | Min History | Parameters / Notes |
|---|---|---:|---|
| `naive_last_period` (`v1.0`) | `baseline` | `1` | Repeats final observed period value |
| `seasonal_naive` (`v1.0`) | `baseline` | `2 * m` (`14` daily / `8` weekly) | Repeats last seasonal cycle (`m=7` daily, `m=4` weekly) |
| `moving_average` (`v1.0`) | `baseline` | `3` | Mean of last `min(m, n)` periods |
| `simple_exponential_smoothing` (`v1.0`) | `statistical` | `6` | Grid search `alpha ∈ {0.1, 0.2, 0.3, 0.5, 0.7, 0.9}` minimizing 1-step SSE |
| `holt_linear_trend` (`v1.0`) | `statistical` | `10` | Damped additive trend (`phi=0.9`), grid search `alpha × beta` |
| `holt_winters_additive` (`v1.0`) | `statistical` | `2 * m` (`14` daily / `8` weekly) | Triple ES additive seasonality; handles constant series explicitly |

**Evaluated & not added:** `Prophet`, `ARIMA/SARIMAX`, `XGBoost/LightGBM` — excluded to avoid adding heavyweight/native C++ dependencies and unnecessary complexity when `statsmodels`/`scipy`/`sklearn` are not in the project environment.

---

## 3. Backtesting, Model Selection & Fallback (`backtesting.py`)

- **Strategy:** strictly chronological **expanding-window** backtesting (up to 4 folds). Random splitting is never used.
- **Per-model exception isolation:** unstable candidates record `status="failed"` without aborting the pipeline.
- **Selection rule:** lowest out-of-sample **`RMSE`** (tie-break: lower `MAE`, then simpler baseline family).
- **Explicit baseline fallback:** if a statistical model does **not** strictly beat the best baseline RMSE (e.g., constant sales series) or no statistical model is eligible, selects the best baseline and marks `status="baseline_fallback"`, `is_baseline_fallback=True`.
- **Minimum history:** `< 7` daily or `< 3` weekly periods (or `0` active sales periods) returns structured `status="insufficient_data"` with `0` points, no fake intervals, and **never** borrows another outlet's data.
- **Horizon limits:** daily `1..90`, weekly `1..12` (UI exposes `7/14/30` days and `4/8/12` weeks).

---

## 4. Prediction Intervals & Non-Negative Clipping (`intervals.py`)

- **Method:** `backtest_residual_normal_sqrt_h` — nominal **`80%` prediction interval** (explicitly distinguished from confidence intervals) using out-of-sample backtest residual std $\sigma_r \times z_{0.80} \times \sqrt{h}$ ($z_{0.80} = 1.2816$).
- **Omission rule:** omitted (`None`) when `< 3` out-of-sample residuals exist.
- **Clipping:** raw model outputs are persisted verbatim in `raw_predicted_sales`; `predicted_sales` and `lower_bound` are clipped to `>= 0.0` with `was_clipped` recorded per point and `clipping_applied` per run.

---

## 5. Database Schema (`database/migrations/phase5_2_sales_forecasting.sql`)

Three immutable, outlet-scoped tables appended to `database/schema.sql` (`72 → 75` tables):
- `sales_forecast_runs` — run metadata, optional `idempotency_key`, `dataset_version_id` FK, model/selection provenance, exclusion counts, interval metadata, summary metrics, `historical_tail_json`.
- `sales_forecast_points` — unique `(forecast_run_id, step_index)`, `predicted_sales`, `raw_predicted_sales`, `was_clipped`, `lower_bound`, `upper_bound`.
- `sales_forecast_model_results` — per-candidate backtest status, `skip_reason`, fitted params, fold counts, train/val windows, `MAE`, `RMSE`, zero-safe `MAPE`, `sMAPE`, `forecast_bias`.

All 3 models registered in `backend/app/core/scoping.py` and verified by `backend/tests/test_query_scoping_guard.py`.
