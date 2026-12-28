# Module 8.6 — Enterprise Optimization Scorecard

**No Arbitrary Composite Score:** `composite_score_suppressed = True`. High performance in one dimension never conceals missing financial data, blocked policies, or unresolved conflicts.

Dimensions reported independently from real backend records:
1. `predictive_quality` (M5 evaluations & active drift events)
2. `benchmarking_quality` (M8.1 runs & completeness)
3. `business_optimization` (M8.2 runs & high-risk count)
4. `strategic_performance` (M8.3 plans, approved/completed, unresolved conflicts)
5. `revenue_integrity` (M8.4 runs; explicitly retains `operating_and_net_profit = "unavailable"`)
6. `decision_explainability` (M8.5 explanation count & average quality score)
7. `governance_compliance` (`COMPLIANT | WARNING | BLOCKED` + exact policy outcome counts)
