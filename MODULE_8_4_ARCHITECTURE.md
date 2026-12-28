# Module 8.4 — Revenue & Profitability Optimization Architecture

**Repository:** `balakumarvadivel/Ps-FranchiseOpsAi`  
**Worktree:** `d:\programs\psFranchiseOpsAi-module7`  
**Branch:** `feature/module-7-agentic-automation`  
**Base Commit (HEAD):** `4c47ee3aa263601f05871fcc99932f85ccc3e459`  
**Schema Progression:** `121` → `125` (M8.1) → `126` (M8.2) → `130` (M8.3) → **`133`** (M8.4, local)

---

## 1. Purpose
Module 8.4 provides decimal-safe revenue intelligence, Pareto/ABC product mix analysis, honest profitability availability reporting, explainable revenue opportunity detection, and isolated simulation-only pricing/volume/mix/recovery scenarios — integrated cleanly with Modules 8.1 (benchmarking), 8.2 (optimization & `scenario_simulations`), and 8.3 (strategic planning).

## 2. Additive Database Schema (`130 → 133`, 3 Tables)
Migration: [phase8_4_revenue_profitability.sql](./database/migrations/phase8_4_revenue_profitability.sql)  
Models: [revenue_intelligence.py](./backend/app/models/revenue_intelligence.py)

1. **`revenue_analysis_runs`** — Snapshot of scope, period, data availability matrix, outlet metrics, product mix/ABC summary, daily trends, profitability block, and cross-module FKs (`benchmark_run_id`, `optimization_run_id`, `strategic_planning_run_id`).
2. **`revenue_opportunities`** — Deduplicated, strictly advisory revenue/margin opportunities (`approval_required=True`, expiry, evidence, assumptions, uncertainty).
3. **`revenue_scenario_evaluations`** — Simulation-only scenario evaluations (`is_simulation_only=True`, sensitivity grid, `margin_basis`, linked to existing `scenario_simulations`).

## 3. Reused Infrastructure
- Operational data: `sales`, `products`, `inventory`, `payroll`, `marketing_campaigns`, `employees`
- Module 5: `InventoryRiskAssessment`, `ScenarioSimulation`
- Module 7: `record_audit_event` (`decision_audit_logs`), `scoped_outlet_ids`
- Module 8.1: `BenchmarkRun`, `BenchmarkOutletScore`, `resolve_authorized_outlets`
- Module 8.2: `BusinessOptimizationRun`
- Module 8.3: `StrategicPlanningRun`
