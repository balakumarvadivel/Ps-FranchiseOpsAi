# FranchiseOps AI — Phase 4.8 Final Publication Readiness Audit

**Classification:** **`PUBLICATION READY WITH DOCUMENTED LIMITATIONS`**  
**Repository:** `https://github.com/balakumarvadivel/Ps-FranchiseOpsAi`  
**Local Path:** `d:\programs\psFranchiseOpsAi\franchiseops-ai`  
**Branch:** `feature/phase-4-7-integrations`  
**HEAD:** `a503fc82b151c3bdc6f5d196bf10936956103d52`  
**Audit Date:** 2026-12-27  
**Mode:** Strictly read-only audit (zero source edits, zero Git staging, zero commits/pushes/PRs/merges/deployments)

---

## 1. Executive Decision

Phase 4.8 (4.8.1 → 4.8.8) is **`PUBLICATION READY WITH DOCUMENTED LIMITATIONS`** for a separately authorized selective Git commit/push/PR step.

Why not `PUBLICATION READY — ALL AUDIT CHECKS VERIFIED`? Because four honest, documented external/pre-existing limitations remain:
1. Pre-existing `pillow==13.0.0` advisory (`CVE-2026-137940` / `GHSA-rr9w-vmjp-9cg9`) remains unsuppressed (live PyPI check confirmed latest release is still `13.0.0`).
2. `tests/test_redis_multiprocess.py` skipped locally (`REDIS_URL not set`); Docker CLI is absent on Windows host.
3. Playwright live E2E exited `1` due to one **pre-existing** non-Phase-4.8 console error (`GET /api/v1/marketing/budget-optimization -> 404` when newly created campaigns tie at `0%` ROI); all **8/8** Phase 4.8 functional flows passed.
4. *(Closed in evidence correction)* On SQLite, `tests/test_phase4_8_intelligence.py` (`6` tests) and `tests/test_query_scoping_guard.py` (`2` tests) were freshly re-executed against the **final** Phase 4.8.8 source (`task-2916`, `2026-12-27 05:48:46 UTC`, `8 passed, 0 failed`). No stale Phase 4.8 SQLite evidence gap remains.

---

## 2. Preservation Evidence

| Item | Verified State |
|---|---|
| Active branch | `feature/phase-4-7-integrations` |
| Active HEAD | `a503fc82b151c3bdc6f5d196bf10936956103d52` |
| Git index staged count | `0` (strictly empty) |
| `main` ref | `3c41040f5a89bb6ba7f7c60ec46f88413259e824` (untouched) |
| `franchiseops-ai-p463` worktree HEAD | `b12e1a962ae2929d73d6ed600ee653eab9244ac9` (untouched) |
| `PHASE_4_6_3_FINAL_VERIFICATION_REPORT.md` | Preserved modified (`199` diff lines, untouched by Phase 4.8) |
| Untracked CSVs (`overall_*.csv`) | **`50`** untracked (`+2` tracked = `52` total on disk in `backend/app/generated_reports/`) |
| Untracked screenshots (`p45_*.png`) | **`4`** preserved |
| `.env` files | `backend/.env` (`True`), `frontend/.env` (`True`) — unopened/untouched |
| Windows PostgreSQL 18 (`127.0.0.1:5432`) | `postgresql-x64-18` `Running` (`Automatic`), untouched |
| Temporary PG/E2E ports (`5458–5462`, `8013–8017`, `5176–5180`) | All free (no orphan listeners/processes) |

---

## 3. PostgreSQL 18.4 Test-Count Reconciliation (Exact `item.nodeid` Set Proof)

Collected via pytest collection hook (`reconcile_hook.py`) directly against `backend/tests` and cross-checked with raw task logs (`task-2758.log`, `task-2826.log`).

| Metric | Verified Result |
|---|---:|
| Total repository node IDs collected | `174` |
| Earlier run (`task-2758`, PG 18.4, `127.0.0.1:5458`) passed | `43` |
| Earlier run skipped / failed | `0` / `0` |
| New run (`task-2826`, PG 18.4, `127.0.0.1:5459`) passed | `136` |
| New run skipped / failed | `1` / `0` |
| Overlapping node IDs (`PG1 ∩ PG2`) | **`6`** |
| Unique passing node IDs (`43 + 136 - 6`) | **`173`** |
| Unique skipped node IDs | **`1`** |
| Failed node IDs | **`0`** |
| Missing from union (`174 - |PG1 ∪ PG2|`) | **`0`** |
| Combined classification | **Independently reconciled from exact node IDs & logs** |

