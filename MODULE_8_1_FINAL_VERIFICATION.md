# FranchiseOps AI — Module 8.1 Final Verification Report

**Date:** `2026-12-28`  
**Final Classification:** **`COMPLETE WITH LIMITATIONS`**  
*(All Module 8.1 acceptance criteria pass locally on SQLite, isolated PostgreSQL 18, frontend lint/build, Bandit, and live Playwright E2E. Classified `COMPLETE WITH LIMITATIONS` strictly because full 219-test PG 18 rerun was not repeated after M8.1, CI workflow `.github/workflows/ci.yml` has not yet been updated for `125` tables, changes are unpublished locally, and `SEC-EXC-2026-PILLOW-137940` remains open through `2027-01-15`.)*

---

## 1. Acceptance Criteria Checklist

| # | Criterion | Status | Evidence |
|---|---|---|---|
| 1 | Uses real authorized business data (no fabrication) | **PASS** | `metrics.py` queries `Sale`, `Product`, `Payroll`, `Inventory`, `Employee`, `Attendance`, `Shift`, `Audit`, `OperationalIncident`, `MarketingCampaign`; unavailable metrics disclosed |
| 2 | Transparent, deterministic scoring & tests | **PASS** | `scoring.py` pure math unit tests + `/methodology` endpoint |
| 3 | Missing & unreliable data handled safely | **PASS** | Proportional renormalization, `INSUFFICIENT_DATA`, Tukey IQR outlier protection, `<30d` exclusion |
| 4 | Outlet isolation verified | **PASS** | `401`/`403` verified across admin, regional_manager, outlet_manager (pytest + E2E) |
| 5 | Reuses Module 7 agent infrastructure | **PASS** | `OrchestrationCoordinator`, `Recommendation`, `record_audit_event` reused; zero duplicates |
| 6 | Backend tests pass | **PASS** | Existing regression `216 passed, 2 skipped` + post-fix M8.1 `2 passed` (SQLite) |
| 7 | PostgreSQL 18 & SQLite compatibility verified | **PASS** | `125→125→121→125`, `PG_PARITY_OK=125`, M8.1 PG `2 passed` |
| 8 | Frontend lint & production build pass | **PASS** | `LINT_EXIT=0`, `BUILD_EXIT=0` (`2916` modules) |
| 9 | Relevant Playwright E2E passes | **PASS** | `PLAYWRIGHT_P81_BENCHMARKING=PASS`, `0` console/page/HTTP errors |
| 10 | Existing regression tests pass | **PASS** | `0` regressions across all `216` existing SQLite tests |
| 11 | Complete documentation produced | **PASS** | All 5 `MODULE_8_1_*.md` reports created |
| 12 | No existing work/artifacts damaged | **PASS** | Prior M7 reports, `9` excluded CSVs, protected worktrees, PG `5432` untouched |

---

## 2. Known Limitations

1. **Unavailable Financial Metrics:** `operating_expenses_total` and `net_profit` are unavailable because no general-ledger expense table exists; gross margin and payroll cost ratio are provided instead.
2. **Network Campaign Attribution:** Network-wide campaigns (`outlet_id IS NULL`) are excluded from per-outlet scoring.
3. **CI Workflow Sync (Deferred):** `.github/workflows/ci.yml` was intentionally left untouched during Module 8.1 so existing security/CI verification remains unmodified; before publishing Module 8.1 to GitHub, update `ci.yml` migration drills from `121 → 125` tables and add `phase8_1_cross_outlet_benchmarking.sql` + `e2e_browser_phase8_1_benchmarking.py`.
4. **Full PG 18 Regression Suite:** Only the `125`-table migration drill, parity check, and `test_phase8_1_benchmarking.py` ran on PG 18 locally (full 218-test PG 18 suite should be run prior to PR/merge).
5. **Pre-existing Generated CSV Artifact:** Test run produced `backend/app/generated_reports/overall_f080dc72.csv` (left untouched on disk alongside the 9 previously excluded CSVs; do not stage when committing).
6. **Inherited Security Exception:** `SEC-EXC-2026-PILLOW-137940` (`pillow==13.0.0`, `CVE-2026-137940`) remains `OPEN` / `TEMPORARILY ACCEPTED` through `2027-01-15`.

---

## 3. Recommended Next Phase

1. **Independent Verification & CI Alignment (Module 8.1.1 / Pre-Publication):** Update `.github/workflows/ci.yml` for `125` tables + `phase8_1_cross_outlet_benchmarking.sql` + Playwright E2E, run the full PG 18 suite, and obtain explicit authorization before committing/pushing.
2. **Module 8.2 (After Independent Verification):** Deepen cross-outlet intelligence with peer-group clustering, predictive variance benchmarking (linking Module 5 forecasts to actuals across outlets), and scheduled automated benchmark digests.
