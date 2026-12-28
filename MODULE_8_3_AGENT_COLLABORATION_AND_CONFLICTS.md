# Module 8.3 — Agent Collaboration & Conflict Resolution

---

## 1. Participating Registered Agents
Reuses existing `agent_registry` keys (zero duplicate agent classes):
- `outlet_performance` (domain: `revenue`)
- `inventory` (domain: `inventory`)
- `workforce` (domain: `workforce`)
- `marketing` (domain: `marketing`)
- `audit` (domain: `risk_and_compliance`)
- `intelligence_orchestrator` (domain: `orchestration` — delegates to existing M7 `OrchestrationCoordinator` when `run_orchestration=True`)

Each agent's `is_enabled` flag is checked before execution. Disabled agents are logged as `UNAVAILABLE` (setting `run.status = "PARTIAL"`), and exceptions are captured cleanly as `FAILED` with error details — never silently dropped.

## 2. Six Explicit Conflict Categories

| Category | Trigger Example | Default Status / Human Gate |
| --- | --- | --- |
| `resource_conflict` | Demand expansion vs critical/high stockout SKUs or `< 75%` attendance | `NEEDS_HUMAN_REVIEW` |
| `financial_constraint` | Low/negative historical marketing ROI (`<= 20%`) vs revenue push | `DETECTED` (human review) |
| `operational_conflict` | `HIGH`/`CRITICAL` composite operational risk vs expansion | `NEEDS_HUMAN_REVIEW` |
| `forecast_disagreement` | Observed revenue trend diverges from M5 forecast (`>5%` opposite) or active drift | `DETECTED` (human review if drift active) |
| `timeline_conflict` | Short `<= 14d` horizon with active stockout risk & unknown supplier lead time | `DETECTED` |
| `evidence_conflict` | Improving recent trend (`>+5%`) vs M8.1 `LAGGING` benchmark tier | `DETECTED` |

Conflicts detected by the linked M7 `OrchestrationCoordinator` run are also merged into `strategic_planning_conflicts` with `orchestration_conflict_id` preserved.

## 3. Human Conflict Resolution
Endpoint: `POST /api/v1/strategic-planning/conflicts/{conflict_id}/resolve`
- Restricted to `admin` and `regional_manager` (`require_role`).
- Allowed resolution methods: `accept_constraint`, `sequence_initiatives`, `modify_scope`, `defer_initiative`, `override_with_evidence`.
- Requires meaningful `final_resolution` (`>= 10` characters).
- Uses PostgreSQL `FOR UPDATE` locking and rejects duplicate resolution (`HTTP 409`).
- Preserves original agent outputs and records an append-only audit event (`strategic_planning.conflict_resolved`).
