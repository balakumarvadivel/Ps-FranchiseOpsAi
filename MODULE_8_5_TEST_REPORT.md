# Module 8.5 — Test & Verification Report

**Verification Policy:** Targeted verification executed for Module 8.5. **Full PostgreSQL 18 regression suite is deliberately deferred until overall Module 8 completion after Module 8.6.**

| Check | Command / Scope | Result | Exact Output & Exit Code |
| --- | --- | --- | --- |
| **Focused SQLite Tests** | `ENV=test pytest tests/test_phase8_5_decision_intelligence.py tests/test_phase8_4_revenue_intelligence.py tests/test_phase8_3_strategic_planning.py tests/test_phase8_2_optimization.py tests/test_phase8_1_benchmarking.py tests/test_query_scoping_guard.py -v --tb=short` | **PASS** | **`13 passed, 24 warnings in 18.43s`** (`SQLITE_P85_FOCUSED_EXIT=0`, `task-5390`) |
| **Targeted PG 18 Tests** | Isolated PG 18 (`127.0.0.1:5491`), `tests/test_phase8_5_decision_intelligence.py` | **PASS** | **`2 passed, 1 warning in 11.61s`** (`PG18_P85_FOCUSED_EXIT=0`, `task-5394`) |
| **CI YAML & Step 6 Replay** | Exact `.github/workflows/ci.yml` Step 6 replay (`136` tables, reverse-FK rollbacks, zero `CASCADE`) | **PASS** | `YAML_VALID=OK JOBS=6 ZERO_CASCADE=OK`, **`EXACT_CI_STEP6_REPLAY=PASS psql_cmds=117 count_checks=39`** (`task-5394`) |
| **Schema / ORM Parity** | SQLAlchemy `inspect(eng)` vs `Base.metadata.tables` | **PASS** | **`PG_MIGRATION_PARITY_OK=136`** (`task-5394`) |
| **Playwright E2E — P8.5** | `backend/tests/e2e_browser_phase8_5_decision_intelligence.py` (isolated PG 18, ports `8025`/`5185`) | **PASS** | **`PLAYWRIGHT_P85_DECISION_INTEL=PASS r1=1 r2=2 unauth_403=PASS console_errors=0 page_errors=0 failed_http=0`** (`task-5394`) |
| **Bandit Static Security** | `python -m bandit -r app -ll -f txt` | **PASS** | `No issues identified.`, `46,795` LOC, `0` High / `0` Medium / `4` Low, `0` `#nosec`, `BANDIT_EXIT=0` (`task-5391`) |
| **npm audit (prod)** | `npm audit --omit=dev` | **PASS** | `found 0 vulnerabilities` (`NPM_AUDIT_PROD_EXIT=0`, `task-5391`) |
| **Frontend ESLint & Build** | `npm run lint` / `npm run build` | **PASS** | `LINT_EXIT=0`, `BUILD_EXIT=0` (`2924` modules, `9.86s`, `DecisionIntelligenceCenter-BZkjtUVU.js` `11.86 kB`, `task-5391`) |

### Deferred / Retained
- **Full PG 18 Regression:** Deferred until after Module 8.6.
- **Remote CI:** Pending publication (local uncommitted tree).
- **`SEC-EXC-2026-PILLOW-137940`:** Remains `OPEN` / `TEMPORARILY ACCEPTED` through `2027-01-15`.
