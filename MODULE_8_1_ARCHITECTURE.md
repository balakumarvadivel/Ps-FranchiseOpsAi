# FranchiseOps AI — Module 8.1 Architecture
## Cross-Outlet Intelligence & Benchmarking Foundation

**Date:** `2026-12-28`  
**Branch:** `feature/module-7-agentic-automation`  
**Baseline Commit:** `4c47ee3aa263601f05871fcc99932f85ccc3e459`

---

## 1. Architectural Goals & Reuse Strategy

Module 8.1 adds a real, backend-driven cross-outlet benchmarking layer on top of the verified Module 5–7 platform without duplicating registries, orchestrators, or authorization code:

- **Reused Data Models:** `Outlet`, `Sale`, `Product`, `Payroll`, `Inventory`, `Employee`, `Attendance`, `Shift`, `Audit`, `OperationalIncident`, `MarketingCampaign`.
- **Reused Authorization:** `get_current_user`, `require_role`, and fail-closed `scoped_outlet_ids(current_user, db)` from `app.core.deps`.
- **Reused Module 7 Orchestration & Governance:** `OrchestrationCoordinator.create_run(...)` / `execute_run(...)` (reusing `AGENT_REGISTRY` & governance gates), `Recommendation` model (`risk_class="approval_required"`, `status="open"`), and append-only `record_audit_event(...)` (`DecisionAuditLog`).
- **Reused Frontend Primitives:** `DashboardLayout`, `PageHeader`, `GlassCard`, `KPICard`, `StatusBadge`, `EmptyState`, `ErrorState`, `CardSkeleton`, `@tanstack/react-query`, `recharts`.

---

## 2. Database Schema (Additive: `121 → 125` Tables)

Migration: `database/migrations/phase8_1_cross_outlet_benchmarking.sql` (mirrored in `database/schema.sql` and `backend/app/models/benchmarking.py`).

1. **`benchmark_profiles`** — Versioned weight & policy profiles (`domain_weights_json`, `metric_weights_json`, `outlier_iqr_multiplier`, `min_comparable_outlets`, `min_completeness_pct`, `include_inactive`, `is_default`).
2. **`benchmark_runs`** — Persisted execution snapshot (`run_uid`, `period_start`, `period_end`, `scope_type`, `region`, `outlet_ids_json`, `outlet_count`, `ranked_count`, `excluded_count`, `data_completeness_avg`, `weights_snapshot_json`, `summary_json`, `limitations_json`, `orchestration_run_id`).
3. **`benchmark_outlet_scores`** — Per-outlet normalized scores, raw metrics, `missing_metrics_json`, `outlier_flags_json`, `evidence_refs_json`, `rank`, `tier`, `confidence_level`, `is_comparable`, `exclusion_reason`.
4. **`benchmark_findings`** — Explainable cross-outlet findings (`GAP`, `BEST_PRACTICE`, `CONFLICT`, `OUTLIER`, `DATA_QUALITY`), `observation_kind`, `evidence_refs_json`, optional `recommendation_id` FK (`SET NULL`).

Compatible with both PostgreSQL 18 and SQLite.

---

## 3. Deterministic Benchmarking Methodology (`v1.0`)

### Domain & Metric Weights
- **Financial (`40%`):** `revenue` (`0.40`, observed), `gross_margin_pct` (`0.30`, calculated), `discount_rate_pct` (`0.15`, calculated, lower-is-better), `payroll_cost_ratio_pct` (`0.15`, calculated, lower-is-better).
- **Operational (`40%`):** `inventory_health_pct` (`0.20`, observed), `stockout_rate_pct` (`0.15`, observed, lower-is-better), `inventory_turnover` (`0.10`, calculated), `attendance_rate_pct` (`0.15`, observed), `shift_completion_pct` (`0.10`, observed), `audit_compliance_score` (`0.20`, observed), `incident_count` (`0.10`, observed, lower-is-better).
- **Marketing (`20%`):** `campaign_roi_pct` (`0.45`, calculated), `conversion_rate_pct` (`0.35`, calculated), `cost_per_conversion` (`0.20`, calculated, lower-is-better). Outlet-specific campaigns only (`outlet_id IS NOT NULL`).

