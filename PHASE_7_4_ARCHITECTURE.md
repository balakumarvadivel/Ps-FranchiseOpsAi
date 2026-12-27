# FranchiseOps AI — Module 7.4: Adaptive Learning & Feedback Architecture

**Date:** 2026-12-27  
**Worktree:** `d:\programs\psFranchiseOpsAi-module7`  
**Branch:** `feature/module-7-agentic-automation`  
**Base Commit:** `4265cd7c5e7e644697c9685d1f7fd2fdb9094f60`  
**Schema Delta:** `107 → 112` tables (`+5` additive tables)

---

## 1. Design Principles & Safety Invariants

Module 7.4 adds a **governed, evidence-backed adaptive learning layer** on top of the existing 7 registered agents (`outlet_performance`, `inventory`, `workforce`, `marketing`, `audit`, `intelligence_orchestrator`, `notification_action`), Phase 7.1 orchestration, Phase 7.2 human resolution, and Phase 7.3 collaboration & delegation.

Key invariants enforced in backend code and database constraints:
1. **No Self-Modification of Security or Policies:** Learning profiles are strictly allowlisted to safe advisory parameters (`ranking_weight`, `freshness_bias`, `min_confidence_hint`, `advisory_mode`, `conflict_priority_adjustment`, `notes`). Governance-critical keys (`allowed_roles`, `permissions`, `roles`, `is_enabled`, `requires_approval`, `approval_required`, `bypass_approval`, `auto_execute`, `execute_actions`, `max_retries`, `timeout_seconds`, `max_depth`, `max_concurrent`, `allowed_capabilities`, `secret_key`, `policy`) are hard-blocked (`HTTP 400`).
2. **Unverified Feedback Is Never Ground Truth:** Every submitted feedback record starts as `UNVERIFIED` and requires explicit verification (`VERIFIED` / `REJECTED`) before entering evaluation scoring.
3. **Delayed Outcomes Exclude Missing Data:** Outcomes start as `PENDING_OBSERVATION` or `OBSERVED`; verification rejects `VERIFIED` while `outcome_alignment == "pending"`. Missing/unverified outcomes are counted in `unverified_or_missing_count` / `outcome_missing_excluded` and **never** enter the performance-score denominator.
4. **Evidence Independence & Anti-Skew Gates:**
   - Reuses Phase 7.3 `compute_evidence_fingerprint` and `redact_intelligence_data` to flag duplicate underlying evidence (`is_duplicate_evidence=True`, excluded from evaluation).
   - `MIN_VERIFIED_SAMPLES = 3` (`< 3` → `INSUFFICIENT_EVIDENCE`).
   - `MAX_SINGLE_USER_RATIO = 0.65` (dominant user skew → `EVALUATION_ONLY`).
   - `MIN_CONFIDENCE_THRESHOLD = 60.0` (low avg confidence → `EVALUATION_ONLY`).
   - `DEGRADATION_DROP_THRESHOLD = 15.0` (drop `>= 15` pts from prior baseline → `degradation_detected=True` + WS alert).
5. **Segregation of Duties & Reversible Profiles:**
   - Only `admin` and `regional_manager` may approve, reject, or roll back learning profiles (`HTTP 403` otherwise).
   - Self-approval is hard-blocked (`proposed_by_user_id == approver.id` → `HTTP 403`).
   - PostgreSQL row-level locking (`SELECT ... FOR UPDATE`) serializes approval/supersession/rollback transitions.
   - Rollback marks an `ACTIVE` profile `ROLLED_BACK` and atomically restores its `previous_active_profile_id` from `SUPERSEDED` back to `ACTIVE`.
6. **Zero Autonomous Business Mutations:** Learning endpoints never create `PurchaseOrderDraft` or `ActionRecord` rows.
7. **Reuse Over Duplication:** Existing Phase 4.8 / Module 5 outcome tables (`recommendation_outcomes`, `prescriptive_outcomes`, `forecast_actual_evaluations`) are referenced optionally via `linked_outcome_table` / `linked_outcome_id`, and audit events mirror to `decision_audit_log`.

