# Module 8.2 — Predictive Business Optimization Architecture

**Repository:** `balakumarvadivel/Ps-FranchiseOpsAi`  
**Worktree:** `d:\programs\psFranchiseOpsAi-module7`  
**Branch:** `feature/module-7-agentic-automation`  
**Base Commit (HEAD):** `4c47ee3aa263601f05871fcc99932f85ccc3e459`  
**Schema Progression:** `121` (Module 7) → `125` (Module 8.1, local) → **`126`** (Module 8.2, local)  
**Methodology Version:** `v1.0`

---

## 1. Architectural Purpose

Module 8.2 evolves FranchiseOps AI from descriptive monitoring and cross-outlet benchmarking (Module 8.1) into a unified, strictly advisory predictive business optimization layer. It synthesizes authoritative forecasts, risk signals, benchmarks, and multi-agent review capabilities **without duplicating** existing Module 5, Module 7, or Module 8.1 infrastructure.

## 2. Strict Reuse vs. Minimal Additive Footprint

### Reused Authoritative Infrastructure (Zero Duplication)
| Domain | Source Module | Reused Tables / Services |
| --- | --- | --- |
| Sales Revenue Forecasting | Module 5 (5.2) | `sales_forecast_runs`, `sales_forecast_points` |
| Inventory Demand & Stockout Risk | Module 5 (5.3) | `inventory_demand_forecast_runs`, `inventory_risk_assessments` |
| Forecast Accuracy, Drift & Governance | Module 5 (5.4) | `forecast_actual_evaluations`, `forecast_governance_decisions`, `forecast_drift_events`, `app.services.predictive.evaluation.compute_forecast_metrics` |
| Prescriptive Recommendations | Module 5 (5.5) | `prescriptive_recommendations` (`is_advisory_only=True`, deduplicated via `dedup_key`) |
| Isolated What-If Scenarios | Module 5 (5.5) | `scenario_simulations` (`is_simulation_only=True`) |
| Outcome Tracking | Module 5 (5.6) | `prescriptive_outcomes` |
| Multi-Agent Orchestration | Module 7 (7.1–7.6) | `orchestration_runs`, `OrchestrationCoordinator`, `agent_evaluation_runs` |
| Append-Only Audit Trail | Module 7 / Core | `record_audit_event` (`decision_audit_logs`) |
| Cross-Outlet Benchmarking | Module 8.1 | `benchmark_runs`, `benchmark_outlet_scores`, `resolve_authorized_outlets` |
| Operational Data | Core | `outlets`, `users`, `sales`, `inventory`, `products`, `employees`, `attendance`, `shifts`, `payroll`, `marketing_campaigns`, `operational_incidents` |

### Single Justified Additive Table (`125 → 126`)
Migration: [phase8_2_predictive_optimization.sql](./database/migrations/phase8_2_predictive_optimization.sql)  
Model: [optimization.py](./backend/app/models/optimization.py) (`BusinessOptimizationRun`)

`business_optimization_runs` stores immutable assessment snapshots across an authorized outlet scope:
- Identity & scope: `id`, `run_uid` (unique), `title`, `scope_type` (`network | region | custom | single_outlet`), `region`, `outlet_ids_json`
- Configuration: `horizon_days`, `lookback_days`, `as_of_date`, `methodology_version`, `status`
- Summary rollups: `outlet_count`, `high_risk_count`, `opportunity_count`, `data_completeness_avg`
- Structured payloads (JSON/JSONB): `summary_json`, `outlet_assessments_json`, `opportunities_json`, `limitations_json`
- Cross-module linkages (`ON DELETE SET NULL`): `benchmark_run_id → benchmark_runs(id)`, `orchestration_run_id → orchestration_runs(id)`, `created_by_user_id → users(id)`
- Timestamp: `created_at`
- Indexes: `idx_bopt_run_uid`, `idx_bopt_run_scope_time`, `idx_bopt_run_region`, `idx_bopt_run_status`, `idx_bopt_run_created`

## 3. Component Architecture

```mermaid
flowchart LR
    UI["PredictiveOptimizationCenter.jsx (/app/optimization)"] --> SVC["optimizationService.js"]
    SVC --> API["FastAPI Router (/api/v1/optimization)"]
    API --> AUTH["JWT + scoped_outlet_ids + require_role"]
    API --> ENG["services/optimization/engine.py"]
    API --> WFR["services/optimization/workforce_risk.py"]

    ENG --> WFR
    ENG --> M5["Module 5 Tables (Forecasts, Risks, Governance, Drift, Recs, Scenarios, Outcomes)"]
    ENG --> M81["Module 8.1 (BenchmarkRun, BenchmarkOutletScore, resolve_authorized_outlets)"]
    ENG --> M7["Module 7 (OrchestrationCoordinator, AgentEvaluationRun, record_audit_event)"]
    ENG --> DB["business_optimization_runs (126th table)"]

    WFR --> OPS["Attendance, Shifts, Payroll, Employees, Sales, Incidents, Campaigns"]
    WFR --> M5EVAL["M5 compute_forecast_metrics"]
```

## 4. Module Boundaries & File Layout

### Backend (New Files)
- [phase8_2_predictive_optimization.sql](./database/migrations/phase8_2_predictive_optimization.sql) — Idempotent additive migration (`125 → 126`)
- [optimization.py (model)](./backend/app/models/optimization.py) — `BusinessOptimizationRun`
- [__init__.py](./backend/app/services/optimization/__init__.py) — Package marker
- [workforce_risk.py](./backend/app/services/optimization/workforce_risk.py) — Attendance SES vs naive backtest, staffing gap proxy, 5-signal composite operational risk, descriptive marketing outlook
- [engine.py](./backend/app/services/optimization/engine.py) — Assessment orchestration, opportunity synthesis, idempotent recommendation materialization, isolated what-if simulations, M7 orchestration trigger, unified governance summary
- [optimization.py (schema)](./backend/app/schemas/optimization.py) — Pydantic request/response contracts
- [optimization.py (router)](./backend/app/routers/optimization.py) — 11 REST endpoints under `/api/v1/optimization`

### Frontend (New Files)
- [optimizationService.js](./frontend/src/services/optimizationService.js) — API client wrapper
- [PredictiveOptimizationCenter.jsx](./frontend/src/pages/optimization/PredictiveOptimizationCenter.jsx) — 6-tab Command Center (`Overview`, `Sales & Inventory`, `Workforce & Risk`, `Opportunities`, `What-If Simulation`, `Model Governance`)

### Cumulative Minimal Wiring (Existing Files)
- `backend/app/models/__init__.py` — exports `BusinessOptimizationRun`
- `backend/app/main.py` — mounts `optimization.router`
- `database/schema.sql` — authoritative 126-table schema
- `frontend/src/routes/AppRoutes.jsx` — registers `/app/optimization`
- `frontend/src/components/layout/Sidebar.jsx` — adds `"Predictive Optimize"` nav item
- `.github/workflows/ci.yml` — updates table parity to `126`, adds M8.2 migration/rollback drills & M8.2 Playwright E2E suite
