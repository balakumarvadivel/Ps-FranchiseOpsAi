# FranchiseOps AI — Module 8.1 Security & Isolation Report

**Date:** `2026-12-28`  
**Bandit Result:** `No issues identified.` (`40,682` LOC, `0` High/Medium, `0` `#nosec`, `0` skipped files)

---

## 1. Authentication & Outlet-Level Authorization

All `/api/v1/benchmarking/*` routes enforce:
- **JWT Authentication (`get_current_user`):** Unauthenticated requests return `HTTP 401` (verified on `GET /api/v1/benchmarking/runs`).
- **Role-Based Controls (`require_role`):**
  - `POST /profiles` → `admin` only (`regional_manager` verified `HTTP 403`).
  - `POST /findings/{id}/recommend` and `POST /runs/{id}/orchestrate` → `admin` and `regional_manager` only.
- **Fail-Closed Outlet Scoping (`scoped_outlet_ids`):**
  - `admin`: network-wide authorized scope.
  - `regional_manager`: strictly own assigned `region` (misconfigured account with no region sees `[]` / `403`, never network-wide). Cannot request `region=North` or North outlet IDs (`HTTP 403` verified). Cannot view admin runs containing out-of-region outlets (`HTTP 403` verified).
  - `outlet_manager`: strictly own `outlet_id` (`[]` / `403` if unset). Cannot request peer outlets or view multi-outlet runs (`HTTP 403` verified). Own benchmark returns `scope_type="single_outlet"`, `tier="SINGLE_OUTLET_SCOPE"`, `rank=None` — **never leaks unauthorized peer aggregates**.
  - `GET /runs` filters persisted runs so callers only see runs whose `outlet_ids_json` is a subset of their authorized scope.

## 2. Verified Negative Security Tests (SQLite, PG 18 & Playwright)

- `GET /api/v1/benchmarking/runs` (no token) → **`401`**
- `POST /api/v1/benchmarking/profiles` (`regional_manager`) → **`403`**
- `GET /api/v1/benchmarking/runs/{network_id}` (`regional_manager` South, `outlet_manager` Alpha) → **`403`**
- `GET /api/v1/benchmarking/runs/{network_id}/compare` (`regional_manager` South) → **`403`**
- `POST /api/v1/benchmarking/runs` with North outlet ID (`regional_manager` South) → **`403`**
- `POST /api/v1/benchmarking/runs` with `region="North"` (`regional_manager` South) → **`403`**
- `GET /api/v1/benchmarking/trends?region=North` (`regional_manager` South) → **`403`**
- `POST /api/v1/benchmarking/runs` with Beta outlet ID (`outlet_manager` Alpha) → **`403`** (verified both in pytest and live Playwright E2E)

## 3. Injection, Validation & Governance Controls

- **Zero raw SQL string interpolation:** All queries use parameterized SQLAlchemy ORM expressions.
- **Strict Pydantic validation:** `days` `[1..366]`, `periods` `[2..12]`, `bucket_days` `[7..90]`, `profile_key` regex, `outlet_ids` max length `200`, non-negative weights enforced.
- **Governance preserved:** Benchmarking never directly executes business actions; findings route into `Recommendation` (`risk_class="approval_required"`) or existing Module 7 `OrchestrationCoordinator`, preserving approvals, risk checks, and audit logs.

## 4. Existing Dependency Security Exception (`SEC-EXC-2026-PILLOW-137940`)

- `pillow==13.0.0` (`CVE-2026-137940` / `GHSA-rr9w-vmjp-9cg9`) remains **OPEN**, **unsuppressed**, and **`TEMPORARILY ACCEPTED` through `2027-01-15`** per Module 7.14/7.15 governance records.
- Module 8.1 introduced **zero** new Python or npm dependencies and did **not** modify `requirements.txt`, `package.json`, or `.github/workflows/ci.yml`.