**Exact 6 overlapping node IDs (all in `tests/test_phase4_8_intelligence.py`):**
1. `tests/test_phase4_8_intelligence.py::test_autonomy_safety_emergency_halt_and_dry_run_non_mutation`
2. `tests/test_phase4_8_intelligence.py::test_end_to_end_collaboration_conflicts_decisions_and_outcomes`
3. `tests/test_phase4_8_intelligence.py::test_investigation_context_immutability_and_redaction`
4. `tests/test_phase4_8_intelligence.py::test_investigation_lifecycle_transitions_and_delegation_limits`
5. `tests/test_phase4_8_intelligence.py::test_rbac_and_strict_outlet_isolation`
6. `tests/test_phase4_8_intelligence.py::test_reasoning_provider_disabled_by_default_and_ledger`

**Skipped node ID (`PG2` only; `REDIS_IN_PG1=False`, `REDIS_IN_PG2=True`):**
- `tests/test_redis_multiprocess.py` (`REDIS_URL not set — real Redis 7+ multi-process test requires an isolated Redis server.`)

**Evidence origin:** `37` non-overlapping PG Run 1 node IDs reused (unchanged code/fixtures); `137` PG Run 2 node IDs freshly executed in Phase 4.8.8 (`136 passed, 1 skipped`). Exact server version: `PostgreSQL 18.4 on x86_64-windows, compiled by msvc-19.44.35227, 64-bit`. All temporary clusters stopped and deleted cleanly.

---

## 4. SQLite Test-Count Reconciliation (Exact `item.nodeid` Set Proof)

Cross-checked against raw task logs (`task-2713.log`, `task-2757.log`, `task-2916.log`), file modification timestamp (`backend/app/routers/intelligence.py`: `2026-12-25 11:44:03 UTC`), and Phase 4.8.8 workflow test output.

| Run | UTC Timestamp | Collected | Passed | Failed | Skipped | Overlap & Freshness Status |
|---|---|---:|---:|---:|---:|---|
| Run A (`task-2713`, full `tests/` pre-workflow) | `2026-12-25 11:38:23` | `173` | `167` | `4` | `2` | **`163`** non-overlapping passes + **`4`** passes overlapping B/B2 + **`4`** failures overlapping B/B2 + **`2`** skips |
| Run B (`task-2757`, `phase4_8_intelligence` + `query_scoping_guard`) | `2026-12-25 11:39:43` | `8` | `8` | `0` | `0` | **Superseded by Run B2** (ran before `intelligence.py` edit at `11:44:03 UTC`) |
| **Run B2 (`task-2916`, final-source SQLite rerun)** | **`2026-12-27 05:48:46`** | **`8`** | **`8`** | **`0`** | **`0`** | **Fresh final-source run** — overlaps **`4`** Run A passes + **`4`** Run A failures (`0` skips) |
| Run C (Phase 4.8.8 `test_phase4_8_e2e_workflow.py`) | `2026-12-25 11:45` | `1` | `1` | `0` | `0` | **Fresh final-source run** — `0` overlap with `A ∪ B2` |
| **Reconciled Union (`A ∪ B2 ∪ C`)** | — | **`174`** | **`172`** | **`0`** | **`2`** | **`(167 - 4) + 8 + 1 = 163 + 8 + 1 = 172` unique passes** |

**Exact 4 Run A failed node IDs (all caused by `TypeError: 'role_title' is an invalid keyword argument for Employee` in `_seed_two_outlets_with_conflict`; all 4 freshly PASSED in Run B2):**
1. `tests/test_phase4_8_intelligence.py::test_investigation_lifecycle_transitions_and_delegation_limits` — **PASSED** in Run B2 (`task-2916`)
2. `tests/test_phase4_8_intelligence.py::test_end_to_end_collaboration_conflicts_decisions_and_outcomes` — **PASSED** in Run B2 (`task-2916`)
3. `tests/test_phase4_8_intelligence.py::test_autonomy_safety_emergency_halt_and_dry_run_non_mutation` — **PASSED** in Run B2 (`task-2916`)
4. `tests/test_phase4_8_intelligence.py::test_rbac_and_strict_outlet_isolation` — **PASSED** in Run B2 (`task-2916`)

