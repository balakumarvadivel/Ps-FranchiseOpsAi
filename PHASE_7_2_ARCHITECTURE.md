# FranchiseOps AI — Module 7.2: Human Conflict Resolution & Controlled Action Proposal Architecture

**Worktree:** `d:\programs\psFranchiseOpsAi-module7`  
**Branch:** `feature/module-7-agentic-automation`  
**Base Checkpoint:** `4265cd7c5e7e644697c9685d1f7fd2fdb9094f60` (on top of Phase 7.1 local changes)  
**Schema Baseline → Target:** `98` → **`101` tables** (+3 additive tables)

---

## 1. End-to-End Governance Flow

```text
Agent Results (7 real registered agents, Phase 7.1)
        │
        ▼
Result Validation (validator.py — identity, schema, outlet scope, timestamp, confidence)
        │
        ▼
Conflict Detection (conflicts.py — domain-peer checks only; meta-agents excluded)
        │
        ▼
Human Review Decision (resolution.py — JWT reviewer identity, FOR UPDATE lock, reason required)
   ├── ACCEPT_AGENT_RESULT / SELECT_PREFERRED_RESULT / REJECT_AGENT_RESULT -> RESOLVED
   ├── MARK_UNRESOLVED -> stays NEEDS_HUMAN_REVIEW
   └── REQUEST_REANALYSIS -> bounded new OrchestrationRun linked to parent run & conflict
        │
        ▼
Controlled Action Proposal (proposals.py — real ACTION_REGISTRY only, role check, SHA-256 hash)
        │
        ▼
Existing Phase 4.4 Safe Action Engine (`create_action_record(..., auto_submit=True)`)
        │
        ├── approval-required actions -> ActionRecord(`pending_approval`) + Phase 4.3 ApprovalRequest(`pending`)
        └── low-risk actions -> ActionRecord(`ready`) — NEVER executed during proposal creation
```

---

## 2. Phase 7.1 Baseline Audit Finding & Fix
During Phase 7.2 verification, a real defect was found in Phase 7.1's `conflicts.py`:
- The meta-agent `intelligence_orchestrator` emitted an aggregate `escalate` signal based on an inventory stockout, and `conflicts.py` erroneously compared that meta-signal pairwise against unrelated healthy domain checks (`audit` and `outlet_performance` reporting `healthy`), creating 2 false-positive conflicts alongside the genuine `inventory` vs `marketing` conflict.
- **Fix:** Added `META_ORCHESTRATION_AGENTS = frozenset({"intelligence_orchestrator", "notification_action"})` in `backend/app/services/orchestration/conflicts.py` so only domain-peer results are checked pairwise for contradictions.

---

## 3. Database Schema (`database/migrations/phase7_2_human_resolution.sql`)

| Table | Purpose | Key Constraints & Safety Features |
| --- | --- | --- |
| `orchestration_conflict_resolutions` | Immutable human conflict decisions | `UNIQUE(resolution_uid)`, `UNIQUE(idempotency_key)`, FK `orchestration_conflicts`, `reviewer_user_id` bound from JWT |
| `orchestration_reanalysis_requests` | Bounded reanalysis requests linked to new run | `UNIQUE(conflict_id, attempt_number)`, `UNIQUE(idempotency_key)`, `reanalysis_depth` (max 2), `attempt_number` (max 2) |
| `orchestration_action_proposals` | Controlled proposal bridge to existing Action/Approval engines | `UNIQUE(proposal_uid)`, `UNIQUE(idempotency_key)`, FK `action_records`, FK `approval_requests`, FK `workflow_instances`, `payload_hash` (SHA-256) |

Reuses `action_records`, `approval_requests`, `workflow_instances`, and `decision_audit_log` — **zero** duplicate workflow, approval, or execution tables created.

---

## 4. Security Boundaries

1. **Trustworthy reviewer identity:** `ResolveConflictRequest` uses `extra="forbid"`; reviewer identity (`reviewer_user_id`, `reviewer_email`) is derived strictly from the authenticated JWT `User`.
2. **Duplicate & concurrent resolution protection:** PostgreSQL row-level locking (`with_for_update()`), idempotency keys, and rejection (`409 Conflict`) of resolutions against already-resolved conflicts.
3. **Result membership validation:** `selected_result_uid` must exist in `conflict.involved_result_uids_json` and belong to the same orchestration run.
4. **Loop-safe reanalysis:** Hard caps of `MAX_REANALYSIS_ATTEMPTS_PER_CONFLICT = 2` and `MAX_REANALYSIS_DEPTH = 2`. Original runs, tasks, and agent results remain unmodified.
5. **Proposal ≠ Approval ≠ Execution:** `create_action_proposal` validates against real `ACTION_REGISTRY`, checks `spec.allowed_roles` against the caller's role, enforces non-empty evidence references and justification, computes canonical SHA-256 `payload_hash`, and calls `create_action_record(..., auto_submit=True)` — **never** `execute_action()`.
6. **Outlet isolation:** All endpoints enforce `scoped_outlet_ids` (fail-closed `403`). WebSocket broadcasts are outlet-scoped and published strictly after `db.commit()`.
