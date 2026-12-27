# Module 5, Phase 5.1 — Predictive Data Foundation Architecture

**Repository:** `https://github.com/balakumarvadivel/Ps-FranchiseOpsAi`  
**Worktree:** `d:\programs\psFranchiseOpsAi-module5`  
**Branch:** `feature/module-5-predictive-intelligence`  
**Base Commit:** `545b0429d8ba8a60986ee7895b6596e8ea8f3a9e` (committed Phase 4.8 baseline — uncommitted Phase 4.9 changes intentionally NOT copied)  
**Schema Version:** `67 → 72` tables (additive, idempotent, reversible)

---

## 1. Scope & Non-Goals

Phase 5.1 builds the reusable **predictive data foundation** required before training forecasting models in Phase 5.2+.

**In scope:** historical extraction, UTC normalization, duplicate detection, leakage-safe feature engineering, data-quality validation, chronological dataset splitting, reproducible versioned dataset persistence, multi-metric model evaluation math, scoped REST APIs, and a minimal `/app/predictive` coverage/catalog UI.

**Explicitly out of scope (Phase 5.2+):** sales forecasting model training, inventory demand prediction models, customer churn models, revenue optimization, autonomous decisions, and automated purchasing/inventory actions.

---

## 2. Actual Historical Data Sources vs. Missing Domains

| Domain | Source Table(s) | Status | Notes |
|---|---|---|---|
| Historical Sales | `sales` | **Available** | Line-item transactions (`outlet_id`, `product_id`, nullable `customer_id`, `quantity`, `unit_price`, `total_amount`, `discount`, `sale_date`). Treated as single-line transactions (no `order_id` table). |
| Product Catalog | `products` | **Available** | SKU, category, `unit_price`, `cost_price`, `reorder_level`, `supplier_id`. |
| Inventory Levels | `inventory`, `inventory_batches` | **Snapshot only** | Current point-in-time stock only; no historical daily stock ledger. Excluded from historical lag features to prevent look-ahead leakage. |
| Customers | `customers` | **PII — excluded** | Raw names, phones, and emails are **never** copied into predictive datasets. Only anonymized `COUNT(DISTINCT customer_id)` is computed. |
| Stock Movements | *(none)* | **Missing** | Required for `historical_stock_availability` & `historical_stockout_frequency`. |
| Completed POs | *(none — only `purchase_order_drafts`)* | **Missing** | Required for `supplier_lead_time_days`. |
| Multi-Item Orders | *(none)* | **Missing** | Required for `order_basket_size`. |
| Returns / Refunds | *(none)* | **Missing** | Required for `return_rate`. |
| Weather / Holidays | *(none)* | **Missing** | Required for `external_weather_and_holiday_flags`. No paid APIs or external feeds used. |

---

## 3. Database Schema (`database/migrations/phase5_1_predictive_foundation.sql`)

Five additive tables appended to `database/schema.sql` (`67 → 72` tables):

1. `predictive_feature_definitions` (global catalog, no `outlet_id`): 15 `available`, 1 `partial` (`current_stock_snapshot`, flagged non-leakage-safe), 6 honestly documented `unavailable` features.
2. `predictive_datasets` (outlet-scoped): logical dataset metadata (`dataset_key`, `scope_type`, `granularity`, `outlet_id`, `product_id`).
3. `predictive_dataset_versions` (outlet-scoped): immutable reproducible snapshot with `content_hash` (SHA-256 over canonical sorted JSON of config + feature keys + rows + split policy), split boundaries (`train`/`validation`/`test`), coverage stats, and anonymized feature rows.
4. `predictive_data_quality_reports` (outlet-scoped): structured 9-check validation results and non-discarded issue payloads.
5. `predictive_model_evaluations` (outlet-scoped): evaluation metrics computed strictly from real `actuals` vs `predictions` linked to a `PredictiveDatasetVersion`.

Outlet-scoped models registered in `backend/app/core/scoping.py` and verified by `backend/tests/test_query_scoping_guard.py`.

---

## 4. Modular Services (`backend/app/services/predictive/`)

- `feature_catalog.py` — 22 canonical feature definitions + idempotent `ensure_feature_definitions_seeded()`.
- `data_extraction.py` — UTC date normalization, `get_historical_data_coverage()`, `extract_sales_history()`, exact duplicate signature detection (never silently hidden), continuous calendar enumeration.
- `feature_engineering.py` — Daily/weekly aggregation with strictly past-only lag/rolling features (`prev_period_sales`, `sales_lag_7`, `rolling_avg_7`, `prev_period_growth_pct`), calendar seasonality (`day_of_week`, `week_of_year`, `month`, `is_weekend`), anonymized `unique_customer_count`, and `avg_order_value = None` on zero-sale periods.
- `data_quality.py` — 9 structured checks (`outlet_reference_validity`, `date_range_consistency`, `missing_values_and_gaps`, `duplicate_observations`, `invalid_numerical_values`, `outlier_detection` via IQR, `historical_period_coverage`, `training_record_sufficiency`, `leakage_risk_check`).
- `splitting.py` — Strict chronological `train / validation / test` splitting with non-overlap assertions (`max(train) < min(val) < min(test)`) and rejection of duplicate periods or invalid ratio sums.
- `dataset_manager.py` — Orchestrates extraction → features → chronological split → quality validation → SHA-256 version persistence.
- `evaluation.py` — Exact `MAE`, `RMSE`, `MAPE` (skips zero actuals; `None` if all actuals are 0), `sMAPE` (skips zero-zero pairs), and `forecast_bias` (`mean(predicted - actual)`). Rejects mismatched, empty, or non-finite inputs.

---

## 5. API Surface (`backend/app/routers/predictive.py`)

Mounted at `/api/v1/predictive` (10 endpoints, JWT + strict outlet scoping + `extra="forbid"`):

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/data/coverage` | Historical sales/inventory coverage & missing-domain list |
| `GET` | `/features` | Seeded catalog of available, partial, and unavailable features |
| `GET` | `/datasets` | List authorized datasets |
| `POST` | `/datasets` | Generate reproducible dataset version + linked quality report |
| `GET` | `/datasets/{dataset_id}` | Dataset metadata + versions (`404` if out of scope) |
| `GET` | `/datasets/{dataset_id}/versions/{version_id}` | Version details, splits, quality report, anonymized rows (`404` if out of scope) |
| `POST` | `/quality/validate` | Run and persist on-demand 9-check validation report |
| `GET` | `/quality/reports` | List authorized quality reports |
| `GET` | `/evaluation` | List authorized model evaluations |
| `POST` | `/evaluation` | Compute & persist honest metrics from real `actuals` vs `predictions` |
