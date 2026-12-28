# FranchiseOps AI — Module 8 Selective Git Publication Manifest

**Audit Date:** `2026-12-28`  
**Authorization Status:** **AUDIT ONLY — NO FILES STAGED, COMMITTED, PUSHED, MERGED, OR DEPLOYED**

---

## 1. Repository & Branch Identity

| Field | Verified Value |
|---|---|
| Repository | `https://github.com/balakumarvadivel/Ps-FranchiseOpsAi.git` |
| Worktree Root | `D:/programs/psFranchiseOpsAi-module7` |
| Active Branch | `feature/module-7-agentic-automation` |
| Upstream Tracking Branch | `origin/feature/module-7-agentic-automation` |
| Remote Configuration | `origin` fetch/push → `https://github.com/balakumarvadivel/Ps-FranchiseOpsAi.git` |

## 2. Local vs Remote HEAD Comparison

| Check | Result |
|---|---|
| Local `HEAD` | `4c47ee3aa263601f05871fcc99932f85ccc3e459` |
| Live Remote `HEAD` (`git ls-remote`) | `4c47ee3aa263601f05871fcc99932f85ccc3e459` |
| Local Tracking Ref (`origin/feature/module-7-agentic-automation`) | `4c47ee3aa263601f05871fcc99932f85ccc3e459` |
| Ahead / Behind (`git rev-list --left-right --count`) | `0` ahead / `0` behind (in sync) |
| Remote Advanced? | **No** (matches known published base commit) |
| Staged Files | `0` |
| Modified Tracked Files | `6` |
| Untracked Files (pre-audit) | `138` (plus `2` publication audit reports created by this audit) |

---

## 3. Complete Module 8 File Inventory & Classification

**Summary Totals (Intended Publication Set = `118` files; Optional Audit Reports = `2`):**

| Classification | Count | Included in Proposed Publication? |
|---|---|---|
| `SHARED_MODULE_8_INTEGRATION` (modified tracked) | `5` | **Yes** |
| `CI_REQUIRED` (modified tracked) | `1` | **Yes** |
| `INTENDED_MODULE_8` (new source, migration, UI, tests) | `66` | **Yes** |
| `DOCUMENTATION` (Module 8.1–8.6 + consolidated reports) | `46` | **Yes** |
| **Core Module 8 Publication Total** | **`118`** | **Yes (awaiting user approval)** |
| `DOCUMENTATION` (this audit: manifest + readiness) | `2` | Optional (pending user choice) |
| `USER_DATA_OR_PROTECTED` (M7.11–7.14 & SEC-EXC untracked docs) | `5` | **No (excluded & preserved)** |
| `TEST_ARTIFACT` (untracked generated CSVs) | `17` | **No (excluded & preserved)** |
| `TEST_ARTIFACT` (Playwright PNG screenshots) | `4` | **No (excluded & preserved)** |
| `UNRELATED` (other source/dependency changes) | `0` | N/A |
| `NEEDS_REVIEW` | `0` | N/A *(all `87` non-portable doc links resolved to relative paths — see [MODULE_8_DOCUMENTATION_LINK_CLEANUP_REPORT.md](./MODULE_8_DOCUMENTATION_LINK_CLEANUP_REPORT.md))* |

*(Note: Pre-audit untracked count = `66 + 46 + 5 + 17 + 4 = 138` exact match; modified tracked count = `5 + 1 = 6`.)*

### 3.1 Shared Integration & CI Files (Modified Tracked — 6 files)