**Exact 4 Run A passing node IDs overlapping Run B2:**
1. `tests/test_phase4_8_intelligence.py::test_investigation_context_immutability_and_redaction` — **PASSED** in Run B2
2. `tests/test_phase4_8_intelligence.py::test_reasoning_provider_disabled_by_default_and_ledger` — **PASSED** in Run B2
3. `tests/test_query_scoping_guard.py::test_every_scoped_model_query_is_scoped_or_allowlisted` — **PASSED** in Run B2
4. `tests/test_query_scoping_guard.py::test_scoped_models_registry_matches_models_with_outlet_id_column` — **PASSED** in Run B2

**Exact 2 unique skipped node IDs (Run A only):**
- `tests/test_phase4_7_hardening.py` (1 PG-only advisory lock test)
- `tests/test_redis_multiprocess.py` (`REDIS_URL not set`)

**SQLite evidence note:** The `163` non-overlapping Run A tests belong to pre-Phase-4.8.8 unchanged code paths (and all `163` were also executed against PostgreSQL 18.4 in `task-2826`). All `9` Phase 4.8 + scoping tests (`8` in Run B2 + `1` in Run C) passed on isolated in-memory SQLite against the **final** Phase 4.8.8 source code.

---

## 5. Source, Security & API Isolation Audit

- **Path discrepancy noted:** The audit prompt referenced `backend/app/api/v1/endpoints/intelligence.py` (`exists=False`); the actual router is **`backend/app/routers/intelligence.py`** (`exists=True`, **`21`** `@router.*` endpoints).
- **Zero unsafe execution primitives:** Regex scan across `backend/app/services/intelligence/*.py`, `backend/app/routers/intelligence.py`, and `backend/app/models/intelligence.py` returned **0** matches for `eval(`, `exec(`, `subprocess`, `os.system`, hardcoded `sk-...` keys, or hardcoded `password=`.
- **Safe defaults confirmed in `backend/app/config.py`:** `LLM_PROVIDER_MODE: str = "disabled"` (line 46), `AUTONOMY_MODE: str = "advisory"` (line 54).
- **Cross-outlet FK isolation confirmed in `backend/app/routers/intelligence.py:616-662`:** `create_outcome_endpoint` applies `apply_outlet_scope()` on `Recommendation` (`recommendation_id`) AND optional `AgentInvestigation` (`investigation_id`), `DecisionReport` (`decision_report_id`), and `ActionRecord` (`action_record_id`). All return identical `HTTP 404` (`"... not found or not authorized"`), preventing cross-outlet resource-existence leakage.
- **Registry & scoping parity:** All `9` outlet-owned Phase 4.8 models registered in both `app/core/scoping.py` and `tests/test_query_scoping_guard.py`.
- **Frontend audit:** No `TODO`/`FIXME`/mock/fake data in `IntelligenceOperationsHub.jsx` or `intelligenceService.js`; only HTML input `placeholder` attributes matched. `dashQ.isError` renders `<ErrorState>` with retry; `OutletAgent.jsx` uses `o.outlet_id ?? o.id`.

---

## 6. Playwright Result Classification

**Classification:** **`8/8 PHASE 4.8 FUNCTIONAL FLOWS PASSED — ONE PRE-EXISTING CONSOLE ERROR`**

- Verified from `task-2856.log` and `p488_be5.err.log`: script exited `1` solely on `AssertionError: Console errors: ['Failed to load resource: the server responded with a status of 404 (Not Found)']`.
- Exact 404 URL: pre-existing `GET /api/v1/marketing/budget-optimization -> 404` (`backend/app/routers/marketing.py:146-153`).
- All 8 Phase 4.8 flows passed live against Chromium + FastAPI + PG 18.4 (`127.0.0.1:5462`, cleaned): (1) login + live WS, (2) deterministic/advisory badges, (3) investigation launch, (4) delegation tasks/findings/evidence provenance, (5) decision report, (6) autonomy dry-run (`DB Mutated: false`), (7) `OutletAgent` diagnostics dropdown, (8) `MarketingAgent` inventory-aware panel.

---

## 7. Security Advisory Status

- **Bandit:** `0 High / 0 Medium / 1 Low` (`19,774` LOC; single pre-existing `B105` in `app/config.py:5`).
- **`npm audit --omit=dev`:** `0 vulnerabilities`.
- **`pip-audit -r requirements.txt`:** `1` pre-existing unsuppressed advisory — **`pillow==13.0.0` (`CVE-2026-137940` / `GHSA-rr9w-vmjp-9cg9`)**. Live PyPI check (`https://pypi.org/pypi/pillow/json`) on 2026-12-27 returned **`13.0.0`** as the latest published release. No suppression, downgrade, or dependency edit applied.