---

## 2. Database Schema (`+5` Tables: `107 → 112`)

Migration file: `database/migrations/phase7_4_adaptive_learning.sql` (mirrored in `database/schema.sql`):

| Table | Purpose | Key Constraints / Indexes |
| --- | --- | --- |
| `agent_learning_feedback` | Structured human/operator/system feedback linked optionally to runs, delegations, recommendations, or conflict resolutions | `feedback_uid` UNIQUE, `idempotency_key` UNIQUE, `evidence_fingerprint`, `is_duplicate_evidence`, `verification_status` |
| `agent_learning_outcomes` | Delayed expected vs. observed outcome records with optional link to existing outcome tables | `outcome_uid` UNIQUE, `idempotency_key` UNIQUE, `outcome_alignment`, `verification_status`, `evidence_fingerprint` |
| `agent_learning_evaluations` | Windowed historical performance & evidence-quality snapshots integrating P7.3 delegation & P7.2 conflict-resolution signals | `evaluation_uid` UNIQUE, `evidence_quality_status`, `performance_score`, `baseline_score`, `degradation_detected`, `dominant_user_ratio` |
| `agent_learning_profiles` | Versioned advisory tuning profiles (`PROPOSED` / `ACTIVE` / `SUPERSEDED` / `REJECTED` / `ROLLED_BACK`) | `profile_uid` UNIQUE, `uq_alp_agent_scope_ver (agent_key, outlet_scope_key, version)`, `previous_active_profile_id` |
| `agent_learning_audit_events` | Immutable audit log for all learning lifecycle transitions (also mirrored to `decision_audit_log`) | `event_uid` UNIQUE, `(agent_key, created_at)`, `entity_uid`, `event_type` |

---

## 3. Architecture & API Surface

```mermaid
flowchart LR
    FB["Feedback (/feedback, UNVERIFIED)"] --> VF["Verify (/verify -> VERIFIED/REJECTED)"]
    OUT["Outcome (/outcomes, PENDING_OBSERVATION)"] --> VO["Verify (/verify -> VERIFIED/INSUFFICIENT_DATA)"]
    VF --> EV["Evaluator (/evaluations)"]
    VO --> EV
    P73["P7.3 Delegations & P7.2 Resolutions"] --> EV
    EV -->|"SUFFICIENT only"| PR["Propose Profile (/profiles/propose)"]
    PR -->|"Independent admin/regional_manager"| AP["Approve (/approve -> ACTIVE, supersedes prior)"]
    PR --> RJ["Reject (/reject -> REJECTED)"]
    AP --> RB["Rollback (/rollback -> ROLLED_BACK, restores prior ACTIVE)"]
    EV -->|"drop >= 15 pts"| DEG["learning.degradation_detected WS event"]
```

Mounted at `/api/v1/orchestration/learning` (JWT + fail-closed `scoped_outlet_ids` + Pydantic v2 `extra="forbid"`):
- `POST /feedback`, `GET /feedback`, `POST /feedback/{feedback_uid}/verify`
- `POST /outcomes`, `GET /outcomes`, `POST /outcomes/{outcome_uid}/verify`
- `GET /metrics/{agent_key}`, `POST /evaluations`, `GET /evaluations`
- `POST /profiles/propose`, `GET /profiles`, `POST /profiles/{profile_uid}/approve`, `POST /profiles/{profile_uid}/reject`, `POST /profiles/{profile_uid}/rollback`
- `GET /audit`

Realtime WebSocket events (commit-before-broadcast, outlet-isolated):
`learning.feedback_received`, `learning.outcome_verified`, `learning.evaluation_completed`, `learning.adjustment_proposed`, `learning.adjustment_rejected`, `learning.profile_activated`, `learning.profile_rolled_back`, `learning.degradation_detected`.
