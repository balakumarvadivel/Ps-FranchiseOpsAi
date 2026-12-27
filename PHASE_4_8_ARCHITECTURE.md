# FranchiseOps AI — Phase 4.8 Architecture

**Branch:** `feature/phase-4-7-integrations`  
**Base Commit:** `a503fc82b151c3bdc6f5d196bf10936956103d52`  
**Date:** 2026-12-25  

## 1. Design Principles

1. **Deterministic-first intelligence:** All revenue metrics, statistical trends, anomalies, inventory ratios, conflict rules, impact scenarios, and risk classifications are computed deterministically from live database records.
2. **Provider-neutral reasoning (`LLM_PROVIDER_MODE=disabled`):** No external LLM is called in default deployment. `DeterministicReasoningProvider` generates structured rule-based summaries and explicitly reports `used_external_llm=False`.
3. **Human approval remains authoritative (`AUTONOMY_MODE=advisory`):** All medium/high-risk and forbidden actions route through existing Phase 4.3 Approval Engine and Phase 4.4 Safe Action Execution Engine.
4. **Reuse over duplication:** Extends existing `agent_registry` (7 agents), `ACTION_REGISTRY` (6 allowlisted actions), `DecisionAuditLog`, `RealtimeBroker` (WebSockets), `scoped_outlet_ids()` / `apply_outlet_scope()`, and `database/migrations/*.sql` conventions.

## 2. Historical Workflow Model Reconciliation

- **Legacy `ActionWorkflow` (`action_workflows`):** Active in `agents/base.py`, `agents/specialized.py`, and `routers/agents.py`. Preserved intact.
- **Phase 4.2 `WorkflowInstance` (`workflow_instances`):** Active in `services/workflow_engine.py`, `services/approval_engine.py`, and `routers/workflows.py`. Preserved intact.
- Neither model was deleted or mutated.

## 3. Registered Agents & Actions (Audited)

- **7 Registered Agents (`backend/app/agents/runtime.py`):** `outlet_performance`, `inventory`, `workforce`, `marketing`, `audit`, `intelligence_orchestrator`, `notification_action`.
- **6 Registered Actions (`backend/app/services/action_registry.py`):** `inventory_status_update`, `staff_shift_assignment`, `recommendation_status_update`, `internal_notification`, `email_notification`, `purchase_order_draft`.

## 4. Investigation Lifecycle & Multi-Agent Flow

```text
pending -> investigating -> synthesizing -> completed
        \               \                \
         -> failed | cancelled
```

1. `create_investigation()` persists `AgentInvestigation` and returns a frozen `InvestigationContext` (immutable `outlet_id` / `allowed_outlet_ids`).
2. `run_collaborative_investigation()` delegates bounded `InvestigationTask` rows enforcing `max_depth`, `max_tasks`, and unique `(investigation_id, dedup_key)`.
3. Participating agents (`outlet_performance`, `inventory`, `workforce`, `marketing`, `audit`) emit structured `AgentFinding` rows and traceable `InvestigationEvidence` provenance records with isolated per-agent failure handling.
4. `detect_and_resolve_conflicts()` applies deterministic rules:
   - `rule_stock_before_promotion_v1` (Marketing expansion vs. insufficient inventory)
   - `rule_capacity_before_promotion_v1` (Marketing expansion vs. workforce shortage)
   - `rule_compliance_first_v1` (Marketing expansion vs. open severe audit violation)
5. `ProviderFactory.synthesize_and_record()` logs every call to `llm_call_ledger` and returns a deterministic summary.
6. `generate_decision_report()` synthesizes proposed decisions, alternatives, required approvals (from `ACTION_REGISTRY`), and non-guaranteed low/base/high scenario ranges.
7. `create_outcome_tracker()` / `evaluate_recommendation_outcome()` tracks 7/14/30-day changes with confounder checks and causal attribution safeguards (`insufficient_evidence_for_attribution`, `possible_contribution`, `associated_change`, `observed_improvement`, `observed_decline`).
8. Commit-before-broadcast WebSocket events (`investigation.*`, `finding.*`, `conflict.*`, `decision.*`, `autonomy.*`) invalidate React Query caches in `LiveEventsContext.jsx`.

## 5. Database Schema (57 → 67 Tables)

Additive, idempotent migration: `database/migrations/phase4_8_intelligence.sql` (mirrored in `database/schema.sql` and `backend/app/models/intelligence.py`):
- `agent_investigations`
- `investigation_tasks`
- `agent_findings`
- `investigation_evidence`
- `investigation_conflicts`
- `decision_reports`
- `recommendation_outcomes`
- `autonomy_policies`
- `autonomy_emergency_switches`
- `llm_call_ledger`
