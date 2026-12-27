# FranchiseOps AI — Phase 6.2: Production Readiness & Release Audit Report

**Final Classification:** **`READY WITH LIMITATIONS`**  
*(Also carries 1 documented inherited security exception: `pillow==13.0.0` / `CVE-2026-137940`, no fixed version published on PyPI yet.)*

**Worktree:** `d:\programs\psFranchiseOpsAi-integration`  
**Branch:** `feature/phase-6-integrated-platform`  
**Base HEAD:** `545b0429d8ba8a60986ee7895b6596e8ea8f3a9e` (no commit, push, PR, merge, or deployment)

---

## 1. Workspace, Branch & Baseline Verification

- **Authoritative workspace:** `d:\programs\psFranchiseOpsAi-integration` (`feature/phase-6-integrated-platform`, HEAD `545b0429d8ba8a60986ee7895b6596e8ea8f3a9e`)
- **Staged files:** `INTEG_STAGED=0`
- **Modified tracked files (`9`):** `.github/workflows/ci.yml`, `backend/app/core/scoping.py`, `backend/app/main.py`, `backend/app/models/__init__.py`, `backend/tests/test_query_scoping_guard.py`, `database/schema.sql`, `frontend/src/components/layout/Sidebar.jsx`, `frontend/src/context/LiveEventsContext.jsx`, `frontend/src/routes/AppRoutes.jsx`
- **Untracked files:** `84` (verified Phase 4.9, Module 5, Phase 6.1, Phase 6.1.1 source, migrations, tests, docs)
- **`.env` files in integration worktree:** `INTEG_BE_ENV=False`, `INTEG_FE_ENV=False`

## 2. Architecture & Integration Baseline
- **Schema count:** **`91` tables** (`67` Phase 4.8 base → `71` Phase 4.9 → `76 → 79 → 82 → 85 → 88 → 91` Module 5).
- **Phase 4.8 `recommendation_outcomes`:** Preserved untouched; Phase 5.6 namespaced under `prescriptive_*`.
- **OpenAPI:** `237` paths (`14` Operations Center, `45` Predictive Center); `predictiveService.js` (`38/38`) and `operationsService.js` (`13/13`) aligned 100%.

## 3. Production Configuration Audit

| Area | Status | Findings |
| --- | --- | --- |
| Production `SECRET_KEY` guard | **PASS** | `backend/app/config.py` raises `RuntimeError` in `ENV=production` if default, empty, `replace-this-*`, or `< 32` chars |
| CORS & URLs | **PASS** | Restrictive configurable `FRONTEND_ORIGINS`; `render.yaml` template enforces HTTPS origin |
| Auth & WebSockets | **PASS** | JWT required on API & WS; `wsClient.js` auto-selects `wss://` on `https://`, heartbeat 25s, skips retry on `4401/4429`, dedups by `event_id` |
| DB pooling & scheduler | **PASS** | `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT`, `DB_POOL_RECYCLE`, `DB_CONNECT_TIMEOUT`, `SCHEDULER_ENABLED` configurable |
| Health / readiness | **PASS** | `/health` + `/ready` (real DB `SELECT 1`, scheduler & broker telemetry) |
| Dockerfile | **PASS** | Non-root `appuser`, `--no-cache-dir`, `HEALTHCHECK`, `--proxy-headers`, `--timeout-graceful-shutdown 30` |
| Deployment headers | **PASS** | `frontend/vercel.json` sets `nosniff`, `DENY`, `strict-origin-when-cross-origin`, `Permissions-Policy`, SPA rewrites |
| Secret scan (`backend/app`, `frontend/src`, `frontend/dist`) | **PASS** | `SECRET_SCAN_HITS=[]`, `FRONTEND_DIST_SECRET_LEAKS=[]` |
| `backend/Procfile` note | **INFO** | `release: psql $DATABASE_URL -f ../database/schema.sql` is idempotent; `web:` lacks `--proxy-headers --timeout-graceful-shutdown 30` (minor parity gap with `Dockerfile`) |
| `backend/requirements.txt` vs venv | **PASS** | `REQ_VS_VENV_MISMATCHES=[]`; `package-lock.json` present |

