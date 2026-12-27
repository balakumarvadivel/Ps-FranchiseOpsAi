# Module 5 — Final Architecture (Phases 5.1–5.6)

**Worktree:** `d:\programs\psFranchiseOpsAi-module5`  
**Branch:** `feature/module-5-predictive-intelligence`  
**Base Commit:** `545b0429d8ba8a60986ee7895b6596e8ea8f3a9e`  
**Total Database Tables:** **`87`** (`67` Phase 4.8 base + `20` Module 5 additive tables; `0` collisions)

---

## 1. End-to-End Data & Intelligence Flow

```mermaid
flowchart LR
    DB[(Operational DB: sales, products, inventory, outlets)]
    P51["Phase 5.1: Data Foundation\n(extract_sales_history, quality,\nfeature catalog, splits, metrics)"]
    P52["Phase 5.2: Sales Forecasting\n(backtesting, intervals,\nSalesForecastRun/Point)"]
    P53["Phase 5.3: Inventory Demand\n(Croston/SBA, stockout risk,\nInventoryDemandRun/Risk)"]
    P54["Phase 5.4: Forecast Governance\n(actualization, WAPE/bias,\ndrift events, health decisions)"]
    P55["Phase 5.5: Prescriptive & Scenarios\n(priority scoring w/ <=69 cap,\nadvisory recs, read-only sims)"]
    P56["Phase 5.6: Outcome Intelligence\n(pre/post tracking, unit-safe\nexpected vs observed, sustained,\neffectiveness denominators)"]
    UI["PredictiveCenter.jsx\n(9 tabs, read/advisory UI)"]

    DB --> P51
    P51 --> P52
    P51 --> P53
    P52 --> P54
    P53 --> P54
    P54 --> P55
    P53 --> P55
    P52 --> P55
    P55 --> P56
    DB --> P56
    P54 --> P56
    P51 --> UI
    P52 --> UI
    P53 --> UI
    P54 --> UI
    P55 --> UI
    P56 --> UI
```

---

## 2. Internal Service Dependency DAG (Zero Circular Imports Verified)

Verified via AST import scan and `import app.main`:

- `data_extraction.py` → `[]` (shared root for net-sales semantics, UTC bucketing, outlet scoping)
- `evaluation.py` → `[]` (shared root for MAE, RMSE, MAPE, sMAPE, WAPE, bias)
- `feature_catalog.py` → `[]`
- `splitting.py` → `[]`
- `prescriptive.py` → `[]` (queries persisted 5.2–5.4 models directly)
- `forecasting/intervals.py` → `[]`
- `forecasting/models.py` → `[]`
- `data_quality.py` → `['data_extraction']`
- `feature_engineering.py` → `['data_extraction']`
- `governance.py` → `['data_extraction', 'evaluation']`
- `outcomes.py` → `['data_extraction']`
- `dataset_manager.py` → `['data_extraction', 'data_quality', 'feature_engineering', 'splitting']`
- `forecasting/backtesting.py` → `['evaluation', 'forecasting.models']`
- `demand_engine.py` → `['data_extraction', 'feature_engineering', 'forecasting.backtesting', 'forecasting.models']`
- `forecasting/engine.py` → `['data_extraction', 'dataset_manager', 'evaluation', 'feature_engineering', 'forecasting.backtesting', 'forecasting.intervals', 'forecasting.models']`

**Hidden dependencies on Phase 4.9 (`app.models.operations` / `app.services.operations`):** **`0`**.

---

## 3. Database Schema Summary (`20` Module 5 Tables, `80` Indexes)

| Phase | Migration File | Tables Added | Indexes | Running Total |
| --- | --- | --- | --- | --- |
| Base | Phase 4.8 `database/schema.sql` | *(base)* | — | `67` |
| 5.1 | `phase5_1_predictive_foundation.sql` | `predictive_feature_definitions`, `predictive_datasets`, `predictive_dataset_versions`, `predictive_data_quality_reports`, `predictive_model_evaluations` | `17` | `72` |
| 5.2 | `phase5_2_sales_forecasting.sql` | `sales_forecast_runs`, `sales_forecast_points`, `sales_forecast_model_results` | `11` | `75` |
| 5.3 | `phase5_3_inventory_demand.sql` | `inventory_demand_forecast_runs`, `inventory_demand_forecast_points`, `inventory_risk_assessments` | `13` | `78` |
| 5.4 | `phase5_4_forecast_governance.sql` | `forecast_actual_evaluations`, `forecast_governance_decisions`, `forecast_drift_events` | `14` | `81` |
| 5.5 | `phase5_5_prescriptive_intelligence.sql` | `prescriptive_recommendations`, `scenario_simulations`, `recommendation_feedback` | `11` | `84` |
| 5.6 | `phase5_6_outcome_intelligence.sql` | `prescriptive_outcomes`, `prescriptive_outcome_observations`, `prescriptive_impact_assessments` | `14` | `87` |

- **Collision check vs Phase 4.8:** Phase 4.8's `recommendation_outcomes` is completely preserved and untouched; Phase 5.6 namespaces its outcome tables under `prescriptive_*`.
- **Table/index collisions across Module 5:** `0` / `0`.
- **ORM parity (`Base.metadata` vs PG 18.4 `public`):** `87 == 87`, `SCHEMA_ONLY=[]`, `ORM_ONLY=[]`, `COL_MM=[]`.

---

## 4. Safety & Non-Autonomy Guarantees

Across all 6 phases (`backend/app/services/predictive/**`):
- `0` mutations to `sales`, `inventory`, `products`, or `purchase_order_drafts`.
- `0` calls to Phase 4.4 `execute_action()`.
- `0` automatic model retraining/replacement or silent edits to `PRIORITY_CONFIG` / `GOVERNANCE_THRESHOLDS`.
- `is_advisory_only = TRUE` on all prescriptive recommendations; `is_simulation_only = TRUE` on all scenario simulations; `is_causal_claim = FALSE` on all outcome records.
- `0` new Python or npm dependencies added across Phases 5.1–5.6.

---

## 5. API & Frontend Architecture

- **Backend Router:** `backend/app/routers/predictive.py` mounted at `/api/v1/predictive` — **49 endpoints total**, all JWT-authenticated, strict Pydantic `extra="forbid"`, outlet-scoped (except global read-only `GET /features`).
- **Frontend Hub:** `frontend/src/pages/predictive/PredictiveCenter.jsx` (1,154 lines) + `OutcomeIntelligenceTab.jsx` (480 lines) + `predictiveService.js` (48 lines) — **9 tabs** accessible under `/app/predictive`:
  1. `Sales Forecasting` (5.2)
  2. `Inventory Demand` (5.3)
  3. `Forecast Intelligence` (5.4)
  4. `Prescriptive Intelligence` (5.5)
  5. `Outcome Intelligence` (5.6)
  6. `Data Coverage` (5.1)
  7. `Datasets & Splits` (5.1)
  8. `Feature Catalog` (5.1)
  9. `Quality & Evaluations` (5.1)
