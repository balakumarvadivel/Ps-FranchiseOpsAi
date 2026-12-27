# Module 5 — Integration, Security & Quality Audit

**Overall Classification:** **`READY WITH LIMITATIONS`**  
*(Ready for controlled reconciliation/integration with Phase 4.9; limitations are environment/schema-reality items and one pre-existing third-party Pillow CVE outside Module 5.)*

---

## 1. Phase-by-Phase Audit Status

| Phase | Scope | Schema | Tests (SQLite & PG 18.4) | Status |
| --- | --- | --- | --- | --- |
| **5.1** | Predictive Data Foundation | `67 → 72` | 4/4 passed on both | **PASS** |
| **5.2** | Sales Forecasting Engine | `72 → 75` | 3/3 passed on both | **PASS** |
| **5.3** | Inventory Demand & Stockout Risk | `75 → 78` | 2/2 passed on both | **PASS** |
| **5.4** | Forecast Accuracy & Governance | `78 → 81` | 2/2 passed on both | **PASS** |
| **5.5** | Prescriptive Intelligence & Scenarios | `81 → 84` | 2/2 passed + E2E PASS | **PASS** |
| **5.6** | Outcome Tracking & Business Impact | `84 → 87` | 2/2 passed + E2E PASS | **PASS** |

---

## 2. Cross-Phase Functional Coverage

All 10 steps of the predictive workflow are implemented and verified across SQLite, PostgreSQL 18.4, and Playwright E2E:

1. Historical sales extraction, data quality, leakage-safe splits, and feature catalog (5.1).
2. Multi-model sales forecasting with backtesting, intervals, and baseline fallback (5.2).
3. Intermittent/Croston-SBA inventory demand forecasting and stockout risk assessment (5.3).
4. Completed-period actualization, WAPE/bias monitoring, governance status, and operational drift detection (5.4).
5. Governance-gated, deduplicated prescriptive recommendations with `69.0` cap on uncertain forecasts (5.5).
6. Read-only baseline/optimistic/conservative/custom sales, demand, and inventory scenario simulations (5.5).
7. Non-overlapping pre/post outcome tracking with duplicate prevention (5.6).
8. Unit-safe expected-vs-observed comparison (`unavailable` / `incompatible_units` / `insufficient_observed_data` / `compared`) (5.6).
9. Multi-window sustained-impact and improvement-reversal evaluation (5.6).
10. Effectiveness analytics with explicit denominators excluding unmeasured recommendations (5.6).

Edge cases verified: insufficient data, missing actuals (never treated as zero), zero-baseline & zero-demand handling, intermittent demand, degraded governance suppression, incompatible units, overlapping/inverted dates, repeated evaluation/refresh idempotency, incomplete follow-up windows, reversed & sustained outcomes.

---

## 3. Security & Tenant-Isolation Audit

Static AST audit over `backend/app/routers/predictive.py` and `backend/app/services/predictive/**`:

| Control | Result | Notes |
| --- | --- | --- |
| JWT authentication | **PASS** | `49/49` endpoints require `get_current_user` (`UNAUTHENTICATED_ENDPOINTS=[]`) |
| Outlet / network scoping | **PASS** | `47/49` contain direct `scoped_outlet_ids`/`apply_outlet_scope`; `GET /features` is global read-only catalog; `GET /forecasts/{forecast_id}` delegates to `_get_scoped_forecast()` which enforces scoping internally |
| Static query-scoping guard | **PASS** | `test_query_scoping_guard.py` passed (`2/2`) on both SQLite and PG 18.4 |
| Input validation | **PASS** | `PYDANTIC_MISSING_EXTRA_FORBID=[]` (every request model enforces `extra="forbid"`) |
| Role-based access | **PASS** | Manual outcome observations restricted to `admin`, `regional_manager`, `outlet_manager`; viewer returns `403`; cross-outlet returns `403`/`404` |
| SQL injection | **PASS** | `UNSAFE_DYNAMIC_SQL=[]` (parameterized SQLAlchemy ORM queries only) |
| Operational side effects | **PASS** | `OPERATIONAL_SIDE_EFFECTS=[]` (`0` writes to `sales`, `inventory`, `products`, `purchase_order_drafts`, or Phase 4.4 actions) |
| Bandit (`-ll -q`) | **PASS** | `BANDIT_EXIT=0` (0 Medium/High findings) |
| Frontend audit (`npm audit --omit=dev`) | **PASS** | `0 vulnerabilities` |

### Pre-Existing Security Exception (Outside Module 5)
- **`pillow==13.0.0`** (installed transitively via `reportlab==4.2.2`, verified via `importlib.metadata`): **`CVE-2026-137940` / `GHSA-rr9w-vmjp-9cg9`** (Moderate, unsuppressed). Module 5 did not add or modify `pillow` or `reportlab`.

### First-Admin Registration Guard Confirmed Live
Running `e2e_browser_phase5_6.py` against a database already seeded by `e2e_browser_phase5_5.py` returned HTTP `403` (*"Admin accounts cannot be self-registered once an admin exists"*), confirming that first-admin bootstrap hardening works properly. Running `e2e_browser_phase5_6.py` on its own isolated DB passed cleanly (`PLAYWRIGHT_P56_E2E=PASS`).

---

## 4. Frontend Audit & Small Correction Applied

- **Defect found & fixed:** `OutcomeIntelligenceTab.jsx` formatted `metric_unit === "currency"` with `Number.toLocaleString()` instead of the project's shared INR `currency()` formatter.
- **Minimal fix applied:** Imported `currency` from `../../utils/formatters` and routed `unit === "currency"` through `currency(Number(v))`. Re-verified with ESLint (`0 errors, 0 warnings`), Vite build (`8.24s`), and fresh-DB Playwright E2E (`PLAYWRIGHT_P56_E2E=PASS`).
- **Tab, state & chart health:** All 9 tabs verified in `PredictiveCenter.jsx`; loading (`isLoading`), error (`isError`), empty (`EmptyState`), and `console_calls=0` confirmed across both predictive files.

---

## 5. Known Schema & Environment Limitations

- **Unavailable schema fields (disclosed explicitly, never fabricated):** `stock_movements`, `lead_time_days`, `procurement_cost`, `operating_cost`, `profit_margin`, `returns`, `tax`, `discontinued`, `customer_retention`, `campaign_roi`, `supplier_savings`, `labor_productivity`, and causal control-group attribution.
- **Unverified in local environment:** Remote GitHub Actions CI (no push authorized), Docker container build, and Redis 7+ multi-worker tests (`test_redis_multiprocess.py` skipped; PG advisory-lock test skipped on SQLite only — **runs and passes on PG 18.4**).
- **Pre-existing pytest warnings:** 30 deprecation warnings across the full 189-test suite (Starlette `testclient`/`HTTP_422`/`HTTP_413` and Pydantic v2 class-based `config`).
