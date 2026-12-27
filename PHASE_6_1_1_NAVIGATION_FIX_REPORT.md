# Phase 6.1.1 — Cross-Center Navigation Diagnosis & Fix Report

**Classification:** **`EXPECTED 404 — TEST CORRECTED`**  
**Worktree:** `d:\programs\psFranchiseOpsAi-integration`  
**Branch:** `feature/phase-6-integrated-platform`  
**Base HEAD:** `545b0429d8ba8a60986ee7895b6596e8ea8f3a9e` (no commit, push, PR, merge, or deployment)

---

## 1. Exact 404 Reproduced

Captured via isolated Playwright probe (`task-3715`, PG 18.4 port `5483`, FastAPI `8026`, Vite `5189`, fresh unseeded DB) using explicit waits:

- **Method & URL:** `GET http://127.0.0.1:8026/api/v1/ai/executive-summary`
- **Status:** `404 Not Found` (3 requests total: initial Dashboard fetch + 2 React Query retries, spilling into step `2_operations_initial`)
- **Response Body:** `{"error":true,"message":"No outlets in scope","path":"/api/v1/ai/executive-summary","request_id":"08b33d0cadb84060"}`
- **Initiating Component:** `Dashboard.jsx` (`summaryQ = useQuery({ queryKey: ["ai", "executive-summary"], queryFn: aiService.executiveSummary })`)
- **Authentication State:** Authenticated (`Authorization: Bearer ...` present)
- **Backend Source:** `backend/app/routers/ai_insights.py` lines `246–255`:
  ```python
  outlets = outlets_q.all()
  if not outlets:
      raise HTTPException(status.HTTP_404_NOT_FOUND, "No outlets in scope")
  ```
- **Operations Center (`/app/operations`) 404s:** **`0`**
- **Predictive Center (`/app/predictive`) & all 9 tabs 404s:** **`0`**

---

## 2. Root Cause Classification

**Category F — Expected 404 caused by an empty test database (zero `Outlet` rows seeded).**

The Phase 2 `GET /api/v1/ai/executive-summary` endpoint intentionally returns HTTP `404` (`"No outlets in scope"`) when no outlets exist in the authenticated user's scope. In Phase 6.1, the ad-hoc cross-center navigation snippet registered an admin on an empty database without seeding an `Outlet`, causing the Dashboard summary query to return `404` and log console errors during navigation.

No runtime backend code, frontend code, route, proxy config, migration, or authorization rule was defective, and **none were modified**.

---

## 3. Changes Applied

- **Added:** `backend/tests/e2e_browser_phase6_1_cross_center.py` — permanent Playwright regression test that:
  1. Verifies unauthenticated `/app/operations` and `/app/predictive` redirect to `/login` on an isolated `guard_page`.
  2. Seeds a valid `Outlet` record before login.
  3. Authenticates cleanly via `/login`, lands on `/app/dashboard`, and explicitly asserts `GET /api/v1/ai/executive-summary` returns HTTP `200`.
  4. Navigates via sidebar to `/app/operations`, verifies primary content and `GET /api/v1/operations/overview` returns `200`.
  5. Navigates via sidebar to `/app/predictive`, verifies `GET /api/v1/predictive/forecasts` returns `200`, and opens **all 9 phase tabs** (`Sales Forecasting`, `Inventory Demand`, `Forecast Intelligence`, `Prescriptive Intelligence`, `Outcome Intelligence`, `Data Coverage`, `Datasets & Splits`, `Feature Catalog`, `Quality & Evaluations`).
  6. Returns via sidebar to `/app/operations` and verifies `GET /api/v1/operations/overview` returns `200`.
  7. Verifies live WebSocket connections opened (`WS_COUNT=4`), **zero console errors**, **zero page errors**, and **zero unexpected HTTP ≥400 responses**.

No existing runtime files, migrations, or source worktrees were modified.

---

## 4. Verification Matrix

### Newly Executed (Isolated PG 18.4)
| Test | Result | Evidence |
| --- | --- | --- |
| `backend/tests/e2e_browser_phase6_1_cross_center.py` | **PASS** | `PLAYWRIGHT_P611_CROSS_CENTER=PASS WS_COUNT=4`, `E2E_P611_NAV_EXIT=0` (`task-3747`, port `5487`) |
| `backend/tests/e2e_browser_phase4_9.py` | **PASS** | `PLAYWRIGHT_P49_E2E=PASS`, `WS_CONNECTIONS=4 WS_FRAMES=13 WS_INCIDENT_EVENT=True`, `E2E_P49_EXIT=0` (`task-3726`) |
| `backend/tests/e2e_browser_phase5_5.py` | **PASS** | `PLAYWRIGHT_P55_E2E=PASS`, `E2E_P55_EXIT=0` (`task-3726`) |
| `backend/tests/e2e_browser_phase5_6.py` | **PASS** | `PLAYWRIGHT_P56_E2E=PASS`, `E2E_P56_EXIT=0` (`task-3726`) |

### Reused from Phase 6.1 (Zero Runtime Backend/Frontend Changes)
- Frontend ESLint: **0 errors, 0 warnings** (`LINT_EXIT=0`)
- Vite production build: **`BUILD_EXIT=0`** (`OperationsCenter-B1Rev8Yd.js 18.42 kB`, `PredictiveCenter-Clbp2CUC.js 63.61 kB`, `9.50s`)
- Frontend `npm audit --omit=dev`: **`found 0 vulnerabilities`**
- Full integrated SQLite suite: **`191 passed, 2 skipped, 30 warnings in 180.32s`** (`FULL_SQLITE_EXIT=0`)
- Full integrated PG 18.4 suite: **`191 passed, 2 skipped, 30 warnings in 176.84s`** (`FULL_PG_EXIT=0`)
- PG 18.4 migration drill & ORM parity: **`67->71->76->79->82->85->88->91`**, **`91 == 91`**
- Bandit: **`BANDIT_EXIT=0`**

---

## 5. Remaining Limitations
- **Inherited CVE (unsuppressed):** `pillow 13.0.0` (`CVE-2026-137940`, no fixed version available; `PIP_AUDIT_EXIT=1`).
- **Not executed locally:** Remote GitHub Actions CI, Docker build, and Redis 7+ multi-worker tests.
- **Note for UX:** On a brand-new unseeded deployment with zero outlets, `GET /api/v1/ai/executive-summary` intentionally returns `404 ("No outlets in scope")`; seeding at least one outlet resolves it normally.
