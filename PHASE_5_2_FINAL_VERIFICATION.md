# Module 5, Phase 5.2 — Final Verification Report

**Worktree:** `d:\programs\psFranchiseOpsAi-module5`  
**Branch:** `feature/module-5-predictive-intelligence`  
**Base Commit:** `545b0429d8ba8a60986ee7895b6596e8ea8f3a9e`  
**Status:** **PHASE 5.2 COMPLETE — VERIFIED LOCALLY** (no commit, push, PR, merge, or deploy)

---

## 1. Test, Migration & Build Evidence

| Check | Target / Task | Actual Result |
|---|---|---|
| **PostgreSQL 18.4 Migration Drill** | Ephemeral `127.0.0.1:5468` (`task-3258`) | **`DRILL_P52=75->75->72->75`** (schema `75`, idempotent reapply x2 `75`, rollback `72`, re-upgrade `75`) |
| **PostgreSQL 18.4 ORM Parity** | `inspect()` vs `Base.metadata` (`task-3258`) | **`ORM_PARITY_DB=75 ORM_PARITY_META=75 SCHEMA_ONLY=[] ORM_ONLY=[] COL_MM=[]`** |
| **PostgreSQL 18.4 Pytest** | `task-3258` (14 tests) | **`14 passed, 0 failed, 0 skipped, 1 warning in 31.95s`** (`PG_M5_52_OK=1`) |
| **SQLite Pytest** | `task-3257` (14 tests) | **`14 passed, 0 failed, 0 skipped, 23 warnings in 7.63s`** |
| **Bandit Security Scan** | `backend/app` (`task-3257`) | **`BANDIT_LL_EXIT=0`** |
| **Frontend Lint / Build / Audit** | `frontend/` (`task-3259`) | `eslint` passed (`0` errors/warnings); `vite build` (`2904` modules, `10.87s`, `PredictiveCenter-CJCQixS3.js 19.92 kB`); `npm audit --omit=dev` → **`found 0 vulnerabilities`** |

Tests executed on both SQLite and PostgreSQL 18.4:
- `tests/test_phase5_2_sales_forecasting.py` (`3/3 passed`)
- `tests/test_phase5_1_predictive_foundation.py` (`4/4 passed`)
- `tests/test_query_scoping_guard.py` (`2/2 passed`)
- `tests/test_ai_forecasting.py` (`5/5 passed`)

---

## 2. Security & Isolation Verification

- Unauthenticated `GET /api/v1/predictive/forecasts` → **`401`**.
- South `outlet_manager` creating forecast or running evaluation for North outlet or `outlet_id=None` → **`403`**.
- South `outlet_manager` reading North forecast detail / points / comparison → **`404`**.
- Invalid forecast ID (`999999`) → **`404`**; invalid weekly horizon (`20 > 12`) → **`400`**.
- Sparse outlet (3 days) returns `insufficient_data` with `0` points and `interval_coverage_pct=None` (never borrows another outlet's data).
- `test_query_scoping_guard.py` passes for all 7 Phase 5.1 + 5.2 outlet-scoped models.

---

## 3. Known Limitations & Remaining Work for Phase 5.3

1. **No tax/refund/cancellation columns on `sales`:** forecasts model `net_sales_total_amount_utc` (`SUM(sales.total_amount)`).
2. **Normal residual interval assumption:** `backtest_residual_normal_sqrt_h` assumes approximately normal, independent, homoscedastic errors; skewed or heavily seasonal short series may exhibit empirical coverage drift.
3. **No Playwright E2E executed for `/app/predictive` yet:** frontend lint, production build, and `npm audit --omit=dev` passed cleanly; browser E2E can be added in Phase 5.3+ or final Module 5 closure.
4. **Branch schema offset:** Module 5 (`67 → 72 → 75`) is isolated from uncommitted Phase 4.9 (`67 → 71`). When merging both later, combine migrations sequentially (`67 → 71 → 79`) and update `.github/workflows/ci.yml`.
5. **Phase 5.3 candidates:** inventory demand forecasting (after evaluating whether a `stock_movements` / daily snapshot ledger is added), scheduled forecast refresh hooks, and realized-vs-forecast accuracy tracking.
