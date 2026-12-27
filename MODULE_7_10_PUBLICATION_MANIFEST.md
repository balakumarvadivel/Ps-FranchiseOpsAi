# FranchiseOps AI — Module 7.10: Exhaustive Publication Manifest

**Date:** 2026-12-27  
**Worktree:** `d:\programs\psFranchiseOpsAi-module7`  
**Branch:** `feature/module-7-agentic-automation`  
**HEAD:** `4265cd7c5e7e644697c9685d1f7fd2fdb9094f60`  
**Total Intended Publication Files:** **`110`** (`7` modified tracked + `103` new files, including these 2 Module 7.10 reports)  
**Total Excluded Files (Preserved on Disk):** **`9`** untracked generated CSV artifacts

---

## Summary by Category

| Category | Description | Count | Publish? |
| --- | --- | --- | --- |
| **A** | Required Module 7 application source (backend) | `51` (`3` modified + `48` new) | **YES** |
| **B** | Required database migrations and schema | `7` (`1` modified + `6` new) | **YES** |
| **C** | Required frontend source | `9` (`2` modified + `7` new) | **YES** |
| **D** | Required automated tests (SQLite/PG + Playwright E2E) | `12` (new) | **YES** |
| **E** | Required CI/CD configuration | `1` (modified) | **YES** |
| **F** | Required project documentation & phase/release reports | `30` (new, incl. 2 M7.10 reports) | **YES** |
| **G** | Generated reports and CSV artifacts (untracked) | `9` | **NO (EXCLUDED)** |
| **H** | Temporary files/scripts/logs/caches | `0` (gitignored / in scratch dir) | **NO** |
| **I** | Sensitive config / `.env` files | `0` (gitignored / none untracked) | **NO** |
| **J** | Unrelated or unexplained files | `0` | **NO** |

*(Note: 2 additional CSVs — `overall_ca84959b.csv` and `overall_e478d61f.csv` — are already tracked in base commit `4265cd7` and remain untouched.)*

---

## 1. Intended Publication Files (`110` Total)

### Category A — Backend Application Source (`51`: `3` Modified + `48` New)
- `backend/app/agents/runtime.py` (`M`) — Governance gate in `run_agent()` + cold-start `IntegrityError` guard in `ensure_agents_seeded()`
- `backend/app/main.py` (`M`) — Mounts Module 7 routers (`orchestration`, `collaboration`, `learning`, `risk_autonomy`, `governance_eval`)
- `backend/app/models/__init__.py` (`M`) — Exports Module 7 ORM models
- `backend/app/models/orchestration.py` (`??`) — P7.1/7.2 models
- `backend/app/models/collaboration.py` (`??`) — P7.3 models
- `backend/app/models/learning.py` (`??`) — P7.4 models
- `backend/app/models/risk_autonomy.py` (`??`) — P7.5 models
- `backend/app/models/governance_eval.py` (`??`) — P7.6 models
- `backend/app/routers/orchestration.py` (`??`) — P7.1/7.2 API router
- `backend/app/routers/collaboration.py` (`??`) — P7.3 API router
- `backend/app/routers/learning.py` (`??`) — P7.4 API router
- `backend/app/routers/risk_autonomy.py` (`??`) — P7.5 API router
- `backend/app/routers/governance_eval.py` (`??`) — P7.6 API router
- `backend/app/schemas/orchestration.py` (`??`) — P7.1/7.2 Pydantic schemas
- `backend/app/schemas/collaboration.py` (`??`) — P7.3 Pydantic schemas
- `backend/app/schemas/learning.py` (`??`) — P7.4 Pydantic schemas
- `backend/app/schemas/risk_autonomy.py` (`??`) — P7.5 Pydantic schemas
- `backend/app/schemas/governance_eval.py` (`??`) — P7.6 Pydantic schemas
- `backend/app/services/orchestration/__init__.py` (`??`)
- `backend/app/services/orchestration/aggregator.py` (`??`)
- `backend/app/services/orchestration/conflicts.py` (`??`)
- `backend/app/services/orchestration/coordinator.py` (`??`)
- `backend/app/services/orchestration/dependencies.py` (`??`)
- `backend/app/services/orchestration/execution_manager.py` (`??`)
- `backend/app/services/orchestration/planner.py` (`??`)
- `backend/app/services/orchestration/proposals.py` (`??`)
- `backend/app/services/orchestration/registry.py` (`??`)
- `backend/app/services/orchestration/resolution.py` (`??`)
- `backend/app/services/orchestration/state_machine.py` (`??`)
- `backend/app/services/orchestration/validator.py` (`??`)
- `backend/app/services/collaboration/__init__.py` (`??`)
- `backend/app/services/collaboration/aggregator.py` (`??`)
- `backend/app/services/collaboration/context.py` (`??`)
- `backend/app/services/collaboration/lifecycle.py` (`??`)
- `backend/app/services/collaboration/manager.py` (`??`)
- `backend/app/services/collaboration/policies.py` (`??`)
- `backend/app/services/collaboration/protocol.py` (`??`)
- `backend/app/services/learning/__init__.py` (`??`)
- `backend/app/services/learning/evaluation.py` (`??`)
- `backend/app/services/learning/feedback.py` (`??`)
- `backend/app/services/learning/governance.py` (`??`)
- `backend/app/services/learning/outcomes.py` (`??`)
- `backend/app/services/learning/profiles.py` (`??`)
- `backend/app/services/risk_autonomy/__init__.py` (`??`)
- `backend/app/services/risk_autonomy/assessment.py` (`??`)
- `backend/app/services/risk_autonomy/controls.py` (`??`)
- `backend/app/services/risk_autonomy/decision.py` (`??`)
- `backend/app/services/risk_autonomy/policies.py` (`??`)
- `backend/app/services/governance_eval/__init__.py` (`??`)
- `backend/app/services/governance_eval/evaluator.py` (`??`)
- `backend/app/services/governance_eval/lifecycle.py` (`??`)

