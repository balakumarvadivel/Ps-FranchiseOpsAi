# Module 8.5 — Governance & Security Report

- **Authentication & Isolation:** All `13` endpoints under `/api/v1/decision-intelligence` enforce JWT (`get_current_user`) and fail-closed `scoped_outlet_ids` (`401`/`403`/`404`). Network-wide records require `admin`.
- **Cross-Scope Source Checks:** Benchmark, optimization, strategic plan, and revenue opportunity adapters verify `run_outlet_ids.issubset(allowed)` before returning explanations.
- **Non-Execution Guarantee:** Generating or refreshing an explanation **never** changes the source recommendation's status or bypasses Module 7 approval workflows.
- **Auditability:** Emits `decision_intelligence.explanation_generated`, `explanation_versioned`, and `outcome_{status}` via `record_audit_event`.
- **Static Security (Bandit, `task-5391`):** `No issues identified.`, `46,795` LOC, `0` High / `0` Medium / `4` Low, `0` `#nosec`, `BANDIT_EXIT=0`.
- **Retained Security Exception:** `SEC-EXC-2026-PILLOW-137940` (`pillow==13.0.0`, `CVE-2026-137940`) remains `OPEN` / `TEMPORARILY ACCEPTED` through `2027-01-15`.
