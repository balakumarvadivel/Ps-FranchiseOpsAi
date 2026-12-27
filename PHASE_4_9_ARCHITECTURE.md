# Phase 4.9 — Architecture Specification
## Production Observability, Reliability & Operational Intelligence

**Repository:** `https://github.com/balakumarvadivel/Ps-FranchiseOpsAi`  
**Branch:** `feature/phase-4-7-integrations`  
**Base Commit:** `545b0429d8ba8a60986ee7895b6596e8ea8f3a9e`  
**Schema Version:** `67 → 71` tables (additive, idempotent, reversible)

---

## 1. Objectives & Design Principles

Phase 4.9 layers production observability, health monitoring, resilience controls, safe recovery, and technical incident management directly onto FranchiseOps AI's existing FastAPI + SQLAlchemy 2.0 + PostgreSQL 18 / SQLite + React/Vite architecture.

Core invariants:
1. **No false healthy states:** Agents without execution telemetry in the requested window report `unknown`, never `healthy`.
2. **Explicit `NULL` vs `0`:** Unavailable or disabled metrics (`duration_ms`, `prompt_tokens`, `completion_tokens`, `estimated_cost_usd`) are stored as `NULL` rather than fabricated `0` values.
3. **Never auto-retry non-idempotent business actions:** Automatic recovery covers only idempotent interrupted investigations, workflows, and connector syncs. Non-idempotent operations are recorded as `skipped_non_idempotent`.
4. **Reuse existing infrastructure:** Phase 4.9 reuses `DecisionAuditLog` (`record_audit_event`), `broker` (WebSocket fan-out), `get_scheduler_status`, `ProviderFactory.status`, `redact_intelligence_data`, `recover_interrupted_investigations`, `recover_interrupted_workflows`, and `recover_interrupted_syncs`.
5. **Commit-before-broadcast:** Incident lifecycle transitions persist state and append-only audit log entries before publishing WebSocket events.
6. **Technical incidents only:** Operational incidents capture technical failures (repeated agent failures, stalled investigations, open circuit breakers, WebSocket broker degradation) — never ordinary business anomalies.

---

## 2. Database Schema (`database/migrations/phase4_9_operations.sql`)

Four additive tables appended to `database/schema.sql` (`67 → 71` tables):

| Table | Purpose | Outlet-Scoped | Key Indexes |
|---|---|---|---|
| `operational_telemetry_events` | Structured execution/system telemetry with parent-child correlation, failure category, nullable latency/token/cost metrics, sanitized metadata | Yes (`outlet_id`, nullable for global) | `correlation_id`, `parent_event_uid`, `(correlation_id, occurred_at)`, `(agent_key, occurred_at)`, `source_component`, `event_type`, `category`, `severity`, `status`, `failure_category`, `occurred_at` |
| `operational_incidents` | Deduplicated technical incidents with strict lifecycle FSM, occurrence counter, resolution notes, and optimistic `version` | Yes (`outlet_id`, nullable for global) | `incident_key` (unique), `dedup_key` (unique), `(status, severity)`, `category`, `outlet_id`, `agent_key`, `correlation_id`, `created_at` |
| `circuit_breaker_states` | Persistent circuit breakers (`closed` → `open` → `half_open` → `closed`) for external/shared dependencies | No (global dependency state) | `breaker_key` (unique), `state` |
| `recovery_attempts` | Idempotent recovery attempt ledger with retry backoff, failure category, and dead-letter status | Yes (`outlet_id`, nullable for global) | `attempt_uid` (unique), `idempotency_key` (unique nullable), `operation_type`, `outlet_id`, `correlation_id`, `status`, `created_at` |

### ORM & Query Scoping Registration
- Models defined in `backend/app/models/operations.py` and exported in `backend/app/models/__init__.py`.
- `OperationalTelemetryEvent`, `OperationalIncident`, and `RecoveryAttempt` are registered in `backend/app/core/scoping.py` (covered by `backend/tests/test_query_scoping_guard.py`).

