# FranchiseOps AI — Module 7.1: Multi-Agent Orchestration & Coordination Architecture

**Worktree:** `d:\programs\psFranchiseOpsAi-module7`  
**Branch:** `feature/module-7-agentic-automation`  
**Base Checkpoint:** `4265cd7c5e7e644697c9685d1f7fd2fdb9094f60` (`feature/phase-6-integrated-platform`)  
**Schema Baseline → Target:** `91` → **`98` tables** (+7 additive orchestration tables)

---

## 1. Platform Audit Map

### Existing Real Registered Agents (`app.agents.runtime.AGENT_REGISTRY` & `agent_registry` table)
No agents were fabricated or duplicated. Module 7.1 reuses all **7** real registered agents:

| Agent Key | Name | Method | Real Registered Capabilities | Orchestration Task Types |
| --- | --- | --- | --- | --- |
| `outlet_performance` | Outlet Performance Agent | `composite_scoring` | `revenue_monitoring`, `growth_drop_detection`, `zscore_anomaly_detection`, `health_scoring` | `outlet_analysis`, `revenue_check`, `health_scoring` |
| `inventory` | Inventory Agent | `statistical_analysis` | `stockout_detection`, `demand_forecasting`, `expiry_monitoring`, `po_draft_preparation` | `inventory_analysis`, `stockout_check`, `demand_forecast`, `expiry_check` |
| `workforce` | Workforce Agent | `statistical_analysis` | `attendance_monitoring`, `attrition_trend_detection`, `shift_coverage_review` | `workforce_analysis`, `attendance_check`, `attrition_check` |
| `marketing` | Marketing Intelligence Agent | `deterministic_rules` | `roi_monitoring`, `campaign_expiry_alerts`, `budget_review_proposals` | `marketing_analysis`, `campaign_roi_check`, `budget_review` |
| `audit` | Audit & Compliance Agent | `deterministic_rules` | `overdue_audit_detection`, `fraud_risk_flagging`, `corrective_action_tracking` | `audit_analysis`, `compliance_check`, `fraud_risk_check` |
| `intelligence_orchestrator` | Franchise Intelligence Orchestrator | `composite_scoring` | `cross_agent_correlation`, `risk_prioritization`, `recovery_plan_coordination` | `cross_domain_synthesis`, `risk_prioritization`, `correlation_analysis` |
| `notification_action` | Notification & Action Agent | `deterministic_rules` | `role_based_notifications`, `overdue_workflow_escalation`, `approval_routing` | `proposal_routing`, `escalation_check` |

### Reused Existing Services & Infrastructure
- **Domain math & analytics:** `compute_outlet_health_score`, `zscore_anomalies`, `compute_inventory_demand_forecast`, `compute_employee_performance`, `compute_audit_risk`, `compute_risk_predictions`.
- **Registry:** `agent_registry` (`AgentRecord`) and `ensure_agents_seeded`.
- **Audit trail:** `decision_audit_log` via append-only `record_audit_event`.
- **Real-time transport:** `app.services.realtime.broker` (outlet-scoped, commit-before-broadcast, payload sanitization) and `frontend/src/services/wsClient.js`.
- **Auth & isolation:** `get_current_user` (JWT) and `scoped_outlet_ids` (fail-closed outlet/region scoping).
- **Approval & execution boundaries (authoritative, NOT replaced):** Recommendations, Workflows (`workflow_engine.py`), Approvals (`approval_engine.py`), Safe Actions (`action_engine.py`).

### Missing Capabilities Addressed by Phase 7.1
- Explicit DAG task planner with wave-based parallel + sequential dependency ordering.
- Cycle / self-dependency rejection before dispatch.
- Bounded-concurrency execution manager with per-task timeouts, bounded retries, and read-only worker rollback boundary.
- Strict result schema/identity/scope/confidence validator.
- Cross-agent conflict detector & deterministic resolver escalating ambiguous/high-stakes disagreements to `NEEDS_HUMAN_REVIEW`.
- Explicit 11-state orchestration lifecycle with transition history table.
- Dedicated `/api/v1/orchestration` REST API and `/app/orchestration` Orchestration Center UI.

---

## 2. Logical Architecture

```text
User / API / Scheduled Trigger
              │
              ▼
   POST/GET /api/v1/orchestration/*  (JWT + scoped_outlet_ids + extra="forbid")
              │
              ▼
   OrchestrationCoordinator          (backend/app/services/orchestration/coordinator.py)
       ├── DeterministicTaskPlanner  (planner.py — PlannerInterface ready for future LLM)
       ├── Capability Registry       (registry.py — adapts existing agent_registry)
       ├── DAG Dependency Manager    (dependencies.py — Kahn's algorithm wave builder)
       ├── Bounded Execution Manager (execution_manager.py — ThreadPoolExecutor, timeouts, retries)
       ├── Result Validator          (validator.py — identity, schema, outlet scope, timestamp, confidence)
       ├── Conflict Resolver         (conflicts.py — deterministic scoring or NEEDS_HUMAN_REVIEW)
       ├── Decision Aggregator       (aggregator.py — facts | predictions | recommendations | simulations)
       ├── State Machine             (state_machine.py — 11-state transitions + DecisionAuditLog)
       └── Realtime Broker           (app.services.realtime.broker — commit-before-broadcast)
              │
              ▼
   Validated Orchestration Result (Read-only — proposals routed to existing Approval/Action engines)
```

