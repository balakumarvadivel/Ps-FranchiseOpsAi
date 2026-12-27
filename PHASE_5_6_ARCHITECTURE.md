# Module 5, Phase 5.6 — Architecture: Recommendation Outcome Tracking & Business Impact Measurement

## 1. Purpose & Non-Causal Design Boundary

Phase 5.6 closes the Module 5 decision-support feedback loop by measuring what happens **after** Phase 5.5 recommendations are reviewed, accepted, rejected, or completed using real database records.

### Core Integrity Principles
- **Observed vs causal strictly separated:** `is_causal_claim` is ALWAYS `FALSE`. Every outcome records an explicit `attribution_limitation` noting that pre/post comparisons do not control for seasonality, weather, holidays, promotions, pricing, or unlogged operational changes.
- **No fabricated metrics:** Profit margins, operating costs, procurement costs, customer retention, campaign ROI, supplier savings, labor productivity, and causal revenue uplift are marked `unavailable`.
- **Missing data is never zero:** Missing sales periods and missing inventory snapshots are excluded from calculations and disclosed explicitly.
- **No silent mutation:** Phase 5.6 never modifies `sales`, `inventory`, `products`, forecasts, `purchase_order_drafts`, Phase 4.4 actions, Phase 5.5 `PRIORITY_CONFIG`, or Phase 5.4 `GOVERNANCE_THRESHOLDS`.

---

## 2. Outcome Data Audit

| Data Source | Status | Usage & Limitations |
| --- | --- | --- |
| `prescriptive_recommendations` | Available | Scope (`outlet_id`, `product_id`), `category`, `status`, `priority`, `expected_impact_json`, `reviewed_at` |
| `recommendation_feedback` | Available | Qualitative ratings and user comments |
| `sales` | Available | Observed net-sales revenue (`total_amount`) and quantities (`quantity`) via `extract_sales_history` |
| `products` | Available | SKU, category, `reorder_level`, `unit_price`, `cost_price` |
| `inventory` / `inventory_batches` | Partially available | Point-in-time snapshot only; **no** historical `stock_movements` ledger |
| `forecast_actual_evaluations` / governance / drift | Available | Realized WAPE, bias, and drift events for operational recommendations |
| `inventory_risk_assessments` | Available | Snapshot risk assessments and days of cover |
| `scenario_simulations` | Available | Baseline-vs-scenario assumptions (simulation-only) |
| Profit margin, operating cost, procurement cost, retention, campaign ROI, supplier savings, labor productivity, causal uplift | Unavailable | Never fabricated or inferred |

---

## 3. Database Schema Extension (`84 → 87` tables)

Migration file: `database/migrations/phase5_6_outcome_intelligence.sql` (additive, idempotent, reversible rollback block). Synced with `database/schema.sql`.

> **Collision Avoidance:** Phase 4.8 already owns `recommendation_outcomes` (`app.models.intelligence.RecommendationOutcome`). Phase 5.6 namespaces its tables cleanly as `prescriptive_outcomes`, `prescriptive_outcome_observations`, and `prescriptive_impact_assessments`.

| Table | Key Constraints & Purpose |
| --- | --- |
| `prescriptive_outcomes` | `UNIQUE(recommendation_id, window_label)`, `UNIQUE(outcome_uid)`. Stores baseline/follow-up window dates, frequency, metrics, absolute/% change, observation counts, expected-vs-observed comparison JSON, status, completeness %, attribution limitations, `is_causal_claim = FALSE`, and source refs. |
| `prescriptive_outcome_observations` | `UNIQUE(outcome_id, period_start, observation_source, metric_name)`. Deduplicated period-level automated or manual observations with `is_complete_period` and `possible_censored_demand`. |
| `prescriptive_impact_assessments` | `UNIQUE(recommendation_id)`, `UNIQUE(assessment_uid)`. Tracks multi-window sustained status (`insufficient_history`, `sustained_improvement`, `reversed_improvement`, `persistent_decline`, `mixed_or_flat`), `reversal_detected`, and `repeated_weak_pattern`. |

All three outlet-scoped models are registered in `backend/app/core/scoping.py`, exported in `backend/app/models/__init__.py`, and mirrored in `backend/tests/test_query_scoping_guard.py`.

---

## 4. Measurement Engine (`backend/app/services/predictive/outcomes.py`)

