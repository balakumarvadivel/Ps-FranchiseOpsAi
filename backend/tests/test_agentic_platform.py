from datetime import date, timedelta
import pytest
from starlette.websockets import WebSocketDisconnect

from app.agents.runtime import AGENT_REGISTRY, dispatch_event, run_agent, ensure_agents_seeded
from app.models.inventory import Product, Inventory
from app.models.staff import Employee, Attendance
from app.models.marketing_audit import Audit
from app.models.agents import ActionWorkflow, AgentRecord
from app.services.realtime import broker
from tests.conftest import TestingSessionLocal


def _create_outlet(client, headers, name, code, region):
    r = client.post("/api/v1/outlets", json={
        "name": name, "code": code, "city": "City", "state": "State", "region": region,
    }, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _register_headers(client, email, role, region=None, outlet_id=None):
    payload = {"full_name": email, "email": email, "password": "StrongPassword123", "role": role}
    if region:
        payload["region"] = region
    if outlet_id is not None:
        payload["outlet_id"] = outlet_id
    r = client.post("/api/v1/auth/register", json=payload)
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}, r.json()["access_token"]


def test_agent_registry_lists_all_7_agents(client, auth_headers):
    resp = client.get("/api/v1/agents", headers=auth_headers)
    assert resp.status_code == 200
    agents = resp.json()
    keys = {a["key"] for a in agents}
    assert keys == set(AGENT_REGISTRY.keys())
    assert len(keys) == 7
    for a in agents:
        assert a["analysis_method"] in ("statistical_analysis", "deterministic_rules", "composite_scoring")
        assert a["status"] == "idle"


def test_admin_toggle_disables_and_blocks_execution(client, auth_headers):
    oid = _create_outlet(client, auth_headers, "Toggle Store", "TG-1", "South")
    rm_headers, _ = _register_headers(client, "rm_tg@test.com", "regional_manager", region="South")

    # Regional manager cannot toggle agents
    assert client.put("/api/v1/agents/inventory/toggle", json={"is_enabled": False}, headers=rm_headers).status_code == 403

    # Admin disables inventory agent
    t = client.put("/api/v1/agents/inventory/toggle", json={"is_enabled": False}, headers=auth_headers)
    assert t.status_code == 200 and t.json()["status"] == "disabled"

    # Running a disabled agent logs a skipped failure instead of running
    run_resp = client.post("/api/v1/agents/inventory/run", json={"outlet_id": oid}, headers=auth_headers)
    assert run_resp.status_code == 200
    assert run_resp.json()["status"] == "failed"
    assert "disabled" in run_resp.json()["error_message"].lower()

    # Re-enable works
    t2 = client.put("/api/v1/agents/inventory/toggle", json={"is_enabled": True}, headers=auth_headers)
    assert t2.status_code == 200 and t2.json()["status"] == "idle"


def test_agent_failure_and_retry_persistence(monkeypatch):
    db = TestingSessionLocal()
    try:
        ensure_agents_seeded(db)
        orig = AGENT_REGISTRY["marketing"].analyze

        def boom(_ctx):
            raise RuntimeError("Simulated provider failure")

        monkeypatch.setattr(AGENT_REGISTRY["marketing"], "analyze", boom)
        ex = run_agent(db, "marketing", trigger_type="manual", max_retries=1)
        assert ex.status == "failed"
        assert ex.attempt == 2
        assert "Simulated provider failure" in ex.error_message

        rec = db.query(AgentRecord).filter(AgentRecord.key == "marketing").first()
        assert rec.status == "failed"
        assert rec.failed_runs == 1

        # Restore and retry succeeds
        monkeypatch.setattr(AGENT_REGISTRY["marketing"], "analyze", orig)
        ex2 = run_agent(db, "marketing", trigger_type="retry")
        assert ex2.status == "succeeded"
    finally:
        db.close()


def test_event_deduplication_and_max_depth_guard():
    db = TestingSessionLocal()
    try:
        first = dispatch_event(db, "sale.recorded", source="test", dedup_key="sale:unique-1", run_orchestrator=False)
        assert first["status"] == "processed"

        second = dispatch_event(db, "sale.recorded", source="test", dedup_key="sale:unique-1", run_orchestrator=False)
        assert second["status"] == "deduplicated"

        deep = dispatch_event(db, "sale.recorded", source="test", depth=99)
        assert deep["status"] == "dropped_max_depth"
    finally:
        db.close()