### Normalization, Outlier Protection & Missing Data
- **Tukey IQR winsorization:** When `>= 4` comparable outlets report a metric, normalization inputs are clipped to `[Q1 - k*IQR, Q3 + k*IQR]` (`k=1.5` default). Raw values are preserved verbatim; outliers are flagged (`HIGH_OUTLIER` / `LOW_OUTLIER`).
- **Min-max scaling (`0..100`):** Respects `higher_is_better` / `lower_is_better`. Tied values yield neutral `50.0` (`zero_variance=true`).
- **No fabricated defaults:** Missing metrics return `None` with explicit `reason`; weights renormalize strictly over available metrics.
- **Confidence levels:** `HIGH` (`>= 80%`), `MEDIUM` (`>= 50%`), `LOW` (`>= min_completeness_pct`, default `35%`), `INSUFFICIENT` (`< 35%`, excluded from ranking).
- **Comparability guards:** Inactive outlets excluded by default; outlets opened `< 30` days before `period_end` are excluded from peer ranking; single-outlet scope returns `SINGLE_OUTLET_SCOPE` with no peer ranking.
- **Tiering (relative spread, no arbitrary revenue thresholds):** `LEADER` (top quartile and `>= median + 5.0` when spread `>= 5.0`), `LAGGING` (bottom quartile and `<= median - 5.0`), `AVERAGE` otherwise.

### Explicitly Unavailable Metrics
- `operating_expenses_total` — No general-ledger operating expense table exists (only payroll `net_pay` and product COGS).
- `net_profit` — Cannot be computed honestly without operating expenses.
- `network_campaign_attribution` — Network-wide campaigns (`outlet_id IS NULL`) excluded from per-outlet scoring.

---

## 4. API Contracts (`/api/v1/benchmarking`)

| Method | Path | Roles | Purpose |
|---|---|---|---|
| `GET` | `/methodology` | Any authenticated | Active formulas, weights, thresholds & unavailable disclosures |
| `GET` | `/profiles` | Any authenticated | List active benchmark weight profiles |
| `POST` | `/profiles` | `admin` | Create configurable profile (strict weight validation) |
| `POST` | `/runs` | Any authenticated (scoped) | Execute & persist cross-outlet benchmark run |
| `GET` | `/runs` | Any authenticated (scoped) | Paginated benchmark runs within caller scope |
| `GET` | `/runs/{run_id}` | Any authenticated (scoped) | Detailed run scores, exclusions & limitations |
| `GET` | `/runs/{run_id}/compare` | Any authenticated (scoped) | Side-by-side raw + normalized metric matrix |
| `GET` | `/runs/{run_id}/metrics/{metric_key}` | Any authenticated (scoped) | Single metric distribution, IQR bounds & flags |
| `GET` | `/runs/{run_id}/findings` | Any authenticated (scoped) | Filterable findings (`GAP`, `BEST_PRACTICE`, `CONFLICT`, `OUTLIER`, `DATA_QUALITY`) |
| `POST` | `/findings/{finding_id}/recommend` | `admin`, `regional_manager` | Route finding to `Recommendation` (`open`, `approval_required`) |
| `POST` | `/runs/{run_id}/orchestrate` | `admin`, `regional_manager` | Launch linked Module 7 `OrchestrationRun` |
| `GET` | `/trends` | Any authenticated (scoped) | Multi-period trends (revenue, gross margin, inventory health, attendance) |

---

## 5. Future Integration Opportunities (Module 8.2+)
- Link benchmark findings directly to Module 5 predictive forecasts (`sales_forecast_runs`) and Module 7 adaptive learning outcomes (`agent_learning_outcomes`).
- Add automated scheduled cross-outlet benchmark snapshots (using APScheduler) and WebSocket notifications.
- Introduce outlet peer-clustering once store-size / format attributes exist in the schema.
