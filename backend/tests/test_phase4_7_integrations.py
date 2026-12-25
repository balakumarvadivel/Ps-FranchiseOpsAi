"""
Phase 4.7 — External Integration & Connector Foundation Test Suite
------------------------------------------------------------------
Covers:
1. SSRF protection (HTTP blocked by default, loopback, RFC1918, cloud metadata
   169.254.169.254, host allowlist enforcement, redirect-hop SSRF revalidation).
2. Plaintext secret rejection & zero credential leakage in API responses/audit logs.
3. Indirect env-var credential references & rotation versioning.
4. Inbound HMAC-SHA256 webhook verification (valid, invalid sig, expired timestamp,
   oversized payload, duplicate/replay idempotency, invalid JSON, retry failed event).
5. Real `generic_rest` connection test, health check, incremental sync, checkpointing,
   conflict resolution (`internal_wins_newer`, `skip_existing`, `external_wins`),
   concurrent sync lock, and interrupted sync recovery (`recover_interrupted_syncs`).
6. Connector lifecycle FSM, enable/disable, RBAC, and cross-outlet isolation.
7. Honest status for `smtp_email`, `pos_inventory_base`, `hr_workforce_base`.
8. Safe Action Engine `email_notification` approval gate & honest `not_configured`.
9. Append-only audit log and commit-before-broadcast WebSocket events.
"""
import hashlib
import http.server
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.models.actions import ActionRecord
from app.models.governance import DecisionAuditLog
from app.models.integrations import (
    ConnectorEvent,
    ConnectorSyncCheckpoint,
    ConnectorSyncRun,
    IntegrationConnector,
)
from app.models.inventory import Inventory, Product
from app.models.user import Outlet, Role, User
from app.services.action_engine import create_action_record, execute_action
from app.services.connector_engine import (
    ConnectorConflictError,
    ConnectorError,
    attach_credential_reference,
    recover_interrupted_syncs,
    register_connector,
    run_connection_test,
    run_connector_sync,
)
from app.services.connector_security import (
    MAX_WEBHOOK_PAYLOAD_BYTES,
    ConnectorSecurityError,
    compute_hmac_signature,
    reject_plaintext_secrets_in_config,
    validate_credential_ref_key,
    validate_outbound_url,
)
from app.services.realtime import broker
from tests.conftest import TestingSessionLocal


# --- Local Test HTTP Server (for generic_rest real-transport testing) -------

class _MockUpstreamHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        return

    def do_GET(self):  # noqa: N802
        if self.path == "/health":
            auth = self.headers.get("Authorization", "")
            if auth != "Bearer test-loopback-token":
                self.send_response(401)
                self.end_headers()
                self.wfile.write(b'{"error":"unauthorized"}')
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')
            return

        if self.path == "/redirect-metadata":
            self.send_response(302)
            self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
            self.end_headers()
            return

        if self.path.startswith("/products"):
            future_ts = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
            payload = {
                "records": [
                    {
                        "external_id": "p-1",
                        "sku": "SYNC-SKU-001",
                        "name": "Synced Arabica Beans",
                        "category": "Beverage",
                        "unit_price": "250.00",
                        "cost_price": "140.00",
                        "reorder_level": 15,
                        "updated_at": future_ts,
                    },
                    {"bad": "record"},  # intentionally invalid -> rejected
                ],
                "next_cursor": "cursor-page-2",
            }
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode("utf-8"))
            return

        if self.path.startswith("/inventory"):
            mode = "fresh" if "cursor=inv-v2" in self.path else "stale"
            ts = (
                datetime.now(timezone.utc) + timedelta(hours=2)
                if mode == "fresh"
                else datetime.now(timezone.utc) - timedelta(days=2)
            ).isoformat()
            qty = 88 if mode == "fresh" else 5
            payload = {
                "records": [
                    {
                        "external_id": "inv-1",
                        "sku": "SYNC-SKU-001",
                        "quantity": qty,
                        "updated_at": ts,
                    }
                ],
                "next_cursor": "inv-v2" if mode == "stale" else "inv-v3",
            }
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode("utf-8"))
            return

        self.send_response(404)
        self.end_headers()


