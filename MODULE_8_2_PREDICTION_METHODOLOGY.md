# Module 8.2 — Prediction Methodology

**Methodology Version:** `v1.0`  
**Workforce Model Identifier:** `workforce_ses_v1.0`  
**Composite Risk Model:** `composite_risk_v1.0`  
**Marketing Outlook Model:** `marketing_descriptive_v1.0`

All methodologies are deterministic, transparent, zero-leakage, and refuse to fabricate outputs when underlying data is missing.

---

## 1. Reused Module 5 Forecasts

Module 8.2 does **not** re-implement sales revenue or inventory demand forecasting:
- **Sales Outlook:** Reads the latest `completed` `SalesForecastRun` and ordered `SalesForecastPoint` rows for each outlet. If no completed run or points exist, returns `{"availability": "unavailable", "reason": "..."}`.
- **Inventory Stockout Risk:** Aggregates existing `InventoryRiskAssessment` rows by `stockout_risk_category` (`critical`, `high`, `medium`, `low`, `unknown`). If absent, returns `{"availability": "unavailable"}`.

## 2. Workforce Attendance Forecasting (`workforce_ses_v1.0`)

Implemented in [workforce_risk.py](./backend/app/services/optimization/workforce_risk.py).

- **Input series:** Chronological daily attendance rate (%) computed across active employees of the outlet within `[as_of - lookback_days + 1, as_of]`:
  $$\text{rate}_d = 100 \times \frac{\text{present}_d}{\text{total}_d}$$
- **Minimum history gates:**
  - `< 7` observed days or `0` active employees → `status = "insufficient_data"` (no forecast points generated).
  - `< 10` observed days → backtest returns `status = "insufficient_history"` explicitly.
- **Zero-leakage chronological backtest (`backtest_attendance_series`):**
  - Splits chronologically into `train = values[:-holdout]` and `test = values[-holdout:]`, where `holdout = min(5, max(2, len(series) // 5))` (default `3` when invoked directly).
  - Compares two models using Module 5's `compute_forecast_metrics`:
    1. **Simple Exponential Smoothing (SES):** Level-only recursion with $\alpha = 0.35$, clamped to `[0, 100]`.
    2. **Naive Last-Period Baseline:** Constant projection of the final training observation, clamped to `[0, 100]`.
  - Selects `simple_exponential_smoothing` when $\text{MAE}_{\text{SES}} \le \text{MAE}_{\text{naive}}$, else `naive_last_period`.
- **Empirical uncertainty band:** Computes residual standard deviation $s_r$ from in-sample 1-step residuals of the selected model and emits a symmetric ~80% empirical band clipped to `[0, 100]`:
  $$\text{bound} = \text{clip}_{[0,100]}(\hat{y} \pm 1.28 \cdot s_r)$$
  Explicitly labeled as an empirical historical residual band, not a guaranteed future bound.
- **Shift risk context:** Reports observed `completion_rate_pct` and `missed_rate_pct` across `Shift` records in the window, or `unavailable` when no shifts exist.
- **Demand-linked staffing capacity gap proxy (`observation_kind = "estimated"`):** Joins observed daily revenue with the latest completed Module 5 `SalesForecastRun` to compute implied headcount under constant historical revenue-per-active-employee-day. Marked strictly advisory and returns `unavailable` if no completed sales forecast or positive revenue exists.

## 3. Composite Operational Risk (`composite_risk_v1.0`)

A transparent 0–100 score combining five domain signals with **proportional weight renormalization over available signals only** (missing domains never mask risk as `0`):

| Signal | Nominal Weight | Source | Scoring Formula |
| --- | --- | --- | --- |
| `predicted_revenue_decline` | `0.30` | M5 `SalesForecastRun` + `Sale` | `clip(10 + max(0, -pct_change) * 3.0, 0, 100)` |
| `inventory_stockout_risk` | `0.25` | M5 `InventoryRiskAssessment` | Mean severity (`critical=100, high=75, medium=45, low=15, unknown=40`) |
| `workforce_shortage_risk` | `0.20` | Attendance forecast (or observed fallback) | `clip((100 - attendance_pct) * 2.5, 0, 100)` |
| `repeated_incident_pattern` | `0.15` | `OperationalIncident` (current vs prior window) | `clip(cur * 20 + (20 if cur > prev > 0 else 0), 0, 100)` |
| `open_forecast_drift` | `0.10` | M5 `ForecastDriftEvent` (`status == "active"`) | `clip(drift_cnt * 45.0, 0, 100)` |

- **Completeness:** `100 * (sum of available weights / sum of nominal weights)`.
- **Renormalized score:** `sum(score_i * weight_i) / sum(available weights)`. Returns `None` and `risk_level = "UNKNOWN"` if zero signals are available.
- **Severity tiers:** `CRITICAL` (`>= 75`), `HIGH` (`>= 55`), `MEDIUM` (`>= 30`), `LOW` (`< 30`).

## 4. Marketing Response Outlook (`marketing_descriptive_v1.0`)

- Strictly descriptive historical summary over **outlet-specific** `MarketingCampaign` rows (`outlet_id == target`, `ad_cost > 0`, active within `[as_of - max(lookback, 90) + 1, as_of]`).
- **Excludes** network-wide campaigns (`outlet_id IS NULL`) to prevent misattribution.
- **Minimum gate:** Requires `>= 2` qualifying campaigns; otherwise returns `availability = "unavailable"`.
- Reports `blended_roi_pct`, `roi_range_pct` (`min`/`max`), and `conversion_rate_pct` (when `leads > 0`). Explicitly notes this is **not** a causal lift model.

## 5. Isolated What-If Simulation Models

Persisted to existing `scenario_simulations` (`is_simulation_only=True`):
- **`workforce`:** Linear capacity model $\text{effective\_staff\_days} = \max(0, \text{headcount} + \Delta) \times (\text{target\_attendance\_pct} / 100)$. Bounds: `|headcount_delta| <= 50`, `0 <= attendance_target_pct <= 100`. Does not model overtime, ramp time, or skill mix.
- **`inventory_reorder`:** Uniform threshold/stock sensitivity across outlet SKUs (`stock_adjustment_qty` within `[-100000, 100000]`, `reorder_threshold_delta_pct` within `[-200, 200]`). Never modifies stock or raises POs.
- **`campaign_budget`:** Illustrative diminishing-returns scaling with explicit exponent $\alpha = 0.75$ (`budget_multiplier` within `[0.0, 5.0]`): $\text{sim\_rev} = \text{base\_rev} \times m^{0.75}$. Requires `>= 2` outlet-specific campaigns; explicitly non-causal.

## 6. Known Schema & Data Limitations

- Supplier lead times, unit procurement costs, and GL operating expenses are absent from the database schema; stockout benefit ranges are qualitative only.
- Outlet size/format normalization controls are absent in benchmarking inputs.
- Full-window daily sales/inventory forecasting depends on prior Module 5 forecast runs existing for each outlet.
