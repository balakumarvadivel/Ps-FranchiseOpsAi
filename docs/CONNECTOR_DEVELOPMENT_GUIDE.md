# FranchiseOps AI — Connector Development Guide

## Adding a New Provider Adapter

All adapters are explicitly allowlisted in `CONNECTOR_REGISTRY` (`backend/app/services/connector_adapters.py`). Dynamic module imports, `eval`, and `exec` are prohibited.

1. **Subclass `BaseConnectorAdapter`** and declare:
   - `provider_type` (stable snake_case identifier)
   - `display_name`, `category`, `description`
   - `auth_methods` (subset of `none`, `bearer_env`, `api_key_header_env`, `basic_env`, `hmac_sha256_env`, `smtp_env`)
   - `credential_slots` (indirect env-var slot names)
   - `capabilities` and `supported_entities`
   - `external_vendor_status` (`"real_transport"` only when backed by real protocol execution; otherwise `"contract_only"`)
2. **Implement `test_connection(...)`** returning `AdapterCheckResult`. Never report `healthy` unless the real target responded successfully or the required environment configuration is genuinely verified.
3. **Implement `fetch_records(...)`** (optional) returning `AdapterSyncPayload` with normalized dicts matching Pydantic schemas (`NormalizedProduct`, `NormalizedInventory`, `NormalizedSupplier`, `NormalizedEmployee`, `NormalizedShift`, `NormalizedSale`, `NormalizedPurchaseOrder`, `NormalizedOutlet`).
4. **Enforce SSRF Safety:** Always perform outbound HTTP calls through `_safe_http_request(...)`, which applies HTTPS enforcement, host allowlisting, DNS IP checks, and redirect-hop revalidation.
5. **Resolve Secrets at Call Time Only:** Use `resolve_credential_ref(cred_refs.get("<slot>"))`. Never persist, return, log, or include raw secrets in exception messages or audit metadata.
6. **Register Explicitly** in `CONNECTOR_REGISTRY` and add tests in `backend/tests/test_phase4_7_integrations.py`.

## Inbound Webhook Contract

Send signed webhooks to:

```text
POST /api/v1/integrations/webhooks/{connector_id}/events
Content-Type: application/json
X-FranchiseOps-Timestamp: <unix_epoch_seconds>
X-FranchiseOps-Signature: sha256=<hmac_sha256_hex>
X-FranchiseOps-Event-Id: <optional_external_id>
X-Idempotency-Key: <optional_header_ignored_for_signed_replay_identity>
```

> **Replay Identity:** Deduplication binds strictly to the HMAC-signed body (`event_id` field inside the signed JSON payload, or the SHA-256 digest of the exact raw request bytes). Unsigned headers cannot override replay protection.

Signature message format:

```text
<X-FranchiseOps-Timestamp>.<exact_raw_utf8_request_body>
```

Body shape:

```json
{
  "event_id": "ext-evt-100",
  "event_type": "sale.recorded",
  "payload": {
    "outlet_id": 1,
    "amount": 1200,
    "severity": "low"
  }
}
```

## Sync Conflict Policies

- `internal_wins_newer` (default): skips external updates whose timestamp is older than or equal to the internal record.
- `external_wins`: applies valid external updates directly.
- `skip_existing`: inserts new records only; leaves existing rows unchanged.
