# Module 8.3 — Strategic Planning Methodology

**Methodology Version:** `v1.0`  
**Default Weights Version:** `weights_v1.0`  
**Implementation:** [evaluation.py](./backend/app/services/strategic_planning/evaluation.py)

---

## 1. Supported Strategic Objectives
- `revenue_recovery`
- `operational_efficiency`
- `inventory_workforce_alignment`
- `marketing_strategy`
- `cross_outlet_improvement`
- `risk_reduction`
- `balanced`

## 2. Configurable Versioned Evaluation Weights (`weights_v1.0`)

| Dimension | Default Weight | Notes |
| --- | --- | --- |
| `expected_business_impact` | `0.25` | Qualitative/evidence-backed impact score |
| `evidence_strength` | `0.20` | Based on available agents & evidence coverage |
| `feasibility` | `0.15` | Penalized when hard constraints fail |
| `resource_availability` | `0.10` | Inventory/workforce/comparability readiness |
| `operational_risk` | `0.15` | Higher score = lower risk |
| `execution_complexity` | `0.05` | Higher score = simpler execution |
| `strategic_alignment` | `0.10` | Alignment with selected `objective_type` |

Weights are normalized to sum to `1.0`. Custom overrides are tagged `weights_v1.0-custom` and snapshotted on each `StrategicPlanningRun`.

### Missing-Data Handling
`score_strategy_dimensions` computes the weighted average over **non-null dimensions only** (proportional renormalization). Missing dimensions are explicitly listed in `missing_dimensions` and **never** converted to zero. Confidence (`HIGH | MEDIUM | LOW | INSUFFICIENT`) degrades automatically when dimension coverage or available-agent ratio drops.

## 3. Hard Constraints (Evaluated BEFORE Ranking & Selection)

1. **`inventory_readiness`:** Blocks immediate expansion (`growth_and_marketing`) when critical/high stockout SKUs exist.
2. **`workforce_capacity`:** Blocks `growth_and_marketing` when attendance `< 70%` and `balanced_recovery` when attendance `< 65%`.
3. **`operational_risk_ceiling`:** Blocks `growth_and_marketing` at `HIGH`/`CRITICAL` composite risk and `balanced_recovery` at `CRITICAL`.
4. **`marketing_evidence`:** Blocks `growth_and_marketing` when fewer than 2 outlet-specific campaigns with positive `ad_cost` exist.
5. **`comparability_check`:** Blocks `peer_benchmark_alignment` when M8.1 marks an outlet non-comparable or no benchmark run exists.
6. **`budget_availability`:** Always marked **`UNKNOWN`** because no GL/operating-expense budget table exists in the current schema. Never assumes unlimited resources.

## 4. Candidate Strategy Ranking & Selection Rule
1. Sort compliant strategies (`hard_constraints_passed == True`) strictly ahead of non-compliant strategies.
2. Within each group, sort by descending `weighted_score`, then deterministic `strategy_key`.
3. Select the top-ranked strategy **only** if `hard_constraints_passed == True`. If every candidate violates a hard constraint, none is auto-selected and human intervention is required.

## 5. Limitations
- No causal marketing sales-lift claims; descriptive ROI only.
- No guaranteed financial savings; unit procurement costs, supplier lead times, and GL operating expenses are absent from the schema.
- Outlet size/format normalization controls are absent from M8.1 peer benchmarks.