| Path | Classification | Purpose |
|---|---|---|
| `backend/app/main.py` | `SHARED_MODULE_8_INTEGRATION` | Registers all 6 Module 8 routers (`benchmarking`, `optimization`, `strategic_planning`, `revenue_intelligence`, `decision_intelligence`, `enterprise_governance`) |
| `backend/app/models/__init__.py` | `SHARED_MODULE_8_INTEGRATION` | Exports all 19 Module 8 ORM model classes |
| `database/schema.sql` | `SHARED_MODULE_8_INTEGRATION` | Canonical 140-table schema (`+545` lines; verified `CREATE TABLE` count = `140`) |
| `frontend/src/components/layout/Sidebar.jsx` | `SHARED_MODULE_8_INTEGRATION` | Adds navigation items for all 6 Module 8 centers |
| `frontend/src/routes/AppRoutes.jsx` | `SHARED_MODULE_8_INTEGRATION` | Adds lazy-loaded routes for all 6 Module 8 centers |
| `.github/workflows/ci.yml` | `CI_REQUIRED` | Adds `phase8_1..phase8_6` migrations, idempotency, reverse-FK zero-`CASCADE` rollback drills, `140`-table parity checks, and P8.1–P8.6 Playwright E2E suites |

*(Diff stat: `6 files changed, 680 insertions(+), 46 deletions(-)`. Zero changes to `backend/requirements.txt`, `frontend/package.json`, or `frontend/package-lock.json`.)*

### 3.2 Module 8.1 — Cross-Outlet Intelligence & Benchmarking (12 code/test + 6 docs)

All classified `INTENDED_MODULE_8`:
- `database/migrations/phase8_1_cross_outlet_benchmarking.sql`
- `backend/app/models/benchmarking.py`
- `backend/app/schemas/benchmarking.py`
- `backend/app/services/benchmarking/__init__.py`
- `backend/app/services/benchmarking/engine.py`
- `backend/app/services/benchmarking/metrics.py`
- `backend/app/services/benchmarking/scoring.py`
- `backend/app/routers/benchmarking.py`
- `backend/tests/test_phase8_1_benchmarking.py`
- `backend/tests/e2e_browser_phase8_1_benchmarking.py`
- `frontend/src/services/benchmarkingService.js`
- `frontend/src/pages/benchmarking/CrossOutletCenter.jsx`

### 3.3 Module 8.2 — Predictive Business Optimization (11 code/test + 7 docs)

All classified `INTENDED_MODULE_8`:
- `database/migrations/phase8_2_predictive_optimization.sql`
- `backend/app/models/optimization.py`
- `backend/app/schemas/optimization.py`
- `backend/app/services/optimization/__init__.py`
- `backend/app/services/optimization/engine.py`
- `backend/app/services/optimization/workforce_risk.py`
- `backend/app/routers/optimization.py`
- `backend/tests/test_phase8_2_optimization.py`
- `backend/tests/e2e_browser_phase8_2_optimization.py`
- `frontend/src/services/optimizationService.js`
- `frontend/src/pages/optimization/PredictiveOptimizationCenter.jsx`

### 3.4 Module 8.3 — Multi-Agent Strategic Planning (11 code/test + 8 docs)

All classified `INTENDED_MODULE_8`:
- `database/migrations/phase8_3_strategic_planning.sql`
- `backend/app/models/strategic_planning.py`
- `backend/app/schemas/strategic_planning.py`
- `backend/app/services/strategic_planning/__init__.py`
- `backend/app/services/strategic_planning/engine.py`
- `backend/app/services/strategic_planning/evaluation.py`
- `backend/app/routers/strategic_planning.py`
- `backend/tests/test_phase8_3_strategic_planning.py`
- `backend/tests/e2e_browser_phase8_3_strategic_planning.py`
- `frontend/src/services/strategicPlanningService.js`
- `frontend/src/pages/strategic-planning/StrategicPlanningCenter.jsx`

### 3.5 Module 8.4 — Revenue & Profitability Optimization (11 code/test + 8 docs)

All classified `INTENDED_MODULE_8`:
- `database/migrations/phase8_4_revenue_profitability.sql`
- `backend/app/models/revenue_intelligence.py`
- `backend/app/schemas/revenue_intelligence.py`
- `backend/app/services/revenue_intelligence/__init__.py`
- `backend/app/services/revenue_intelligence/calculations.py`
- `backend/app/services/revenue_intelligence/engine.py`
- `backend/app/routers/revenue_intelligence.py`
- `backend/tests/test_phase8_4_revenue_intelligence.py`
- `backend/tests/e2e_browser_phase8_4_revenue_intelligence.py`
- `frontend/src/services/revenueIntelligenceService.js`
- `frontend/src/pages/revenue-intelligence/RevenueIntelligenceCenter.jsx`

