# Module 8.6 — Governance Risk & Security

- All `12` endpoints under `/api/v1/enterprise-governance` enforce JWT + fail-closed `scoped_outlet_ids` (`401`/`403`/`404`/`409`).
- Policy updates: **`admin`-only** (`require_role("admin")`).
- Issue acknowledgment, remediation start, resolution: **`admin` / `regional_manager`**.
- Risk acceptance (`ACCEPTED_RISK`): **`admin`-only**, audited via `record_audit_event`, appended to immutable `history_json`.
- Observational only: never executes business actions, approves recommendations, modifies inventory/payroll/sales, or retrains models.
- Retained exception: `SEC-EXC-2026-PILLOW-137940` (`pillow==13.0.0`, `CVE-2026-137940`, `OPEN` / `TEMPORARILY ACCEPTED` through `2027-01-15`).