## 4. Docker, Redis & Secret-Scanner Availability
- `docker`: **`NOT_FOUND`** — Docker build/compose/smoke test **`BLOCKED`** locally.
- `redis-server` / `redis-cli`: **`NOT_FOUND`** — Redis 7+ multi-worker verification **`BLOCKED`** locally (`test_redis_multiprocess.py` skipped).
- `gitleaks` / `trufflehog`: **`NOT_FOUND`** — used regex secret scan over `backend/app`, `frontend/src`, `frontend/dist` (`0` hits).

## 5. Complete Verification Table

| Check | Result | Evidence | Classification |
| --- | --- | --- | --- |
| Workspace & protected worktrees | **PASS** | `INTEG_BRANCH=feature/phase-6-integrated-platform`, `HEAD=545b0429`, `INTEG_STAGED=0`, `P49/M5/MAIN/P463` untouched | **NEWLY VERIFIED** |
| Production config & `Procfile`/`render.yaml`/`vercel.json`/`Dockerfile` | **PASS** | Hard `SECRET_KEY` fail-fast, non-root `appuser`, `wss://`, security headers | **NEWLY VERIFIED** |
| Regex secret scan & `frontend/dist` leak check | **PASS** | `SECRET_SCAN_HITS=[]`, `FRONTEND_DIST_SECRET_LEAKS=[]` | **NEWLY VERIFIED** |
| `requirements.txt` vs venv & lockfiles | **PASS** | `HAS_REQ_TXT=True`, `HAS_PKG_JSON=True`, `HAS_PKG_LOCK=True`, `REQ_VS_VENV_MISMATCHES=[]` | **NEWLY VERIFIED** |
| Live PyPI Pillow CVE check | **UNRESOLVED** | `PYPI_PILLOW_LATEST=13.0.0`, `PYPI_PILLOW_13_1_0_EXISTS=False`, `REPORTLAB_PILLOW_REQ=['pillow >=9.0.0']` | **NEWLY VERIFIED** |
| CI workflow static inspection | **PASS (minor gap)** | `CI_YAML_VALID=OK` (6 jobs, `91`-table drill & parity); `playwright-e2e` job does not yet invoke `4.9`, `5.5`, `5.6`, `6.1.1` E2E scripts | **NEWLY VERIFIED** |
| Remote GitHub Actions CI | **NOT RUN** | **`REMOTE CI NOT RUN — BRANCH NOT PUSHED`** | **BLOCKED** |
| Docker build & non-root smoke test | **BLOCKED** | `CMD_docker=NOT_FOUND` | **BLOCKED** |
| Redis 7+ multi-worker verification | **BLOCKED** | `CMD_redis-server=NOT_FOUND` | **BLOCKED** |
| PG 18.4 migration drill & recovery | **PASS** | `COMBINED_SEQ_UP=67->71->76->79->82->85->88->91`, `COMBINED_IDEM=91`, `P49_DRILL=91->87->91`, `M5_DRILL=91->71->91` | **REUSED EVIDENCE** (Phase 6.1) |
| PG 18.4 ORM parity | **PASS** | `ORM_PARITY_DB=91`, `ORM_PARITY_META=91`, `SCHEMA_ONLY=[]`, `ORM_ONLY=[]`, `COL_MM=[]` | **REUSED EVIDENCE** (Phase 6.1) |
| Full integrated SQLite suite (193) | **PASS** | `191 passed, 2 skipped, 30 warnings in 180.32s` (`FULL_SQLITE_EXIT=0`) | **REUSED EVIDENCE** (Phase 6.1) |
| Full integrated PG 18.4 suite (193) | **PASS** | `191 passed, 2 skipped, 30 warnings in 176.84s` (`FULL_PG_EXIT=0`) | **REUSED EVIDENCE** (Phase 6.1) |
| Bandit (`-ll -q`) | **PASS** | `BANDIT_EXIT=0` (0 Medium/High) | **REUSED EVIDENCE** (Phase 6.1) |
| `pip-audit --strict` | **KNOWN FINDING** | `PIP_AUDIT_EXIT=1` — `pillow 13.0.0`, `CVE-2026-137940` (unsuppressed) | **REUSED EVIDENCE** (Phase 6.1) |
| Frontend ESLint | **PASS** | 0 errors, 0 warnings (`LINT_EXIT=0`) | **REUSED EVIDENCE** (Phase 6.1) |
| Frontend Vite build | **PASS** | `OperationsCenter-B1Rev8Yd.js 18.42 kB`, `PredictiveCenter-Clbp2CUC.js 63.61 kB`, `9.50s` | **REUSED EVIDENCE** (Phase 6.1) |
| Frontend `npm audit --omit=dev` | **PASS** | `found 0 vulnerabilities` (`AUDIT_EXIT=0`) | **REUSED EVIDENCE** (Phase 6.1) |
| Playwright E2E — Phase 4.9 | **PASS** | `PLAYWRIGHT_P49_E2E=PASS`, `WS_CONNECTIONS=4 WS_FRAMES=13 WS_INCIDENT_EVENT=True` | **REUSED EVIDENCE** (Phase 6.1.1) |
| Playwright E2E — Phase 5.5 | **PASS** | `PLAYWRIGHT_P55_E2E=PASS` | **REUSED EVIDENCE** (Phase 6.1.1) |
| Playwright E2E — Phase 5.6 | **PASS** | `PLAYWRIGHT_P56_E2E=PASS` | **REUSED EVIDENCE** (Phase 6.1.1) |
| Playwright E2E — Phase 6.1.1 cross-center | **PASS** | `PLAYWRIGHT_P611_CROSS_CENTER=PASS WS_COUNT=4`, `E2E_P611_NAV_EXIT=0` | **REUSED EVIDENCE** (Phase 6.1.1) |

