# FranchiseOps AI — Module 7.6: Agent Performance Evaluation & Governance Architecture

**Date:** 2026-12-27  
**Worktree:** `d:\programs\psFranchiseOpsAi-module7`  
**Branch:** `feature/module-7-agentic-automation`  
**Base Commit:** `4265cd7c5e7e644697c9685d1f7fd2fdb9094f60`  
**Schema Delta:** `116 → 121` tables (`+5` additive tables)

---

## 1. Evidence-Based Evaluation Model

Evaluates all 7 real registered agents (`AGENT_REGISTRY`) across **5 measurable indicator domains**, reusing existing tables across Phases 2–7.5 (zero duplicate registries or execution stores):

| Domain | Source Tables | Metrics | Missing / Zero-Denominator Rule |
| --- | --- | --- | --- |
| **Operational** | `agent_executions`, `orchestration_tasks` | Completion, success/failure/timeout/retry rates, avg latency ms | `None` when denom = 0 |
| **Decision Quality** | `recommendations`, `agent_learning_feedback`, `agent_learning_outcomes` | Acceptance/rejection rates, verified positive feedback rate, outcome alignment rate | Missing/unverified outcomes excluded |
| **Collaboration Quality** | `agent_delegations`, `agent_collaborative_findings`, `orchestration_conflict_resolutions` | Delegation completion/failure rates, duplicate evidence rate, conflict resolutions selected | `None` when denom = 0 |
| **Governance Compliance** | `execution_decisions`, `risk_assessments` | Auto-execute, approval-required, rejected/policy-violation, critical-risk, compliance rate | `None` when denom = 0 |
| **Learning Effectiveness** | `agent_learning_evaluations`, `agent_learning_profiles` | Latest evidence quality, before/after score delta, degradation flag, active version, rollback count | `None` when absent |

**Anti-Fabrication Rule:** When total completed/verified observations `< 3` (`MIN_SUFFICIENT_SAMPLES`), `evidence_status="INSUFFICIENT_DATA"`, `confidence_level="NONE"|"LOW"`, and **`overall_score=None`** (never fabricated or defaulted to 0%/100%).

---

## 2. Governed Agent Lifecycle & Enforcement

```mermaid
stateDiagram-v2
    [*] --> ACTIVE
    ACTIVE --> MONITORED
    ACTIVE --> RESTRICTED
    ACTIVE --> SUSPENDED : Approval Required
    ACTIVE --> RETIRED : Approval Required
    MONITORED --> ACTIVE
    MONITORED --> RESTRICTED
    MONITORED --> SUSPENDED : Approval Required
    MONITORED --> RETIRED : Approval Required
    RESTRICTED --> ACTIVE
    RESTRICTED --> MONITORED
    RESTRICTED --> SUSPENDED : Approval Required
    RESTRICTED --> RETIRED : Approval Required
    SUSPENDED --> MONITORED
    SUSPENDED --> RESTRICTED
    SUSPENDED --> ACTIVE
    SUSPENDED --> RETIRED : Approval Required
    RETIRED --> [*]
```

- **Segregation of Duties:** Agents can never alter their own status. `SUSPENDED` and `RETIRED` require formal approval workflow (`/requests`) with `requested_by_user_id != approver.id` (`HTTP 403` on self-approval). Global governance mutations require `admin`.
- **Single-Source Enforcement Gate (`is_agent_governance_allowed`):**
  1. `backend/app/services/orchestration/registry.py` (`find_agent_for_capability_or_type`): excludes `SUSPENDED`/`RETIRED` agents and enforces `RESTRICTED` `allowed_capabilities`/`blocked_capabilities`/`block_orchestration`.
  2. `backend/app/services/collaboration/manager.py` (`request_delegation`): enforces governance + `block_delegation` for both requesting and target agents.
  3. `backend/app/agents/runtime.py` (`run_agent`): blocks manual, event, and scheduled background executions for `SUSPENDED`/`RETIRED` agents.
- **Queued-Task Invalidation:** Transitioning to `SUSPENDED` or `RETIRED` atomically cancels queued `PENDING` orchestration tasks assigned to that agent while preserving all historical completed records.

---

## 3. Database Schema (`+5` Tables: `116 → 121`)

Migration file: `database/migrations/phase7_6_agent_governance.sql` (mirrored in `database/schema.sql`):
- `agent_evaluation_runs`: Durable evaluation run metadata, policy version, status, baseline link, `idempotency_key`.
- `agent_evaluation_results`: Per-agent metric snapshots across all 5 domains (`UNIQUE(eval_run_id, agent_key)`).
- `agent_governance_states`: Authoritative lifecycle state & restrictions per registered agent (`UNIQUE(agent_key)`).
- `agent_governance_requests`: Human-approval workflow requests for lifecycle transitions.
- `agent_governance_audit_events`: Immutable append-only audit log (also mirrored to `decision_audit_log`).

---

## 4. REST API Surface (`/api/v1/orchestration/governance`)

JWT-protected, fail-closed `scoped_outlet_ids`, Pydantic v2 `extra="forbid"`:
- `GET /overview`
- `POST /evaluations`, `GET /evaluations`, `GET /evaluations/compare`, `GET /evaluations/{eval_run_uid}`
- `GET /states`, `POST /states/{agent_key}`
- `GET /requests`, `POST /requests`, `POST /requests/{request_uid}/approve`, `POST /requests/{request_uid}/reject`
- `GET /audit`

Realtime WebSocket events: `governance.evaluation_completed`, `governance.request_created`, `governance.status_changed`.
