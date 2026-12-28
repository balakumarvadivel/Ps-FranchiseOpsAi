# Module 8.2 — Security & Isolation Report

**Scope:** Authentication, RBAC, fail-closed outlet scoping, input validation, static analysis (Bandit), dependency audit status, and simulation isolation.

---

## 1. Authentication & Authorization Matrix

All 11 endpoints under `/api/v1/optimization` in [optimization.py](./backend/app/routers/optimization.py) require a valid JWT (`get_current_user`) and enforce `scoped_outlet_ids(current_user, db)`.

| Endpoint | Method | Role Restriction | Outlet Isolation Check |
| --- | --- | --- | --- |
| `/overview` | GET | Authenticated | Filters runs to `run.outlet_ids_json ⊆ allowed`; scopes governance summary |
| `/runs` | POST | Authenticated | `resolve_authorized_outlets` + blocks `regional_manager` outside own `region` (`403`) |
| `/runs` | GET | Authenticated | Filters runs to `run.outlet_ids_json ⊆ allowed` |
| `/runs/{run_id}` | GET | Authenticated | `ensure_run_accessible` (`403` if any outlet outside caller scope) |
| `/outlets/{outlet_id}/workforce-forecast` | GET | Authenticated | `_ensure_outlet_access` (`403`) |
| `/outlets/{outlet_id}/risk` | GET | Authenticated | `_ensure_outlet_access` (`403`) |
| `/runs/{run_id}/materialize-recommendations` | POST | `admin`, `regional_manager` | `require_role` + `ensure_run_accessible` (`403`) |
| `/runs/{run_id}/orchestrate` | POST | `admin`, `regional_manager` | `require_role` + `ensure_run_accessible` (`403`) |
| `/scenarios/simulate` | POST | Authenticated | `_ensure_outlets` against `allowed_outlet_ids` (`403`) |
| `/scenarios` | GET | Authenticated | Filters to `ScenarioSimulation.outlet_id ∈ allowed`; rejects unauthorized query `outlet_id` (`403`) |
| `/governance` | GET | Authenticated | Filters M5 governance/eval/drift/outcome rows to `allowed`; `AgentEvaluationRun` returned to admins only |

### Benchmark Run Cross-Scope Leak Prevention
When linking an M8.1 `BenchmarkRun` during optimization assessment, `run_optimization_assessment` checks `br_set.issubset(set(allowed_outlet_ids))` for non-admin callers before reading any score from that run.

### Verified Rejection Paths
- Unauthenticated `GET /api/v1/optimization/overview` → `401`.
- `outlet_manager` reading another outlet's workforce forecast → `403`.
- `regional_manager` reading another region's risk or creating a run targeting another outlet/region → `403`.
- `regional_manager` / `outlet_manager` reading an admin network run → `403`.
- `regional_manager` attempting `materialize-recommendations` on an admin network run → `403`.
- `outlet_manager` attempting `orchestrate` on an admin network run → `403`.
- `outlet_manager` simulating a scenario for another outlet → `403` (verified in both pytest and Playwright E2E `unauth_403=PASS`).

## 2. Input Validation & Safe Bounds

- Pydantic validation in [optimization.py (schema)](./backend/app/schemas/optimization.py):
  - `horizon_days`: `1..90`
  - `lookback_days`: `7..365`
  - `outlet_ids`: max `200`
  - `scenario_type`: strict regex `^(workforce|inventory_reorder|campaign_budget)$`
  - `scenario_name`: length `2..60`
- Domain bounds in [engine.py](./backend/app/services/optimization/engine.py):
  - `workforce`: `|headcount_delta| <= 50`, `0 <= attendance_target_pct <= 100`
  - `inventory_reorder`: `|stock_adjustment_qty| <= 100000`, `|reorder_threshold_delta_pct| <= 200.0`
  - `campaign_budget`: `0.0 <= budget_multiplier <= 5.0` (verified `budget_multiplier=99.0` → HTTP `400`)

## 3. Production Data Isolation

- Zero raw SQL string interpolation in Module 8.2 code (SQLAlchemy ORM parameterized queries only).
- All what-if simulations persist solely to `scenario_simulations` (`is_simulation_only=True`). Verified zero mutation to `Inventory.quantity` and `Employee` counts across `workforce`, `inventory_reorder`, and `campaign_budget` simulations.
- All materialized recommendations persist with `is_advisory_only=True`.

## 4. Static Security Analysis (Bandit)

Fresh Module 8.2 scan executed locally (`task-5105`):
- Command: `bandit -r app -ll -f txt`
- Result: **`No issues identified.`** (`BANDIT_EXIT=0`)
- Lines scanned: **`42,174` LOC**
- High / Medium issues: **`0` / `0`**
- `#nosec` suppressions added: **`0`**

## 5. Dependency Audit Status

- **Frontend (`npm audit --omit=dev`):** Last verified clean on Module 8.1 (`0` production vulnerabilities; `6` dev-only advisories: `3` moderate, `1` high, `2` critical). Module 8.2 added **zero** frontend or backend package dependencies (`package.json`, `package-lock.json`, `backend/requirements.txt` unchanged).
- **Backend (`pip-audit`):** Not re-run locally during Module 8.2 closure because `backend/requirements.txt` is unchanged. Known sole open finding remains **`pillow==13.0.0` (`CVE-2026-137940` / `GHSA-rr9w-vmjp-9cg9`)**, tracked under active owner-approved exception **`SEC-EXC-2026-PILLOW-137940`** (status `OPEN` / `TEMPORARILY ACCEPTED`, expiry `2027-01-15`).