### 3.6 Module 8.5 — Explainable Business Decision Intelligence (11 code/test + 8 docs)

All classified `INTENDED_MODULE_8`:
- `database/migrations/phase8_5_explainable_intelligence.sql`
- `backend/app/models/decision_intelligence.py`
- `backend/app/schemas/decision_intelligence.py`
- `backend/app/services/decision_intelligence/__init__.py`
- `backend/app/services/decision_intelligence/engine.py`
- `backend/app/services/decision_intelligence/evaluator.py`
- `backend/app/routers/decision_intelligence.py`
- `backend/tests/test_phase8_5_decision_intelligence.py`
- `backend/tests/e2e_browser_phase8_5_decision_intelligence.py`
- `frontend/src/services/decisionIntelligenceService.js`
- `frontend/src/pages/decision-intelligence/DecisionIntelligenceCenter.jsx`

### 3.7 Module 8.6 — Enterprise Optimization Governance & Evaluation (10 code/test + 8 docs)

All classified `INTENDED_MODULE_8`:
- `database/migrations/phase8_6_enterprise_governance.sql`
- `backend/app/models/enterprise_governance.py`
- `backend/app/schemas/enterprise_governance.py`
- `backend/app/services/enterprise_governance/__init__.py`
- `backend/app/services/enterprise_governance/engine.py`
- `backend/app/routers/enterprise_governance.py`
- `backend/tests/test_phase8_6_enterprise_governance.py`
- `backend/tests/e2e_browser_phase8_6_enterprise_governance.py`
- `frontend/src/services/enterpriseGovernanceService.js`
- `frontend/src/pages/enterprise-governance/EnterpriseGovernanceCenter.jsx`

---

## 4. Excluded Files (Unrelated, Protected & Test Artifacts — 26 total)

### 4.1 Excluded Prior Module 7 & Security Exception Untracked Reports (`USER_DATA_OR_PROTECTED` — 5)
- `MODULE_7_11_GIT_PUBLICATION_REPORT.md`
- `MODULE_7_12_CI_REMEDIATION_REPORT.md`
- `MODULE_7_13_SECURITY_REMEDIATION_REPORT.md`
- `MODULE_7_14_SECURITY_EXCEPTION_GOVERNANCE_REPORT.md`
- `SEC-EXC-2026-PILLOW-137940_DECISION_PACKAGE.md`

*(Note: Preserved untouched; can be considered for a separate governance documentation commit if the owner requests.)*

### 4.2 Excluded Untracked Generated CSVs (`TEST_ARTIFACT` — 17)
- `backend/app/generated_reports/overall_0abc7043.csv`
- `backend/app/generated_reports/overall_0ffa02b4.csv`
- `backend/app/generated_reports/overall_241549ce.csv`
- `backend/app/generated_reports/overall_2fa9830c.csv`
- `backend/app/generated_reports/overall_57adb74b.csv`
- `backend/app/generated_reports/overall_771559e4.csv`
- `backend/app/generated_reports/overall_8888af2b.csv`
- `backend/app/generated_reports/overall_901e3389.csv`
- `backend/app/generated_reports/overall_a11be017.csv`
- `backend/app/generated_reports/overall_b5d0a9a0.csv`
- `backend/app/generated_reports/overall_b7909309.csv`
- `backend/app/generated_reports/overall_d284eb2b.csv`
- `backend/app/generated_reports/overall_d3db8c87.csv`
- `backend/app/generated_reports/overall_d4ccbc0d.csv`
- `backend/app/generated_reports/overall_d78a252a.csv`
- `backend/app/generated_reports/overall_e28b3b97.csv`
- `backend/app/generated_reports/overall_f080dc72.csv`

