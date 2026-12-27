# Phase 6.1 — Integration Report

**Worktree:** `d:\programs\psFranchiseOpsAi-integration`  
**Branch:** `feature/phase-6-integrated-platform`  
**Base Commit:** `545b0429d8ba8a60986ee7895b6596e8ea8f3a9e` (uncommitted local integration; no commit/push/PR/merge/deploy)

## 1. Source Worktree Audit & Exclusions
Both source worktrees were verified untouched at `545b0429d8ba8a60986ee7895b6596e8ea8f3a9e` with `0` staged files.

**Excluded from integration worktree:**
- `.env` files (`INTEG_BE_ENV=False`, `INTEG_FE_ENV=False`)
- Local databases, virtual environments, `node_modules` (fresh `npm ci` installed cleanly: `383` packages in `11s`)
- Unrelated Phase 4.9 local edits (`PHASE_4_6_3_FINAL_VERIFICATION_REPORT.md`, `PHASE_4_8_REMOTE_CI_VERIFICATION.md`), generated `overall_*.csv` artifacts, and `p45_*.png` screenshots.

## 2. Shared-File Reconciliation (`7` files)

| File | Resolution |
| --- | --- |
| `backend/app/core/scoping.py` | Imported & registered both Phase 4.9 (`3` outlet-scoped ops models) and Module 5 (`19` outlet-scoped predictive models) in `SCOPED_MODELS` and `nullable_ok` |
| `backend/app/main.py` | Imported and mounted both `operations.router` and `predictive.router` |
| `backend/app/models/__init__.py` | Exported both `app.models.operations` (`4` models) and `app.models.predictive` (`20` models) |
| `backend/tests/test_query_scoping_guard.py` | Combined `SCOPED_MODEL_NAMES` for both Phase 4.9 and Module 5 |
| `database/schema.sql` | Combined base (`67`) + Phase 4.9 (`+4`) + Module 5 (`+20`) = **`91` tables** (`0` duplicates) |
| `frontend/src/components/layout/Sidebar.jsx` | Added `Activity` + `Database` icons and links for both `/app/operations` and `/app/predictive` |
| `frontend/src/routes/AppRoutes.jsx` | Lazy-loaded and registered both `/app/operations` and `/app/predictive` |

## 3. Non-Overlapping Files Integrated
- **Phase 4.9:** `.github/workflows/ci.yml` (updated for `91` tables + Module 5 drill), `backend/app/models/operations.py`, `backend/app/routers/operations.py`, `backend/app/services/operations/`, `backend/tests/test_phase4_9_operations.py`, `backend/tests/e2e_browser_phase4_9.py`, `database/migrations/phase4_9_operations.sql`, `frontend/src/context/LiveEventsContext.jsx`, `frontend/src/pages/operations/`, `frontend/src/services/operationsService.js`, `PHASE_4_9_*.md`.
- **Module 5:** `backend/app/models/predictive.py`, `backend/app/routers/predictive.py`, `backend/app/services/predictive/`, `backend/tests/*phase5_*.py`, `database/migrations/phase5_*.sql`, `frontend/src/pages/predictive/`, `frontend/src/services/predictiveService.js`, `PHASE_5_*.md`, `MODULE_5_*.md`.

## 4. CI Workflow Update (`.github/workflows/ci.yml`)
- Validated YAML syntax (`CI_YAML_VALID=OK`, all 6 jobs present: `backend-postgres-redis`, `backend-security`, `backend-sqlite`, `docker-verify`, `frontend`, `playwright-e2e`).
- Added idempotent `phase5_1..5_6` applications after `phase4_9_operations.sql`.
- Updated table-count assertions to **`91`**, adjusted Phase 4.7/4.8/4.9 rollback drills (`91→83→91`, `91→81→91`, `91→87→91`), added Module 5 rollback drill (`91→71→91`), and updated ORM parity assertion to **`PG_MIGRATION_PARITY_OK=91`**.
- Did **not** suppress `pillow==13.0.0` (`CVE-2026-137940`).

## 5. Known Issues & Limitations
- **Inherited CVE (unsuppressed):** `pip-audit --strict -r requirements.txt` reports **1 known vulnerability**: `pillow 13.0.0` (`CVE-2026-137940`, no fixed version available; `PIP_AUDIT_EXIT=1`).
- **Unidentified console 404 in ad-hoc cross-center nav script:** While all 3 dedicated E2E suites (`4.9`, `5.5`, `5.6`) passed with zero console/HTTP errors and `predictiveService.js` (`38/38`) + `operationsService.js` (`13/13`) match OpenAPI 100%, an ad-hoc authenticated cross-center nav snippet logged one console 404 (*"Failed to load resource: 404"*); the exact URL could not be captured cleanly because the diagnostic probe hung waiting on `networkidle` with the live WebSocket open and was cancelled. Reported honestly as unresolved/unidentified for follow-up.
- **Not executed locally:** Remote GitHub Actions CI, Docker image build, and Redis 7+ multi-worker tests (`test_redis_multiprocess.py` skipped; `1` test skipped in `test_phase4_7_hardening.py`).