---

## 8. Migration / ORM Evidence

- `database/schema.sql`: **`67`** `CREATE TABLE` statements (unchanged since PG 18.4 drill).
- `database/migrations/phase4_8_intelligence.sql`: **`10`** `CREATE TABLE` statements (unchanged since PG 18.4 drill).
- Reused PG 18.4 migration drill evidence: `67` → idempotent reapply `67` → rollback `57` → re-upgrade `67`; `SCHEMA_ONLY=[]`, `ORM_ONLY=[]`, `COL_MISMATCHES=[]`.

---

## 9. Documentation Consistency Audit

All 4 prior Phase 4.8 reports audited against source code and logs:
- `PHASE_4_8_ARCHITECTURE.md` — accurate (7 agents, 6 actions, 10 new tables, lifecycle, conflict rules).
- `PHASE_4_8_IMPLEMENTATION_REPORT.md` — accurate (21 API endpoints match `@router.*` count; Phase 4.8.8 defects listed).
- `PHASE_4_8_SECURITY_REVIEW.md` — accurate (Pillow unsuppressed, `LLM_PROVIDER_MODE=disabled`, `AUTONOMY_MODE=advisory`).
- `PHASE_4_8_FINAL_VERIFICATION.md` — corrected minor SQLite double-count wording (`"165 + 8"` → `"163 non-overlapping + 8"`).

---

## 10. Proposed Staging Manifest (Dry-Run Only — **31 Files**, Nothing Staged)

### 10.1 Modified Tracked Files (10)
- `backend/app/config.py`
- `backend/app/core/scoping.py`
- `backend/app/main.py`
- `backend/app/models/__init__.py`
- `backend/tests/test_query_scoping_guard.py`
- `database/schema.sql`
- `frontend/src/context/LiveEventsContext.jsx`
- `frontend/src/pages/intelligence-engine/IntelligenceEngine.jsx`
- `frontend/src/pages/marketing-agent/MarketingAgent.jsx`
- `frontend/src/pages/outlet-agent/OutletAgent.jsx`

### 10.2 New Source Files (12)
- `backend/app/models/intelligence.py`
- `backend/app/routers/intelligence.py`
- `backend/app/services/intelligence/__init__.py`
- `backend/app/services/intelligence/autonomy.py`
- `backend/app/services/intelligence/collaboration.py`
- `backend/app/services/intelligence/context.py`
- `backend/app/services/intelligence/decisions.py`
- `backend/app/services/intelligence/marketing_intelligence.py`
- `backend/app/services/intelligence/outlet_intelligence.py`
- `backend/app/services/intelligence/reasoning_provider.py`
- `frontend/src/components/ai/IntelligenceOperationsHub.jsx`
- `frontend/src/services/intelligenceService.js`

### 10.3 New Test Files (3)
- `backend/tests/test_phase4_8_intelligence.py`
- `backend/tests/test_phase4_8_e2e_workflow.py`
- `backend/tests/e2e_browser_phase4_8.py`

### 10.4 Migration File (1)
- `database/migrations/phase4_8_intelligence.sql` *(note: `database/schema.sql` counted under 10.1)*

### 10.5 Phase 4.8 Documentation (5 — incl. this audit report)
- `PHASE_4_8_ARCHITECTURE.md`
- `PHASE_4_8_IMPLEMENTATION_REPORT.md`
- `PHASE_4_8_SECURITY_REVIEW.md`
- `PHASE_4_8_FINAL_VERIFICATION.md`
- `PHASE_4_8_PUBLICATION_READINESS_AUDIT.md`

*(Total proposed staging manifest: `10 + 12 + 3 + 1 + 5 = 31` files — excluding this audit report if desired, `30` files.)*

### 10.6 Explicitly Excluded Files & Reasons
- **`PHASE_4_6_3_FINAL_VERIFICATION_REPORT.md`** — pre-existing unrelated local modification (requires human review; preserve).
- **`50` untracked `backend/app/generated_reports/overall_*.csv`** — local/test-generated report artifacts.
- **`4` untracked `p45_*.png`** — historical Playwright screenshots.
- **`backend/.env`, `frontend/.env`** — secrets/local environment config (never stage).
- **`C:\Users\balak\.gemini\...` scratch scripts/logs** — outside repo.

---

## 11. Explicit Confirmation

No `git add`, `git commit`, `git push`, PR creation, merge, deployment, branch switch, or Phase 4.9 work was performed. The Git index remains empty.
