# Module 5, Phase 5.5 — Architecture: Prescriptive Intelligence & Business Scenario Planning

## 1. Purpose & Design Boundary

Phase 5.5 converts the predictive foundation (Phase 5.1), sales forecasts (Phase 5.2), inventory demand & stockout risk assessments (Phase 5.3), and accuracy monitoring & model governance (Phase 5.4) into an **explainable, strictly advisory decision-support and scenario-planning layer**.

### Non-Negotiable Safety Boundaries
- **Advisory-only recommendations:** `is_advisory_only = TRUE` on every `prescriptive_recommendations` record.
- **Simulation-only scenarios:** `is_simulation_only = TRUE` on every `scenario_simulations` record.
- **Zero mutation of operational state:** Phase 5.5 never modifies `inventory`, `sales`, `products`, or persisted forecast runs/points.
- **Zero autonomous execution:** Phase 5.5 never creates `PurchaseOrderDraft` records and never triggers Phase 4.4 safe action execution.
- **Governance-aware uncertainty:** Phase 5.4 `ForecastGovernanceDecision` and active `ForecastDriftEvent` records gate forecast-based recommendations and explicitly surface degradation/drift warnings.

---

## 2. Database Schema Extension (`81 → 84` tables)

Migration file: `database/migrations/phase5_5_prescriptive_intelligence.sql` (additive, idempotent, reversible manual rollback block). Synced with `database/schema.sql`.

| Table | Purpose | Key Constraints / Indexes |
| --- | --- | --- |
| `prescriptive_recommendations` | Persisted advisory recommendations with explainable priority scoring, governance/drift disclosure, structured evidence, lifecycle timestamps, and missing-input flags | `UNIQUE(recommendation_uid)`, `UNIQUE(dedup_key)`, FKs to `outlets`, `products`, `forecast_actual_evaluations`, `forecast_governance_decisions`, `inventory_risk_assessments`, `users`; indexed on `category`, `outlet_id`, `product_id`, `status`, `priority`, `created_at` |
| `scenario_simulations` | Persisted read-only baseline-vs-scenario simulations for sales, demand, and inventory replenishment | `UNIQUE(simulation_uid)`, FKs to `outlets`, `products`, `users`; indexed on `scenario_type`, `outlet_id`, `created_at` |
| `recommendation_feedback` | User ratings and qualitative comments attached to a recommendation | FK `recommendation_id` (`ON DELETE CASCADE`), `outlet_id`, `created_by`; indexed on `recommendation_id`, `outlet_id` |

### ORM & Query Scoping
- Models added in `backend/app/models/predictive.py`: `PrescriptiveRecommendation`, `ScenarioSimulation`, `RecommendationFeedback`.
- Exported in `backend/app/models/__init__.py`.
- All three outlet-scoped models registered in `backend/app/core/scoping.py` and mirrored in `backend/tests/test_query_scoping_guard.py`.

---

## 3. Priority Scoring & Governance Gating (`backend/app/services/predictive/prescriptive.py`)

### Explainable Scoring Formula (`compute_priority`)
Raw score ∈ [0, 100]:

`raw = clamp(urgency, 0..35) + clamp(impact_magnitude, 0..25) + confidence_pts + clamp(data_completeness, 0..10) + clamp(duration_weight, 0..10)`

- `confidence_pts`: `high = 20.0`, `medium = 12.0`, `low = 5.0`
- Bands: `critical >= 80`, `high >= 60`, `medium >= 40`, `low >= 20`, else `informational`.
- **Uncertain-forecast safety cap:** Whenever `governance_status != "healthy"`, the priority score is capped at **`69.0`** (`PRIORITY_CONFIG["uncertain_score_cap"]`), preventing any uncertain, degraded, unavailable, or insufficient-evidence forecast from ever producing a `critical` recommendation.

### Evidence Separation
Every recommendation separates its evidence payload (`evidence_json` + `assumptions_json`) into distinct categories:
- observed facts
- forecast evidence
- rule inferences
- scenario assumptions

Missing schema inputs are disclosed explicitly via `missing_inputs_json` (e.g., `INVENTORY_MISSING_INPUTS`: `supplier_lead_time_days`, `procurement_cost_terms`, `historical_stock_movements`).

---

## 4. Recommendation Lifecycle State Machine

Enforced by `RECOMMENDATION_TRANSITIONS` in `transition_recommendation()` (illegal transitions raise `RecommendationTransitionError` → HTTP `409 Conflict`):

- `generated` → `pending_review`, `accepted`, `rejected`, `expired`
- `pending_review` → `accepted`, `rejected`, `expired`
- `accepted` → `in_progress`, `completed`, `rejected`, `expired`
- `in_progress` → `completed`, `rejected`, `expired`
- `rejected` → `pending_review`
- `completed` → *(terminal)*
- `expired` → *(terminal)*

Every lifecycle transition emits an audit record via the existing `app.services.audit_trail.record_audit_event()`.

---

## 5. API Surface (`/api/v1/predictive/prescriptive/*`)

Added in `backend/app/routers/predictive.py` (10 endpoints, all outlet-scoped via `scoped_outlet_ids` and `apply_outlet_scope`):

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/recommendations/generate` | Generate deduplicated advisory recommendations with governance/drift checks |
| `GET` | `/recommendations/summary` | KPI rollup (`total`, `critical_or_high`, `awaiting_review`, `completed`, `insufficient_evidence`, `drift_flagged`) |
| `GET` | `/recommendations` | Filtered paginated list ordered by `priority_score DESC, id DESC` |
| `GET` | `/recommendations/{rec_id}` | Single recommendation detail + feedback history |
| `POST` | `/recommendations/{rec_id}/transition` | Strict FSM lifecycle transition (`409` on illegal transition) |
| `POST` | `/recommendations/{rec_id}/feedback` | Record rating/comment feedback (`201`) |
| `POST` | `/scenarios/run` | Run read-only sales/demand/inventory scenario simulation (`201`) |
| `GET` | `/scenarios` | List persisted scenario simulations |
| `GET` | `/opportunities/outlets` | Sales & operational recommendations ordered by priority |
| `GET` | `/opportunities/inventory` | Inventory recommendations ordered by priority |

---

## 6. Frontend Integration

- `frontend/src/services/predictiveService.js`: Client methods for prescriptive recommendations, transitions, feedback, summary, opportunities, and scenario simulations.
- `frontend/src/pages/predictive/PredictiveCenter.jsx`: Added **`Prescriptive Intelligence`** tab preserving all prior Module 5 tabs:
  - KPI summary cards
  - Recommendation list with priority score/basis, governance/drift indicators, uncertainty note, and `Accept` / `Reject` actions
  - Scenario Planner with Recharts baseline-vs-scenario comparison chart and explicit simulation-only disclaimer