---

## 3. Service Architecture (`backend/app/services/operations/`)

```text
backend/app/services/operations/
├── __init__.py
├── telemetry.py    # Structured event recording, secret/DSN/JWT redaction, failure classification
├── monitoring.py   # Real DB-backed agent health states, p50/p95 latency, platform overview
├── resilience.py   # Retry eligibility, bounded exponential backoff + jitter, circuit breakers, safe recovery
└── incidents.py    # Deduplicated technical incidents, strict FSM, audit trail, WS broadcasts
```

### 3.1 Telemetry (`telemetry.py`)
- `sanitize_telemetry_text(text, max_len=1000)`: runs `redact_intelligence_data()` plus `_EXTRA_SECRET_RE` to strip PostgreSQL DSNs (`postgres://` / `postgresql://`), JWTs (`eyJ...`), `password=...`, and `secret=...` tokens.
- `classify_failure(exc_or_msg)`: deterministic classifier returning `timeout`, `rate_limit`, `authorization`, `validation`, `conflict`, `non_idempotent`, `transient`, or `unknown`.
- `record_telemetry_event(...)`: persists `OperationalTelemetryEvent` with UUID `event_uid`, `correlation_id`, optional `parent_event_uid`, redacted `metadata_json`, and nullable `duration_ms`, `prompt_tokens`, `completion_tokens`, `estimated_cost_usd`.

### 3.2 Agent Health & Platform Monitoring (`monitoring.py`)
- `compute_agent_health_state(...)`:
  - `unavailable`: agent disabled OR (`failed_runs / total_runs >= 0.80` with `total_runs >= 2`)
  - `degraded`: `failed_runs / total_runs >= 0.25` OR `consecutive_failures >= 2` (or stalled investigations > 0)
  - `unknown`: `total_runs == 0` in window
  - `healthy`: `total_runs >= 1`, enabled, failure rate < 0.25, < 2 consecutive failures
- `get_agent_monitoring_report(...)`: computes per-agent execution counts, retry count (`attempt > 1`), success rate, `avg_duration_ms`, `p50_duration_ms`, `p95_duration_ms`, delegated task counts, stalled investigations (> 15 min in `investigating`/`synthesizing`), and last 5 truncated error summaries.
- `get_operations_overview(...)`: aggregates fleet health, active/critical incidents, open circuit breakers, recovery attempts and dead-letter count, telemetry event count, `ProviderFactory.status()`, `LLMCallLedger` window count, realtime broker state, and scheduler status.

### 3.3 Resilience & Safe Recovery (`resilience.py`)
- Retry allowlist: only `transient`, `timeout`, and `rate_limit` are retry-eligible; `validation`, `authorization`, `conflict`, and `non_idempotent` are strictly non-retryable.
- `compute_backoff_ms(...)`: capped exponential backoff (`base_ms * 2^(attempt - 1)`, clamped to `cap_ms`) with symmetric random jitter using `random.SystemRandom()` by default.
- Persistent circuit breaker (`CircuitBreakerState`): `closed` → `open` (on `failure_count >= failure_threshold` or failure in `half_open`) → `half_open` (after `recovery_timeout_seconds`) → `closed` (on success).
- `record_recovery_attempt(...)`: unique `idempotency_key` enforcement with `IntegrityError` handling; marks non-idempotent operations `skipped_non_idempotent`; schedules retry with backoff when eligible; marks `dead_lettered` when exhausted or non-retryable; emits corresponding telemetry events.
- `run_safe_recovery_cycle(db)`: invokes existing `recover_interrupted_investigations`, `recover_interrupted_workflows`, and `recover_interrupted_syncs`; logs summary attempt when any item is recovered; always reports `non_idempotent_actions_replayed: 0`.

