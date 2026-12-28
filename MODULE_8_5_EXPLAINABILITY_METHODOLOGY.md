# Module 8.5 — Explainability Methodology

**Methodology Version:** `v1.0`  
**Implementation:** [evaluator.py](./backend/app/services/decision_intelligence/evaluator.py)

- **9-Step Reproducible Reasoning Chain:** (1) `observed_condition`, (2) `supporting_evidence`, (3) `pattern_or_deviation`, (4) `business_objective`, (5) `constraints_and_assumptions`, (6) `decision_logic`, (7) `proposed_recommendation`, (8) `expected_outcome`, (9) `risks_and_limitations`. Based strictly on observable records — never claims private chain-of-thought.
- **11-Check Explanation Quality Evaluator:** `evidence_completeness`, `source_traceability`, `assumption_disclosure`, `limitation_disclosure`, `methodology_disclosure`, `confidence_transparency`, `risk_disclosure`, `alternative_coverage`, `reproducibility`, `data_freshness`, `contradiction_detection`.
- **Hard Rule:** `overrides_authorization_or_approval` is always `False`. A high quality score never overrides missing critical evidence, authorization checks, or approval gates.
