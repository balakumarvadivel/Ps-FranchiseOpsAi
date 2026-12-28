# Module 8.6 — Test Report

**Repository:** `balakumarvadivel/Ps-FranchiseOpsAi`  
**Worktree:** `d:\programs\psFranchiseOpsAi-module7`  
**Branch:** `feature/module-7-agentic-automation`  
**Base Commit (HEAD):** `4c47ee3aa263601f05871fcc99932f85ccc3e459`  
**Schema Version Tested:** `140` tables (full Module 8.1–8.6 chain)  
**Test Execution Mode:** Local uncommitted verification (no commit, push, PR, merge, or deploy)

---

## 1. Focused Module 8.6 Verification (SQLite)

- **Command / Task:** `task-5453` (`tests/test_phase8_6_enterprise_governance.py`)
- **Result:** **`1 passed, 23 warnings in 4.14s`** (`SQLITE_P86_FOCUSED_EXIT=0`)
- **Verified Test Node:** `tests/test_phase8_6_enterprise_governance.py::test_enterprise_governance_policies_evaluation_issues_and_security`
- **Defect Caught & Resolved Before Final Run:** Earlier draft sent `"Dup"` (3 chars `< min_length=5`) to the duplicate resolve endpoint, returning HTTP `422` instead of `409`. Updated the test payload to `"Duplicate resolve attempt."` and re-ran cleanly.

## 2. Full Module 8 SQLite Regression Suite

- **Task:** `task-5456`
- **Result:** **`227 passed, 2 skipped, 0 failed, 35 warnings in 368.94s (0:06:08)`** (`SQLITE_FULL_M8_EXIT=0`, wall `DURATION_SEC=377.6`)
- **Expected Skips (2):**
  1. `tests/test_phase4_7_hardening.py::test_postgres_advisory_lock_multiprocess_contention_and_recovery` (PostgreSQL-only; executed and passed in PG 18 run below)
  2. `tests/test_redis_multiprocess.py::test_real_redis_two_process_fanout_and_isolation` (local Redis 7 server unavailable)

## 3. Full Module 8 Isolated PostgreSQL 18 Regression Suite

- **Task:** `task-5458` (isolated temporary PG 18 cluster on port `5492`; Windows PG `5432` untouched; cleaned up as `ISOLATED_PG18_CLEANED=OK`)
- **CI Workflow Validation:** `YAML_VALID=OK JOBS=6 ZERO_CASCADE=OK`
- **Exact CI Step 6 Replay:** `EXACT_CI_STEP6_REPLAY=PASS psql_cmds=119 count_checks=37`
- **Migration Parity:** `PG_MIGRATION_PARITY_OK=140`
- **Full PG 18 Pytest (`--ignore=tests/test_redis_multiprocess.py`):** **`228 passed, 0 failed, 13 warnings in 5882.96s (1:38:02)`** (`PG18_FULL_EXIT=0`, `DURATION_SEC=5890.38`; elapsed wall-clock included Windows sleep)

## 4. Playwright Browser E2E Matrix (9 Suites)

Executed against isolated PG 18:

| Suite | Task | Result | Key Evidence |
|---|---|---|---|
| P8.6 Enterprise Governance | `task-5458` | **PASS** | `o1=1 o2=2 unauth_403=PASS console_errors=0 page_errors=0 failed_http=0` |
| P8.5 Decision Intelligence | `task-5458` | **PASS** | `r1=1 r2=2 unauth_403=PASS console_errors=0 page_errors=0 failed_http=0` |
| P8.4 Revenue Intelligence | `task-5458` | **PASS** | `o1=1 o2=2 unauth_403=PASS console_errors=0 page_errors=0 failed_http=0` |
| P8.3 Strategic Planning | `task-5458` | **PASS** | `o1=1 o2=2 unauth_403=PASS console_errors=0 page_errors=0 failed_http=0` |
| P8.2 Predictive Optimization | `task-5458` | **PASS** | `o1=1 o2=2 unauth_403=PASS console_errors=0 page_errors=0 failed_http=0` |
| P8.1 Cross-Outlet Benchmarking | `task-5458` | **PASS** | `o1=1 o2=2 unauth_403=PASS console_errors=0 page_errors=0 failed_http=0` |
| P7.6 Agent Governance | `task-5458` | **PASS** | `inventory=SUSPENDED console_errors=0 page_errors=0 failed_http=0` |
| P4.5 Core Approval | `task-5458` | **PASS** | All UI/API/RBAC/audit/WS checks PASS, `console_error_count=0 page_error_count=0 failed_http_count=0` |
| P6.1.1 Cross-Center Nav | `task-5458` → `task-5484` | **PASS (on targeted rerun)** | Timed out transiently in `task-5458` (`Page.expect_response: Timeout 30000ms exceeded`); passed cleanly in isolated rerun `task-5484` (`P611_RERUN_EXIT=0`, `PLAYWRIGHT_P611_CROSS_CENTER=PASS WS_COUNT=4`, `P611_CLEANED=OK`, 31s) |

**Final E2E Coverage Status:** **9 / 9 passed** (8/9 on initial matrix run + 1/1 targeted rerun of transient timeout).

## 5. Security, Static Analysis, Lint & Build (`task-5457`)

| Check | Result | Details |
|---|---|---|
| Bandit | **PASS** (`BANDIT_EXIT=0`) | `No issues identified.`; `47,701` LOC; `0` High / `0` Medium / `4` Low; `0` `#nosec` |
| `pip-audit -r requirements.txt` | **EXCEPTION OPEN** (`PIP_AUDIT_EXIT=1`) | 1 finding: `pillow 13.0.0 CVE-2026-137940` (`GHSA-rr9w-vmjp-9cg9`). Unsuppressed under `SEC-EXC-2026-PILLOW-137940` (expires `2027-01-15`). |
| `npm audit --omit=dev` | **PASS** (`NPM_AUDIT_PROD_EXIT=0`) | `found 0 vulnerabilities` |
| `npm audit` (incl. devDeps) | Informational | `{'info': 0, 'low': 0, 'moderate': 3, 'high': 1, 'critical': 2, 'total': 6}` (dev-only) |
| ESLint | **PASS** (`LINT_EXIT=0`) | Clean |
| Vite Production Build | **PASS** (`BUILD_EXIT=0`) | `2926 modules transformed`, built in `10.90s`; `EnterpriseGovernanceCenter-1kDXGPPW.js` (`10.12 kB`, gzip `3.28 kB`) |

## 6. Known Local Environment Limitations

- `redis-server` and Docker are not available locally; Redis 7 multiprocess fanout and container smoke tests require remote GitHub Actions CI.
- Deprecation warnings observed during pytest (`StarletteDeprecationWarning` for `httpx`/`HTTP_422_UNPROCESSABLE_ENTITY`/`HTTP_413_REQUEST_ENTITY_TOO_LARGE` and Pydantic V2 class-based `config`) are pre-existing non-blocking warnings.