---

## 3. Execution Lifecycle State Machine

States:
`CREATED` → `PLANNING` → `PLANNED` → `RUNNING` → (`PARTIALLY_COMPLETED`) → `VALIDATING` → (`CONFLICT_DETECTED`) → `COMPLETED` | `NEEDS_HUMAN_REVIEW` | `FAILED` | `CANCELLED`.

- Terminal states (`COMPLETED`, `FAILED`, `CANCELLED`) have zero outbound transitions.
- Re-executing a `COMPLETED`, `FAILED`, or `CANCELLED` run returns HTTP `409 Conflict`.
- Every transition increments `version`, records a row in `orchestration_state_transitions`, and writes an immutable entry to `decision_audit_log`.

---

## 4. Dependency Graph & Conflict Rules

### DAG Rules (`dependencies.py`)
- Rejects self-loops, unknown task references, and multi-node cycles before dispatch.
- Produces sorted parallel execution waves (`Wave 0`, `Wave 1`, ...).
- Failed/timed-out `required` or `sequential` prerequisites mark downstream tasks `SKIPPED` while preserving successful sibling results. `optional` prerequisites allow downstream execution.

### Conflict Rules (`conflicts.py`)
Detects opposing directions within shared outlet scope:
- `reduce_stock` vs `demand_up` (`inventory_demand_contradiction`, high-stakes threshold `28.0`)
- `reduce_stock` vs `stockout_risk` (`inventory_stockout_contradiction`, threshold `28.0`)
- `reduce_stock` vs `increase_stock` (`inventory_direction_conflict`, threshold `28.0`)
- `promote` vs `stockout_risk` (`promotion_vs_stockout_conflict`, threshold `28.0`)
- `increase_stock` vs `demand_down` (`overstock_risk_conflict`, threshold `18.0`)
- `healthy` vs `escalate` (`health_vs_escalation_conflict`, threshold `18.0`)

Incompatible signals are **never averaged**. Deterministic scoring weighs evidence count (max 30), freshness (max 25), domain priority (max ~24), and calibrated confidence (max 20). If margin < threshold, the conflict escalates to **`NEEDS_HUMAN_REVIEW`**, preserving every original agent result verbatim.

---

## 5. Database Tables (`database/migrations/phase7_1_orchestration.sql`)

| Table | Purpose | Key Constraints & Indexes |
| --- | --- | --- |
| `orchestration_runs` | Run metadata, bounds, lifecycle, plan & aggregate JSON | `UNIQUE(run_uid)`, `UNIQUE(idempotency_key)`, `(status, created_at)`, `(outlet_id, status)` |
| `orchestration_tasks` | Planned DAG tasks & wave ordering | `UNIQUE(run_id, task_key)`, FK `agent_registry.key`, `(run_id, execution_order)` |
| `orchestration_task_dependencies` | Directed DAG edges | `UNIQUE(task_id, depends_on_task_id)`, `CHECK(task_id <> depends_on_task_id)` |
| `orchestration_agent_executions` | Per-attempt execution audit & timings | `UNIQUE(task_id, attempt)`, FK `agent_executions.id` |
| `orchestration_results` | Validated/rejected typed outputs | `UNIQUE(task_id)`, `(run_id, validation_status)` |
| `orchestration_conflicts` | Detected disagreements & resolutions | `(run_id, status)`, `conflict_uid` unique |
| `orchestration_state_transitions` | Immutable transition timeline | `(run_id, transitioned_at)` |

---

## 6. Security & Safety Boundaries

- **Zero direct business mutations:** Worker sessions in `execution_manager.py` always execute `w_db.rollback()` in `finally:`. No POs, inventory edits, staff assignments, or external messages are triggered during Phase 7.1.
- **No parallel approval system:** `approval_required` and `requires_human_review` flags direct operators to existing Recommendations → Workflows → Approval Inbox → Action Center.
- **Strict isolation:** All endpoints authenticate via JWT, apply fail-closed `scoped_outlet_ids`, validate idempotent replays against caller outlet scope, and broadcast WebSocket events scoped by `outlet_id`.
- **Bounded execution:** `MAX_TASKS_PER_RUN = 12`, `MAX_CONCURRENCY_CAP = 5`, `MAX_RETRIES_CAP = 3`, `MAX_TIMEOUT_CAP = 120s`.
- **Payload hygiene:** Request schemas enforce `extra="forbid"`, and persisted metadata/WS payloads pass through `sanitize_payload`.
