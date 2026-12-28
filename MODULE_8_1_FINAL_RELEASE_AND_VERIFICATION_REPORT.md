# FranchiseOps AI — Module 8.1 Final Release & Verification Report

**Date:** `2026-12-28`  
**Worktree:** `d:\programs\psFranchiseOpsAi-module7`  
**Branch:** `feature/module-7-agentic-automation`  
**Published Baseline HEAD:** `4c47ee3aa263601f05871fcc99932f85ccc3e459` *(no commit, push, PR, merge, or deployment performed)*  
**Final Classification:** **`LOCALLY VERIFIED — REMOTE CI PENDING`**

> **Governance & Production Readiness Notice:** All local Module 8.1 verification gates passed with zero failures. However, changes are local-only (not pushed to GitHub Actions yet), and inherited exception `SEC-EXC-2026-PILLOW-137940` (`pillow==13.0.0`, `CVE-2026-137940`) remains **OPEN / unsuppressed / `TEMPORARILY ACCEPTED` through `2027-01-15`**. Do NOT claim production readiness solely from functional test passes.

---

## 1. Final Architecture & Reuse Summary

Module 8.1 delivers **Cross-Outlet Intelligence & Benchmarking Foundation** as a cohesive additive layer (`121 → 125` tables):
- **Reused Data Models:** `Outlet`, `Sale`, `Product`, `Payroll`, `Inventory`, `Employee`, `Attendance`, `Shift`, `Audit`, `OperationalIncident`, `MarketingCampaign`.
- **Reused Auth & Scoping:** `get_current_user`, `require_role`, fail-closed `scoped_outlet_ids`.
- **Reused Module 7 Infrastructure:** `OrchestrationCoordinator` (idempotently linked via `orchestration_run_id`), `Recommendation` (`status="open"`, `risk_class="approval_required"`), and append-only `record_audit_event` (`DecisionAuditLog`).
- **New Tables (`phase8_1_cross_outlet_benchmarking.sql`):** `benchmark_profiles`, `benchmark_runs`, `benchmark_outlet_scores`, `benchmark_findings`.
- **New APIs (`/api/v1/benchmarking`):** `/methodology`, `/profiles` (GET/POST), `/runs` (POST/GET), `/runs/{id}` (GET), `/runs/{id}/compare`, `/runs/{id}/metrics/{key}`, `/runs/{id}/findings`, `/findings/{id}/recommend`, `/runs/{id}/orchestrate`, `/trends`.
- **New UI (`/app/benchmarking` — "Cross-Outlet Intel"):** 5 tabs (`Overview & Rankings`, `Compare Outlets`, `Trends`, `Findings & Actions`, `Methodology`), real backend `recharts` visualizations, zero mock data.

---

## 2. Defects Identified & Fixed During Finalization

1. **Idempotency hardening in `trigger_orchestration_for_run` (`backend/app/services/benchmarking/engine.py`):** Added early return when `bm_run.orchestration_run_id` is already linked and avoided re-executing non-`PLANNED` orchestration runs (preventing `OrchestrationConflictError` on duplicate POSTs). Returns `reused: true` idempotently.
2. **Prior M8.1 fixes retained & verified across full suites:** `orch_run, created = coordinator.create_run(...)` tuple unpack; `record_audit_event` / `Recommendation` signature alignment; frontend `KPICard` / `EmptyState` / `StatusBadge` prop alignment.
3. **CI integration gap closed (`.github/workflows/ci.yml`):** Added `phase8_1_cross_outlet_benchmarking.sql` (applied twice for idempotency), updated all table-count assertions `121 → 125` (preserving reverse-FK rollback ordering for Phase 4.8 and Phase 7.3), added Module 8.1 rollback drill (`125 → 125 → 121 → 125`) and combined `125 → 91 → 125` drill, updated `PG_MIGRATION_PARITY_OK=125`, and added `e2e_browser_phase8_1_benchmarking.py` to Playwright CI.

---

## 3. Fresh Verification Evidence Matrix (All Executed `2026-12-28`)

| Verification Gate | Environment | Evidence Type | Status | Exact Result |
|---|---|---|---|---|
| **Full SQLite Regression Suite** | Windows SQLite, Python 3.11.9 | Fresh local | **PASS** | **`218 passed, 2 skipped, 0 failed, 35 warnings in 223.89s`** (`220` collected) |
| **Full PostgreSQL 18 Regression Suite** | Isolated Temp PG 18 (`127.0.0.1:5484`) | Fresh local | **PASS** | **`219 passed, 0 failed, 13 warnings in 1087.69s (0:18:07)`** (`--ignore=tests/test_redis_multiprocess.py`) |
| **Exact `ci.yml` Step 6 Replay & Parity** | Isolated Temp PG 18 (`127.0.0.1:5483`) | Fresh local | **PASS** | `YAML_VALID=OK JOBS=6 ZERO_CASCADE=OK`; **`EXACT_CI_STEP6_REPLAY=PASS psql_cmds=92 count_checks=34`**; **`PG_MIGRATION_PARITY_OK=125`** |
| **Playwright E2E (`/app/benchmarking`)** | Isolated Temp PG 18 (`8019` / `5179`) | Fresh local | **PASS** | **`PLAYWRIGHT_P81_BENCHMARKING=PASS o1=1 o2=2 unauth_403=PASS console_errors=0 page_errors=0 failed_http=0`** |
| **Frontend ESLint (`npm run lint`)** | `frontend/` | Fresh local | **PASS** | `LINT_EXIT=0` (`0` errors) |
| **Frontend Production Build (`npm run build`)** | `frontend/` | Fresh local | **PASS** | `BUILD_EXIT=0` (`2916` modules, `9.57s`, `CrossOutletCenter-DXLCxnFK.js`) |
| **Frontend `npm audit --omit=dev`** | `frontend/` | Fresh local | **PASS** | **`found 0 vulnerabilities`** (`EXIT=0`) |
| **Frontend `npm audit` (incl. dev deps)** | `frontend/` | Fresh local | **INFO** | `6` dev-only advisories (`3 moderate, 1 high, 2 critical`) |
| **Bandit Security Scan (`-r app -ll -f txt`)** | `backend/` | Fresh local | **PASS** | **`No issues identified.`** (`40,697` LOC, `0` High/Medium, `0` `#nosec`) |
| **Remote GitHub Actions (Module 8.1)** | GitHub | Not run | **PENDING** | Local only; awaiting explicit publication authorization |
| **Real Redis 7 Multi-Worker (on M8.1)** | Local Redis absent | Historical M7.12 | **NOT VERIFIED ON M8.1** | Last verified remotely on `4c47ee3` Run `52256257323` (`1 passed`); zero realtime changes in M8.1 |
| **Docker Build & Non-Root Smoke (on M8.1)** | Local Docker absent | Historical M7.12 | **NOT VERIFIED ON M8.1** | Last verified remotely on `4c47ee3` Run `52256257323` (`success`); zero Dockerfile/dep changes in M8.1 |

