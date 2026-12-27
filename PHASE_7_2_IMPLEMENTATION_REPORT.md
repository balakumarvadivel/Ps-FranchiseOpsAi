# FranchiseOps AI — Module 7.2: Implementation Report

**Date:** 2026-12-27  
**Worktree:** `d:\programs\psFranchiseOpsAi-module7`  
**Branch:** `feature/module-7-agentic-automation`  
**Starting HEAD:** `4265cd7c5e7e644697c9685d1f7fd2fdb9094f60` (Phase 7.1 local changes preserved)

---

## 1. Files Created & Modified

### New Files
- `database/migrations/phase7_2_human_resolution.sql` (additive idempotent migration `98 → 101` tables with rollback header)
- `backend/app/services/orchestration/resolution.py` (human conflict resolution & bounded reanalysis engine)
- `backend/app/services/orchestration/proposals.py` (controlled action proposal bridge to existing Phase 4.4 / 4.3 engines)
- `frontend/src/pages/orchestration/HumanReviewTab.jsx` (conflict review, resolution form, reanalysis trigger, resolution audit history, controlled proposal form & live Approval/Action Center links)
- `backend/tests/test_phase7_2_human_resolution.py` (comprehensive conflict resolution, reanalysis, proposal bridge & safety tests)
- `backend/tests/e2e_browser_phase7_2_human_review.py` (full Playwright browser E2E test)
- `PHASE_7_2_ARCHITECTURE.md`, `PHASE_7_2_IMPLEMENTATION_REPORT.md`, `PHASE_7_2_FINAL_VERIFICATION.md`

### Minimally Extended Files
- `backend/app/models/orchestration.py` (+3 ORM models)
- `backend/app/models/__init__.py` (+3 exports)
- `database/schema.sql` (appended 3 `CREATE TABLE IF NOT EXISTS` statements)
- `backend/app/services/orchestration/conflicts.py` (bug fix: exclude meta-agents `intelligence_orchestrator` & `notification_action` from domain-peer conflict pairs)
- `backend/app/schemas/orchestration.py` (+3 strict `extra="forbid"` schemas)
- `backend/app/routers/orchestration.py` (+8 authenticated endpoints)
- `frontend/src/services/orchestrationService.js` (+8 API client methods)
- `frontend/src/pages/orchestration/OrchestrationCenter.jsx` (wired `Human Review` tab + 5 new WS events)
- `.github/workflows/ci.yml` (updated table assertions `91 → 101`, preserved all historical Phase 4.7/4.8/4.9/Module 5 drills, added Phase 7.1 + 7.2 drills and E2E suites; all 6 CI jobs intact, Pillow CVE left unsuppressed)

---

## 2. API Endpoints Added (under `/api/v1/orchestration`)

| Method | Path | Purpose | Security |
| --- | --- | --- | --- |
| `GET` | `/action-types` | Read-only real `ACTION_REGISTRY` metadata | JWT |
| `GET` | `/runs/{run_id}/conflicts/{conflict_id}/resolution` | Conflict detail, resolution history & linked reanalysis requests | JWT + outlet check |
| `POST` | `/runs/{run_id}/conflicts/{conflict_id}/resolve` | Record human decision (`ACCEPT_AGENT_RESULT`, `REJECT_AGENT_RESULT`, `SELECT_PREFERRED_RESULT`, `REQUEST_REANALYSIS`, `MARK_UNRESOLVED`) | JWT + outlet check + `FOR UPDATE` + idempotency |
| `POST` | `/runs/{run_id}/conflicts/{conflict_id}/reanalyze` | Create bounded linked reanalysis run (max 2 attempts, max depth 2) | JWT + outlet check + idempotency |
| `GET` | `/runs/{run_id}/resolutions` | List all resolutions for a run | JWT + outlet check |
| `POST` | `/runs/{run_id}/proposals` | Validate & submit action proposal to existing Safe Action Engine & Approval Inbox (never executes) | JWT + outlet check + role check + `ACTION_REGISTRY` |
| `GET` | `/runs/{run_id}/proposals` | List run proposals enriched with live Action/Approval statuses | JWT + outlet check |
| `GET` | `/proposals/{proposal_id}` | Single proposal detail enriched with live status | JWT + outlet check |

---

## 3. Real-Time WebSocket Events Added (commit-before-broadcast, outlet-scoped)
- `orchestration.conflict.resolution_requested`
- `orchestration.conflict.resolved`
- `orchestration.reanalysis.requested`
- `orchestration.proposal.created`
- `orchestration.proposal.status_changed` (subscribed in UI for future Action/Approval status-change broadcasts)

---

## 4. Workflow, Approval & Action Safety Boundaries
- **Verified action types used:** Only real registered entries in `ACTION_REGISTRY` (`inventory_status_update`, `staff_shift_assignment`, `recommendation_status_update`, `internal_notification`, `email_notification`, `purchase_order_draft`).
- **Approval-required path:** `purchase_order_draft` proposed via Phase 7.2 creates `ActionRecord(status='pending_approval', risk_class='high')` + `ApprovalRequest(status='pending')`, sets proposal `status='PENDING_APPROVAL'`, `is_executed=False`, and creates **0** `PurchaseOrderDraft` business records.
- **Low-risk path:** `internal_notification` enters `ActionRecord(status='ready')`, proposal `status='READY_IN_ACTION_ENGINE'`, `is_executed=False` — still never executed by Phase 7.2.
- **Conflict resolution path:** Resolving conflicts NEVER approves or executes operational actions; when all human-review conflicts resolve, the run transitions cleanly `NEEDS_HUMAN_REVIEW → COMPLETED` with full audit trail.

---

## 5. Known Limitations
1. **Inherited Pillow CVE (`CVE-2026-137940` / `GHSA-rr9w-vmjp-9cg9`):** `pip-audit` fails solely on `pillow==13.0.0` (unsuppressed). Zero new dependencies or CVEs added in Phase 7.2.
2. **Full PG 18 pytest suite & remote CI not executed:** Remote CI cannot trigger without an authorized push; Phase 7.2 ran full SQLite regression + isolated PG 18.4 drill/parity + both Phase 7.1 & 7.2 Playwright E2E suites.
3. **Proposal `workflow_instance_id` linking:** Proposals flow directly into `action_records` and `approval_requests` (Phase 4.4 / 4.3). Multi-step Phase 4.2 workflow instance generation from proposals can be added in Phase 7.3 if needed.
4. **No live `orchestration.proposal.status_changed` emitter yet:** Existing `action_engine.py` / `approval_engine.py` already broadcast `action.*` / `approval.*` events and `GET` endpoints sync live status; emitting a mirrored `orchestration.proposal.status_changed` event from approval/action hooks is deferred to avoid modifying Phase 4.3/4.4 core files in this phase.