### Category B — Database Migrations & Schema (`7`: `1` Modified + `6` New)
- `database/schema.sql` (`M`) — Cumulative 121-table schema (`+30` Module 7 tables)
- `database/migrations/phase7_1_orchestration.sql` (`??`)
- `database/migrations/phase7_2_human_resolution.sql` (`??`)
- `database/migrations/phase7_3_agent_collaboration.sql` (`??`)
- `database/migrations/phase7_4_adaptive_learning.sql` (`??`)
- `database/migrations/phase7_5_risk_autonomy.sql` (`??`)
- `database/migrations/phase7_6_agent_governance.sql` (`??`)

### Category C — Frontend Source (`9`: `2` Modified + `7` New)
- `frontend/src/components/layout/Sidebar.jsx` (`M`) — Orchestration navigation item
- `frontend/src/routes/AppRoutes.jsx` (`M`) — `/app/orchestration` route
- `frontend/src/services/orchestrationService.js` (`??`)
- `frontend/src/pages/orchestration/OrchestrationCenter.jsx` (`??`)
- `frontend/src/pages/orchestration/HumanReviewTab.jsx` (`??`)
- `frontend/src/pages/orchestration/CollaborationTab.jsx` (`??`)
- `frontend/src/pages/orchestration/AdaptiveLearningTab.jsx` (`??`)
- `frontend/src/pages/orchestration/RiskAutonomyTab.jsx` (`??`)
- `frontend/src/pages/orchestration/PerformanceGovernanceTab.jsx` (`??`)

### Category D — Automated Tests (`12` New)
- `backend/tests/test_phase7_1_orchestration.py` (`??`)
- `backend/tests/test_phase7_2_human_resolution.py` (`??`)
- `backend/tests/test_phase7_3_collaboration.py` (`??`)
- `backend/tests/test_phase7_4_adaptive_learning.py` (`??`)
- `backend/tests/test_phase7_5_risk_autonomy.py` (`??`) *(includes PG FK fix `ensure_agents_seeded(db)`)*
- `backend/tests/test_phase7_6_governance_eval.py` (`??`)
- `backend/tests/e2e_browser_phase7_1_orchestration.py` (`??`)
- `backend/tests/e2e_browser_phase7_2_human_review.py` (`??`)
- `backend/tests/e2e_browser_phase7_3_collaboration.py` (`??`)
- `backend/tests/e2e_browser_phase7_4_learning.py` (`??`)
- `backend/tests/e2e_browser_phase7_5_autonomy.py` (`??`)
- `backend/tests/e2e_browser_phase7_6_governance.py` (`??`)