*(Baseline-tracked CSVs untouched: `backend/app/generated_reports/overall_ca84959b.csv`, `backend/app/generated_reports/overall_e478d61f.csv` — total `19` CSVs preserved.)*

### 4.3 Excluded Playwright Screenshots (`TEST_ARTIFACT` — 4)
- `p45_action_completed.png`
- `p45_audit_trail.png`
- `p45_recommendations.png`
- `p45_workflow_paused.png`

---

## 5. Exact Intended Publication Paths (118 core files)

- **Modified tracked (6):** listed in §3.1
- **New source, migration, test, frontend (66):** listed in §3.2–§3.7
- **New Module 8 documentation (46):** listed in §9 below
- **Optional publication-audit docs (2):** `MODULE_8_PUBLICATION_MANIFEST.md`, `MODULE_8_PUBLICATION_READINESS.md` (include only if explicitly selected by user)

## 6. Unrelated Modifications Excluded

- None (`0` unrelated tracked modifications).

## 7. Migration Sequence & Final Schema Count

`121` (Module 7 baseline) → `125` (`phase8_1_cross_outlet_benchmarking.sql`, `+4`) → `126` (`phase8_2_predictive_optimization.sql`, `+1`) → `130` (`phase8_3_strategic_planning.sql`, `+4`) → `133` (`phase8_4_revenue_profitability.sql`, `+3`) → `136` (`phase8_5_explainable_intelligence.sql`, `+3`) → **`140`** (`phase8_6_enterprise_governance.sql`, `+4`).

- `database/schema.sql` `CREATE TABLE` count: **`140`**.
- Exact CI Step 6 replay (`task-5458`): **`EXACT_CI_STEP6_REPLAY=PASS psql_cmds=119 count_checks=37`**.
- ORM/DB parity: **`PG_MIGRATION_PARITY_OK=140`**.
- Rollback drill policy: **Zero `DROP TABLE ... CASCADE`** (`ZERO_CASCADE=OK`); drops execute in strict reverse-FK order (including dropping M8.4 tables before M5 `scenario_simulations` rollback). Note: 10 child-table FK definitions inside `phase8_*.sql` use standard row-level `ON DELETE CASCADE` (not rollback drops).

## 8. CI Workflow Changes (`.github/workflows/ci.yml`)

- YAML valid, **6 jobs**:
  1. `frontend` — `Frontend Lint, Build & Audit`
  2. `backend-security` — `Python Security Scans (Bandit & pip-audit)`
  3. `backend-sqlite` — `Backend SQLite Test Suite`
  4. `backend-postgres-redis` — `PostgreSQL 18 + Real Redis 7 Multi-Worker Verification`
  5. `docker-verify` — `Backend Docker Build & Non-Root Smoke Test`
  6. `playwright-e2e` — `Playwright End-to-End Regression`
- Push branch triggers include `feature/module-7-agentic-automation`.
- All 6 jobs will trigger upon future authorized push to `origin/feature/module-7-agentic-automation`.

## 9. Documentation Inventory (`DOCUMENTATION` — 46 Module 8 files)

