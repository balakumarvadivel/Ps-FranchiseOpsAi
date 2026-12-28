# Module 8.6 — Governance Policy Methodology

Six seeded, versioned, configurable policies cover every required governance category without inventing arbitrary monetary limits:
1. `fin_profitability_evidence` (`financial`, blocking) — returns `INSUFFICIENT_DATA` while GL OpEx, taxes, and historical COGS are absent.
2. `ops_risk_ceiling` (`operational`) — checks Module 8.2 high/critical operational risk outlets.
3. `pred_drift_monitoring` (`predictive`) — checks Module 5 evaluations and active drift events (`INSUFFICIENT_DATA` when evaluation count is below floor).
4. `strat_unresolved_conflicts` (`strategic`, blocking) — returns `BLOCKED` when unresolved strategic conflicts exceed threshold and creates deduplicated governance issues.
5. `expl_quality_minimum` (`explainability`) — checks Module 8.5 average quality check coverage against configurable floor (`70%`).
6. `exec_approval_mandatory` (`execution`, blocking) — verifies mandatory human approval flags on strategic plans and revenue opportunities.

Statuses: `PASS | WARNING | BLOCKED | NOT_APPLICABLE | INSUFFICIENT_DATA`. Missing inputs **never** evaluate to `PASS`.
