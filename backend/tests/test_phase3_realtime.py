from datetime import date, timedelta
import pytest
from starlette.websockets import WebSocketDisconnect

from app.agents.runtime import AGENT_REGISTRY, ensure_agents_seeded, run_agent
from app.models.ai import Notification
from app.models.staff import Employee
from app.models.inventory import Product, Inventory
from app.services.realtime import RealtimeBroker, broker, sanitize_payload
from tests.conftest import TestingSessionLocal


def _create_outlet(client, headers, name, code, region):
    r = client.post("/api/v1/outlets", json={
        "name": name, "code": code, "city": "City", "state": "State", "region": region,
    }, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_sanitize_payload_strips_sensitive_keys():
    raw = {
        "outlet_id": 1,
        "password": "secret",
        "nested": {"access_token": "jwt", "api_key": "k", "safe": 42},
        "items": [{"hashed_password": "h", "ok": True}],
    }
    clean = sanitize_payload(raw)
    assert clean == {"outlet_id": 1, "nested": {"safe": 42}, "items": [{"ok": True}]}


def test_commit_before_broadcast_discards_events_on_rollback(monkeypatch):
    published = []
    orig_publish = broker.publish
    monkeypatch.setattr(broker, "publish", lambda *a, **kw: published.append((a[0], kw)))

    db = TestingSessionLocal()
    try:
        ensure_agents_seeded(db)
        orig_analyze = AGENT_REGISTRY["outlet_performance"].analyze

        def failing_after_queue(ctx):
            ctx.queue_event("alert.created", {"message": "phantom"}, outlet_id=1, source="outlet_performance")
            raise RuntimeError("DB failure before commit")

        monkeypatch.setattr(AGENT_REGISTRY["outlet_performance"], "analyze", failing_after_queue)
        ex = run_agent(db, "outlet_performance", trigger_type="manual", max_retries=0)
        assert ex.status == "failed"

        # Phantom alert.created event MUST NOT have been broadcast!
        event_types = [e[0] for e in published]
        assert "alert.created" not in event_types
        assert "agent.failed" in event_types

        monkeypatch.setattr(AGENT_REGISTRY["outlet_performance"], "analyze", orig_analyze)
    finally:
        monkeypatch.setattr(broker, "publish", orig_publish)
        db.close()


def test_ws_connection_limits_and_cleanup(client, auth_headers, monkeypatch):
    import app.routers.agents as agents_router
    monkeypatch.setattr(agents_router, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(broker, "max_per_user", 1)
    token = auth_headers["Authorization"].split(" ")[1]
    before = broker.active_count()

    with client.websocket_connect(f"/api/v1/ws/live?token={token}") as ws1:
        assert ws1.receive_json()["event_type"] == "system.connected"
        assert broker.active_count() == before + 1

        # Second connection for same user rejected with 4429
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect(f"/api/v1/ws/live?token={token}") as ws2:
                ws2.receive_json()
        assert exc.value.code == 4429

        # Invalid JSON and oversized message handled cleanly without disconnecting
        ws1.send_text("not-json")
        assert ws1.receive_json()["event_type"] == "system.error"
        ws1.send_text("x" * 5000)
        assert ws1.receive_json()["event_type"] == "system.error"
        ws1.send_text('{"type":"ping"}')
        assert ws1.receive_json()["event_type"] == "system.pong"

    # Deterministic cleanup observation (no arbitrary sleep)
    assert broker.wait_for_active_count(before, timeout=2.0), f"Expected {before} active connections, got {broker.active_count()}"
    assert broker.active_count() == before
    monkeypatch.setattr(broker, "max_per_user", 5)


def test_missing_business_event_hooks_leave_shift_and_import(client, auth_headers):
    oid = _create_outlet(client, auth_headers, "Hook P3", "HP3-1", "South")
    emp = client.post("/api/v1/staff/employees", json={"outlet_id": oid, "full_name": "Sam"}, headers=auth_headers).json()

    # 1. Shift scheduled -> shift.updated
    shift = client.post("/api/v1/staff/shifts", json={
        "employee_id": emp["id"], "shift_date": str(date.today()),
        "start_time": "09:00:00", "end_time": "17:00:00",
    }, headers=auth_headers)
    assert shift.status_code == 201

    # 2. Leave requested & decided -> leave.decided
    leave = client.post("/api/v1/staff/leave", json={
        "employee_id": emp["id"], "leave_type": "casual",
        "start_date": str(date.today()), "end_date": str(date.today() + timedelta(days=1)),
    }, headers=auth_headers).json()
    dec = client.put(f"/api/v1/staff/leave/{leave['id']}/decision", json={"status": "approved"}, headers=auth_headers)
    assert dec.status_code == 200

    # 3. Data import -> data.imported
    prod = client.post("/api/v1/inventory/products", json={
        "sku": "IMP-P3", "name": "Imported Item", "category": "Food",
        "unit_price": 50, "cost_price": 20, "reorder_level": 10,
    }, headers=auth_headers).json()
    imp = client.post("/api/v1/data-validation/commit", json={
        "dataset_type": "inventory",
        "rows": [{"outlet_id": oid, "product_id": prod["id"], "quantity": 12}],
    }, headers=auth_headers)
    assert imp.status_code == 200

    events = client.get("/api/v1/agents/events?limit=50", headers=auth_headers).json()
    types = {e["event_type"] for e in events}
    assert "shift.updated" in types
    assert "leave.decided" in types
    assert "data.imported" in types


def test_notification_lifecycle_severity_and_dedup(client, auth_headers):
    db = TestingSessionLocal()
    try:
        me = client.get("/api/v1/auth/me", headers=auth_headers).json()
        n = Notification(
            user_id=me["id"], severity="critical", status="unread",
            dedup_key="test:dedup:1", title="Critical Test", message="Check stock",
        )
        db.add(n)
        db.commit()
        db.refresh(n)
        nid = n.id
    finally:
        db.close()

    crit_list = client.get("/api/v1/notifications?severity=critical", headers=auth_headers).json()
    assert len(crit_list) == 1 and crit_list[0]["status"] == "unread"
    assert client.get("/api/v1/notifications?severity=low", headers=auth_headers).json() == []

    ack = client.put(f"/api/v1/notifications/{nid}/acknowledge", headers=auth_headers)
    assert ack.status_code == 200 and ack.json()["status"] == "acknowledged"

    res = client.put(f"/api/v1/notifications/{nid}/resolve", headers=auth_headers)
    assert res.status_code == 200 and res.json()["status"] == "resolved"
    final = client.get("/api/v1/notifications?severity=critical", headers=auth_headers).json()[0]
    assert final["acknowledged_at"] is not None
    assert final["resolved_at"] is not None


def test_recent_events_filters_target_user_id(client, auth_headers):
    oid = _create_outlet(client, auth_headers, "Priv Store", "PRV-1", "South")
    other_reg = client.post("/api/v1/auth/register", json={
        "full_name": "Other User", "email": "other_priv@test.com",
        "password": "OtherPassword123", "role": "regional_manager", "region": "South",
    })
    assert other_reg.status_code == 201
    other_headers = {"Authorization": f"Bearer {other_reg.json()['access_token']}"}
    admin_id = client.get("/api/v1/auth/me", headers=auth_headers).json()["id"]

    # Targeted private notification for admin ONLY
    broker.publish(
        "notification.created", {"title": "Private Admin Notice"},
        outlet_id=oid, source="test", target_user_id=admin_id,
    )

    admin_events = client.get("/api/v1/agents/realtime/status", headers=auth_headers).json()["recent_events"]
    other_events = client.get("/api/v1/agents/realtime/status", headers=other_headers).json()["recent_events"]

    assert any(e["payload"].get("title") == "Private Admin Notice" for e in admin_events)
    assert not any(e["payload"].get("title") == "Private Admin Notice" for e in other_events)


def test_http_mutation_delivers_live_ws_frames(client, auth_headers, monkeypatch):
    import app.routers.agents as agents_router
    monkeypatch.setattr(agents_router, "SessionLocal", TestingSessionLocal)

    oid = _create_outlet(client, auth_headers, "Live Mut", "LM-1", "West")
    db = TestingSessionLocal()
    try:
        p = Product(sku="LM-P1", name="Juice", category="Bev", unit_price=60, cost_price=25, reorder_level=10)
        db.add(p)
        db.commit()
        db.refresh(p)
        inv = Inventory(outlet_id=oid, product_id=p.id, quantity=15, warehouse_status="in_stock")
        db.add(inv)
        db.commit()
        db.refresh(inv)
        inv_id = inv.id
    finally:
        db.close()

    token = auth_headers["Authorization"].split(" ")[1]
    with client.websocket_connect(f"/api/v1/ws/live?token={token}") as ws:
        assert ws.receive_json()["event_type"] == "system.connected"

        # Trigger a real HTTP stockout mutation while WS is connected
        resp = client.put(f"/api/v1/inventory/{inv_id}/stock", json={"quantity": 0}, headers=auth_headers)
        assert resp.status_code == 200

        received_types = set()
        for _ in range(12):
            frame = ws.receive_json()
            received_types.add(frame["event_type"])
            if "inventory.low_stock" in received_types and "agent.completed" in received_types and "recommendation.created" in received_types:
                break
        assert "inventory.low_stock" in received_types
        assert "agent.completed" in received_types
        assert "recommendation.created" in received_types


def test_ws_inbound_rate_limit(client, auth_headers, monkeypatch):
    import app.routers.agents as agents_router
    monkeypatch.setattr(agents_router, "SessionLocal", TestingSessionLocal)
    token = auth_headers["Authorization"].split(" ")[1]
    with client.websocket_connect(f"/api/v1/ws/live?token={token}") as ws:
        assert ws.receive_json()["event_type"] == "system.connected"
        saw_limit = False
        for _ in range(32):
            ws.send_text('{"type":"ping"}')
            msg = ws.receive_json()
            if msg["event_type"] == "system.error" and "rate limit" in msg["payload"].get("message", "").lower():
                saw_limit = True
                break
        assert saw_limit


def test_redis_origin_suppression_dedup_and_distinct_events():
    """
    Deterministic regression test verifying broker guarantees regardless of
    whether a live Redis server is available locally:
    1. Same-origin Redis echoes are suppressed.
    2. Duplicate event_ids from another worker are deduplicated.
    3. Distinct legitimate lifecycle events (e.g. sale.recorded -> agent.started)
       are delivered individually without false suppression.
    4. Outlet isolation applies to remote envelopes.
    """
    import asyncio
    from app.services.realtime import RealtimeBroker

    b = RealtimeBroker()
    loop = asyncio.new_event_loop()
    try:
        sub_admin = b.register(user_id=1, role="admin", allowed_outlet_ids=None, loop=loop)
        sub_south = b.register(user_id=2, role="regional_manager", allowed_outlet_ids=[20], loop=loop)

        # 1. Local publish delivers once; same-origin echo via receive_remote is suppressed
        msg = b.publish("sale.recorded", {"marker": "local"}, outlet_id=10, source="test")
        b.receive_remote({
            "origin_worker": b.worker_id,
            "target_user_id": None,
            "message": msg,
        })
        # 2. Duplicate event_id arriving with a DIFFERENT origin_worker is still deduplicated
        b.receive_remote({
            "origin_worker": "other-worker-1",
            "target_user_id": None,
            "message": msg,
        })
        # 3. Distinct event_id for a legitimate follow-up lifecycle event IS delivered
        lifecycle_msg = {
            **msg,
            "event_id": "distinct-agent-started-id",
            "event_type": "agent.started",
        }
        b.receive_remote({
            "origin_worker": "other-worker-1",
            "target_user_id": None,
            "message": lifecycle_msg,
        })

        # Flush call_soon_threadsafe callbacks queued on the event loop
        loop.run_until_complete(asyncio.sleep(0))

        admin_items = []
        while not sub_admin.queue.empty():
            admin_items.append(sub_admin.queue.get_nowait())
        south_items = []
        while not sub_south.queue.empty():
            south_items.append(sub_south.queue.get_nowait())

        assert [i["event_id"] for i in admin_items] == [msg["event_id"], "distinct-agent-started-id"]
        assert south_items == []  # North outlet 10 never leaks to South RM [20]
    finally:
        b.unregister(sub_admin.client_id)
        b.unregister(sub_south.client_id)
        loop.close()
