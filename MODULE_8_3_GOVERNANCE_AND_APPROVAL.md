# Module 8.3 — Governance, Approval & Outcome Tracking

---

## 1. Strict Human Approval Gate
Module 8.3 **never** executes operational mutations autonomously. All consequential initiatives (`purchase_order_draft`, `shift_adjustment`, `audit_corrective_action`, `campaign_budget_change`, `operational_policy_change`) require human approval through the existing Module 7 approval engine (`app.services.approval_engine`).

- **`POST /api/v1/strategic-planning/plans/{plan_id}/submit`** creates and submits a real `ApprovalRequest` (`request_type="strategic_plan_approval"`, idempotency key `sp_approval_{plan_uid}`), transitioning the plan to `UNDER_REVIEW`.
- **`POST /api/v1/strategic-planning/plans/{plan_id}/decision`** delegates directly to `decide_approval_request`:
  - Enforces **strict self-approval block** (`requested_by != approver.id`).
  - Enforces **RBAC role hierarchy** (`admin`, `regional_manager`).
  - Enforces **optimistic version locking** (`FOR UPDATE` on PostgreSQL).
  - Rejects expired plans (`EXPIRED`).
  - Emits append-only audit events (`strategic_planning.plan_approved` / `strategic_planning.plan_rejected`).

## 2. Legal Plan Lifecycle Transitions
- `DRAFT` → `UNDER_REVIEW`, `EXPIRED`, `SUPERSEDED`
- `UNDER_REVIEW` → `APPROVED`, `REJECTED`, `EXPIRED`, `SUPERSEDED`
- `APPROVED` → `COMPLETED`, `EXPIRED`, `SUPERSEDED`
- Terminal: `REJECTED`, `EXPIRED`, `SUPERSEDED`, `COMPLETED`

## 3. Approval ≠ Execution ≠ Causal Outcome
`POST /api/v1/strategic-planning/plans/{plan_id}/outcomes` explicitly separates:
1. **`approval_state`**: `APPROVED` stays `APPROVED` if `execution_confirmed=False`.
2. **`execution_confirmed`**: only transitions `APPROVED → COMPLETED` when execution is explicitly confirmed.
3. **`causal_attribution`**: always recorded as `"unverified_observational_only"` with explicit attribution limitations.

## 4. Simulation-Only Scenario Comparison
`POST /api/v1/strategic-planning/scenarios/compare` delegates directly to Module 8.2 `run_isolated_simulation` (`scenario_simulations`, `is_simulation_only=True`). Verified zero mutation to `Inventory`, `Employee`, `Sale`, `Payroll`, or `MarketingCampaign`.

## 5. Inherited Security Exception
`SEC-EXC-2026-PILLOW-137940` (`pillow==13.0.0`, `CVE-2026-137940`) remains `OPEN` / `TEMPORARILY ACCEPTED` through **`2027-01-15`**; `backend/requirements.txt` and `pip-audit` remain untouched and unsuppressed.
