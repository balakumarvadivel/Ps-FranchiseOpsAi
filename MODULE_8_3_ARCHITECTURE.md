# Module 8.3 — Multi-Agent Strategic Planning Architecture

**Repository:** `balakumarvadivel/Ps-FranchiseOpsAi`  
**Worktree:** `d:\programs\psFranchiseOpsAi-module7`  
**Branch:** `feature/module-7-agentic-automation`  
**Base Commit (HEAD):** `4c47ee3aa263601f05871fcc99932f85ccc3e459`  
**Schema Progression:** `121` (M7) → `125` (M8.1) → `126` (M8.2) → **`130`** (M8.3, local)  
**Methodology Version:** `v1.0` (`weights_v1.0`)

---

## 1. Architectural Purpose

Module 8.3 coordinates existing specialized FranchiseOps AI agents to produce unified, explainable, conflict-checked, constraint-aware strategic plans routed through mandatory human approval. It moves beyond isolated predictions (Module 5 / 8.2) and outlet rankings (Module 8.1) without duplicating any existing agent registry, orchestration engine, approval engine, simulation store, or audit log.

## 2. Reused Infrastructure vs. Minimal Additive Footprint

### Reused Authoritative Modules (Zero Duplication)
| Module | Reused Entities / Services |
| --- | --- |
| **Module 5** | `SalesForecastRun`, `SalesForecastPoint`, `InventoryRiskAssessment`, `ForecastDriftEvent`, `ScenarioSimulation` |
| **Module 7** | `AgentRecord` (`agent_registry`), `ensure_agents_seeded`, `OrchestrationCoordinator`, `OrchestrationConflict`, `ApprovalRequest`, `create_approval_request`, `decide_approval_request`, `record_audit_event`, `AgentLearningOutcome` |
| **Module 8.1** | `BenchmarkRun`, `BenchmarkOutletScore`, `resolve_authorized_outlets` |
| **Module 8.2** | `BusinessOptimizationRun`, `forecast_workforce_for_outlet`, `compute_operational_risk`, `predict_marketing_outlook`, `run_isolated_simulation` |

### Additive Tables (`126 → 130`, 4 Tables)
Migration: [phase8_3_strategic_planning.sql](./database/migrations/phase8_3_strategic_planning.sql)  
Models: [strategic_planning.py](./backend/app/models/strategic_planning.py)

1. **`strategic_planning_runs`** — Run metadata, objective, scope, weights snapshot, status (`CREATED | COORDINATING | PARTIAL | COMPLETED | FAILED`), participating agents, missing inputs, and links to `orchestration_runs`, `business_optimization_runs`, and `benchmark_runs`.
2. **`strategic_agent_contributions`** — Per-agent structured contribution (`AVAILABLE | PARTIAL | UNAVAILABLE | FAILED`), direction, confidence, summary, evidence refs, assumptions, missing data, duration, and error message.
3. **`strategic_planning_conflicts`** — Explicit inter-agent conflicts across 6 categories with resolution method, final resolution, reviewer attribution, and optional link to `orchestration_conflicts`.
4. **`strategic_plans`** — Candidate strategies and selected plan with initiatives, hard-constraint checks, weighted scores, lifecycle status (`DRAFT | UNDER_REVIEW | APPROVED | REJECTED | EXPIRED | SUPERSEDED | COMPLETED`), FK to `approval_requests`, and outcome evaluation JSON.

## 3. Data Flow

```mermaid
flowchart LR
    UI["StrategicPlanningCenter.jsx (/app/strategic-planning)"] --> SVC["strategicPlanningService.js"]
    SVC --> API["FastAPI Router (/api/v1/strategic-planning)"]
    API --> ENG["services/strategic_planning/engine.py"]
    API --> EVAL["services/strategic_planning/evaluation.py"]

    ENG --> REG["M7 agent_registry (enabled/disabled check)"]
    ENG --> ORCH["M7 OrchestrationCoordinator"]
    ENG --> M81["M8.1 BenchmarkOutletScore"]
    ENG --> M82["M8.2 Workforce/Risk/Marketing & Isolated Sim"]
    ENG --> M5["M5 Sales/Inventory Forecasts & Drift"]
    ENG --> EVAL
    ENG --> APR["M7 approval_requests (approval_engine.py)"]
    ENG --> AUD["M7 decision_audit_logs (record_audit_event)"]
    ENG --> DB["4 M8.3 Tables (130 total)"]
```

## 4. Operational Bounds & Reliability
- `MAX_OUTLETS_PER_RUN = 25` to prevent unbounded execution.
- Per-agent failures are captured cleanly inside `try/except` as `FAILED` (`run.status = "PARTIAL"`), never silent.
- Disabled agents in `agent_registry` are recorded honestly as `UNAVAILABLE`.
- Idempotent `idempotency_key` on planning runs and approval submissions.
- PostgreSQL `FOR UPDATE` row locking on conflict resolution.