- **Module 8.1 (6):** `MODULE_8_1_ARCHITECTURE.md`, `MODULE_8_1_FINAL_RELEASE_AND_VERIFICATION_REPORT.md`, `MODULE_8_1_FINAL_VERIFICATION.md`, `MODULE_8_1_IMPLEMENTATION_REPORT.md`, `MODULE_8_1_SECURITY_AND_ISOLATION_REPORT.md`, `MODULE_8_1_TEST_REPORT.md`
- **Module 8.2 (7):** `MODULE_8_2_ARCHITECTURE.md`, `MODULE_8_2_FINAL_VERIFICATION.md`, `MODULE_8_2_IMPLEMENTATION_REPORT.md`, `MODULE_8_2_OPTIMIZATION_GOVERNANCE.md`, `MODULE_8_2_PREDICTION_METHODOLOGY.md`, `MODULE_8_2_SECURITY_AND_ISOLATION_REPORT.md`, `MODULE_8_2_TEST_REPORT.md`
- **Module 8.3 (8):** `MODULE_8_3_AGENT_COLLABORATION_AND_CONFLICTS.md`, `MODULE_8_3_ARCHITECTURE.md`, `MODULE_8_3_FINAL_VERIFICATION.md`, `MODULE_8_3_GOVERNANCE_AND_APPROVAL.md`, `MODULE_8_3_IMPLEMENTATION_REPORT.md`, `MODULE_8_3_SECURITY_AND_ISOLATION_REPORT.md`, `MODULE_8_3_STRATEGIC_PLANNING_METHODOLOGY.md`, `MODULE_8_3_TEST_REPORT.md`
- **Module 8.4 (8):** `MODULE_8_4_ARCHITECTURE.md`, `MODULE_8_4_FINAL_VERIFICATION.md`, `MODULE_8_4_GOVERNANCE_AND_SECURITY.md`, `MODULE_8_4_IMPLEMENTATION_REPORT.md`, `MODULE_8_4_PROFITABILITY_DATA_AVAILABILITY.md`, `MODULE_8_4_REVENUE_METHODOLOGY.md`, `MODULE_8_4_SCENARIO_SIMULATION.md`, `MODULE_8_4_TEST_REPORT.md`
- **Module 8.5 (8):** `MODULE_8_5_ARCHITECTURE.md`, `MODULE_8_5_CONFIDENCE_AND_UNCERTAINTY.md`, `MODULE_8_5_EVIDENCE_AND_PROVENANCE.md`, `MODULE_8_5_EXPLAINABILITY_METHODOLOGY.md`, `MODULE_8_5_FINAL_VERIFICATION.md`, `MODULE_8_5_GOVERNANCE_AND_SECURITY.md`, `MODULE_8_5_IMPLEMENTATION_REPORT.md`, `MODULE_8_5_TEST_REPORT.md`
- **Module 8.6 (8):** `MODULE_8_6_ARCHITECTURE.md`, `MODULE_8_6_FINAL_VERIFICATION.md`, `MODULE_8_6_GOVERNANCE_POLICY_METHODOLOGY.md`, `MODULE_8_6_GOVERNANCE_RISK_AND_SECURITY.md`, `MODULE_8_6_IMPLEMENTATION_REPORT.md`, `MODULE_8_6_MODEL_AND_OUTCOME_EVALUATION.md`, `MODULE_8_6_OPTIMIZATION_SCORECARD.md`, `MODULE_8_6_TEST_REPORT.md`
- **Consolidated (1):** `MODULE_8_FINAL_COMPLETION_REPORT.md`

## 10. Test Evidence Summary

| Layer | Evidence Type | Result |
|---|---|---|
| SQLite Focused M8.6 (`task-5453`) | Verified Local | `1 passed, 23 warnings in 4.14s` (`EXIT=0`) |
| SQLite Full Suite (`task-5456`) | Verified Local | `227 passed, 2 skipped, 0 failed, 35 warnings in 368.94s` (`EXIT=0`) |
| PostgreSQL 18 Full Suite (`task-5458`) | Verified Local (isolated port `5492`) | `228 passed, 0 failed, 13 warnings in 5882.96s` (`EXIT=0`; Redis test excluded) |
| CI Step 6 Replay (`task-5458`) | Verified Local | `EXACT_CI_STEP6_REPLAY=PASS psql_cmds=119 count_checks=37`, `PG_MIGRATION_PARITY_OK=140` |
| Playwright E2E (`task-5458` + `task-5484`) | Verified Local | `9 / 9 PASS` (`P6.1.1` transient timeout in `task-5458` → `PASS WS_COUNT=4` in `task-5484`) |
| ESLint / Vite Build (`task-5457`) | Verified Local | `LINT_EXIT=0`, `2926 modules transformed`, `BUILD_EXIT=0` |
| Bandit (`task-5457`) | Verified Local | `No issues identified.`, `47,701` LOC, `0` H / `0` M / `4` L, `0` `#nosec` (`EXIT=0`) |
| Redis 7 Multiprocess / Docker Smoke | **Remote CI Only** | Not yet executed for Module 8 (unavailable locally) |
| Remote GitHub Actions (all 6 jobs) | **Not Yet Available** | Pending authorized publication |

