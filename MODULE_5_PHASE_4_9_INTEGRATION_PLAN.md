# Module 5 + Phase 4.9 — Integration & Migration Compatibility Plan

> **Planning Only — Zero Merges or Cross-Worktree Edits Performed.**

Both worktrees branch cleanly from the exact same committed SHA: **`545b0429d8ba8a60986ee7895b6596e8ea8f3a9e`**.

- **Phase 4.9 (`franchiseops-ai`, `feature/phase-4-7-integrations`):** `67 → 71` tables (`+4` tables, `27` indexes).
- **Module 5 (`psFranchiseOpsAi-module5`, `feature/module-5-predictive-intelligence`):** `67 → 87` tables (`+20` tables, `80` indexes).
- **Combined target:** **`91` tables** (`67 + 4 + 20`).

---

## 1. Collision Analysis (Verified by AST & Regex Scan)

### Tables & Indexes — **ZERO Collisions**
- Phase 4.9 adds: `operational_telemetry_events`, `operational_incidents`, `circuit_breaker_states`, `recovery_attempts` (`27` indexes).
- Module 5 adds `20` `predictive_*`, `sales_forecast_*`, `inventory_demand_*`, `inventory_risk_assessments`, `forecast_*`, `prescriptive_*`, `scenario_simulations`, `recommendation_feedback` tables (`80` indexes).
- **`P49_VS_M5_TABLE_OVERLAP = []`**
- **`P49_VS_M5_INDEX_OVERLAP = []`**
- **`P49_HIDDEN_DEPS = []`** (neither module imports the other).

### Exact Shared Tracked Files Requiring Additive Merge (`7` files)

| File | Phase 4.9 Change | Module 5 Change | Risk / Resolution |
| --- | --- | --- | --- |
| `backend/app/core/scoping.py` | `+7` lines (4 ops models) | `+34` lines (20 predictive models) | **Low** — keep both imports, `SCOPED_MODELS` entries, and `nullable_ok` entries |
| `backend/app/main.py` | `+3/-1` (import + `include_router(operations.router)`) | `+3/-1` (import + `include_router(predictive.router)`) | **Low** — keep both routers |
| `backend/app/models/__init__.py` | `+4` lines (export ops models) | `+9` lines (export predictive models) | **Low** — keep both export blocks |
| `backend/tests/test_query_scoping_guard.py` | `+1` line (4 ops model names) | `+7` lines (20 predictive model names) | **Low** — union `SCOPED_MODEL_NAMES` |
| `database/schema.sql` | `+123` lines (4 ops tables appended) | `+581` lines (20 predictive tables appended) | **Low** — append Phase 4.9 block first, then Module 5 block (exact `91` tables) |
| `frontend/src/components/layout/Sidebar.jsx` | `+3/-1` (Operations Center nav link) | `+3/-1` (Predictive Data nav link) | **Low** — keep both nav links |
| `frontend/src/routes/AppRoutes.jsx` | `+2` lines (`/app/operations` route) | `+2` lines (`/app/predictive` route) | **Low** — keep both routes |

### Non-Overlapping Files (Clean Auto-Merge)
- Phase 4.9 only: `.github/workflows/ci.yml` (`+31/-?`), `frontend/src/context/LiveEventsContext.jsx`, `backend/app/models/operations.py`, `backend/app/routers/operations.py`, `backend/app/services/operations/`, `frontend/src/pages/operations/`, `frontend/src/services/operationsService.js`.
- Module 5 only: `backend/app/models/predictive.py`, `backend/app/routers/predictive.py`, `backend/app/services/predictive/`, `frontend/src/pages/predictive/`, `frontend/src/services/predictiveService.js`, `database/migrations/phase5_*.sql`.

---

## 2. Proposed Migration Order & `.github/workflows/ci.yml` Update

**Order (additive, no rebasing required):**
1. Base Phase 4.8 schema (`67` tables)
2. `database/migrations/phase4_9_operations.sql` (`67 → 71`)
3. `database/migrations/phase5_1_predictive_foundation.sql` (`71 → 76`)
4. `database/migrations/phase5_2_sales_forecasting.sql` (`76 → 79`)
5. `database/migrations/phase5_3_inventory_demand.sql` (`79 → 82`)
6. `database/migrations/phase5_4_forecast_governance.sql` (`82 → 85`)
7. `database/migrations/phase5_5_prescriptive_intelligence.sql` (`85 → 88`)
8. `database/migrations/phase5_6_outcome_intelligence.sql` (`88 → 91`)

**CI updates needed in `.github/workflows/ci.yml` (lines `105–155`):**
- Apply `phase5_1..5_6` (×2 for idempotency) after `phase4_9_operations.sql`.
- Update base table-count assertion from `71` to **`91`**.
- Adjust rollback assertions for combined baseline:
  - Phase 4.7 drill: `91 → 91 → 83 → 91`
  - Phase 4.8 drill: `91 → 91 → 81 → 91`
  - Phase 4.9 drill: `91 → 91 → 87 → 91`
  - Module 5 drill: `91 → 91 → 71 → 91`
- Update ORM parity assertion to **`PG_MIGRATION_PARITY_OK=91`**.

---

## 3. Recommended Safe Integration Sequence (When Authorized)

1. Checkpoint-commit Phase 4.9 (excluding generated CSVs, `.env`, screenshots) on its branch.
2. Checkpoint-commit Module 5 on `feature/module-5-predictive-intelligence`.
3. Create a fresh integration branch from Phase 4.9 (do **not** merge directly into `main`).
4. Merge Module 5 into the integration branch, resolving the 7 additive shared files above.
5. Update `.github/workflows/ci.yml` to assert `91` tables and add the Module 5 migration drill.
6. Run on isolated PG 18.4: combined `67 → 71 → 91` drill, ORM parity `91 == 91`, full pytest suite (SQLite + PG 18.4), Bandit, ESLint, Vite build, `npm audit`, and Playwright E2E (`4.9` + `5.5` + `5.6`).
7. Push integration branch and verify all 6 remote GitHub Actions jobs (noting pre-existing `pillow==13.0.0` `CVE-2026-137940`).
