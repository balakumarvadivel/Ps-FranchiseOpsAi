# FranchiseOps AI — Phase 4.8 Security Review

## 1. Authentication, RBAC & Outlet Isolation
- Every `/api/v1/intelligence` endpoint requires valid JWT authentication via `get_current_user`.
- State-changing endpoints enforce explicit role checks (`admin`, `regional_manager`, `outlet_manager`); emergency halt switch and autonomy policy writes are restricted strictly to `admin`.
- All 9 outlet-owned Phase 4.8 models are registered in `app/core/scoping.py` (`SCOPED_MODELS`) and statically verified by `tests/test_query_scoping_guard.py`.
- `InvestigationContext` is a frozen dataclass; cross-outlet mutations raise `PermissionError`.
- Network-wide investigations (`outlet_id=None`) are blocked for scoped managers (`HTTP 403`).

## 2. Data Protection & Prompt-Injection Safety
- `redact_intelligence_data()` composes `sanitize_payload()` with PII key redaction (`email`, `phone`, `mobile`, `address`, `ssn`, `pan`, `aadhaar`, `bank_account`, `credit_card`, `api_secret`, `client_secret`, `private_key`) and regex secret redaction (`sk-...`, `ghp_...`, `AKIA...`, `Bearer ...`).
- `wrap_untrusted_data()` isolates untrusted DB strings inside `<untrusted_data>` boundaries and neutralizes closing-tag breakout attempts.
- No internal stack traces or credentials are returned in API responses or WebSocket events.
- External LLM calls remain disabled (`LLM_PROVIDER_MODE=disabled`); invoking `require_external=True` raises `DisabledExternalProviderError` and records `blocked_disabled` in `llm_call_ledger`.

## 3. Controlled Autonomy & Execution Safety
- Default deployment mode is `AUTONOMY_MODE=advisory`.
- Hardcoded `NEVER_AUTONOMOUS_ACTIONS` blocks level-3 autonomy for `purchase_order_draft`, `purchase_order_submission`, `email_notification`, `inventory_status_update`, `staff_shift_assignment`, `payment`, `payroll_change`, `employee_termination`, and `financial_transaction` (`HTTP 403`).
- `simulate_action_dry_run()` performs read-only validation and precondition checks with `mutated_database=False` confirmed by automated tests.
- Global emergency halt switch (`autonomy_emergency_switches`) overrides all policies and records append-only `DecisionAuditLog` entries.

## 4. Security Scan Evidence
- **Bandit:** `19,774` LOC scanned — `0` High, `0` Medium, `1` pre-existing Low (`B105` in `app/config.py:5`). Zero new findings introduced in Phase 4.8.
- **`npm audit --omit=dev`:** `0` vulnerabilities.
- **`pip-audit -r requirements.txt`:** `1` pre-existing documented vulnerability — **`pillow==13.0.0` (`CVE-2026-137940` / `GHSA-rr9w-vmjp-9cg9`)**. Upstream fix is not yet published on PyPI (`13.1.0` targeted `2027-01-02`). Not suppressed, downgraded, or masked. Zero new Python advisories introduced.

## 5. Phase 4.8.8 Security Closure Verification
- **Cross-outlet FK attachment blocked:** `POST /api/v1/intelligence/outcomes` now verifies outlet scope on `investigation_id`, `decision_report_id`, and `action_record_id` (`HTTP 404` verified on both SQLite and PostgreSQL 18.4).
- **12-step approval & execution enforcement verified:** Unapproved `purchase_order_draft` execution blocked (`HTTP 409`), self-approval blocked (`HTTP 403`), second authorized admin approves, Safe Action Engine creates internal draft (`external_submission_status=not_connected`), and `DecisionAuditLog` records `investigation.completed`, `decision_report.generated`, and `action.execution_completed`.
- **Dry-run non-mutation verified live in Chromium:** `DB Mutated: false` confirmed via UI + PostgreSQL 18.4 backend.
- **No new security regressions:** Bandit (`0H / 0M / 1L` pre-existing `B105`), `npm audit --omit=dev` (`0 vulnerabilities`), `pip-audit` (`1` pre-existing unsuppressed `pillow==13.0.0` `CVE-2026-137940`).

## 6. Limitations
- External HTTP LLM adapters are intentionally not installed or activated; deterministic synthesis is active.
- Causal attribution in outcome evaluation is observational before/after analysis; seasonality adjustment is explicitly marked `False`.
- Local Windows host lacks Docker CLI and Redis 7+ server, so container smoke and live Redis multi-worker tests were not re-run locally in this pass (prior remote CI evidence remains documented separately).
