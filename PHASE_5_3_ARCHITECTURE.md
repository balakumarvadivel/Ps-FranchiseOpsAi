# Module 5, Phase 5.3 — Inventory Demand Prediction & Stockout Risk Architecture

**Worktree:** `d:\programs\psFranchiseOpsAi-module5`  
**Branch:** `feature/module-5-predictive-intelligence`  
**Base Commit:** `545b0429d8ba8a60986ee7895b6596e8ea8f3a9e`  
**Schema Version:** `75 → 78` tables (additive, idempotent, reversible)

---

## 1. Inventory Data Audit (Actual Database State)

| Data Element | Source Table / Column | Availability | Limitation / Handling |
|---|---|---|---|
| Product IDs & reorder threshold | `products` (`id`, `sku`, `name`, `category`, `reorder_level`, `supplier_id`) | **Available** | No `is_active` / discontinuation column |
| Current outlet stock | `inventory` (`outlet_id`, `product_id`, `quantity`, `warehouse_status`, `last_restocked`) | **Partially available** | **Snapshot only** — never treated as historical daily stock |
| Batch inventory | `inventory_batches` | **Partially available** | Snapshot only; no movement ledger |
| Historical consumption proxy | `sales` (`outlet_id`, `product_id`, `quantity`, `sale_date`) | **Available** | Subject to **censored demand** during unlogged stockouts |
| Suppliers | `suppliers` (`id`, `name`, `rating`) | **Partially available** | **No `lead_time_days` column** — never fabricated |
| Purchase orders | `purchase_order_drafts` (Phase 4.4) | **Partially available** | Drafts only; no supplier receipt/delivery dates |
| Stock movements / adjustments / wastage | *(none)* | **Unavailable** | Cannot reconstruct historical balances or historical stockouts |
| Returns / cancelled sales | *(none)* | **Unavailable** | Negative `quantity` rows are excluded transparently (`invalid_rows_excluded`) |

---

## 2. Demand Forecasting & Risk Engine (`backend/app/services/predictive/demand_engine.py`)

- **Demand series:** `units_sold` (`SUM(sales.quantity)`) per outlet × product using Phase 5.1 `extract_sales_history()` + `build_feature_matrix()`. Zero-demand periods and missing calendar dates are tracked separately (`zero_demand_periods`, `missing_calendar_periods`).
- **Minimum history & active-period sufficiency:** daily requires `>= 7` calendar periods AND `>= 4` active sales periods; weekly requires `>= 3` calendar periods AND `>= 2` active sales periods. Otherwise returns structured `insufficient_data` with `0` points and withheld replenishment (`suggested_replenishment_qty=None`), never borrowing another outlet's data.
- **Intermittent demand:** when `zero_demand_ratio >= 0.30`, adds **`croston_sba`** (Syntetos-Boylan Approximation, `alpha = 0.2`, requires `>= 3` non-zero demand events) alongside Phase 5.2's `naive_last_period`, `moving_average`, `seasonal_naive`, and `simple_exponential_smoothing`.
- **Selection & fallback:** reuses Phase 5.2 `backtest_candidates()` (chronological expanding-window, lowest out-of-sample RMSE, explicit `baseline_fallback`).
- **Censored demand disclosure:** every run sets `possible_censored_demand=True` with `censored_demand_note`.
- **Stockout risk classification:**
  - `critical`: `current_stock <= 0` OR `estimated_days_of_cover < 3.0` OR `current_stock <= reorder_level * 0.5`
  - `high`: `estimated_days_of_cover < 7.0` OR `current_stock <= reorder_level`
  - `medium`: `estimated_days_of_cover < 14.0`
  - `low`: `estimated_days_of_cover >= 14.0` (or zero forecast demand with positive stock)
  - `unknown`: insufficient forecast data with `current_stock > reorder_level`
- **Advisory replenishment (NO fake lead time, NO mutations):**
  - `suggested_replenishment_qty = max(0, ceil(forecast_horizon_demand) + reorder_level - current_stock)`
  - `lead_time_days_used = None` (explicitly unavailable on `suppliers`)
  - `safety_stock_used = reorder_level` (existing product threshold proxy)
  - `is_advisory_only = True` — never mutates `inventory`, never creates `PurchaseOrderDraft`, never triggers Phase 4.4 actions.

---

## 3. Database Schema (`database/migrations/phase5_3_inventory_demand.sql`)

Three additive, outlet-scoped tables (`75 → 78` tables):
- `inventory_demand_forecast_runs` (unique `demand_uid`, optional `idempotency_key`, censored-demand & intermittent flags, exclusion counts, metrics, `model_comparison_json`, `historical_tail_json`).
- `inventory_demand_forecast_points` (unique `(demand_run_id, step_index)`, non-negative `predicted_demand`, `raw_predicted_demand`, `was_clipped`).
- `inventory_risk_assessments` (snapshot stock, reorder level, cover days, depletion date, risk category, advisory replenishment qty & formula basis, `lead_time_days_used=NULL`, `is_advisory_only=TRUE`).

All 3 registered in `backend/app/core/scoping.py` and verified by `backend/tests/test_query_scoping_guard.py`.