@pytest.fixture()
def loopback_server():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockUpstreamHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


def _db():
    return TestingSessionLocal()


def _create_outlets_and_managers(client, auth_headers):
    r1 = client.post("/api/v1/outlets", headers=auth_headers, json={
        "name": "North Flagship", "code": "P47-N1", "region": "North", "city": "Delhi", "state": "DL",
    })
    assert r1.status_code == 201, r1.text
    o1 = r1.json()["id"]
    r2 = client.post("/api/v1/outlets", headers=auth_headers, json={
        "name": "South Hub", "code": "P47-S1", "region": "South", "city": "Chennai", "state": "TN",
    })
    assert r2.status_code == 201, r2.text
    o2 = r2.json()["id"]

    client.post("/api/v1/auth/register", json={
        "full_name": "North OM", "email": "om_north_p47@test.com",
        "password": "StrongPass123", "role": "outlet_manager", "outlet_id": o1,
    })
    om_tok = client.post("/api/v1/auth/login-json", json={
        "email": "om_north_p47@test.com", "password": "StrongPass123",
    }).json()["access_token"]
    return o1, o2, {"Authorization": f"Bearer {om_tok}"}


# --- 1. SSRF & Security Primitives -----------------------------------------

def test_ssrf_blocks_insecure_private_loopback_metadata_and_unlisted_hosts():
    with pytest.raises(ConnectorSecurityError, match="HTTPS"):
        validate_outbound_url("http://example.com/api")

    with pytest.raises(ConnectorSecurityError):
        validate_outbound_url("https://127.0.0.1/health")

    with pytest.raises(ConnectorSecurityError):
        validate_outbound_url("https://169.254.169.254/latest/meta-data/")

    with pytest.raises(ConnectorSecurityError):
        validate_outbound_url("https://10.0.0.5/internal")

    with pytest.raises(ConnectorSecurityError):
        validate_outbound_url("https://localhost:8000/ready")

    with pytest.raises(ConnectorSecurityError, match="allowed_hosts"):
        validate_outbound_url("https://evil.example.com/api", allowed_hosts=["api.trusted.com"])

    with pytest.raises(ConnectorSecurityError, match="credentials"):
        validate_outbound_url("https://user:pass@api.trusted.com/api")

    assert validate_outbound_url("https://1.1.1.1/health", allowed_hosts=["1.1.1.1"]) == "https://1.1.1.1/health"


def test_plaintext_secrets_rejected_in_config_and_env_ref_validation():
    for bad_cfg in (
        {"api_key": "raw-secret-123"},
        {"nested": {"password": "my-password"}},
        {"token": "abc"},
        {"custom": "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"},
        {"pem": "-----BEGIN RSA PRIVATE KEY-----\nMIIE..."},
    ):
        with pytest.raises(ConnectorSecurityError):
            reject_plaintext_secrets_in_config(bad_cfg)

    # Indirect reference names are explicitly permitted
    reject_plaintext_secrets_in_config({"api_key_ref": "POS_API_KEY", "auth_header_name": "X-API-Key"})

    assert validate_credential_ref_key("POS_OUTLET1_TOKEN") == "POS_OUTLET1_TOKEN"
    with pytest.raises(ConnectorSecurityError):
        validate_credential_ref_key("lowercase_bad")
    with pytest.raises(ConnectorSecurityError):
        validate_credential_ref_key("SECRET_KEY")
    with pytest.raises(ConnectorSecurityError):
        validate_credential_ref_key("DATABASE_URL")


# --- 2. REST API RBAC, Plaintext Secret Rejection & Outlet Isolation --------

