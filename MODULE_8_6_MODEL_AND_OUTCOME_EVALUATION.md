# Module 8.6 — Model & Outcome Evaluation

- Monitors Module 5 `ForecastActualEvaluation` counts and active `ForecastDriftEvent` records honestly (`data_drift_active | insufficient_evaluation_data | no_active_drift`).
- Does **not** retrain models automatically.
- Does **not** claim causal business impact without controlled evaluation design (`causal_impact_claimed = False`).
- Preserves Module 8.4 financial honesty: revenue ≠ profit, partial payroll/marketing ≠ total OpEx, static catalog cost ≠ historical COGS, operating/net profit = `unavailable`.
