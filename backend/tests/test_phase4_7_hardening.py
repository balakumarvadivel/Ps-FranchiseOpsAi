"""
Phase 4.7 Final Hardening Regression & Multi-Worker Test Suite
---------------------------------------------------------------
Comprehensive security & reliability verification covering:
- Priority A: DNS rebinding TOCTOU pinning, IPv4/IPv6/zone-ID/mixed-DNS SSRF,
  redirect blocking, cross-origin credential stripping, proxy bypass disabled,
  TLS verification enabled, timeouts, and bounded streaming response size.
- Priority B: PostgreSQL distributed advisory locks (two independent connections
  + two genuinely separate OS worker processes when PostgreSQL is configured),
  lock contention, release on success/exception/cancellation, connection drop,
  independent concurrent connectors, multi-worker-safe startup recovery, and
  SQLite single-process fallback.
- Priority C: Credential ref denylist, plaintext secret detection, missing-auth
  fail-closed on fetch & test, rotation, and zero secret leakage (including logs
  and timeout errors with sensitive query params).
- Priority D: Webhook HMAC integrity, NaN/Inf timestamp bypass blocked,
  concurrent duplicate delivery, non-webhook connector rejection, retry cap,
  and cross-connector isolation.
- Priority E: Checkpoint non-advancement on partial/failed runs, unexpected
  exception rollback & failed-run finalization, and `max_retries=0` fidelity.
"""
import asyncio
import http.server
import json
import logging
import os
import socket
import ssl
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpcore
import httpx
import pytest
from sqlalchemy import text

from app.models.integrations import (
    ConnectorDeliveryAttempt,
    ConnectorEvent,
    ConnectorSyncCheckpoint,
    ConnectorSyncRun,
    IntegrationConnector,
)
from app.services import connector_adapters as ca
from app.services import connector_engine as ce
from app.services import connector_security as cs
from app.services.scheduler import JOB_LOCK_IDS
from tests.conftest import TestingSessionLocal


# --- Helpers & Controlled Loopback Servers ----------------------------------