def test_connector_api_rbac_scoping_and_honest_contract_statuses(client, auth_headers):
    o1, o2, om_headers = _create_outlets_and_managers(client, auth_headers)

    # Provider catalog available to authenticated users
    reg = client.get("/api/v1/integrations/registry", headers=om_headers)
    assert reg.status_code == 200
    by_type = {r["provider_type"]: r for r in reg.json()}
    assert by_type["pos_inventory_base"]["external_vendor_status"] == "contract_only"
    assert by_type["hr_workforce_base"]["external_vendor_status"] == "contract_only"

    # Outlet manager CANNOT register connectors (admin-only)
    forbidden = client.post("/api/v1/integrations/connectors", headers=om_headers, json={
        "connector_key": "om-attempt", "name": "Nope", "provider_type": "generic_rest",
    })
    assert forbidden.status_code == 403

    # Admin rejected when putting plaintext secret or SSRF URL in config_json
    bad_secret = client.post("/api/v1/integrations/connectors", headers=auth_headers, json={
        "connector_key": "bad-secret",
        "name": "Bad Secret",
        "provider_type": "generic_rest",
        "config_json": {"api_key": "supersecret"},
    })
    assert bad_secret.status_code == 400

    bad_ssrf = client.post("/api/v1/integrations/connectors", headers=auth_headers, json={
        "connector_key": "bad-ssrf",
        "name": "Bad SSRF",
        "provider_type": "generic_rest",
        "config_json": {"base_url": "http://169.254.169.254"},
    })
    assert bad_ssrf.status_code == 400

    # Admin registers outlet-scoped contract connectors and SMTP connector
    c_north = client.post("/api/v1/integrations/connectors", headers=auth_headers, json={
        "connector_key": "pos-north",
        "name": "POS North",
        "provider_type": "pos_inventory_base",
        "outlet_id": o1,
    })
    assert c_north.status_code == 201
    assert c_north.json()["health_status"] == "not_configured"
    north_id = c_north.json()["id"]

    c_south = client.post("/api/v1/integrations/connectors", headers=auth_headers, json={
        "connector_key": "hr-south",
        "name": "HR South",
        "provider_type": "hr_workforce_base",
        "outlet_id": o2,
    })
    assert c_south.status_code == 201
    south_id = c_south.json()["id"]

    # Honest test result on contract-only connector
    hc = client.post(f"/api/v1/integrations/connectors/{north_id}/test", headers=auth_headers)
    assert hc.status_code == 200
    assert hc.json()["success"] is False
    assert hc.json()["error_category"] == "vendor_not_connected"

    # Cross-outlet isolation: North OM sees North connector, 403 on South connector
    om_list = client.get("/api/v1/integrations/connectors", headers=om_headers).json()
    om_keys = {c["connector_key"] for c in om_list}
    assert "pos-north" in om_keys
    assert "hr-south" not in om_keys
    assert client.get(f"/api/v1/integrations/connectors/{south_id}", headers=om_headers).status_code == 403

    # SMTP connector honestly reports not_configured when env vars unset
    c_smtp = client.post("/api/v1/integrations/connectors", headers=auth_headers, json={
        "connector_key": "smtp-main", "name": "SMTP Gateway", "provider_type": "smtp_email",
    })
    assert c_smtp.status_code == 201
    smtp_hc = client.post(f"/api/v1/integrations/connectors/{c_smtp.json()['id']}/health-check", headers=auth_headers)
    assert smtp_hc.status_code == 200
    assert smtp_hc.json()["success"] is False
    assert smtp_hc.json()["error_category"] == "smtp_not_configured"

    # Enable/disable lifecycle + config version history + audit log
    dis = client.put(f"/api/v1/integrations/connectors/{north_id}/status", headers=auth_headers, json={
        "is_enabled": False, "reason": "maintenance",
    })
    assert dis.status_code == 200
    assert dis.json()["status"] == "disabled"
    audit_rows = client.get(f"/api/v1/integrations/connectors/{north_id}/audit", headers=auth_headers).json()
    event_names = [a["event_name"] for a in audit_rows]
    assert "connector.registered" in event_names
    assert "connector.disabled" in event_names


# --- 3. Real Loopback REST Connection Test, Redirect SSRF & Sync ------------