### 3.4 Operational Incident Management (`incidents.py`)
- Deterministic `dedup_key` prevents incident storms (`occurrence_count` incremented, `last_seen_at` refreshed, `version` bumped). Resolved incidents automatically reopen on recurrence.
- Strict lifecycle FSM (`INCIDENT_TRANSITIONS`):
  - `open` → `acknowledged | investigating | resolved | suppressed`
  - `acknowledged` → `investigating | resolved | suppressed`
  - `investigating` → `resolved | suppressed`
  - `resolved` → `open`
  - `suppressed` → `open | resolved`
- Every creation and transition writes an append-only `DecisionAuditLog` record (`incident.created`, `incident.acknowledged`, `incident.investigating`, `incident.resolved`, `incident.suppressed`).
- `transition_incident(...)` commits DB changes before calling `broker.publish("operations.incident_*", ...)`.

---

## 4. API Surface (`backend/app/routers/operations.py`)

Mounted at `/api/v1/operations` (14 endpoints):

| Method | Endpoint | Auth / Role | Outlet Scope | Notes |
|---|---|---|---|---|
| `GET` | `/health` | Public (safe, non-secret) | Global | DB ping, realtime mode/degraded/WS count, `llm_provider_mode`, `autonomy_mode`, `scheduler_running` |
| `GET` | `/overview` | JWT | `scoped_outlet_ids` | `window_hours` in `[1, 720]` |
| `GET` | `/agents` | JWT | `scoped_outlet_ids` | Includes `provider_status` and per-agent health/percentiles |
| `GET` | `/executions` | JWT | `outlet_id IN allowed OR NULL` | Paginated (`limit <= 100`), error message truncated to 300 chars |
| `GET` | `/incidents` | JWT | `apply_outlet_scope` | Filter by `status`, `severity`, `category` |
| `POST` | `/incidents/evaluate` | Admin only | Global scan | Runs `evaluate_platform_incidents` |
| `GET` | `/incidents/{incident_ref}` | JWT | `apply_outlet_scope` | Accepts numeric ID or `incident_key`; returns 404 if out of scope |
| `POST` | `/incidents/{incident_ref}/acknowledge` | Admin only | `apply_outlet_scope` | Strict FSM (`409` on illegal transition) |
| `POST` | `/incidents/{incident_ref}/resolve` | Admin only | `apply_outlet_scope` | Strict FSM (`409` on illegal transition) |
| `POST` | `/incidents/{incident_ref}/suppress` | Admin only | `apply_outlet_scope` | Strict FSM (`409` on illegal transition) |
| `GET` | `/recovery` | JWT | `apply_outlet_scope` (attempts) | Returns breakers, attempts, `dead_letter_count`, `autonomy_mode` |
| `POST` | `/recovery/run` | Admin only | Global safe cycle | Audited via `record_audit_event` (`recovery.cycle_executed`) |
| `POST` | `/recovery/breakers/{breaker_key}/reset` | Admin only | Global breaker | Audited via `record_audit_event` (`circuit_breaker.reset`) |
| `GET` | `/events` | JWT | `apply_outlet_scope` | Filter by `correlation_id`, `agent_key`, `category`, `severity` |

---

## 5. Frontend Integration

- `frontend/src/services/operationsService.js`: Axios client wrapper for `/api/v1/operations/*`.
- `frontend/src/pages/operations/OperationsCenter.jsx` (`/app/operations`): 5 tabs (`Platform Overview`, `Agent Monitoring`, `Incident Center`, `Recovery & Breakers`, `Telemetry Events`), 30s polling fallback, React Query invalidation on `operations.*` / `agent.*` WebSocket events and reconnects, admin-only RBAC action controls, and loading/empty/error/retry states.
- Route registered in `frontend/src/routes/AppRoutes.jsx`, navigation entry added to `frontend/src/components/layout/Sidebar.jsx`, and live event invalidation added to `frontend/src/context/LiveEventsContext.jsx`.
