# FranchiseOps AI — Module 7.7: PostgreSQL 18.4 Verification Report

**Date:** 2026-12-27  
**Environment:** Isolated temporary PostgreSQL 18.4 cluster on `127.0.0.1:5478` (Windows PG 18 service on port `5432` untouched)  
**Schema:** **`121` tables** (`91` baseline + `30` additive Module 7 tables)

---

## 1. Migration, Rollback & ORM Parity Results

| Check | Result | Exact Output |
| --- | --- | --- |
| Apply `database/schema.sql` | **PASS** | `CHECK_OK schema_apply db=m77_mig_drill tables=121` |
| Phase 7.6 idempotency (`phase7_6_agent_governance.sql` x2) | **PASS** | `CHECK_OK p76_idempotent db=m77_mig_drill tables=121` |
| Phase 7.6 rollback & re-upgrade | **PASS** | `121 → 116 → 121` |
| Combined Phase 7.1–7.6 rollback & re-upgrade | **PASS** | `121 → 91 → 121` |
| SQLAlchemy ORM vs. live PostgreSQL 18.4 parity | **PASS** | **`PG_MIGRATION_PARITY_OK=121`** |

---

## 2. Full PostgreSQL 18.4 Backend Pytest Suite (`217` Collected Items)

- **Command:** `run_m77_full_pg.ps1` → `run_m77_full_pg_pytest.py` (`pytest tests -q --tb=short` against fresh `m77_pytest_pg`)
- **Result:** **`1 failed, 215 passed, 1 skipped, 12 warnings in 743.05s (0:12:23)`** (`PG_PYTEST_EXIT=1`, total wall `747.86s`)
- **Skipped (1):** `tests/test_redis_multiprocess.py` (`REDIS_URL` not set — Redis not installed locally).
- **Notable PG-Only Passes:** All **11/11** tests in `test_phase4_7_hardening.py` passed on real PostgreSQL 18.4 (including the PG advisory-lock concurrency test that skips on SQLite).
- **Sole Failure (Test-Fixture Only — ZERO Application Defects):**
  - Test: `tests/test_phase7_5_risk_autonomy.py::test_execution_gate_idempotency_emergency_stop_approval_only_and_learning`
  - Error: `psycopg2.errors.ForeignKeyViolation: insert or update on table "agent_learning_evaluations" violates foreign key constraint "agent_learning_evaluations_agent_key_fkey" — Key (agent_key)=(inventory) is not present in table "agent_registry".`
  - Root cause: Test inserted directly into `agent_learning_evaluations` without calling `ensure_agents_seeded(db)` first (SQLite leaves FK checks disabled by default; PostgreSQL enforces them).
  - Fix applied: Added `ensure_agents_seeded(db)` inside that test fixture (`backend/tests/test_phase7_5_risk_autonomy.py`, +2 lines; **zero application code modified**).

## 3. Post-Fix Targeted Reruns (Clearly Distinguished from Full Suite)

| Target | Database | Result | Duration |
| --- | --- | --- | --- |
| `tests/test_phase7_5_risk_autonomy.py` | Isolated PG 18.4 (`port 5478`) | **`3 passed, 1 warning`** | `13.97s` |
| `tests/test_phase7_5_risk_autonomy.py` | SQLite | **`3 passed, 23 warnings`** | `6.37s` |

*(Full 217-item PG 18.4 suite was **not** re-run after the 2-line test-fixture edit; full 217-item SQLite suite passed cleanly in Phase 7.6 prior to this fixture-only addition.)*