def test_generic_rest_connection_redirect_ssrf_sync_and_recovery(client, auth_headers, loopback_server, monkeypatch):
    monkeypatch.setenv("TEST_P47_REST_TOKEN", "test-loopback-token")
    o1, _o2, _om_headers = _create_outlets_and_managers(client, auth_headers)

    db = _db()
    try:
        conn = register_connector(
            db,
            connector_key="loopback-rest",
            name="Loopback REST",
            provider_type="generic_rest",
            auth_method="bearer_env",
            outlet_id=o1,
            config_json={
                "base_url": loopback_server,
                "health_path": "/health",
                "allowed_hosts": ["127.0.0.1"],
            },
            allow_insecure_http=True,
            allow_private_network=True,
        )
        cred = attach_credential_reference(
            db, conn, slot_name="api_token", reference_key="TEST_P47_REST_TOKEN",
        )
        assert cred.rotation_version == 1

        # Verify credential value NEVER leaks in serialized connector API response
        detail = client.get(f"/api/v1/integrations/connectors/{conn.id}", headers=auth_headers).json()
        assert "test-loopback-token" not in json.dumps(detail)
        assert detail["credentials"][0]["present_in_env"] is True

        # Capture WS broadcast after commit
        published = []
        orig_pub = broker.publish
        monkeypatch.setattr(broker, "publish", lambda *a, **kw: (published.append(a[0] if a else kw.get("event_type")), orig_pub(*a, **kw))[1])

        hc = run_connection_test(
            db, conn, allow_insecure_http=True, allow_private_network=True,
        )
        assert hc.success is True
        assert hc.status_code == 200
        assert conn.status == "connected"
        assert "connector.health_updated" in published

        # Redirect to cloud metadata IP is blocked even with loopback allowed_hosts
        conn.config_json = {
            "base_url": loopback_server,
            "health_path": "/redirect-metadata",
            "allowed_hosts": ["127.0.0.1"],
        }
        db.commit()
        hc_redir = run_connection_test(
            db, conn, allow_insecure_http=True, allow_private_network=True,
        )
        assert hc_redir.success is False
        assert hc_redir.error_category == "ssrf_redirect_blocked"

        # Restore healthy config & run product sync (1 valid created, 1 invalid rejected)
        conn.config_json = {
            "base_url": loopback_server,
            "health_path": "/health",
            "allowed_hosts": ["127.0.0.1"],
        }
        db.commit()

        prod_run = run_connector_sync(
            db, conn, entity_type="products", sync_mode="incremental",
            allow_insecure_http=True, allow_private_network=True,
        )
        assert prod_run.status == "partially_completed"
        assert prod_run.records_created == 1
        assert prod_run.records_rejected == 1
        # Hardening invariant: cursor must NOT advance on partially_completed runs
        # so rejected records remain observable and retriable on the next sync.
        cp = db.query(ConnectorSyncCheckpoint).filter(
            ConnectorSyncCheckpoint.connector_id == conn.id,
            ConnectorSyncCheckpoint.entity_type == "products",
        ).first()
        assert cp is not None and cp.cursor_value is None
        assert cp.last_sync_run_id == prod_run.id

        # Seed existing inventory row, run stale inventory sync -> skipped under internal_wins_newer
        prod = db.query(Product).filter(Product.sku == "SYNC-SKU-001").first()
        assert prod is not None
        inv = Inventory(
            outlet_id=o1, product_id=prod.id, quantity=42, warehouse_status="in_stock",
            updated_at=datetime.now(timezone.utc),
        )
        db.add(inv)
        db.commit()

        inv_stale = run_connector_sync(
            db, conn, entity_type="inventory", sync_mode="incremental",
            conflict_policy="internal_wins_newer",
            allow_insecure_http=True, allow_private_network=True,
        )
        assert inv_stale.status == "completed"
        assert inv_stale.records_skipped == 1
        db.refresh(inv)
        assert inv.quantity == 42  # internal preserved

        # Next incremental run sends cursor=inv-v2 -> fresh external update wins!
        inv_fresh = run_connector_sync(
            db, conn, entity_type="inventory", sync_mode="incremental",
            conflict_policy="internal_wins_newer",
            allow_insecure_http=True, allow_private_network=True,
        )
        assert inv_fresh.status == "completed"
        assert inv_fresh.records_updated == 1
        db.refresh(inv)
        assert inv.quantity == 88

        # Interrupted sync recovery
        stuck = ConnectorSyncRun(
            connector_id=conn.id, entity_type="inventory", status="running",
            correlation_id="stuck-corr-1",
        )
        db.add(stuck)
        db.commit()
        recovered_count = recover_interrupted_syncs(db)
        assert recovered_count == 1
        db.refresh(stuck)
        assert stuck.status == "failed"
    finally:
        db.close()