def test_multi_agent_collaboration_correlation_and_approval_workflows(client, auth_headers):
    oid = _create_outlet(client, auth_headers, "Collab Store", "COL-1", "South")
    om_headers, _ = _register_headers(client, "om_col@test.com", "outlet_manager", outlet_id=oid)

    db = TestingSessionLocal()
    try:
        p = Product(sku="COL-P1", name="Cola", category="Bev", unit_price=50, cost_price=20, reorder_level=10)
        db.add(p)
        db.commit()
        db.refresh(p)
        # Out of stock -> InventoryAgent signals
        db.add(Inventory(outlet_id=oid, product_id=p.id, quantity=0, warehouse_status="out_of_stock"))
        # Low attendance -> WorkforceAgent signals
        emp = Employee(outlet_id=oid, full_name="Worker One", status="active")
        db.add(emp)
        db.commit()
        db.refresh(emp)
        for i in range(4):
            db.add(Attendance(employee_id=emp.id, date=date.today() - timedelta(days=i + 1), status="absent"))
        # Overdue audit -> AuditComplianceAgent signals
        db.add(Audit(outlet_id=oid, scheduled_date=date.today() - timedelta(days=45), status="pending"))
        db.commit()
    finally:
        db.close()

    # Run full multi-agent cycle
    run_all = client.post("/api/v1/agents/run-all", json={"outlet_id": oid}, headers=auth_headers)
    assert run_all.status_code == 200
    assert len(run_all.json()["executions"]) == 7

    # Messages exchanged across agents with shared correlation_id
    msgs = client.get(f"/api/v1/agents/messages?outlet_id={oid}", headers=auth_headers).json()
    assert len(msgs) >= 3
    source_agents = {m["source_agent"] for m in msgs}
    assert "inventory" in source_agents and "audit" in source_agents

    # Orchestrator created a cross-agent correlation
    corrs = client.get(f"/api/v1/agents/correlations?outlet_id={oid}", headers=auth_headers).json()
    assert len(corrs) >= 1
    assert "does not" in corrs[0]["explanation"].lower() or "correlation" in corrs[0]["explanation"].lower() or "correlated" in corrs[0]["explanation"].lower()

    # Approval-gated workflows were created
    wfs = client.get(f"/api/v1/agents/workflows?outlet_id={oid}", headers=auth_headers).json()
    assert len(wfs) >= 1
    po_wfs = [w for w in wfs if w["action_type"] == "outlet_recovery_plan"]
    assert len(po_wfs) >= 1
    wf_id = po_wfs[0]["id"]
    assert po_wfs[0]["requires_approval"] is True
    assert po_wfs[0]["status"] == "pending_approval"

    # Outlet manager cannot approve regional_manager workflow
    denied = client.put(f"/api/v1/agents/workflows/{wf_id}/decision", json={"decision": "approved"}, headers=om_headers)
    assert denied.status_code == 403

    # Admin can approve and resolve
    ok = client.put(
        f"/api/v1/agents/workflows/{wf_id}/decision",
        json={"decision": "approved", "notes": "Approved recovery plan"},
        headers=auth_headers,
    )
    assert ok.status_code == 200
    assert ok.json()["status"] == "approved"
    assert ok.json()["decision_notes"] == "Approved recovery plan"

    # In-app notifications were delivered to admin
    notifs = client.get("/api/v1/notifications", headers=auth_headers).json()
    assert len(notifs) >= 1

    # Integration connectors honestly report SMTP/external status
    ints = client.get("/api/v1/agents/integrations", headers=auth_headers).json()
    assert any(i["key"] == "pos" and i["status"] == "not_connected" for i in ints)


def test_business_mutation_triggers_inventory_agent(client, auth_headers):
    oid = _create_outlet(client, auth_headers, "Hook Store", "HK-1", "East")
    db = TestingSessionLocal()
    try:
        p = Product(sku="HK-P1", name="Tea", category="Bev", unit_price=40, cost_price=15, reorder_level=10)
        db.add(p)
        db.commit()
        db.refresh(p)
        inv = Inventory(outlet_id=oid, product_id=p.id, quantity=20, warehouse_status="in_stock")
        db.add(inv)
        db.commit()
        db.refresh(inv)
        inv_id = inv.id
    finally:
        db.close()

    r = client.put(f"/api/v1/inventory/{inv_id}/stock", json={"quantity": 0}, headers=auth_headers)
    assert r.status_code == 200

    # Inventory agent should have run via the event hook
    execs = client.get("/api/v1/agents/executions?agent_key=inventory", headers=auth_headers).json()
    assert any(e["trigger_type"] == "event" and e["outlet_id"] == oid for e in execs)

    # Stockout should have generated an alert automatically
    alerts = client.get("/api/v1/alerts", headers=auth_headers).json()
    assert any(a["outlet_id"] == oid and a["type"] == "low_stock" for a in alerts)


