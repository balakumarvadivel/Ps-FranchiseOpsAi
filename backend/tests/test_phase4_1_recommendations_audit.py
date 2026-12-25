from datetime import date, timedelta

from app.models.agents import AgentExecution
from app.models.ai import Recommendation
from app.models.governance import DecisionAuditLog, RecommendationSource
from app.models.inventory import Inventory, Product
from app.services.ai.recommender import (
    recommend_audit,
    recommend_campaign,
    recommend_for_inventory,
    recommend_for_outlet,
    recommend_stock_transfer,
)
from app.services.audit_trail import record_audit_event
from tests.conftest import TestingSessionLocal


def _create_outlet(client, headers, name, code, region):
    r = client.post("/api/v1/outlets", json={
        "name": name, "code": code, "city": "City", "state": "State", "region": region,
    }, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_recommender_never_fabricates_confidence():
    recs = []
    recs.extend(recommend_for_outlet("O1", 1, health_score=30, growth_percent=-15))
    recs.append(recommend_for_inventory("O1", 1, "Tea", quantity=0, reorder_level=10, avg_daily_sales=2))
    recs.append(recommend_stock_transfer("O1", "O2", "Tea", surplus_qty=20, shortage_qty=10))
    recs.append(recommend_audit("O1", 1, days_overdue=40))
    recs.append(recommend_campaign("social", "South", expected_roi=45.0))

    for rec in recs:
        assert rec.confidence is None, f"Unexpected hardcoded confidence on {rec.title}: {rec.confidence}"
        assert rec.analysis_method in ("deterministic_rules", "composite_scoring", "statistical_analysis")
        assert rec.risk_class == "approval_required"
        assert rec.evidence


def test_agent_recommendation_traceability_and_audit_chain(client, auth_headers):
    oid = _create_outlet(client, auth_headers, "Trace Store", "TR-1", "East")
    db = TestingSessionLocal()
    try:
        p = Product(sku="TR-SKU", name="Coffee", category="Bev", unit_price=100, cost_price=40, reorder_level=10)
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

    resp = client.put(f"/api/v1/inventory/{inv_id}/stock", json={"quantity": 0}, headers=auth_headers)
    assert resp.status_code == 200

    recs = client.get(f"/api/v1/recommendations?outlet_id={oid}&source_agent=inventory", headers=auth_headers).json()
    assert len(recs) >= 1
    rec = recs[0]
    assert rec["source_agent"] == "inventory"
    assert rec["source_execution_id"] is not None
    assert rec["correlation_id"] is not None
    assert rec["analysis_method"] == "statistical_analysis"
    assert rec["recommended_action_type"] == "purchase_order"
    assert rec["risk_class"] == "approval_required"
    assert rec["confidence"] is None
    assert rec["evidence_json"] is not None
    assert "[method:" not in (rec["description"] or "")

    # Verify FK points to a real persisted AgentExecution
    db = TestingSessionLocal()
    try:
        ex = db.query(AgentExecution).filter(AgentExecution.id == rec["source_execution_id"]).first()
        assert ex is not None and ex.agent_key == "inventory"
    finally:
        db.close()

    # Detail endpoint includes sources and append-only audit history
    detail = client.get(f"/api/v1/recommendations/{rec['id']}", headers=auth_headers)
    assert detail.status_code == 200
    body = detail.json()
    assert len(body["sources"]) == 1
    assert body["sources"][0]["agent_key"] == "inventory"
    assert body["sources"][0]["execution_id"] == rec["source_execution_id"]
    assert any(a["event_name"] == "recommendation.created" for a in body["audit_history"])


def test_refresh_supersedes_instead_of_deleting(client, auth_headers):
    oid = _create_outlet(client, auth_headers, "Refresh Store", "RF-1", "South")
    db = TestingSessionLocal()
    try:
        p = Product(sku="RF-SKU", name="Milk", category="Dairy", unit_price=50, cost_price=25, reorder_level=10)
        db.add(p)
        db.commit()
        db.refresh(p)
        db.add(Inventory(outlet_id=oid, product_id=p.id, quantity=2, warehouse_status="low_stock"))
        db.commit()
    finally:
        db.close()

    r1 = client.post("/api/v1/recommendations/refresh", headers=auth_headers)
    assert r1.status_code == 200 and r1.json()["created"] >= 1

    first_open = client.get(f"/api/v1/recommendations?outlet_id={oid}&status_filter=open", headers=auth_headers).json()
    assert len(first_open) >= 1
    old_id = first_open[0]["id"]
    old_title = first_open[0]["title"]

    r2 = client.post("/api/v1/recommendations/refresh", headers=auth_headers)
    assert r2.status_code == 200 and r2.json()["superseded"] >= 1

    # Old recommendation STILL exists with status='superseded' and superseded_by_id set
    old_detail = client.get(f"/api/v1/recommendations/{old_id}", headers=auth_headers)
    assert old_detail.status_code == 200
    old_body = old_detail.json()
    assert old_body["status"] == "superseded"
    assert old_body["superseded_by_id"] is not None
    assert any(a["event_name"] == "recommendation.superseded" for a in old_body["audit_history"])
    assert old_body["title"] == old_title


def test_recommendation_status_change_audited_and_audit_trail_readonly_scoped(client, auth_headers):
    north_id = _create_outlet(client, auth_headers, "Audit North", "AN-1", "North")
    south_id = _create_outlet(client, auth_headers, "Audit South", "AS-1", "South")

    rm_reg = client.post("/api/v1/auth/register", json={
        "full_name": "South RM", "email": "rm_audit_p41@test.com",
        "password": "Password123!", "role": "regional_manager", "region": "South",
    })
    assert rm_reg.status_code == 201
    rm_headers = {"Authorization": f"Bearer {rm_reg.json()['access_token']}"}

    db = TestingSessionLocal()
    try:
        r_north = Recommendation(outlet_id=north_id, title="North Rec", priority="high", status="open")
        r_south = Recommendation(outlet_id=south_id, title="South Rec", priority="high", status="open")
        db.add_all([r_north, r_south])
        db.commit()
        db.refresh(r_north)
        db.refresh(r_south)
        nid, sid = r_north.id, r_south.id
        # Record a sensitive metadata key to prove sanitization
        record_audit_event(
            db, entity_type="recommendation", entity_id=nid, event_name="recommendation.created",
            actor_type="system", actor_label="test", outlet_id=north_id,
            metadata={"api_key": "should-be-stripped", "ok": True},
        )
        db.commit()
    finally:
        db.close()

    # Cross-outlet detail blocked
    assert client.get(f"/api/v1/recommendations/{nid}", headers=rm_headers).status_code == 403

    # Update South recommendation status -> audited
    upd = client.put(
        f"/api/v1/recommendations/{sid}/status",
        json={"status": "accepted", "reason": "Reviewed by RM"},
        headers=rm_headers,
    )
    assert upd.status_code == 200 and upd.json()["status"] == "accepted"

    # RM only sees South audit entries, never North
    rm_trail = client.get("/api/v1/audit-trail", headers=rm_headers)
    assert rm_trail.status_code == 200
    assert all(e["outlet_id"] in (south_id, None) for e in rm_trail.json())
    assert any(e["to_state"] == "accepted" and e["reason"] == "Reviewed by RM" for e in rm_trail.json())
    assert client.get(f"/api/v1/audit-trail?outlet_id={north_id}", headers=rm_headers).status_code == 403

    # Admin sees North metadata sanitized
    admin_north = client.get(f"/api/v1/audit-trail?outlet_id={north_id}", headers=auth_headers).json()
    assert admin_north[0]["metadata"] == {"ok": True}

    # Audit trail is strictly read-only
    assert client.put("/api/v1/audit-trail", json={}, headers=auth_headers).status_code == 405
    assert client.delete("/api/v1/audit-trail/1", headers=auth_headers).status_code in (404, 405)