## 6. Pillow `CVE-2026-137940` Status (Honest & Unsuppressed)
- **Dependency path:** `reportlab==4.2.2` (`pillow >=9.0.0`) → `pillow==13.0.0`.
- **Advisory:** `CVE-2026-137940` / `GHSA-rr9w-vmjp-9cg9` (Moderate).
- **Web advisory vs live PyPI:** External advisories list `13.1.0` as the fixed release, **but live PyPI JSON (`https://pypi.org/pypi/pillow/json`) confirms `13.0.0` is still the latest published version (`13.1.0` does NOT exist on PyPI yet)**.
- **Action taken:** No fabricated pin, no suppression, no removal of ReportLab/Pillow. Keep tracked until `pillow>=13.1.0` is actually published on PyPI and verified compatible with `reportlab==4.2.2`.

## 7. Files Changed in Phase 6.2
- **Created:** `PHASE_6_2_PRODUCTION_READINESS_REPORT.md` only.
- **Runtime source/migration/config changes:** **`0`** (no verified production-readiness defect required code modification).

## 8. Cleanup & Preservation Evidence
- Protected worktrees untouched: `P49_HEAD=545b0429`, `M5_HEAD=545b0429`, `MAIN_HEAD=3c41040f`, `P463_HEAD=b12e1a96`.
- Windows PostgreSQL 18 (`5432`): `WIN_PG5432=Running/Automatic` (untouched).
- Temporary PG clusters/services created in Phase 6.2: **`0`**.
- Commit / push / PR / merge / deployment: **NONE performed**.

## 9. Recommended Next Step
When authorized, checkpoint-commit `feature/phase-6-integrated-platform` (excluding `.env`/artifacts), optionally wire `e2e_browser_phase4_9.py`, `5_5.py`, `5_6.py`, and `6_1_cross_center.py` into `.github/workflows/ci.yml`, push the branch to run all 6 remote GitHub Actions jobs (Docker build + live Redis 7+ multi-worker tests), and upgrade to `pillow>=13.1.0` once published on PyPI.