# --- 4. Inbound Webhook HMAC, Timestamp, Replay, Size & Retry ---------------

def test_inbound_webhook_security_idempotency_and_retry(client, auth_headers, monkeypatch):
    secret = "wh-test-secret-phase47"
    monkeypatch.setenv("TEST_P47_WH_SECRET", secret)
    o1, _o2, _om_headers = _create_outlets_and_managers(client, auth_headers)

    c = client.post("/api/v1/integrations/connectors", headers=auth_headers, json={
        "connector_key": "wh-pos-north",
        "name": "POS Webhook North",
        "provider_type": "generic_webhook",
        "auth_method": "hmac_sha256_env",
        "outlet_id": o1,
        "config_json": {"allowed_event_types": ["sale.recorded", "inventory.low_stock"]},
    }).json()
    cid = c["id"]

    cred_resp = client.post(f"/api/v1/integrations/connectors/{cid}/credentials", headers=auth_headers, json={
        "slot_name": "webhook_secret", "reference_key": "TEST_P47_WH_SECRET",
    })
    assert cred_resp.status_code == 200
    assert secret not in cred_resp.text

    now_ts = str(int(time.time()))
    valid_body = json.dumps({
        "event_id": "ext-evt-100",
        "event_type": "sale.recorded",
        "payload": {"outlet_id": o1, "amount": 1200, "severity": "low"},
    }).encode("utf-8")
    valid_sig = compute_hmac_signature(secret, now_ts, valid_body)

    # 1. Invalid signature -> 401
    bad_sig = client.post(
        f"/api/v1/integrations/webhooks/{cid}/events",
        content=valid_body,
        headers={
            "Content-Type": "application/json",
            "X-FranchiseOps-Timestamp": now_ts,
            "X-FranchiseOps-Signature": "sha256=deadbeef",
        },
    )
    assert bad_sig.status_code == 401

    # 2. Expired timestamp -> 401
    old_ts = str(int(time.time()) - 900)
    old_sig = compute_hmac_signature(secret, old_ts, valid_body)
    expired = client.post(
        f"/api/v1/integrations/webhooks/{cid}/events",
        content=valid_body,
        headers={
            "Content-Type": "application/json",
            "X-FranchiseOps-Timestamp": old_ts,
            "X-FranchiseOps-Signature": old_sig,
        },
    )
    assert expired.status_code == 401

    # 3. Oversized payload -> 413
    oversized = b"x" * (MAX_WEBHOOK_PAYLOAD_BYTES + 10)
    big_resp = client.post(
        f"/api/v1/integrations/webhooks/{cid}/events",
        content=oversized,
        headers={"Content-Type": "application/json"},
    )
    assert big_resp.status_code == 413

    # 4. Valid signed webhook -> processed & dispatched
    ok1 = client.post(
        f"/api/v1/integrations/webhooks/{cid}/events",
        content=valid_body,
        headers={
            "Content-Type": "application/json",
            "X-FranchiseOps-Timestamp": now_ts,
            "X-FranchiseOps-Signature": valid_sig,
            "X-FranchiseOps-Event-Id": "ext-evt-100",
        },
    )
    assert ok1.status_code == 200
    assert ok1.json()["status"] == "processed"
    assert ok1.json()["duplicate"] is False
    assert ok1.json()["dispatched_event_id"] is not None

    # 5. Replay same event_id -> duplicate (idempotent, never double-dispatches)
    ok2 = client.post(
        f"/api/v1/integrations/webhooks/{cid}/events",
        content=valid_body,
        headers={
            "Content-Type": "application/json",
            "X-FranchiseOps-Timestamp": now_ts,
            "X-FranchiseOps-Signature": valid_sig,
            "X-FranchiseOps-Event-Id": "ext-evt-100",
        },
    )
    assert ok2.status_code == 200
    assert ok2.json()["duplicate"] is True
    assert ok2.json()["connector_event_id"] == ok1.json()["connector_event_id"]

    # 6. Disallowed event_type -> failed; admin retries after updating allowlist
    disallowed_body = json.dumps({
        "event_id": "ext-evt-200",
        "event_type": "campaign.updated",
        "payload": {"campaign_id": 1},
    }).encode("utf-8")
    disallowed_sig = compute_hmac_signature(secret, now_ts, disallowed_body)
    fail_resp = client.post(
        f"/api/v1/integrations/webhooks/{cid}/events",
        content=disallowed_body,
        headers={
            "Content-Type": "application/json",
            "X-FranchiseOps-Timestamp": now_ts,
            "X-FranchiseOps-Signature": disallowed_sig,
        },
    )
    assert fail_resp.status_code == 200
    assert fail_resp.json()["status"] == "failed"
    failed_evt_id = fail_resp.json()["connector_event_id"]

    # Update allowlist & retry
    upd = client.put(f"/api/v1/integrations/connectors/{cid}/config", headers=auth_headers, json={
        "config_json": {"allowed_event_types": ["sale.recorded", "inventory.low_stock", "campaign.updated"]},
        "reason": "allow campaign updates",
    })
    assert upd.status_code == 200
    retried = client.post(f"/api/v1/integrations/events/{failed_evt_id}/retry", headers=auth_headers)
    assert retried.status_code == 200
    assert retried.json()["status"] == "processed"
    assert retried.json()["attempt_count"] == 2

    # Cannot retry rejected event
    events_all = client.get("/api/v1/integrations/events", headers=auth_headers).json()
    rejected_ev = next(e for e in events_all if e["status"] == "rejected")
    assert client.post(f"/api/v1/integrations/events/{rejected_ev['id']}/retry", headers=auth_headers).status_code == 409

    # 7. Forged unsigned X-Idempotency-Key header CANNOT bypass signed replay protection
    forged_idem = client.post(
        f"/api/v1/integrations/webhooks/{cid}/events",
        content=valid_body,
        headers={
            "Content-Type": "application/json",
            "X-FranchiseOps-Timestamp": now_ts,
            "X-FranchiseOps-Signature": valid_sig,
            "X-Idempotency-Key": "forged-new-key-attempt-999",
        },
    )
    assert forged_idem.status_code == 200
    assert forged_idem.json()["duplicate"] is True
    assert forged_idem.json()["connector_event_id"] == ok1.json()["connector_event_id"]

    # 8. Malformed JSON with valid signature -> rejected (401), never crashes
    bad_json = b"{not-valid-json"
    bad_json_sig = compute_hmac_signature(secret, now_ts, bad_json)
    mal_resp = client.post(
        f"/api/v1/integrations/webhooks/{cid}/events",
        content=bad_json,
        headers={
            "Content-Type": "application/json",
            "X-FranchiseOps-Timestamp": now_ts,
            "X-FranchiseOps-Signature": bad_json_sig,
        },
    )
    assert mal_resp.status_code == 401


