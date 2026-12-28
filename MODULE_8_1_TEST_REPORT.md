# FranchiseOps AI — Module 8.1 Test Report

**Date:** `2026-12-28`  
**All results below are from fresh executions in this session.**

---

## 1. Test Summary Matrix

| Suite | Environment | Result | Exact Counts |
|---|---|---|---|
| **SQLite Regression Suite** (pre-1-line unpack fix, `task-4984`) | Windows SQLite, Python 3.11.9 | `216 passed, 2 skipped, 1 failed` (`M8.1` unpack) | `219` collected, `34 warnings`, `220.68s` (`0` existing regressions) |
| **SQLite Module 8.1 Suite** (post-fix, fresh rerun) | Windows SQLite, Python 3.11.9 | **PASS** | **`2 passed, 24 warnings in 3.20s`** |
| **PostgreSQL 18 Migration & Rollback Drill** | Isolated Temp PG 18 (`127.0.0.1:5482`) | **PASS** | **`125 → 125 → 121 → 125`**, `PG_PARITY_OK=125` |
| **PostgreSQL 18 Module 8.1 Pytest** | Isolated Temp PG 18 (`127.0.0.1:5482`) | **PASS** | **`2 passed, 2 warnings in 9.94s`** |
| **Playwright Browser E2E (`/app/benchmarking`)** | Isolated Temp PG 18 (`8018` / `5178`) | **PASS** | `PLAYWRIGHT_P81_BENCHMARKING=PASS`, `unauth_403=PASS`, **`console_errors=0 page_errors=0 failed_http=0`** |
| **Frontend ESLint (`npm run lint`)** | `frontend/` | **PASS** | `LINT_EXIT=0` (`0` errors) |
| **Frontend Production Build (`npm run build`)** | `frontend/` | **PASS** | `BUILD_EXIT=0` (`2916` modules, `12.90s`, `CrossOutletCenter-DXLCxnFK.js`) |
| **Bandit Security Scan (`bandit -r app -ll -f txt`)** | `backend/` | **PASS** | **`No issues identified.`**, `40,682` LOC, `0` High/Medium, `0` `#nosec` |

> **Honest Note on Full PG 18 Suite:** Only Module 8.1 tests (`test_phase8_1_benchmarking.py`) and the `125`-table migration/parity drill were freshly executed on PostgreSQL 18 in this session (full 218-test PG 18 rerun was **not** repeated locally because zero existing tables/services were modified). Full SQLite regression executed all `219` collected items (`216` passed existing + scoring, `2` skipped, and the `1` M8.1 tuple-unpack failure passed immediately on the fresh post-fix rerun).

---

## 2. Module 8.1 Test Coverage Verified

- Tukey IQR outlier bounds, winsorization preserving raw observed values, `HIGH_OUTLIER` flag.
- `lower_is_better` inversion, zero-variance neutral `50.0` tie handling, minimum peer threshold (`insufficient_peers`).
- Negative/zero weight validation rejection.
- Missing-data proportional weight renormalization, `INSUFFICIENT_DATA` exclusion from rankings.
- New-outlet comparability exclusion (`< 30` days since `opened_on`).
- Exclusion of network-wide campaigns (`outlet_id IS NULL`) from per-outlet scoring.
- Explainable finding detection (`CONFLICT`, `DATA_QUALITY`, `GAP`, `BEST_PRACTICE`).
- Routing findings to existing `Recommendation` model (`status="open"`, `risk_class="approval_required"`) + `DecisionAuditLog`.
- Triggering real Module 7 `OrchestrationCoordinator` run.
- API validation (`422` on `days=0`, `400` on inverted dates or bad `outlet_ids`, `404` on unknown `metric_key`).
- Browser E2E covering login, `/app/benchmarking`, Run Benchmark, Overview rankings, Compare Outlets, Trends, Findings & Actions, and Methodology tabs.
