# Module 8.3 — Security & Isolation Report

---

## 1. Authentication & Authorization Matrix (`/api/v1/strategic-planning`)

All 17 endpoints require a valid JWT (`get_current_user`) and enforce fail-closed outlet/region scoping (`scoped_outlet_ids`).

| Endpoint | Method | Role Restriction | Isolation Check |
| --- | --- | --- | --- |
| `/methodology`, `/capabilities` | GET | Authenticated | Metadata only (no tenant data) |
| `/runs` | POST | Authenticated | `resolve_authorized_outlets` + blocks RM outside own `region` (`403`) |
| `/runs` | GET | Authenticated | Filters to `run.outlet_ids_json ⊆ allowed` |
| `/runs/{run_id}` | GET | Authenticated | `ensure_planning_run_accessible` (`403`/`404`) |
| `/runs/{run_id}/contributions` | GET | Authenticated | `ensure_planning_run_accessible` |
| `/runs/{run_id}/conflicts` | GET | Authenticated | `ensure_planning_run_accessible` |
| `/conflicts/{conflict_id}/resolve` | POST | `admin`, `regional_manager` | `require_role` + `ensure_planning_run_accessible` + `FOR UPDATE` |
| `/runs/{run_id}/strategies` | GET | Authenticated | `ensure_planning_run_accessible` |
| `/runs/{run_id}/constraints` | GET | Authenticated | `ensure_planning_run_accessible` |
| `/plans`, `/plans/{plan_id}` | GET | Authenticated | `ensure_plan_accessible` (`outlet_id ∈ allowed`) |
| `/plans/{plan_id}/submit` | POST | Authenticated | `ensure_plan_accessible` + idempotent `ApprovalRequest` |
| `/plans/{plan_id}/decision` | POST | `admin`, `regional_manager` | `require_role` + self-approval block + `ensure_plan_accessible` |
| `/plans/{plan_id}/outcomes` | POST | `admin`, `regional_manager` | `require_role` + `ensure_plan_accessible` |
| `/scenarios/compare` | POST | Authenticated | Delegates to M8.2 `run_isolated_simulation` (`403` out-of-scope) |
| `/outcomes` | GET | Authenticated | Filters to `outlet_id ∈ allowed` |

### Cross-Scope Leakage Prevention
- Linking M8.1 `BenchmarkRun` and M8.2 `BusinessOptimizationRun` explicitly verifies `run_outlet_ids.issubset(set(allowed_outlet_ids))` for non-admin callers before reading any score.

## 2. Static Security Analysis (Bandit)
- Command: `python -m bandit -r app -ll -f txt` (`task-5270`)
- Result: **`No issues identified.`** (`BANDIT_EXIT=0`)
- Code scanned: **`44,413` LOC**
- High / Medium / Low: **`0` / `0` / `4`**
- `#nosec` suppressions: **`0`**
- Skipped files: **`0`**

## 3. Verified Rejection Paths
- Unauthenticated access to `/methodology` → `401`.
- `outlet_manager` creating a run for another outlet → `403` (pytest + Playwright E2E).
- `regional_manager` creating a run for another region (`North`) → `403`.
- `outlet_manager` resolving a conflict → `403`.
- Double-resolving an already resolved conflict → `409`.
- `outlet_manager` self-approving own submitted plan → `403`.
- Zero `Employee` / `Inventory` mutations during isolated scenario comparison.
