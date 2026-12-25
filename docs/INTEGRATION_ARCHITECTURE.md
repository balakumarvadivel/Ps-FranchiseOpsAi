# FranchiseOps AI — External Integration Architecture (Phase 4.7)

## Overview

Phase 4.7 introduces a **secure, persistent, extensible, and observable external connector foundation** integrated with FranchiseOps AI's existing Phases 2–4.6.3 infrastructure:

- **No duplicate registries or buses:** inbound verified events route into `app.agents.runtime.dispatch_event`; audit records write to append-only `decision_audit_log`; real-time UI updates broadcast via `app.services.realtime.broker` strictly **after** DB commit; outbound email wraps `app.services.email_service.send_email`; action execution goes through Phase 4.4's `ActionRegistry` + Phase 4.3's human approval engine.
- **Honest integration posture:** `pos_inventory_base` and `hr_workforce_base` are normalized contract adapters reporting `not_configured` until real vendor credentials and endpoints are configured. `smtp_email` reports `smtp_not_configured` until `SMTP_HOST`, `SMTP_USERNAME`, and `SMTP_PASSWORD` are set.

## Architecture Flow

```text
External System ──(HTTPS / HMAC-SHA256)──► Integration Router (/api/v1/integrations)
                                                │
                       ┌────────────────────────┴────────────────────────┐
                       ▼                                                 ▼
           Connector Security Layer                         Connector Engine
     (SSRF + DNS + Redirect Revalidation,             (Lifecycle FSM, Per-Connector Lock,
      Plaintext Secret Rejection, Env Refs,            Checkpoints, Conflict Resolution,
      HMAC-SHA256 + Timestamp + Size Limit)            Interrupted Sync Recovery)
                       │                                                 │
                       ▼                                                 ▼
            PostgreSQL (8 Phase 4.7 Tables) ──(post-commit)──► RealtimeBroker (WS)
                       │                                                 │
                       ├──► Append-Only DecisionAuditLog                 ▼
                       └──► Existing dispatch_event() ──► Agents ──► Integration Center UI
```

## Persistent Data Model (8 Additive Tables)

Defined in `backend/app/models/integrations.py`, `database/migrations/phase4_7_integrations.sql`, and `database/schema.sql`:

| Table | Purpose |
|---|---|
| `integration_connectors` | Registry record, lifecycle state (`draft`, `configured`, `connected`, `degraded`, `disconnected`, `disabled`), health status, outlet scope, config version |
| `connector_credential_references` | Indirect secret references (`provider_kind="env"`, `reference_key` = env var name) and rotation version — **never plaintext secrets** |
| `connector_configuration_versions` | Immutable history of secret-free connector configuration changes |
| `connector_health_checks` | Persisted connection-test and health-check diagnostics |
| `connector_sync_runs` | Per-run sync metrics (`discovered`, `created`, `updated`, `skipped`, `rejected`, `error_count`, `duration_ms`) |
| `connector_sync_checkpoints` | Incremental sync cursor per `(connector_id, entity_type)` |
| `connector_events` | Inbound webhook ledger with HMAC/timestamp validity, idempotency constraint (`uq_connector_event_idem`), and dispatch link |
| `connector_delivery_attempts` | Append-only event delivery and retry history |

## Security Boundaries

1. **SSRF Defense (`connector_security.py`):** HTTPS-only by default, embedded URL credentials rejected, optional `allowed_hosts` allowlist, DNS resolution rejecting loopback/private/link-local/IPv4-mapped-IPv6/cloud metadata (`169.254.169.254`), and full revalidation on every redirect hop (`follow_redirects=False`, max 3 hops). *(Residual note: `validate_outbound_url` resolves DNS before `httpx` connects — pair with production egress firewalling blocking private/metadata CIDR ranges to close any DNS rebinding TOCTOU window.)*
2. **Secret Protection:** Only UPPER_SNAKE_CASE environment variable names are persisted (core keys `SECRET_KEY` and `DATABASE_URL` are blocked). Recursive inspection blocks secret-like keys/values (`api_key`, `password`, `Bearer ...`, PEM blocks) in `config_json`.
3. **Webhook Authentication:** `POST /api/v1/integrations/webhooks/{connector_id}/events` uses constant-time HMAC-SHA256 verification (`X-FranchiseOps-Signature: sha256=<hex>` over `<timestamp>.<raw_body>`), timestamp freshness tolerance (`±300s`), payload cap (`256 KB`), and replay protection bound strictly to the HMAC-signed body (`event_id` in signed JSON or SHA-256 of raw bytes — unsigned `X-Idempotency-Key` headers cannot bypass deduplication).
4. **RBAC & Outlet Isolation:** `IntegrationConnector` and `ConnectorEvent` are registered in `app/core/scoping.py` and guarded by `tests/test_query_scoping_guard.py`.
   - `admin`: register, update config, attach/rotate credential refs, enable/disable.
   - `admin` / `regional_manager`: test connection, health check, trigger sync, retry failed events.
   - `outlet_manager`: read-only view of connectors/events scoped to their assigned outlet or network-wide records.
5. **Approval Preservation:** Inbound webhooks can trigger event dispatch for allowlisted domain event types, never bypassing Phase 4.3 human approvals or Phase 4.4 validation.
6. **Safe Action Engine (`email_notification`):** Medium-risk, approval-required action wrapping `email_service.send_email()`. When SMTP is unconfigured, it records `delivery_status="not_configured"` and `sent=False` honestly rather than fabricating delivery.