def test_websocket_auth_and_scoped_two_client_delivery(client, auth_headers, monkeypatch):
    import app.routers.agents as agents_router
    monkeypatch.setattr(agents_router, "SessionLocal", TestingSessionLocal)

    north_id = _create_outlet(client, auth_headers, "WS North", "WS-N", "North")
    south_id = _create_outlet(client, auth_headers, "WS South", "WS-S", "South")
    admin_tok = auth_headers["Authorization"].split(" ")[1]
    _, rm_south_tok = _register_headers(client, "ws_rm_south@test.com", "regional_manager", region="South")

    # Missing token rejected
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/v1/ws/live"):
            pass

    # Invalid token rejected
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/v1/ws/live?token=bad-token"):
            pass

    # Two simultaneous connected clients with different scopes
    with client.websocket_connect(f"/api/v1/ws/live?token={admin_tok}") as ws_admin:
        c1 = ws_admin.receive_json()
        assert c1["event_type"] == "system.connected"

        with client.websocket_connect(f"/api/v1/ws/live?token={rm_south_tok}") as ws_south:
            c2 = ws_south.receive_json()
            assert c2["event_type"] == "system.connected"
            assert c2["payload"]["active_connections"] >= 2

            # Ping/pong works
            ws_south.send_text("ping")
            assert ws_south.receive_json()["event_type"] == "system.pong"

            # Publish a NORTH event, then a SOUTH event
            broker.publish("sale.recorded", {"amount": 100}, outlet_id=north_id, source="test")
            broker.publish("sale.recorded", {"amount": 250}, outlet_id=south_id, source="test")

            # Admin receives BOTH (north first, then south)
            admin_msg1 = ws_admin.receive_json()
            admin_msg2 = ws_admin.receive_json()
            assert admin_msg1["outlet_id"] == north_id
            assert admin_msg2["outlet_id"] == south_id

            # South RM MUST receive ONLY south (not north!)
            south_msg = ws_south.receive_json()
            assert south_msg["outlet_id"] == south_id
            assert south_msg["payload"]["amount"] == 250


def test_agent_timeout_enforcement(monkeypatch):
    import time
    db = TestingSessionLocal()
    try:
        ensure_agents_seeded(db)
        orig = AGENT_REGISTRY["marketing"].analyze

        def slow(_ctx):
            time.sleep(0.5)
            raise AssertionError("should have timed out")

        monkeypatch.setattr(AGENT_REGISTRY["marketing"], "analyze", slow)
        ex = run_agent(db, "marketing", trigger_type="manual", max_retries=0, timeout_seconds=0.1)
        assert ex.status == "failed"
        assert "timeout" in ex.error_message.lower()
        monkeypatch.setattr(AGENT_REGISTRY["marketing"], "analyze", orig)
    finally:
        db.close()


def test_event_validation_and_new_event_routes(client, auth_headers):
    oid = _create_outlet(client, auth_headers, "Route Store", "RT-1", "North")
    rm_headers, _ = _register_headers(client, "rm_cfg@test.com", "regional_manager", region="North")

    # Unsupported event type rejected
    bad = client.post("/api/v1/agents/events/dispatch", json={
        "event_type": "made.up.event", "outlet_id": oid, "severity": "low", "payload": {},
    }, headers=auth_headers)
    assert bad.status_code == 400

    # Valid audit.deadline_missed routes to AuditComplianceAgent
    good = client.post("/api/v1/agents/events/dispatch", json={
        "event_type": "audit.deadline_missed", "outlet_id": oid, "severity": "high", "payload": {"audit_id": 1},
    }, headers=auth_headers)
    assert good.status_code == 200
    assert "audit" in good.json()["triggered_agents"]

    # Persisted events endpoint lists it
    events = client.get("/api/v1/agents/events?event_type=audit.deadline_missed", headers=auth_headers)
    assert events.status_code == 200
    assert len(events.json()) >= 1

    # Config update is admin-only
    assert client.put("/api/v1/agents/audit/config", json={"timeout_seconds": 60}, headers=rm_headers).status_code == 403
    cfg = client.put("/api/v1/agents/audit/config", json={"timeout_seconds": 45, "max_retries": 3}, headers=auth_headers)
    assert cfg.status_code == 200
    assert cfg.json()["timeout_seconds"] == 45
    assert cfg.json()["max_retries"] == 3
    assert "overdue_audit_detection" in cfg.json()["capabilities"]
    assert cfg.json()["health"] in ("healthy", "not_run", "degraded", "unhealthy")
