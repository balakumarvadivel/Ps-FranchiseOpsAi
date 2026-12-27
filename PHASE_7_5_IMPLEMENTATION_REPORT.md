# FranchiseOps AI — Module 7.5: Implementation Report

**Date:** 2026-12-27  
**Worktree:** `d:\programs\psFranchiseOpsAi-module7`  
**Branch:** `feature/module-7-agentic-automation`  
**Base Commit:** `4265cd7c5e7e644697c9685d1f7fd2fdb9094f60`

---

## 1. Files Created

| File | Purpose |
| --- | --- |
| `backend/app/models/risk_autonomy.py` | SQLAlchemy ORM models for the 4 additive Phase 7.5 tables |
| `database/migrations/phase7_5_risk_autonomy.sql` | Additive idempotent PostgreSQL migration (`112 → 116`) with manual rollback header |
| `backend/app/services/risk_autonomy/__init__.py` | Package marker |
| `backend/app/services/risk_autonomy/controls.py` | Global Emergency Stop & Approval-Only controls reusing `autonomy_emergency_switches`, with cold-start `IntegrityError` safety (`_ensure_switch`) + audit mirroring |
| `backend/app/services/risk_autonomy/policies.py` | Versioned policy management reusing `autonomy_policies` + `autonomy_policy_versions` snapshots; permanently blocks `NEVER_AUTONOMOUS_ACTIONS` from autonomy |
| `backend/app/services/risk_autonomy/assessment.py` | Deterministic explainable risk scoring engine (`LOW`/`MEDIUM`/`HIGH`/`CRITICAL`) with non-zero missing-metric penalties & read-only Phase 7.4 reliability integration |
| `backend/app/services/risk_autonomy/decision.py` | 10-rule decision engine + `execute_with_risk_gate()` (real-time reassessment, idempotency, Phase 4.4 `action_engine` integration) |
| `backend/app/schemas/risk_autonomy.py` | Pydantic v2 request schemas (`extra="forbid"`) |
| `backend/app/routers/risk_autonomy.py` | 13 JWT-protected REST endpoints mounted at `/api/v1/orchestration/autonomy` |
| `frontend/src/pages/orchestration/RiskAutonomyTab.jsx` | Risk & Autonomy UI tab (effective mode banner, KPIs, confirmation-gated admin controls, policies with toggle, decisions with reasons, audit timeline) |
| `backend/tests/test_phase7_5_risk_autonomy.py` | Focused backend test suite covering risk levels, missing/stale/conflict/financial rules, policy matrix, kill switch, approval-only mode, learning degradation, idempotency, Phase 4.4 execution, zero PO drafts |
| `backend/tests/e2e_browser_phase7_5_autonomy.py` | Playwright E2E verifying `/app/orchestration` → `Risk & Autonomy` (safe auto execution, approval-required PO, rejected unregistered action, Emergency Stop, Resume, outlet isolation) |
| `PHASE_7_5_ARCHITECTURE.md` | Architecture & rules reference |
| `PHASE_7_5_IMPLEMENTATION_REPORT.md` | This report |
| `PHASE_7_5_FINAL_VERIFICATION.md` | Exact verification evidence & limitations |

## 2. Existing Files Modified (Additive / Minimal Fix)

| File | Change |
| --- | --- |
| `backend/app/models/__init__.py` | Exported the 4 Phase 7.5 ORM models |
| `backend/app/main.py` | Mounted `risk_autonomy.router` |
| `backend/app/agents/runtime.py` | Minimal 6-line `IntegrityError` rollback guard inside `ensure_agents_seeded()` fixing a real cold-start concurrent-seeding `409 Conflict` caught by `P75` Playwright E2E on PG 18.4 |
| `database/schema.sql` | Appended the 4 Phase 7.5 tables and indexes (`112 → 116`) |
| `frontend/src/services/orchestrationService.js` | Added 8 Phase 7.5 API client methods |
| `frontend/src/pages/orchestration/OrchestrationCenter.jsx` | Added `Risk & Autonomy` tab + 9 `autonomy.*` WebSocket event subscriptions |
| `.github/workflows/ci.yml` | Updated table assertions `112 → 116` (adjusted per-phase rollbacks `108`/`106`/`112`/`96`/`110`/`111`/`112`, combined `7.1–7.5` rollback `116→91→116`), added `Phase 7.5 Risk & Autonomy` E2E suite; preserved all 6 CI jobs and left `CVE-2026-137940` unsuppressed |

## 3. Defects Discovered & Fixed During Verification
1. **Risk-score calibration (`assessment.py`):** Initial weights double-counted `approval_required_baseline=+10` alongside `base=65` + `domain=25` + `cost=8`, pushing routine small `purchase_order_draft` (`2500.00`) to `100 CRITICAL` (`REJECT`) instead of `HIGH` (`REQUIRE_HUMAN_APPROVAL`). Calibrated `BASE_RISK_BY_CLASS` (`low=10, medium=30, high=50, critical=80`) and domain impact weights so routine POs route to Phase 4.3 approval (`HIGH`), large/conflicting POs escalate to `CRITICAL` (`REJECT`), and missing metrics elevate `LOW` actions into `MEDIUM` (blocking autonomy).
2. **Cold-start switch creation race (`controls.py`):** Wrapped `autonomy_emergency_switches` lazy seeding in `_ensure_switch()` with `IntegrityError` rollback + re-query.
3. **Cold-start agent seeding race (`backend/app/agents/runtime.py`):** Playwright `P75` E2E on a fresh PG 18.4 database caught a real `409 Conflict` on `GET /api/v1/orchestration/health` caused by concurrent cold-start calls to `ensure_agents_seeded()`. Wrapped `db.commit()` inside `ensure_agents_seeded()` in `try / except IntegrityError: db.rollback()`.
