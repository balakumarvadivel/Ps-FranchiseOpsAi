# Module 8.2 — Optimization Governance & Advisory Controls

**Scope:** Decision safety, human-in-the-loop controls, model governance reuse, auditability, and security exception continuity.

---

## 1. Strictly Advisory Design (Zero Autonomous Execution)

Module 8.2 **never** executes mutations on core operational tables (`sales`, `inventory`, `employees`, `shifts`, `payroll`, `marketing_campaigns`).

1. **Opportunity synthesis** (`_synthesize_opportunities` in [engine.py](./backend/app/services/optimization/engine.py)) assigns every generated opportunity:
   - `risk_class: "approval_required"`
   - Explicit `assumptions`, `uncertainty_note`, `observed_evidence`, `validation_method`, and 14-day `expires_at`.
   - `confidence_level` (`high` / `medium` / `low`) tied directly to data completeness and sample length.
2. **Idempotent materialization** (`POST /api/v1/optimization/runs/{run_id}/materialize-recommendations`):
   - Restricted to `admin` and `regional_manager` via `require_role`.
   - Inserts into existing Module 5 `prescriptive_recommendations` with `is_advisory_only=True`, `status="pending_review"`, `governance_status="advisory_review"`, and `dedup_key="m82:{opportunity_key}"`.
   - Repeated calls return existing `reused_ids` with `created_ids=[]`.
3. **Isolated what-if simulations** (`POST /api/v1/optimization/scenarios/simulate`):
   - Persists exclusively to existing `scenario_simulations` with `is_simulation_only=True`.
   - Verified in both SQLite and PostgreSQL 18 tests to produce zero changes to `Inventory.quantity` or `Employee` row counts.
4. **Module 7 orchestration handoff** (`POST /api/v1/optimization/runs/{run_id}/orchestrate`):
   - Restricted to `admin` and `regional_manager`.
   - Reuses `OrchestrationCoordinator` with idempotency key `opt_orch_{run_uid}`. Repeated calls reuse the linked `orchestration_run_id` (`reused: true`).

## 2. Unified Model Governance Reuse

`GET /api/v1/optimization/governance` aggregates existing authoritative governance records (scoped to `scoped_outlet_ids` for non-admin roles):
- `ForecastGovernanceDecision` (ordered by `decided_at DESC`, exposes `status_after`, `reason`, `decided_at`)
- `ForecastActualEvaluation` (ordered by `evaluated_at DESC`, exposes `evaluation_state`, `mae`, `rmse`, `wape_pct`, `forecast_bias`)
- `ForecastDriftEvent` (filtered to `status == "active"`, ordered by `detected_at DESC`, exposes `severity`, `explanation`)
- `PrescriptiveOutcome` (total and breakdown by `outcome_status`)
- `AgentEvaluationRun` (admin-only, Module 7.6 agent degradation monitoring)

> Note: An initial field-name mismatch (`created_at` / `governance_status` / `reason_summary` / `summary` instead of the actual M5 column names `decided_at` / `status_after` / `reason` / `evaluated_at` / `detected_at` / `explanation`) was detected by the SQLite regression run and fixed immediately before the final PostgreSQL 18, Playwright, and post-fix SQLite verifications.

## 3. Append-Only Audit Trail

Every state-changing Module 8.2 action emits an event via `record_audit_event`:
- `optimization.run_completed`
- `optimization.recommendations_materialized`
- `optimization.scenario_simulated`
- `optimization.orchestration_triggered`

## 4. Retained Security Exception Status

- **Exception ID:** `SEC-EXC-2026-PILLOW-137940`
- **Vulnerability:** `CVE-2026-137940` / `GHSA-rr9w-vmjp-9cg9` (`pillow==13.0.0`, transitive via `reportlab==4.2.2`)
- **Status:** `OPEN` / `TEMPORARILY ACCEPTED` through **`2027-01-15`** (approved by owner account `balakumarvadivel` on `2026-12-28T14:12+05:30` per [SEC-EXC-2026-PILLOW-137940_DECISION_PACKAGE.md](./SEC-EXC-2026-PILLOW-137940_DECISION_PACKAGE.md))
- **Enforcement:** `backend/requirements.txt` and `pip-audit` CI step remain untouched and unsuppressed.
