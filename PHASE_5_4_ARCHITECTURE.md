# Module 5, Phase 5.4 — Forecast Accuracy Monitoring & Model Governance Architecture

**Worktree:** `d:\programs\psFranchiseOpsAi-module5`  
**Branch:** `feature/module-5-predictive-intelligence`  
**Base Commit:** `545b0429d8ba8a60986ee7895b6596e8ea8f3a9e`  
**Schema Version:** `78 → 81` tables (additive, idempotent, reversible)

---

## 1. Distinction of Concepts

- **Backtesting results** (Phases 5.2–5.3): expanding-window historical validation prior to forecast issuance.
- **Real-world forecast evaluation** (Phase 5.4): matching previously persisted forecast points against **completed** actual periods (`period_end < as_of_date`).
- **Forecast accuracy**: operational `max(0, 100 - WAPE)` when `SUM(|actual|) > 0`; otherwise `None` (never misleading `100%`).
- **Model governance status**: advisory health classification (`insufficient_evidence` | `healthy` | `under_review` | `degraded` | `unavailable`) — never auto-replaces models.
- **Operational drift alerts**: rule-based threshold comparison (`detection_method="operational_threshold"`) between recent and reference evaluation windows — explicitly distinguished from formal statistical hypothesis tests.

---

## 2. Actualization & Metrics

### Actualization (`backend/app/services/predictive/governance.py`)
- **Sales forecasts (Phase 5.2):** matches `outlet_id`, `frequency`, and UTC period bounds against `SUM(sales.total_amount)` (net sales after discount, duplicates/invalid negative rows excluded).
- **Inventory demand forecasts (Phase 5.3):** matches `(outlet_id, product_id)` and period bounds against `SUM(sales.quantity)`. Missing sales rows are counted as `missing_actual_points_count` (never assumed confirmed zero demand); `possible_censored_demand=True` is preserved.
- **States:** `pending_actuals`, `partially_evaluated`, `evaluated`, `insufficient_data`, `evaluation_error`.
- **Idempotency:** unique `(forecast_type, forecast_run_id)` updates in place rather than creating duplicate evaluation rows.

### Shared Metrics (`backend/app/services/predictive/evaluation.py`)
- `MAE = mean(|actual - predicted|)`
- `RMSE = sqrt(mean((actual - predicted)^2))`
- `WAPE = SUM(|actual - predicted|) / SUM(|actual|) * 100` (`None` + `wape_unavailable_reason` if `SUM(|actual|) == 0`)
- `accuracy_pct = max(0, 100 - WAPE)` (`None` when WAPE is `None`)
- `MAPE`: skips `actual == 0` (`None` if all actuals zero)
- `sMAPE`: skips `|actual| + |predicted| == 0` (`None` if no valid pairs)
- `forecast_bias = mean(predicted - actual)` (**positive = overforecasting, negative = underforecasting**)

---

## 3. Configurable Governance & Drift Thresholds

`GOVERNANCE_THRESHOLDS`:
- `min_evaluated_observations = 6`, `min_evaluation_runs = 2` (fewer → `insufficient_evidence`)
- `wape_healthy_max_pct = 20.0`, `wape_review_max_pct = 35.0`
- `degraded_consecutive_poor_windows = 2` (single poor window yields `under_review`, never `degraded`)
- Drift (`operational_threshold`): requires `recent_samples >= 4` AND `reference_samples >= 4`
  - `error_increase`: `recent_wape >= reference_wape + 10.0` percentage points
  - `persistent_overforecast`: `recent_bias / recent_mean_actual >= 0.25`
  - `persistent_underforecast`: `recent_bias / recent_mean_actual <= -0.25`
  - Deduplicated via `dedup_key`; auto-marks `recovered` when subsequent runs clear thresholds.

---

## 4. Database Schema (`database/migrations/phase5_4_forecast_governance.sql`)

Three outlet-scoped tables (`78 → 81`):
- `forecast_actual_evaluations` (unique `(forecast_type, forecast_run_id)`)
- `forecast_governance_decisions` (`is_advisory_only = TRUE`)
- `forecast_drift_events` (unique `dedup_key`, `status: active | recovered`, `detection_method: operational_threshold`)

All 3 models registered in `backend/app/core/scoping.py` and verified by `backend/tests/test_query_scoping_guard.py`.