### Category E — CI/CD Configuration (`1` Modified)
- `.github/workflows/ci.yml` (`M`) — 6 jobs preserved, 121-table assertions, `P71`–`P76` E2E suites, push trigger includes `feature/module-7-agentic-automation`

### Category F — Documentation & Reports (`30` New)
- `PHASE_7_1_ARCHITECTURE.md`, `PHASE_7_1_IMPLEMENTATION_REPORT.md`, `PHASE_7_1_FINAL_VERIFICATION.md`
- `PHASE_7_2_ARCHITECTURE.md`, `PHASE_7_2_IMPLEMENTATION_REPORT.md`, `PHASE_7_2_FINAL_VERIFICATION.md`
- `PHASE_7_3_ARCHITECTURE.md`, `PHASE_7_3_IMPLEMENTATION_REPORT.md`, `PHASE_7_3_FINAL_VERIFICATION.md`
- `PHASE_7_4_ARCHITECTURE.md`, `PHASE_7_4_IMPLEMENTATION_REPORT.md`, `PHASE_7_4_FINAL_VERIFICATION.md`
- `PHASE_7_5_ARCHITECTURE.md`, `PHASE_7_5_IMPLEMENTATION_REPORT.md`, `PHASE_7_5_FINAL_VERIFICATION.md`
- `PHASE_7_6_ARCHITECTURE.md`, `PHASE_7_6_IMPLEMENTATION_REPORT.md`, `PHASE_7_6_FINAL_VERIFICATION.md`
- `MODULE_7_FINAL_INTEGRATION_REPORT.md`
- `MODULE_7_7_SECURITY_REMEDIATION_REPORT.md`, `MODULE_7_7_POSTGRESQL_VERIFICATION_REPORT.md`, `MODULE_7_7_CI_READINESS_REPORT.md`, `MODULE_7_7_FINAL_RELEASE_READINESS.md`
- `MODULE_7_8_FINAL_CLOSURE_REPORT.md`
- `MODULE_7_9_SECURITY_EXCEPTION_DECISION.md`, `MODULE_7_9_DOCKER_REDIS_VERIFICATION.md`, `MODULE_7_9_REMOTE_CI_REPORT.md`, `MODULE_7_9_FINAL_RELEASE_DECISION.md`
- `MODULE_7_10_PUBLICATION_MANIFEST.md`, `MODULE_7_10_GIT_PUBLICATION_READINESS.md`

---

## 2. Intentionally Excluded Files (`9` Generated CSV Artifacts — Preserved on Disk)

| Relative Path | Git Status | Category | Reason for Exclusion |
| --- | --- | --- | --- |
| `backend/app/generated_reports/overall_0abc7043.csv` | `??` | G | Runtime output from `test_scoping_round2.py`; not source or fixture |
| `backend/app/generated_reports/overall_0ffa02b4.csv` | `??` | G | Runtime output from `test_scoping_round2.py`; not source or fixture |
| `backend/app/generated_reports/overall_57adb74b.csv` | `??` | G | Runtime output from `test_scoping_round2.py`; not source or fixture |
| `backend/app/generated_reports/overall_771559e4.csv` | `??` | G | Runtime output from `test_scoping_round2.py`; not source or fixture |
| `backend/app/generated_reports/overall_901e3389.csv` | `??` | G | Runtime output from `test_scoping_round2.py`; not source or fixture |
| `backend/app/generated_reports/overall_a11be017.csv` | `??` | G | Runtime output from `test_scoping_round2.py`; not source or fixture |
| `backend/app/generated_reports/overall_b7909309.csv` | `??` | G | Runtime output from `test_scoping_round2.py`; not source or fixture |
| `backend/app/generated_reports/overall_d78a252a.csv` | `??` | G | Runtime output from `test_scoping_round2.py`; not source or fixture |
| `backend/app/generated_reports/overall_e28b3b97.csv` | `??` | G | Runtime output from `test_scoping_round2.py`; not source or fixture |

*(Note: `.gitignore` currently lists `backend/generated_reports/` rather than `backend/app/generated_reports/`. Left unmodified as instructed; optional future cleanup recommended.)*