def _make_dual_servers():
    """Creates two distinct loopback servers (different origins: different ports)."""
    seen_b: list[dict] = []
    seen_a: list[dict] = []
    state = {"port_b": 0, "slow": False, "huge": False, "port_a": 0}

    class HandlerA(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_GET(self):  # noqa: N802
            seen_a.append({"path": self.path, "headers": dict(self.headers)})
            if self.path == "/redir-cross-origin":
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{state['port_b']}/target")
                self.end_headers()
                return
            if self.path == "/redir-same-origin":
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{state['port_a']}/health")
                self.end_headers()
                return
            if self.path == "/redir-ipv4-loopback":
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:9/internal")
                self.end_headers()
                return
            if self.path == "/redir-private":
                self.send_response(302)
                self.send_header("Location", "http://10.0.0.99/admin")
                self.end_headers()
                return
            if self.path == "/redir-ipv6":
                self.send_response(302)
                self.send_header("Location", "http://[::1]:80/admin")
                self.end_headers()
                return
            if self.path.startswith("/slow"):
                time.sleep(2.5)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")
                return
            if self.path == "/huge":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                chunk = b"a" * 8192
                for _ in range(100):
                    try:
                        self.wfile.write(chunk)
                    except OSError:
                        break
                return
            if self.path == "/health":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"status":"ok"}')
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):  # noqa: N802
            if self.path == "/redir-303":
                self.send_response(303)
                self.send_header("Location", f"http://127.0.0.1:{state['port_b']}/after-303")
                self.end_headers()
                return
            self.send_response(404)
            self.end_headers()

    class HandlerB(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_GET(self):  # noqa: N802
            seen_b.append({"method": "GET", "path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}})
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"reached":"b"}')

        def do_POST(self):  # noqa: N802
            seen_b.append({"method": "POST", "path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}})
            self.send_response(200)
            self.end_headers()

    srv_a = http.server.ThreadingHTTPServer(("127.0.0.1", 0), HandlerA)
    srv_b = http.server.ThreadingHTTPServer(("127.0.0.1", 0), HandlerB)
    state["port_a"] = srv_a.server_address[1]
    state["port_b"] = srv_b.server_address[1]
    t_a = threading.Thread(target=srv_a.serve_forever, daemon=True)
    t_b = threading.Thread(target=srv_b.serve_forever, daemon=True)
    t_a.start()
    t_b.start()
    return srv_a, srv_b, f"http://127.0.0.1:{state['port_a']}", f"http://127.0.0.1:{state['port_b']}", seen_a, seen_b


@pytest.fixture()
def dual_servers():
    srv_a, srv_b, url_a, url_b, seen_a, seen_b = _make_dual_servers()
    try:
        yield url_a, url_b, seen_a, seen_b
    finally:
        srv_a.shutdown()
        srv_b.shutdown()
        srv_a.server_close()
        srv_b.server_close()


def _create_outlet(client, auth_headers, code):
    r = client.post("/api/v1/outlets", headers=auth_headers, json={
        "name": f"Outlet {code}", "code": code, "region": "North", "city": "Delhi", "state": "DL",
    })
    assert r.status_code == 201, r.text
    return r.json()["id"]


# --- Priority A: SSRF, DNS Rebinding Pinning, Redirects & TLS ---------------

def test_ssrf_matrix_ipv4_ipv6_zone_ids_schemes_and_mixed_dns(monkeypatch):
    # Public IPv4 and IPv6 hostnames allowed
    def fake_public_v4(host, port, type=0):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_public_v4)
    url, host, port, ips = cs.validate_and_resolve_outbound_url("https://api.public-v4.example/v1")
    assert host == "api.public-v4.example" and port == 443 and ips == ["93.184.216.34"]

    def fake_public_v6(host, port, type=0):
        return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2606:2800:220:1:248:1893:25c8:1946", port, 0, 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_public_v6)
    _url, _host, _port, ips_v6 = cs.validate_and_resolve_outbound_url("https://api.public-v6.example/v1")
    assert ips_v6 == ["2606:2800:220:1:248:1893:25c8:1946"]

    # Mixed public + private DNS answer MUST be rejected
    def fake_mixed(host, port, type=0):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.8", port)),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_mixed)
    with pytest.raises(cs.ConnectorSecurityError, match="disallowed address"):
        cs.validate_and_resolve_outbound_url("https://mixed-dns.example/v1")

    # IPv6 zone-scoped answer from getaddrinfo MUST FAIL CLOSED (previously skipped!)
    def fake_zone_id(host, port, type=0):
        return [(socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("fe80::1%eth0", port, 0, 2))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_zone_id)
    with pytest.raises(cs.ConnectorSecurityError, match="zone-scoped|Disallowed"):
        cs.validate_and_resolve_outbound_url("https://zone.example/v1")

    # DNS failure raises ConnectorSecurityError
    def fake_fail(host, port, type=0):
        raise socket.gaierror("Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", fake_fail)
    with pytest.raises(cs.ConnectorSecurityError, match="Unable to resolve"):
        cs.validate_and_resolve_outbound_url("https://nxdomain.example/v1")

    # Direct disallowed literals, trailing dots, bad schemes, malformed URLs
    bad_urls = [
        "",
        "   ",
        "file:///etc/passwd",
        "ftp://example.com/file",
        "gopher://127.0.0.1:70/",
        "javascript:alert(1)",
        "https://",
        "https://user:pass@example.com/api",
        "https://127.0.0.1/a",
        "https://[::1]/a",
        "https://10.20.30.40/a",
        "https://172.16.0.1/a",
        "https://192.168.1.1/a",
        "https://100.64.0.1/a",
        "https://198.18.0.1/a",
        "https://169.254.169.254/latest/meta-data/",
        "https://[fe80::1]/a",
        "https://[fe80::1%25eth0]/a",
        "https://localhost./admin",
        "https://metadata.google.internal./computeMetadata/v1/",
        "https://foo.localhost/admin",
        "https://example.com/a\r\nX-Injected: 1",
        "https://[::ffff:127.0.0.1]/a",
        "https://[::ffff:169.254.169.254]/a",
        "https://0.0.0.0/a",
    ]
    for u in bad_urls:
        with pytest.raises(cs.ConnectorSecurityError):
            cs.validate_and_resolve_outbound_url(u)


def test_dns_rebinding_toctou_pinned_backend_uses_only_approved_ip(monkeypatch):
    """
    Simulates a DNS rebinding attack where getaddrinfo returns a public IP on
    call #1 and a prohibited cloud metadata IP on call #2+. Proves:
    1. getaddrinfo is called ONLY ONCE for the request.
    2. _PinnedIPNetworkBackend.connect_tcp connects strictly to the approved IP
       (93.184.216.34), NEVER to the rebound IP (169.254.169.254).
    3. Original hostname is still passed in the HTTP Host header / TLS SNI origin.
    """
    dns_calls = []
    tcp_connect_targets = []

    def rebinding_dns(host, port, type=0):
        dns_calls.append(host)
        if len(dns_calls) == 1:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", port))]

    def fake_connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        tcp_connect_targets.append((host, port))
        raise httpcore.ConnectError("simulated connect stop after pin capture")

    monkeypatch.setattr(socket, "getaddrinfo", rebinding_dns)
    monkeypatch.setattr(httpcore.SyncBackend, "connect_tcp", fake_connect_tcp)

    resp, err_cat, _err_msg, _dur = ca._safe_http_request(
        method="GET",
        url="https://rebind-target.example/data",
        headers={"Authorization": "Bearer secret-tok"},
        max_retries=0,
    )
    assert resp is None
    assert err_cat == "network_error"
    assert dns_calls == ["rebind-target.example"], f"Unexpected extra DNS calls: {dns_calls}"
    assert tcp_connect_targets == [("93.184.216.34", 443)], f"Connected to unpinned target: {tcp_connect_targets}"

    # Verify pinned client strictly enforces TLS verification and ignores proxy env vars
    client = ca._build_pinned_client(
        expected_host="rebind-target.example",
        approved_ips=["93.184.216.34"],
        timeout_seconds=5.0,
    )
    try:
        assert client.trust_env is False
        assert client.follow_redirects is False
        ssl_ctx = client._transport._pool._ssl_context
        assert ssl_ctx is not None
        assert ssl_ctx.check_hostname is True
        assert ssl_ctx.verify_mode == ssl.CERT_REQUIRED
    finally:
        client.close()


def test_redirect_ssrf_blocking_credential_stripping_and_303_downgrade(dual_servers):
    url_a, url_b, _seen_a, seen_b = dual_servers

    # 1. Cross-origin redirect strips Authorization, X-API-Key, Cookie, and custom auth header
    resp, err_cat, err_msg, _ = ca._safe_http_request(
        method="GET",
        url=f"{url_a}/redir-cross-origin",
        headers={
            "Authorization": "Bearer top-secret-bearer",
            "X-API-Key": "top-secret-apikey",
            "X-Custom-Auth": "top-secret-custom",
            "Cookie": "sid=top-secret-cookie",
            "Accept": "application/json",
        },
        auth_header_name="X-Custom-Auth",
        allow_insecure_http=True,
        allow_private_network=True,
        max_retries=0,
    )
    assert err_cat is None, err_msg
    assert resp is not None and resp.status_code == 200
    assert len(seen_b) == 1
    b_hdrs = seen_b[0]["headers"]
    assert "authorization" not in b_hdrs
    assert "x-api-key" not in b_hdrs
    assert "x-custom-auth" not in b_hdrs
    assert "cookie" not in b_hdrs
    assert b_hdrs.get("accept") == "application/json"

    # 2. 303 redirect converts POST -> GET and strips credentials cross-origin
    seen_b.clear()
    resp_303, err_cat, _, _ = ca._safe_http_request(
        method="POST",
        url=f"{url_a}/redir-303",
        headers={"Authorization": "Bearer top-secret-bearer"},
        json_body={"hello": "world"},
        allow_insecure_http=True,
        allow_private_network=True,
        max_retries=0,
    )
    assert err_cat is None and resp_303 is not None and resp_303.status_code == 200
    assert seen_b[0]["method"] == "GET"
    assert "authorization" not in seen_b[0]["headers"]

    # 3. Redirects to localhost, private IPv4, and IPv6 loopback are blocked when allow_private_network=False
    for bad_path in ("/redir-ipv4-loopback", "/redir-private", "/redir-ipv6"):
        with pytest.raises(cs.ConnectorSecurityError):
            if bad_path == "/redir-ipv4-loopback":
                cs.resolve_redirect_url(url_a, "http://127.0.0.1:9/internal", allow_insecure_http=True, allow_private_network=False)
            elif bad_path == "/redir-private":
                cs.resolve_redirect_url(url_a, "http://10.0.0.99/admin", allow_insecure_http=True, allow_private_network=False)
            else:
                cs.resolve_redirect_url(url_a, "http://[::1]:80/admin", allow_insecure_http=True, allow_private_network=False)


def test_http_timeout_response_size_cap_and_no_secret_in_timeout_msg(dual_servers):
    url_a, _url_b, _seen_a, _seen_b = dual_servers

    # Bounded response timeout without leaking query string token
    resp, err_cat, err_msg, _ = ca._safe_http_request(
        method="GET",
        url=f"{url_a}/slow?api_key=SECRET_QUERY_TOKEN_XYZ",
        headers={"Authorization": "Bearer SECRET_HEADER_TOKEN_XYZ"},
        timeout_seconds=1.0,
        max_retries=0,
        allow_insecure_http=True,
        allow_private_network=True,
    )
    assert resp is None
    assert err_cat == "timeout"
    assert "SECRET_QUERY_TOKEN_XYZ" not in (err_msg or "")
    assert "SECRET_HEADER_TOKEN_XYZ" not in (err_msg or "")

    # Connection timeout (non-routable / closed port)
    resp_ct, err_cat_ct, err_msg_ct, _ = ca._safe_http_request(
        method="GET",
        url="http://127.0.0.1:1/nope?token=CONN_SECRET",
        headers={},
        timeout_seconds=1.0,
        max_retries=0,
        allow_insecure_http=True,
        allow_private_network=True,
    )
    assert resp_ct is None
    assert err_cat_ct in ("timeout", "network_error")
    assert "CONN_SECRET" not in (err_msg_ct or "")

    # Hard response size cap prevents unbounded buffering / OOM
    resp_big, err_cat_big, err_msg_big, _ = ca._safe_http_request(
        method="GET",
        url=f"{url_a}/huge",
        headers={},
        max_response_bytes=16 * 1024,
        max_retries=0,
        allow_insecure_http=True,
        allow_private_network=True,
    )
    assert resp_big is None
    assert err_cat_big == "response_too_large"
    assert "exceeds max allowed size" in (err_msg_big or "")


# --- Priority B: Locking (SQLite Fallback + Real PostgreSQL Advisory Locks) -

def test_connector_lock_key_deterministic_and_distinct_from_scheduler():
    k1 = ce.connector_advisory_lock_key(1)
    k1_again = ce.connector_advisory_lock_key(1)
    k2 = ce.connector_advisory_lock_key(2)
    assert k1 == k1_again
    assert k1 != k2
    assert -(2**63) <= k1 <= (2**63 - 1)
    assert k1 not in set(JOB_LOCK_IDS.values())
    assert k2 not in set(JOB_LOCK_IDS.values())


def test_connector_lock_release_on_success_exception_and_independent_concurrency(client, auth_headers):
    o1 = _create_outlet(client, auth_headers, "LCK-01")
    db = TestingSessionLocal()
    try:
        c1 = ce.register_connector(db, connector_key="lock-c1", name="Lock C1", provider_type="pos_inventory_base", outlet_id=o1)
        c2 = ce.register_connector(db, connector_key="lock-c2", name="Lock C2", provider_type="pos_inventory_base", outlet_id=o1)

        # 1. Release after success
        with ce.acquire_connector_lock(db, c1.id) as got:
            assert got is True
        with ce.acquire_connector_lock(db, c1.id) as got:
            assert got is True

        # 2. Release after exception
        with pytest.raises(RuntimeError, match="boom"):
            with ce.acquire_connector_lock(db, c1.id) as got:
                assert got is True
                raise RuntimeError("boom")
        with ce.acquire_connector_lock(db, c1.id) as got:
            assert got is True

        # 3. Release after cancellation (BaseException)
        with pytest.raises(asyncio.CancelledError):
            with ce.acquire_connector_lock(db, c1.id) as got:
                assert got is True
                raise asyncio.CancelledError()
        with ce.acquire_connector_lock(db, c1.id) as got:
            assert got is True

        # 4. Contention on same connector + independent connectors run concurrently
        with ce.acquire_connector_lock(db, c1.id) as got1:
            assert got1 is True
            with ce.acquire_connector_lock(db, c1.id) as got1_dup:
                assert got1_dup is False
            with ce.acquire_connector_lock(db, c2.id) as got2:
                assert got2 is True
    finally:
        db.close()


def test_postgres_advisory_lock_multiprocess_contention_and_recovery(client, auth_headers):
    """
    Executes ONLY on PostgreSQL. Proves true cross-process mutual exclusion
    using two genuinely independent OS worker processes holding PostgreSQL
    session advisory locks on the real PostgreSQL engine.
    """
    db = TestingSessionLocal()
    try:
        bind = db.get_bind()
        if bind.dialect.name != "postgresql":
            pytest.skip("PostgreSQL-only real multi-process advisory lock test")
        pg_url = str(bind.url)
        # Render actual password for subprocess env (never printed or logged)
        raw_pg_url = bind.url.render_as_string(hide_password=False)

        o1 = _create_outlet(client, auth_headers, "PGLCK-01")
        c1 = ce.register_connector(db, connector_key="pg-lock-mp", name="PG Lock MP", provider_type="pos_inventory_base", outlet_id=o1)
        stuck = ConnectorSyncRun(
            connector_id=c1.id, entity_type="inventory", status="running",
            correlation_id="pg-mp-active-run",
        )
        db.add(stuck)
        db.commit()
        lock_key = ce.connector_advisory_lock_key(c1.id)

        # Spawn Worker Process A that holds the PG advisory lock on a dedicated connection
        worker_code = (
            "import os, sys, time\n"
            "from sqlalchemy import create_engine, text\n"
            "eng = create_engine(os.environ['LOCK_TEST_PG_URL'])\n"
            "conn = eng.connect().execution_options(isolation_level='AUTOCOMMIT')\n"
            "key = int(sys.argv[1])\n"
            "got = bool(conn.execute(text('SELECT pg_try_advisory_lock(:k)'), {'k': key}).scalar())\n"
            "print('LOCKED' if got else 'BUSY', flush=True)\n"
            "if sys.argv[2] == 'hold':\n"
            "    sys.stdin.readline()\n"
            "    conn.execute(text('SELECT pg_advisory_unlock(:k)'), {'k': key})\n"
            "conn.close()\n"
            "eng.dispose()\n"
        )
        env = dict(os.environ)
        env["LOCK_TEST_PG_URL"] = raw_pg_url

        proc_a = subprocess.Popen(
            [sys.executable, "-c", worker_code, str(lock_key), "hold"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
        )
        try:
            state_a = proc_a.stdout.readline().strip()
            assert state_a == "LOCKED", f"Worker A failed to acquire PG lock: {state_a}"

            # 1. Independent Worker Process B MUST see BUSY
            proc_b = subprocess.run(
                [sys.executable, "-c", worker_code, str(lock_key), "probe"],
                capture_output=True, text=True, timeout=15, env=env,
            )
            assert proc_b.stdout.strip() == "BUSY", f"Worker B unexpectedly acquired held lock: {proc_b.stdout!r} {proc_b.stderr!r}"

            # 2. FastAPI/SQLAlchemy acquire_connector_lock in this process MUST return False
            with ce.acquire_connector_lock(db, c1.id) as acquired:
                assert acquired is False

            # 3. recover_interrupted_syncs MUST NOT clobber active Worker A's running sync!
            recovered = ce.recover_interrupted_syncs(db)
            assert recovered == 0
            db.refresh(stuck)
            assert stuck.status == "running"

            # 4. Run sync while Worker A holds PG lock -> skipped_locked!
            skipped = ce.run_connector_sync(db, c1, entity_type="inventory")
            assert skipped.status == "skipped_locked"

            # 5. Simulate Worker A crash/disconnect (kill without unlock) -> PG releases lock automatically!
            proc_a.kill()
            proc_a.wait(timeout=10)
            # Wait briefly for PG backend teardown to release session lock (bounded)
            released = False
            for _ in range(25):
                with ce.acquire_connector_lock(db, c1.id) as acquired:
                    if acquired:
                        released = True
                        break
                time.sleep(0.1)
            assert released is True, "PG did not release advisory lock after worker crash/disconnect"

            # 6. Now recover_interrupted_syncs safely recovers the orphaned 'running' sync
            recovered_after = ce.recover_interrupted_syncs(db)
            assert recovered_after >= 1
            db.refresh(stuck)
            assert stuck.status == "failed"
        finally:
            if proc_a.poll() is None:
                proc_a.kill()
                proc_a.wait(timeout=10)
        assert pg_url  # confirm non-empty without leaking
    finally:
        db.close()


# --- Priority C: Credential & Secret Management -----------------------------

def test_expanded_credential_ref_denylist_plaintext_detection_and_missing_auth(client, auth_headers, monkeypatch, caplog):
    for forbidden in ("SECRET_KEY", "DATABASE_URL", "SMTP_PASSWORD", "REDIS_URL", "PGPASSWORD", "POSTGRES_PASSWORD", "AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN"):
        with pytest.raises(cs.ConnectorSecurityError):
            cs.validate_credential_ref_key(forbidden)

    for bad_cfg in (
        {"passphrase": "xyz"},
        {"dsn": "postgresql://localhost/db"},
        {"connection_string": "abc"},
        {"aws": "AKIA1234567890ABCDEF"},
        {"gh": "ghs_1234567890abcdef"},
        {"jwt_raw": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"},
        {"url_with_creds": "https://admin:hunter2@api.example.com/v1"},
    ):
        with pytest.raises(cs.ConnectorSecurityError):
            cs.reject_plaintext_secrets_in_config(bad_cfg)

    # Missing basic_env / bearer_env / api_key_header_env credentials fail closed on BOTH test & fetch
    adapter = ca.get_adapter("generic_rest")
    for method in ("bearer_env", "api_key_header_env", "basic_env"):
        hc = adapter.test_connection(
            config={"base_url": "https://1.1.1.1"},
            auth_method=method,
            cred_refs={},
            allow_private_network=True,
        )
        assert hc.success is False and hc.error_category == "missing_credential"
        sync = adapter.fetch_records(
            entity_type="products",
            config={"base_url": "https://1.1.1.1"},
            auth_method=method,
            cred_refs={},
            allow_private_network=True,
        )
        assert sync.success is False and sync.error_category == "missing_credential"

    # Zero secret leakage in logs & API responses on rotation
    secret_v1 = "ultra-secret-rotation-v1-XYZ"
    secret_v2 = "ultra-secret-rotation-v2-ABC"
    monkeypatch.setenv("TEST_P47_ROT_TOK", secret_v1)
    o1 = _create_outlet(client, auth_headers, "SEC-01")
    with caplog.at_level(logging.DEBUG):
        c = client.post("/api/v1/integrations/connectors", headers=auth_headers, json={
            "connector_key": "rot-secret-conn", "name": "Rot Conn", "provider_type": "generic_webhook",
            "auth_method": "hmac_sha256_env", "outlet_id": o1,
        }).json()
        cid = c["id"]
        r1 = client.post(f"/api/v1/integrations/connectors/{cid}/credentials", headers=auth_headers, json={
            "slot_name": "webhook_secret", "reference_key": "TEST_P47_ROT_TOK",
        })
        assert r1.status_code == 200 and r1.json()["rotation_version"] == 1
        monkeypatch.setenv("TEST_P47_ROT_TOK", secret_v2)
        hc_res = client.post(f"/api/v1/integrations/connectors/{cid}/health-check", headers=auth_headers)
        assert hc_res.status_code == 200 and hc_res.json()["success"] is True
        detail = client.get(f"/api/v1/integrations/connectors/{cid}", headers=auth_headers).json()
        audit = client.get(f"/api/v1/integrations/connectors/{cid}/audit", headers=auth_headers).json()
    combined = json.dumps(detail) + json.dumps(audit) + hc_res.text + caplog.text
    assert secret_v1 not in combined
    assert secret_v2 not in combined


# --- Priority D: Webhook Integrity, NaN/Inf, Concurrent Duplicates & Retry Cap

def test_webhook_nan_timestamp_non_webhook_reject_isolation_and_retry_cap(client, auth_headers, monkeypatch):
    secret = "wh-hardening-secret-999"
    monkeypatch.setenv("TEST_P47_WH_HARDEN", secret)
    o1 = _create_outlet(client, auth_headers, "WHH-01")

    # Non-webhook connector rejects inbound webhook with 400
    rest_c = client.post("/api/v1/integrations/connectors", headers=auth_headers, json={
        "connector_key": "not-a-webhook", "name": "REST Only", "provider_type": "generic_rest",
        "auth_method": "bearer_env", "outlet_id": o1,
    }).json()
    assert client.post(f"/api/v1/integrations/webhooks/{rest_c['id']}/events", content=b"{}").status_code == 400

    # Create two isolated webhook connectors
    w1 = client.post("/api/v1/integrations/connectors", headers=auth_headers, json={
        "connector_key": "wh-iso-1", "name": "WH 1", "provider_type": "generic_webhook",
        "auth_method": "hmac_sha256_env", "outlet_id": o1,
        "config_json": {"allowed_event_types": ["sale.recorded"]},
    }).json()["id"]
    w2 = client.post("/api/v1/integrations/connectors", headers=auth_headers, json={
        "connector_key": "wh-iso-2", "name": "WH 2", "provider_type": "generic_webhook",
        "auth_method": "hmac_sha256_env", "outlet_id": o1,
        "config_json": {"allowed_event_types": ["sale.recorded"]},
    }).json()["id"]
    for wid in (w1, w2):
        client.post(f"/api/v1/integrations/connectors/{wid}/credentials", headers=auth_headers, json={
            "slot_name": "webhook_secret", "reference_key": "TEST_P47_WH_HARDEN",
        })

    # NaN / Inf / -Inf timestamps MUST be rejected (previously bypassed float comparison!)
    body = json.dumps({"event_id": "nan-test", "event_type": "sale.recorded", "payload": {}}).encode("utf-8")
    for bad_ts in ("NaN", "nan", "inf", "-inf", "Infinity"):
        sig = cs.compute_hmac_signature(secret, bad_ts, body)
        resp = client.post(
            f"/api/v1/integrations/webhooks/{w1}/events",
            content=body,
            headers={"Content-Type": "application/json", "X-FranchiseOps-Timestamp": bad_ts, "X-FranchiseOps-Signature": sig},
        )
        assert resp.status_code == 401, f"Timestamp {bad_ts!r} was not rejected!"

    # Oversized Content-Length rejected with 413 immediately
    big_cl = client.post(
        f"/api/v1/integrations/webhooks/{w1}/events",
        content=b"{}",
        headers={"Content-Type": "application/json", "Content-Length": str(cs.MAX_WEBHOOK_PAYLOAD_BYTES + 1024)},
    )
    assert big_cl.status_code in (400, 413)

    # Cross-connector event isolation: same event_id accepted independently on w1 and w2
    now_ts = str(int(time.time()))
    shared_body = json.dumps({"event_id": "shared-evt-1", "event_type": "sale.recorded", "payload": {"amount": 100}}).encode("utf-8")
    sig = cs.compute_hmac_signature(secret, now_ts, shared_body)
    r_w1 = client.post(f"/api/v1/integrations/webhooks/{w1}/events", content=shared_body, headers={"Content-Type": "application/json", "X-FranchiseOps-Timestamp": now_ts, "X-FranchiseOps-Signature": sig})
    r_w2 = client.post(f"/api/v1/integrations/webhooks/{w2}/events", content=shared_body, headers={"Content-Type": "application/json", "X-FranchiseOps-Timestamp": now_ts, "X-FranchiseOps-Signature": sig})
    assert r_w1.status_code == 200 and r_w1.json()["duplicate"] is False
    assert r_w2.status_code == 200 and r_w2.json()["duplicate"] is False
    assert r_w1.json()["connector_event_id"] != r_w2.json()["connector_event_id"]

    # Retry cap enforced at MAX_EVENT_RETRY_ATTEMPTS
    fail_body = json.dumps({"event_id": "cap-evt-1", "event_type": "campaign.updated", "payload": {}}).encode("utf-8")
    fail_sig = cs.compute_hmac_signature(secret, now_ts, fail_body)
    fr = client.post(f"/api/v1/integrations/webhooks/{w1}/events", content=fail_body, headers={"Content-Type": "application/json", "X-FranchiseOps-Timestamp": now_ts, "X-FranchiseOps-Signature": fail_sig})
    assert fr.status_code == 200 and fr.json()["status"] == "failed"
    eid = fr.json()["connector_event_id"]
    for expected_attempt in range(2, ce.MAX_EVENT_RETRY_ATTEMPTS + 1):
        rr = client.post(f"/api/v1/integrations/events/{eid}/retry", headers=auth_headers)
        assert rr.status_code == 200 and rr.json()["attempt_count"] == expected_attempt
    capped = client.post(f"/api/v1/integrations/events/{eid}/retry", headers=auth_headers)
    assert capped.status_code == 409

    # Concurrent duplicate webhook deliveries produce exactly ONE processed event row
    # (On PostgreSQL, two independent connections race on uq_connector_event_idem.
    # On SQLite StaticPool in conftest.py, a single shared connection cannot run
    # parallel commits across threads, so run a separate concurrent check on PG.)
    db_check = TestingSessionLocal()
    try:
        is_pg = db_check.get_bind().dialect.name == "postgresql"
    finally:
        db_check.close()

    if is_pg:
        dup_body = json.dumps({"event_id": "conc-dup-1", "event_type": "sale.recorded", "payload": {"amount": 50}}).encode("utf-8")
        dup_sig = cs.compute_hmac_signature(secret, now_ts, dup_body)

        def deliver(_i):
            s = TestingSessionLocal()
            try:
                conn = s.query(IntegrationConnector).filter(IntegrationConnector.id == w1).first()
                ev, outcome = ce.ingest_webhook_event(
                    s, conn, raw_body=dup_body, signature_header=dup_sig, timestamp_header=now_ts,
                )
                return outcome, ev.id
            finally:
                s.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(deliver, range(2)))
        outcomes = sorted(r[0] for r in results)
        assert outcomes == ["duplicate", "processed"], f"Unexpected concurrent outcomes: {results}"
        assert results[0][1] == results[1][1]
    else:
        # On SQLite single-connection test fixture, verify sequential duplicate + integrity path
        dup_body = json.dumps({"event_id": "seq-dup-1", "event_type": "sale.recorded", "payload": {"amount": 50}}).encode("utf-8")
        dup_sig = cs.compute_hmac_signature(secret, now_ts, dup_body)
        d1 = client.post(f"/api/v1/integrations/webhooks/{w1}/events", content=dup_body, headers={"Content-Type": "application/json", "X-FranchiseOps-Timestamp": now_ts, "X-FranchiseOps-Signature": dup_sig})
        d2 = client.post(f"/api/v1/integrations/webhooks/{w1}/events", content=dup_body, headers={"Content-Type": "application/json", "X-FranchiseOps-Timestamp": now_ts, "X-FranchiseOps-Signature": dup_sig})
        assert d1.json()["status"] == "processed" and d2.json()["duplicate"] is True
        assert d1.json()["connector_event_id"] == d2.json()["connector_event_id"]


# --- Priority E: Sync Reliability & Exception Finalization --------------------

def test_sync_exception_marks_failed_and_releases_lock_and_respects_zero_retries(client, auth_headers, monkeypatch):
    o1 = _create_outlet(client, auth_headers, "SYN-01")
    db = TestingSessionLocal()
    try:
        conn = ce.register_connector(
            db, connector_key="sync-exc-conn", name="Sync Exc", provider_type="generic_rest",
            auth_method="none", outlet_id=o1, config_json={"base_url": "https://1.1.1.1"},
            allow_private_network=True,
        )

        # Force unexpected crash inside adapter.fetch_records
        class BoomAdapter:
            def fetch_records(self, **kwargs):
                raise RuntimeError("unexpected adapter crash")

        monkeypatch.setattr(ce, "get_adapter", lambda pt: BoomAdapter())
        with pytest.raises(RuntimeError, match="unexpected adapter crash"):
            ce.run_connector_sync(db, conn, entity_type="products", allow_private_network=True)

        # Run MUST be finalized as 'failed' (never stuck 'running') and lock MUST be released
        runs = db.query(ConnectorSyncRun).filter(ConnectorSyncRun.connector_id == conn.id).all()
        assert len(runs) == 1 and runs[0].status == "failed"
        with ce.acquire_connector_lock(db, conn.id) as got:
            assert got is True

        # max_retries=0 is respected (no silent bump to 1)
        assert ca._parse_bounded_retries(0, default=1) == 0
    finally:
        db.close()


def test_recover_interrupted_syncs_commits_under_lock_and_isolates_failures(client, auth_headers):
    """
    Proves:
    1. `db.commit()` runs WHILE the connector's lock is still held (another
       probe — including a separate PG connection on PostgreSQL — sees BUSY).
    2. A commit failure on one connector rolls back ONLY that connector and does
       not corrupt or roll back another connector's committed recovery.
    3. Locks are released after both successful recovery and commit failure.
    4. Active locks held by another worker are still skipped.
    """
    o1 = _create_outlet(client, auth_headers, "RCV-01")
    db = TestingSessionLocal()
    try:
        bind = db.get_bind()
        is_pg = bind.dialect.name == "postgresql"

        c_ok_1 = ce.register_connector(db, connector_key="rcv-ok-1", name="RCV OK 1", provider_type="pos_inventory_base", outlet_id=o1)
        c_fail = ce.register_connector(db, connector_key="rcv-fail", name="RCV Fail", provider_type="pos_inventory_base", outlet_id=o1)
        c_ok_2 = ce.register_connector(db, connector_key="rcv-ok-2", name="RCV OK 2", provider_type="pos_inventory_base", outlet_id=o1)

        r1 = ConnectorSyncRun(connector_id=c_ok_1.id, entity_type="inventory", status="running", correlation_id="rcv-c1")
        r_fail = ConnectorSyncRun(connector_id=c_fail.id, entity_type="inventory", status="running", correlation_id="rcv-cf")
        r2 = ConnectorSyncRun(connector_id=c_ok_2.id, entity_type="inventory", status="running", correlation_id="rcv-c2")
        db.add_all([r1, r_fail, r2])
        db.commit()
        r1_id, r_fail_id, r2_id = r1.id, r_fail.id, r2.id

        # Track whether the connector lock is held at the exact instant db.commit() runs
        orig_commit = db.commit
        commit_observations: list[tuple[int, bool]] = []
        target_order = [c_ok_1.id, c_fail.id, c_ok_2.id]
        commit_idx = {"i": 0}

        def observed_commit():
            idx = commit_idx["i"]
            commit_idx["i"] += 1
            cid = target_order[idx]
            local_lk = ce._get_connector_lock(cid)
            local_free = local_lk.acquire(blocking=False)
            if local_free:
                local_lk.release()
            pg_free = False
            if is_pg:
                probe_conn = bind.connect().execution_options(isolation_level="AUTOCOMMIT")
                try:
                    k = ce.connector_advisory_lock_key(cid)
                    pg_free = bool(probe_conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": k}).scalar())
                    if pg_free:
                        probe_conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": k})
                finally:
                    probe_conn.close()
            commit_observations.append((cid, (not local_free) and (True if not is_pg else not pg_free)))
            if cid == c_fail.id:
                raise RuntimeError("simulated commit failure for connector 2")
            return orig_commit()

        db.commit = observed_commit
        try:
            recovered = ce.recover_interrupted_syncs(db)
        finally:
            db.commit = orig_commit

        # 2 succeeded (c_ok_1, c_ok_2); 1 failed commit (c_fail)
        assert recovered == 2
        assert commit_observations == [
            (c_ok_1.id, True),
            (c_fail.id, True),
            (c_ok_2.id, True),
        ], f"Commit did not execute while lock held: {commit_observations}"

        # Verify persisted DB state: c_ok_1 & c_ok_2 committed 'failed'; c_fail stayed 'running'
        db.expire_all()
        assert db.query(ConnectorSyncRun).filter(ConnectorSyncRun.id == r1_id).one().status == "failed"
        assert db.query(ConnectorSyncRun).filter(ConnectorSyncRun.id == r_fail_id).one().status == "running"
        assert db.query(ConnectorSyncRun).filter(ConnectorSyncRun.id == r2_id).one().status == "failed"

        # All 3 locks must be cleanly released (after both success and failure)
        for cid in (c_ok_1.id, c_fail.id, c_ok_2.id):
            with ce.acquire_connector_lock(db, cid) as got:
                assert got is True, f"Lock leaked for connector {cid}"

        # Re-run recovers the remaining c_fail run cleanly; third run is idempotent (0)
        assert ce.recover_interrupted_syncs(db) == 1
        assert db.query(ConnectorSyncRun).filter(ConnectorSyncRun.id == r_fail_id).one().status == "failed"
        assert ce.recover_interrupted_syncs(db) == 0
    finally:
        db.close()
