# Module 8.4 — Test & Verification Report

**Verification Policy:** Targeted verification executed for Module 8.4. **Full PostgreSQL 18 regression suite is deliberately deferred until overall Module 8 completion (Modules 8.3–8.6).**

| Check | Command / Scope | Result | Exact Output & Exit Code |
| --- | --- | --- | --- |
| **Focused SQLite Tests** | `ENV=test pytest tests/test_phase8_4_revenue_intelligence.py tests/test_phase8_3_strategic_planning.py tests/test_phase8_2_optimization.py tests/test_phase8_1_benchmarking.py tests/test_query_scoping_guard.py -v --tb=short` | **PASS** | **`11 passed, 24 warnings in 16.52s`** (`SQLITE_P84_FOCUSED_EXIT=0`, `task-5329`) |
| **Targeted PG 18 Tests** | Isolated PG 18 (`127.0.0.1:5490`), `tests/test_phase8_4_revenue_intelligence.py` | **PASS** | **`2 passed, 1 warning in 7.70s`** (`PG18_P84_FOCUSED_EXIT=0`, `task-5346`) |
| **CI YAML & Step 6 Replay** | Exact `.github/workflows/ci.yml` Step 6 replay (`133` tables, reverse-FK rollbacks incl. M8.4→M5 dependency fix, zero `CASCADE`) | **PASS** | `YAML_VALID=OK JOBS=6 ZERO_CASCADE=OK`, **`EXACT_CI_STEP6_REPLAY=PASS psql_cmds=124 count_checks=47`** (`task-5346`) |
| **Schema / ORM Parity** | SQLAlchemy `inspect(eng)` vs `Base.metadata.tables` | **PASS** | **`PG_MIGRATION_PARITY_OK=133`** (`task-5346`) |
| **Playwright E2E — P8.4** | `backend/tests/e2e_browser_phase8_4_revenue_intelligence.py` (isolated PG 18, ports `8024`/`5184`) | **PASS** | **`PLAYWRIGHT_P84_REVENUE_INTEL=PASS o1=1 o2=2 unauth_403=PASS console_errors=0 page_errors=0 failed_http=0`** (`task-5346`) |
| **Bandit Static Security** | `python -m bandit -r app -ll -f txt` | **PASS** | `No issues identified.`, `45,676` LOC, `0` High / `0` Medium / `4` Low, `0` `#nosec`, `BANDIT_EXIT=0` (`task-5330`) |
| **Frontend ESLint & Build** | `npm run lint` / `npm run build` | **PASS** | `LINT_EXIT=0`, `BUILD_EXIT=0` (`2922` modules, `10.11s`, `RevenueIntelligenceCenter-D12IHCGK.js` `15.93 kB`, `task-5330`) |

### Defect Caught & Fixed During Replay
- `task-5333` caught a real reverse-FK ordering gap in `.github/workflows/ci.yml`: `revenue_scenario_evaluations` references `scenario_simulations`, so the Module 5 rollback drill was updated to drop the 3 Module 8.4 tables first (`133 → 130 → 110 → 130 → 133`, zero `CASCADE`). Fixed and passed cleanly in `task-5346`.

### Deferred / Unavailable
- **Full PG 18 Regression:** Deferred until Module 8 overall completion (Modules 8.3–8.6).
- **Remote CI:** Pending publication (local uncommitted tree).
- **Package manifests:** Unchanged (`SEC-EXC-2026-PILLOW-137940` remains `OPEN` / `TEMPORARILY ACCEPTED` through `2027-01-15`).
