# Module 5, Phase 5.3 — Implementation Report

**Worktree:** `d:\programs\psFranchiseOpsAi-module5`  
**Branch:** `feature/module-5-predictive-intelligence`  
**Base Commit:** `545b0429d8ba8a60986ee7895b6596e8ea8f3a9e`  
**Git Publication Status:** Local only — **NOT** staged, committed, pushed, merged, or deployed.

---

## 1. Files Created

- `database/migrations/phase5_3_inventory_demand.sql` — Additive, idempotent, reversible migration (`75 → 78` tables)
- `backend/app/services/predictive/demand_engine.py` — Product-outlet demand extraction, `croston_sba` intermittent model, Phase 5.2 backtester reuse, stockout-risk classification, advisory-only replenishment calculation
- `backend/tests/test_phase5_3_inventory_demand.py` — Unit + integration tests (Croston-SBA, risk tiers, replenishment arithmetic, advisory safety, intermittent detection, sparse `insufficient_data`, idempotency, RBAC/isolation)
- `backend/tests/e2e_browser_phase5_3.py` — Live Playwright E2E for `/app/predictive` → `Inventory Demand` tab (empty state, normal forecast, insufficient-data explanation, RBAC/isolation, zero console/page/HTTP errors)
- `PHASE_5_3_ARCHITECTURE.md`, `PHASE_5_3_IMPLEMENTATION_REPORT.md`, `PHASE_5_3_FINAL_VERIFICATION.md`

## 2. Files Modified (8)

- `database/schema.sql` (`75 → 78` tables)
- `backend/app/models/predictive.py` (`InventoryDemandForecastRun`, `InventoryDemandForecastPoint`, `InventoryRiskAssessment`)
- `backend/app/models/__init__.py`
- `backend/app/core/scoping.py` (registered 3 new outlet-scoped models)
- `backend/tests/test_query_scoping_guard.py` (synced `SCOPED_MODEL_NAMES`)
- `backend/app/routers/predictive.py` (added `POST /demand`, `GET /demand`, `GET /demand/{id}`, `GET /inventory-risk`)
- `frontend/src/services/predictiveService.js` (added demand & risk client helpers)
- `frontend/src/pages/predictive/PredictiveCenter.jsx` (added **`Inventory Demand`** tab preserving all Phase 5.1 & 5.2 tabs)

## 3. Bug Found & Fixed During Verification

- **`demand_engine.py` active-period sufficiency:** Initial `test_demand_forecast_risk_advisory_safety_and_isolation` caught that a sparse product (only `3` active sale days padded across a `10`-day requested range) passed `len(values) >= 7`. Fixed by also requiring `observed_active_periods >= 4` (daily) / `>= 2` (weekly), keeping sparse products honestly classified as `insufficient_data` while allowing intermittent products (`>= 4` active days with `>= 30%` zero days) to run `croston_sba`.
