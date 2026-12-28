# Module 8.5 — Confidence & Uncertainty Methodology

**Version:** `conf_v1.0`  
**Statistical Calibration:** **`False`** (heuristic structural confidence only — never described as a calibrated probability).

- **Component weights (renormalized over available components only):**
  - `model_confidence`: `0.40` (validated `0..100`; invalid or missing values excluded as `None`)
  - `evidence_completeness`: `0.35` (`min(100, traceable_count / 3 * 100)`)
  - `data_quality`: `0.25` (penalized `-20` per stale item capped at `-40`, `-20` when conflicts exist, `-15` if non-traceable items exist)
- **Zero-evidence behavior:** Returns `overall_score = None`, `overall_label = "Not available"`.
- **Stability:** Marked `reduced_by_conflicts` when source conflicts are detected.
- **Forecast uncertainty:** Preserves source model uncertainty notes (e.g., M8.2 empirical ~80% residual interval) or reports `Not available`.
