# Module 8.5 — Evidence & Provenance

Every evidence item normalized by [engine.py](./backend/app/services/decision_intelligence/engine.py) records:
- `evidence_id`, `category`, `metric`, `observed_value`, `baseline_value`, `unit`
- `source_module`, `source_entity`, `source_record_id`
- `data_freshness` (`fresh <= 3d`, `aging 3..14d`, `stale > 14d`, `unknown`)
- `data_quality` and human-readable `relevance`

Zero record IDs, metrics, dates, or source references are fabricated. Missing evidence yields `coverage_status = "INSUFFICIENT_EVIDENCE"`. Historical explanation versions remain immutable inside `decision_explanation_versions`.
