# Phase 4.9 — Security Review
## Production Observability, Reliability & Operational Intelligence

**Repository:** `https://github.com/balakumarvadivel/Ps-FranchiseOpsAi`  
**Branch:** `feature/phase-4-7-integrations`  
**Base Commit:** `545b0429d8ba8a60986ee7895b6596e8ea8f3a9e`

---

## 1. Security Controls Implemented

### 1.1 Authentication, Authorization & RBAC
- All operational data and control endpoints under `/api/v1/operations/*` require valid JWT authentication via `get_current_user`, except `GET /api/v1/operations/health`.
- Privileged mutations are strictly restricted to `admin` via `require_role("admin")`:
  - `POST /api/v1/operations/incidents/evaluate`
  - `POST /api/v1/operations/incidents/{incident_ref}/acknowledge`
  - `POST /api/v1/operations/incidents/{incident_ref}/resolve`
  - `POST /api/v1/operations/incidents/{incident_ref}/suppress`
  - `POST /api/v1/operations/recovery/run`
  - `POST /api/v1/operations/recovery/breakers/{breaker_key}/reset`
- Non-admin roles (e.g., `outlet_manager`) receive `HTTP 403` on all privileged actions (verified in `test_safe_recovery_incidents_rbac_and_outlet_isolation`).

### 1.2 Outlet Isolation
- `OperationalTelemetryEvent`, `OperationalIncident`, and `RecoveryAttempt` are registered in `backend/app/core/scoping.py` and verified by `backend/tests/test_query_scoping_guard.py`.
- List and detail endpoints apply `scoped_outlet_ids(current_user, db)` and `apply_outlet_scope(...)` (and `AgentExecution.outlet_id.in_(allowed) | AgentExecution.outlet_id.is_(None)` on `/executions`).
- Out-of-scope incident lookups return `HTTP 404` rather than disclosing existence (`test_safe_recovery_incidents_rbac_and_outlet_isolation`).

### 1.3 Secret, Credential & PII Redaction
- `sanitize_telemetry_text()` applies both `redact_intelligence_data()` and `_EXTRA_SECRET_RE` to strip:
  - PostgreSQL DSNs (`postgres://...`, `postgresql://...`)
  - JWTs (`eyJ...`)
  - Inline `password=...` and `secret=...` parameters
- `metadata_json` in `record_telemetry_event()` and `evidence_json` / `description` in `create_or_deduplicate_incident()` are passed through redaction before persistence.
- `GET /api/v1/operations/health` returns only safe booleans, enum modes, and counts (`status`, `database_connected`, `realtime_mode`, `realtime_degraded`, `active_ws_connections`, `llm_provider_mode`, `autonomy_mode`, `scheduler_running`) — never DSNs, secrets, passwords, or environment variables.
- Request body model `IncidentNoteIn` sets `ConfigDict(extra="forbid")` and `max_length=1000`.
- Query pagination is bounded (`limit: ge=1, le=100`, `offset: ge=0`, `window_hours: ge=1, le=720`).

### 1.4 Operational Safety & Auditability
- **Non-idempotent action protection:** `is_retry_eligible()` blocks retries when `is_idempotent=False`; `record_recovery_attempt()` records `skipped_non_idempotent` rather than replaying side effects. `run_safe_recovery_cycle()` never executes or replays action engine proposals.
- **No approval bypass:** Phase 4.9 does not alter approval policies, action authorization, or `AUTONOMY_MODE` (defaults to `advisory`, LLM provider defaults to `disabled`).
- **Append-only audit trail:** Incident creation, acknowledgment, investigation, resolution, suppression, manual recovery cycles, and circuit breaker resets all write immutable `DecisionAuditLog` entries.
- **Commit-before-broadcast:** WebSocket events (`operations.incident_*`) are published only after `db.commit()` succeeds.
- **Idempotency & deduplication:** `operational_incidents.dedup_key` and `recovery_attempts.idempotency_key` are enforced with DB `UNIQUE` constraints and `IntegrityError` handling.

---

## 2. Static & Dependency Security Scan Results

| Tool / Scope | Result | Findings |
|---|---|---|
| **Bandit** (`backend/app`, `21,179` LOC, closure run `task-3101`) | **PASSED** (`exit 0`) | `0` High, `0` Medium, `1` Low (pre-existing `B105` in `app/config.py:5`) |
| **npm audit --omit=dev** (`frontend`, closure run `task-3101`) | **PASSED** (`exit 0`) | `0` vulnerabilities |
| **pip-audit** (`backend/requirements.txt`, closure run `task-3101`) | **DOCUMENTED EXCEPTION** | `Found 1 known vulnerability in 1 package`: `pillow 13.0.0` (`CVE-2026-137940` / `GHSA-rr9w-vmjp-9cg9`, Moderate, transitive via `reportlab==4.2.2`). Live PyPI check confirmed no patched release newer than `13.0.0` exists. **NOT suppressed.** |
| **Live Browser RBAC / Isolation / Auth (`e2e_browser_phase4_9.py`, `task-3121`)** | **PASSED** | Unauthenticated `401`, non-admin `403` + UI controls hidden, cross-outlet incident `404` + hidden from South OM UI, zero console/page/unexpected HTTP errors |
| **CI Workflow Security Preservation (`.github/workflows/ci.yml`)** | **PASSED** | No `continue-on-error` added; security, Redis 7, Docker, and Playwright jobs preserved unchanged |

---

## 3. Residual Security Considerations

1. **Global non-outlet-scoped reads on `/health` and `/recovery` circuit breakers:**
   - `/health` is intentionally unauthenticated for load-balancer/liveness probes and exposes no secrets or outlet-identifying data.
   - `CircuitBreakerState` reflects shared platform dependency health (e.g., LLM provider/broker), not outlet business data. If stricter multi-tenant separation is ever required for external tenants, circuit breaker views can be restricted to `admin`/`regional_manager`.
2. **Public `evaluate_platform_incidents()` scope:**
   - Triggered only by `admin` (`POST /incidents/evaluate`), so scanning all outlets is intentional for platform-wide technical incident detection.
3. **Pillow `CVE-2026-137940`:**
   - Remains open and unsuppressed pending an upstream Pillow release beyond `13.0.0`.
4. **Incident resolution note redaction:**
   - `transition_incident()` stores admin-entered `notes` truncated to 1000 chars without running `sanitize_telemetry_text()`. Considered low risk (trusted admin input), but can optionally be passed through `sanitize_telemetry_text()` in a future hardening pass.
