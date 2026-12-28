# Module 8.4 — Governance & Security Report

- **Authentication & Isolation:** All `15` endpoints under `/api/v1/revenue-intelligence` require JWT (`get_current_user`) and enforce fail-closed `scoped_outlet_ids`.
- **Cross-Scope Prevention:** `run_revenue_analysis` verifies `outlet_ids.issubset(allowed)` before linking any M8.1 `BenchmarkRun`, M8.2 `BusinessOptimizationRun`, or M8.3 `StrategicPlanningRun`.
- **Rejection Paths Verified:** Unauthenticated → `401`; cross-outlet/region run or scenario → `403`; accessing another outlet's analysis run → `403`; invalid run/opportunity → `404`.
- **Advisory & Approval:** All `RevenueOpportunity` rows set `approval_required=True` and never bypass Module 7/8.3 approvals. All scenarios remain `is_simulation_only=True`.
- **Audit Trail:** Emits `revenue_intelligence.run_completed` and `revenue_intelligence.scenario_simulated` via `record_audit_event`.
- **Static Security (Bandit, `task-5330`):** `No issues identified.`, `45,676` LOC, `0` High / `0` Medium / `4` Low, `0` `#nosec`, `BANDIT_EXIT=0`.
- **Inherited Dependency Exception:** `SEC-EXC-2026-PILLOW-137940` (`pillow==13.0.0`, `CVE-2026-137940`) remains `OPEN` / `TEMPORARILY ACCEPTED` through `2027-01-15`.
