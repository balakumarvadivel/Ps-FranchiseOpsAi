# FranchiseOps AI — Module 7.5: Risk-Aware Autonomous Execution Architecture

**Date:** 2026-12-27  
**Worktree:** `d:\programs\psFranchiseOpsAi-module7`  
**Branch:** `feature/module-7-agentic-automation`  
**Base Commit:** `4265cd7c5e7e644697c9685d1f7fd2fdb9094f60`  
**Schema Delta:** `112 → 116` tables (`+4` additive tables)

---

## 1. Zero-Duplication Reuse Strategy

Phase 7.5 wraps — and never bypasses or duplicates — the existing platform engines:
- **`ACTION_REGISTRY`** (`app.services.action_registry`): 6 registered action types, Pydantic v2 `extra="forbid"` schemas, server-computed costs, and `allowed_roles`.
- **`action_engine`** (`app.services.action_engine`): `create_action_record`, `submit_action`, all 14 checks in `verify_execution_authorization`, optimistic locking, isolated worker session, retries, post-execution verification, and drift compensation.
- **`AutonomyPolicy` (`autonomy_policies`)** (Phase 4.8.6): Reused directly for policy storage, with immutable version snapshots recorded in `autonomy_policy_versions`.
- **`AutonomyEmergencySwitch` (`autonomy_emergency_switches`)** (Phase 4.8.6): Reused directly (`switch_key='global'` for global Emergency Stop; `switch_key='approval_only'` for global Approval-Only mode).
- **`NEVER_AUTONOMOUS_ACTIONS`**: Honored permanently so `purchase_order_draft`, `email_notification`, `inventory_status_update`, `staff_shift_assignment`, payments, payroll, and termination can **never** be configured or executed autonomously.
- **Phase 7.4 `AgentLearningEvaluation` / `AgentLearningProfile`**: Consulted read-only for agent reliability; never overrides policy or authorization.
- **`DecisionAuditLog`**: Mirrored on every risk assessment, decision, policy change, control switch toggle, and gated execution attempt.

---

## 2. Deterministic Risk Model

Every assessment computes a bounded score `[0, 100]` mapped to:
- `0 – 24`: **`LOW`**
- `25 – 49`: **`MEDIUM`**
- `50 – 74`: **`HIGH`**
- `75 – 100`: **`CRITICAL`**

Factor weights:
| Factor | Score Contribution |
| --- | --- |
| Base action risk (`ACTION_REGISTRY`) | `low=10`, `medium=30`, `high=50`, `critical=80`, unregistered=`95` |
| Domain impact (ops/inv/wf/cust) | `internal_notification=2`, `recommendation_status_update=2`, `inventory_status_update=10`, `staff_shift_assignment=10`, `email_notification=12`, `purchase_order_draft=10` |
| Financial impact | `<1k: +2`, `1k–10k: +8`, `10k–50k: +18`, `>=50k: +30`, missing PO cost: `+25` |
| Scope | Network-wide (`outlet_id=None`): `+15` |
| Evidence confidence | Missing: `+20` (**never 0**), `<60%: +25`, `60–79%: +10`, `>=80%: +0` |
| Evidence freshness | Missing: `+15` (**never 0**), `>48h: +20`, `>24h: +10`, `<=24h: +0` |
| Conflict flag | `has_conflict=True`: `+25` |
| Phase 7.4 learning reliability | `DEGRADED: +20`, non-`SUFFICIENT: +10`, `NO_EVALUATION: +5`, `SUFFICIENT` score>=80 with active profile: `-5` |

Missing metrics are explicitly tracked in `missing_metrics_json` and **always prevent auto-execution**.

---

## 3. Execution Decision Rules & Flow

```mermaid
flowchart LR
    REQ["Proposed Action + Evidence"] --> RA["Risk Assessment (0-100, LOW/MED/HIGH/CRIT)"]
    RA --> DE["Decision Engine (10 Rules)"]
    DE -->|"Invalid / Unauthorized / Cross-Outlet / CRITICAL"| REJ["REJECT (0 mutations)"]
    DE -->|"Missing Policy / Disabled / Expired / Kill Switch / Approval-Only / HIGH / MED / Incomplete / Conflict / Degraded / Cap"| APR["REQUIRE_HUMAN_APPROVAL (Phase 4.3/4.4 pipeline, never executed)"]
    DE -->|"LOW + Allowlisted + Active Policy + Fresh High-Conf Evidence + All Controls Clear"| AE["AUTO_EXECUTE -> Re-assess -> Phase 4.4 execute_action() (14 checks + locking)"]
```

Every `POST /execute` call performs a **fresh real-time risk re-assessment immediately before execution** to prevent stale decisions, enforces `idempotency_key`, and delegates execution exclusively to Phase 4.4 `execute_action()`.

---

## 4. Database Schema (`+4` Tables: `112 → 116`)

Migration file: `database/migrations/phase7_5_risk_autonomy.sql` (mirrored in `database/schema.sql`):
- `risk_assessments`: Immutable risk scores, levels, factor breakdowns, reasons, missing metrics, and reassessment flags.
- `execution_decisions`: Decision records (`AUTO_EXECUTE | REQUIRE_HUMAN_APPROVAL | REJECT`), blocking gates, check results, linked `action_record_id`, execution status, and `idempotency_key`.
- `autonomy_policy_versions`: Immutable snapshot history for every create/update/toggle on the reused `autonomy_policies` table.
- `execution_risk_audit_events`: Append-only audit timeline (also mirrored to `decision_audit_log`).

---

## 5. REST API Surface (`/api/v1/orchestration/autonomy`)

All endpoints require JWT auth, enforce fail-closed `scoped_outlet_ids`, and validate payloads with Pydantic v2 `extra="forbid"`:
- `GET /status`: Control state, risk distribution, decision distribution, execution metrics.
- `POST /assess`, `GET /assessments`
- `POST /decide`, `POST /execute`, `GET /decisions`
- `GET /policies`, `POST /policies` (admin only), `POST /policies/{policy_key}/toggle` (admin only)
- `POST /controls/emergency-stop` (admin only), `POST /controls/approval-only` (admin only), `POST /controls/resume` (admin only)
- `GET /audit`

Realtime WebSocket events: `autonomy.emergency_stop.activated`, `autonomy.emergency_stop.resumed`, `autonomy.approval_only.enabled`, `autonomy.approval_only.disabled`, `autonomy.policy.created`, `autonomy.policy.updated`, `autonomy.policy.toggled`, `autonomy.decision_made`, `autonomy.action_executed`.