## 11. Security Findings

1. **`SEC-EXC-2026-PILLOW-137940` (`OPEN` / `TEMPORARILY ACCEPTED` until `2027-01-15`):**
   - Live PyPI check (`2026-12-28`): latest release still `13.0.0` (no `13.1.0` released).
   - Live OSV check (`GHSA-rr9w-vmjp-9cg9`, modified `2026-12-22T00:45:13.627279936Z`): `last_affected: "13.0.0"`, no fixed version yet.
   - `pip-audit -r requirements.txt` remains **unsuppressed** (`EXIT=1`, expected CI failure until upstream fix releases).
2. **`npm audit --omit=dev`:** **`0` vulnerabilities** (`EXIT=0`).
3. **Full `npm audit` (6 dev-only advisories, none in `dependencies`):**
   - `vite` (`critical`, direct devDep, `<=6.4.5`): dev-server advisories; fix requires **breaking** major upgrade (`vite@8.4.6`, `major=True`).
   - `esbuild` (`moderate`, transitive via `vite`, `<=0.24.2`): dev-server CORS advisory; fix requires `vite@8.4.6` (`major=True`).
   - `cross-spawn` (`critical`, transitive devDep, `7.0.0 - 7.1.0`): Windows batch command/arg injection; `fixAvailable: true`.
   - `source-map-js` (`high`, transitive devDep, `1.0.0 - 1.2.1`): DoS via indexed source maps; `fixAvailable: true`.
   - `postcss-selector-parser` (`moderate`, transitive devDep, `<=6.1.5`): quadratic selector parsing; `fixAvailable: true`.
   - `semver` (`moderate`, transitive devDep, `6.0.0 - 6.3.1`): ReDoS in range parsing; `fixAvailable: true`.
4. **Module 8 Code Scans:** `0` secrets/credentials, `0` debug breakpoints/`console.log`, `0` absolute local paths in all 66 code/migration/test/frontend files.

## 12. Remote CI Requirements

- On push to `feature/module-7-agentic-automation`, all 6 jobs in `.github/workflows/ci.yml` will execute: `frontend`, `backend-security` (expected red on unsuppressed Pillow CVE until `>= 13.1.0`), `backend-sqlite`, `backend-postgres-redis`, `docker-verify`, and `playwright-e2e`.

## 13. Known Limitations

- **Doc Hyperlinks (Cleaned):** Re-audit of the 46 Module 8 markdown reports reconciled the prior `106`-line grep (`25` files) into **`87` actual `file:///` Markdown hyperlinks across `18` files** plus **`22` ordinary explanatory prose lines** mentioning local worktree paths (not hyperlinks; left untouched). All **`87`** hyperlinks were replaced with verified repository-relative links (`./...`); `REPAIRED_LOCAL_LINKS=87`, `UNRESOLVED_LINKS=0`, `LOCAL_FILE_LINKS_REMAINING=0`, `BROKEN_INTERNAL_LINKS=0`. See [MODULE_8_DOCUMENTATION_LINK_CLEANUP_REPORT.md](./MODULE_8_DOCUMENTATION_LINK_CLEANUP_REPORT.md). *(The 2 publication audit reports contained `0` non-portable Markdown hyperlinks.)*
- **Local Infrastructure:** `redis-server` and Docker unavailable locally; verified only in remote CI.
- **No Unrequested Dependency Upgrades:** `backend/requirements.txt`, `frontend/package.json`, and `frontend/package-lock.json` remain untouched.

## 14. Explicit Publication Authorization Boundary

- This manifest authorizes **nothing**. No files have been staged, committed, pushed, merged, or deployed.
- Explicit user approval is required before executing selective staging, commit, push, PR creation, merge, or deployment.