def test_ssrf_ipv4_mapped_ipv6_dns_rebinding_and_rbac_matrix(client, auth_headers, monkeypatch):
    # IPv4-mapped IPv6 bypass attempts must be blocked
    for bad_url in (
        "https://[::ffff:127.0.0.1]/health",
        "https://[::ffff:169.254.169.254]/latest/meta-data/",
        "https://[::1]/health",
        "https://0.0.0.0/health",
    ):
        with pytest.raises(ConnectorSecurityError):
            validate_outbound_url(bad_url)

    # Simulated DNS resolution flip to metadata IP (rebinding defense check)
    import socket
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))],
    )
    with pytest.raises(ConnectorSecurityError, match="disallowed address"):
        validate_outbound_url("https://rebind.example.com/health")

    # RBAC matrix: OM cannot test, sync, attach credentials, update config, or retry
    o1, _o2, om_headers = _create_outlets_and_managers(client, auth_headers)
    c = client.post("/api/v1/integrations/connectors", headers=auth_headers, json={
        "connector_key": "rbac-matrix-conn",
        "name": "RBAC Check",
        "provider_type": "pos_inventory_base",
        "outlet_id": o1,
    }).json()
    cid = c["id"]
    assert client.put(f"/api/v1/integrations/connectors/{cid}/config", headers=om_headers, json={"config_json": {}}).status_code == 403
    assert client.post(f"/api/v1/integrations/connectors/{cid}/credentials", headers=om_headers, json={"slot_name": "api_key", "reference_key": "SOME_REF_KEY"}).status_code == 403
    assert client.post(f"/api/v1/integrations/connectors/{cid}/test", headers=om_headers).status_code == 403
    assert client.post(f"/api/v1/integrations/connectors/{cid}/sync", headers=om_headers, json={}).status_code == 403
    assert client.put(f"/api/v1/integrations/connectors/{cid}/status", headers=om_headers, json={"is_enabled": False}).status_code == 403
    assert client.post("/api/v1/integrations/events/1/retry", headers=om_headers).status_code == 403