### Configurable Thresholds (`OUTCOME_THRESHOLDS`)
- `material_change_pct = 5.0`
- `wape_material_change_pts = 2.0`
- `min_obs_daily = 3`, `min_obs_weekly = 2`
- `min_completeness_for_confident_pct = 75.0`
- Default window lengths: `initial = 7d`, `intermediate = 14d`, `long_term = 30d`
- `high_coverage_gap_pct_pts = 25.0`
- `repeated_weak_threshold = 2`

### Window Validation & Semantics
- Rejects inverted ranges, windows > 366 days, weekly windows < 7 days, and overlapping windows (`followup_start <= baseline_end`).
- Excludes open/incomplete periods (`period_end >= today_utc`).
- Reuses `extract_sales_history` net-sales semantics.

### Outcome Statuses
`awaiting_follow_up`, `measuring`, `positive_observed_outcome`, `negative_observed_outcome`, `no_material_change`, `inconclusive` (zero baseline or insufficient observation count), `insufficient_data` (missing observations — never zero-filled), `measurement_error`.

### Expected vs Observed Impact
`compare_expected_vs_observed()` enforces strict unit compatibility:
- Returns `unavailable` when Phase 5.5 provides no numeric expected target + unit.
- Returns `incompatible_units` when units mismatch (e.g., `currency` vs `units` without validated conversion).
- Returns `insufficient_observed_data` when follow-up or baseline is missing.
- Returns `compared` with `difference` and `met_or_exceeded` only when units match.

### Sustained Monitoring & Effectiveness Analytics
- Requires ≥ 2 elapsed non-overlapping measurable windows before evaluating sustained status (`insufficient_history` otherwise).
- Detects `reversed_improvement` when an initial `positive_observed_outcome` is followed by `negative_observed_outcome` or `no_material_change`.
- Analytics breakdowns (`by_category`, `by_outlet`, `by_product_category`, `by_priority`, `by_recommendation_status`) ALWAYS separate `generated_count`, `accepted_count`, `completed_count`, and `measurable_count`, computing `positive_rate_of_measurable_pct = positive / measurable * 100` (unmeasured recommendations are excluded from the denominator and never counted as failures).
- Emits advisory-only learning signals (`coverage_gap_warning`, `weak_category_pattern`, `unsupported_expected_impact`, `recurring_outlet_negative`).

---

## 5. API Surface (`/api/v1/predictive/*`)

All endpoints require JWT authentication, strict Pydantic validation (`extra="forbid"`), and outlet scoping via `scoped_outlet_ids` / `apply_outlet_scope`. Manual observations require `admin`, `regional_manager`, or `outlet_manager` role.

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/outcomes/start` | Initialize & evaluate an outcome measurement window (`201`; idempotent dedup) |
| `POST` | `/outcomes/refresh` | Idempotently refresh eligible outcome measurements |
| `GET` | `/outcomes/effectiveness` | Aggregated effectiveness analytics, denominators, advisory signals & data audit |
| `GET` | `/outcomes/sustained/history` | List persisted sustained-impact assessments |
| `GET` | `/outcomes` | Filtered paginated outcome list (`outlet_id`, `product_id`, `category`, `status`, `window_label`, `recommendation_id`) |
| `GET` | `/outcomes/{outcome_id}` | Outcome detail + linked recommendation + observations |
| `POST` | `/outcomes/{outcome_id}/observations` | Record deduplicated manual observation (`201`; RBAC-gated) |
| `GET` | `/outcomes/{outcome_id}/comparison` | Expected-vs-observed impact comparison & attribution notice |
| `POST` | `/recommendations/{rec_id}/sustained-impact/evaluate` | Evaluate multi-window persistence & reversal |
| `GET` | `/recommendations/{rec_id}/sustained-impact` | Retrieve sustained assessment & ordered windows |

---

## 6. Frontend Integration

- `frontend/src/services/predictiveService.js`: Added 9 Phase 5.6 client methods.
- `frontend/src/pages/predictive/OutcomeIntelligenceTab.jsx`: Dedicated **`Outcome Intelligence`** tab wired into `PredictiveCenter.jsx` (all 8 prior tabs preserved), providing KPI cards, Start/Refresh controls, status filter, detail panel with expected-vs-observed & attribution notice, Recharts outcome distribution bar chart, category breakdown table with explicit denominator footnotes, advisory learning signals, and sustained-impact monitoring.