---

## 4. Mathematical, Security & Isolation Verification

- **Mathematical Edge Cases Tested (`test_phase8_1_benchmarking.py`):** Tukey IQR outlier winsorization (preserves raw values, flags `HIGH_OUTLIER`), `lower_is_better` inversion, zero-variance / all-zero ties (`50.0`, never missing), negative valid values (e.g. `-50%` campaign ROI), minimum peer threshold (`insufficient_peers`), invalid negative/zero weights rejected, **all metrics missing** (`composite=None`, `completeness=0.0`, `INSUFFICIENT_DATA`, `rank=None`), equal full-metric scores (`AVERAGE`, never misleading `LEADER`/`LAGGING`), `<30d` new outlet exclusion, exclusion of network-wide campaigns (`outlet_id IS NULL`).
- **Negative Auth & Outlet Isolation Tests Verified:** `401` unauthenticated; `403` `POST /profiles` (`regional_manager`); `403` cross-region/cross-outlet `GET /runs/{id}`, `GET /runs/{id}/compare`, manipulated `outlet_ids`, `POST /runs`, `GET /trends`, `POST /findings/{id}/recommend`, and `POST /runs/{id}/orchestrate`; `404` unknown run ID / metric key; `422` `days=0`; `400` inverted dates / bad `outlet_ids`.
- **Idempotency Verified:** Duplicate `POST /findings/{id}/recommend` returns existing `recommendation_id`; duplicate `POST /runs/{id}/orchestrate` returns existing `orchestration_run_id` with `reused=true`.

---

## 5. Dependency Security Exception & Performance Findings

- **`SEC-EXC-2026-PILLOW-137940`:** `pillow==13.0.0` (`CVE-2026-137940` / `GHSA-rr9w-vmjp-9cg9`) remains **OPEN**, **unsuppressed**, and **`TEMPORARILY ACCEPTED` through `2027-01-15`**. Rechecked PyPI on `2026-12-28`: latest is still `13.0.0` (`13.x: ['13.0.0']`). Zero dependency or security-control weakening introduced.
- **Performance Characteristics (Honest Assessment):** `collect_outlet_metrics` executes ~`7`–`8` aggregate SQLAlchemy queries per outlet per benchmark run (no row-level N+1 inside sales/payroll/inventory aggregations). For `compute_trends`, complexity is `O(outlets × periods)` (~`7 * N * P` queries). Suitable for typical franchise networks (`< 50` outlets); for `> 100` outlets, a future optimization should batch aggregations with `GROUP BY outlet_id`. `GET /runs` currently filters authorized runs in Python after fetching ordered rows — acceptable at current scale; future optimization can add a join table or SQL JSON containment filter for large run histories.

---

## 6. Preservation & Publication State

- **Windows PostgreSQL 18 (`5432`):** Untouched (`postgresql-x64-18:Running:Automatic`). All temporary PG clusters (`5483`, `5484`) cleanly stopped and deleted.
- **Protected worktrees:** All unchanged (`integration @ 4265cd7`, `franchiseops-ai @ 545b042`, `module5 @ 545b042`, `p463 @ b12e1a9`).
- **Preserved artifacts:** All `9` original excluded CSVs + `3` test-generated CSVs (`overall_f080dc72.csv`, `overall_8888af2b.csv`, `overall_d4ccbc0d.csv` — `12` untracked CSVs total), all Module 7 reports (`7.11`–`7.14`, `SEC-EXC-2026-PILLOW-137940_DECISION_PACKAGE.md`), and all 5 original Module 8.1 reports preserved intact.
- **Intended publication scope (awaiting explicit authorization):** `6` modified tracked files (`backend/app/main.py`, `backend/app/models/__init__.py`, `database/schema.sql`, `frontend/src/components/layout/Sidebar.jsx`, `frontend/src/routes/AppRoutes.jsx`, `.github/workflows/ci.yml`) + Module 8.1 source, migration, tests, frontend files, and selected Module 8.1 documentation. Exclude all `12` untracked generated CSVs.
- **Module 8.2 status:** Ready to be unblocked **after** authorized publication + remote CI verification of Module 8.1.