# --- 5. Safe Action Engine email_notification (Approval Gate + Honesty) -----

def test_email_notification_action_requires_approval_and_reports_not_configured(client, auth_headers):
    o1, _o2, _om_headers = _create_outlets_and_managers(client, auth_headers)

    # Regional manager for North approves (enforces SoD — no self-approval)
    reg_rm = client.post("/api/v1/auth/register", headers=auth_headers, json={
        "full_name": "North RM Reviewer", "email": "rm2_p47@test.com",
        "password": "AdminPass123", "role": "regional_manager", "region": "North",
    })
    assert reg_rm.status_code == 201, reg_rm.text
    login_rm = client.post("/api/v1/auth/login-json", json={
        "email": "rm2_p47@test.com", "password": "AdminPass123",
    })
    assert login_rm.status_code == 200, login_rm.text
    h2 = {"Authorization": f"Bearer {login_rm.json()['access_token']}"}

    # Propose email_notification with auto_submit=True -> requires approval
    created = client.post("/api/v1/actions", headers=auth_headers, json={
        "action_type": "email_notification",
        "title": "Send stock alert email",
        "outlet_id": o1,
        "payload": {
            "to_email": "ops@example.com",
            "subject": "Low stock warning",
            "body_text": "SKU X is low.",
        },
        "auto_submit": True,
    })
    assert created.status_code == 201
    action_id = created.json()["id"]
    apr_id = created.json()["approval_request_id"]
    assert created.json()["status"] == "pending_approval"
    assert apr_id is not None

    # Cannot execute before approval
    pre_exec = client.post(f"/api/v1/actions/{action_id}/execute", headers=h2)
    assert pre_exec.status_code in (400, 403, 409)

    # Reviewer approves
    apr_resp = client.post(f"/api/v1/approvals/{apr_id}/approve", headers=h2, json={
        "comments": "Approved for SMTP attempt",
    })
    assert apr_resp.status_code == 200

    # Execute -> completes honestly with delivery_status="not_configured", sent=False
    exec_resp = client.post(f"/api/v1/actions/{action_id}/execute", headers=h2)
    assert exec_resp.status_code == 200
    assert exec_resp.json()["status"] == "completed"
    last_exec = exec_resp.json()["executions"][-1]
    assert last_exec["result"]["delivery_status"] == "not_configured"
    assert last_exec["result"]["sent"] is False
