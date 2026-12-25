"""
Phase 4.4 Safe Action Execution Engine Verification Suite
----------------------------------------------------------
Tests all allowlisted internal actions, strict Pydantic schemas, independent
14-point approval & payload-hash verification, RBAC & outlet scoping,
idempotency & concurrency claims, timeout rollback isolation, startup crash
recovery, drift-checked compensation, workflow integration, audit logs, and
commit-before-broadcast real-time events.
"""
import threading
import time
from datetime import date, datetime, time as dt_time, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401
from app.database import Base
from app.models.actions import (
    ActionExecution, ActionExecutionLog, ActionRecord, PurchaseOrderDraft,
)
from app.models.ai import Notification, Recommendation
from app.models.approvals import ApprovalRequest
from app.models.governance import DecisionAuditLog
from app.models.inventory import Inventory, Product, Supplier
from app.models.staff import Employee, Shift
from app.models.user import Outlet, Region, Role, User
from app.models.workflows import WorkflowInstance
from app.services import action_engine as ae
from app.services import action_registry as ar
from app.services.approval_engine import ensure_default_policies
import tests.conftest as cf


@pytest.fixture()
def db():
    session = cf.TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


def _create_outlet(client, headers, name, code, region):
    r = client.post("/api/v1/outlets", json={
        "name": name, "code": code, "city": "City", "state": "State", "region": region,
    }, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _register(client, email, role, region=None, outlet_id=None, name=None):
    payload = {
        "full_name": name or f"User {email}",
        "email": email,
        "password": "Password123!",
        "role": role,
    }
    if region:
        payload["region"] = region
    if outlet_id:
        payload["outlet_id"] = outlet_id
    r = client.post("/api/v1/auth/register", json=payload)
    assert r.status_code == 201, r.text
    tok = r.json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}, tok, r.json()["user"]["id"]


def _seed_domain_fixtures(db, outlet_id, suffix="1"):
    sup = Supplier(name=f"Acme Supply {suffix}", contact_person="Alice", email=f"sup{suffix}@test.com")
    db.add(sup)
    db.flush()

    prod = Product(
        sku=f"SKU-P44-{suffix}", name=f"Coffee Beans {suffix}", category="Beverage",
        unit_price=Decimal("500.00"), cost_price=Decimal("300.00"), reorder_level=10,
        supplier_id=sup.id,
    )
    db.add(prod)
    db.flush()

    inv = Inventory(outlet_id=outlet_id, product_id=prod.id, quantity=5, warehouse_status="low_stock")
    db.add(inv)

    emp = Employee(outlet_id=outlet_id, full_name=f"Ravi Staff {suffix}", designation="Barista", status="active")
    db.add(emp)

    rec = Recommendation(
        outlet_id=outlet_id, title=f"Restock Beans {suffix}",
        description="Low stock observed", priority="high", category="inventory", status="open",
        risk_class="approval_required",
    )
    db.add(rec)
    db.commit()
    db.refresh(sup)
    db.refresh(prod)
    db.refresh(inv)
    db.refresh(emp)
    db.refresh(rec)
    return sup, prod, inv, emp, rec


# ---------------------------------------------------------------------------
# 1. Registry, Schema Strictness & Server-Enforced Risk Class
# ---------------------------------------------------------------------------

def test_registry_validation_and_unknown_fields_blocked(client, auth_headers, db):
    oid = _create_outlet(client, auth_headers, "Reg Outlet", "REG-44", "South")
    _, _, inv, _, _ = _seed_domain_fixtures(db, oid, "reg")

    # Registry metadata lists all 6 grounded actions (Phase 4.7 added email_notification)
    meta = client.get("/api/v1/actions/registry", headers=auth_headers)
    assert meta.status_code == 200
    types = {m["action_type"] for m in meta.json()}
    assert types == {
        "inventory_status_update",
        "staff_shift_assignment",
        "recommendation_status_update",
        "internal_notification",
        "email_notification",
        "purchase_order_draft",
    }

    # Unregistered action rejected (400)
    r_bad = client.post("/api/v1/actions", json={
        "action_type": "shell_exec", "title": "Nope", "outlet_id": oid,
        "payload": {"cmd": "ls"},
    }, headers=auth_headers)
    assert r_bad.status_code == 400

    # Unknown field inside payload rejected (extra="forbid" -> 400)
    r_extra = client.post("/api/v1/actions", json={
        "action_type": "inventory_status_update", "title": "Extra field", "outlet_id": oid,
        "payload": {"inventory_id": inv.id, "warehouse_status": "in_stock", "approved": True},
    }, headers=auth_headers)
    assert r_extra.status_code == 400

    # Caller-supplied `approved` or `risk_class` on outer body rejected (422)
    r_outer = client.post("/api/v1/actions", json={
        "action_type": "inventory_status_update", "title": "Forge risk", "outlet_id": oid,
        "risk_class": "low", "approved": True,
        "payload": {"inventory_id": inv.id, "warehouse_status": "in_stock"},
    }, headers=auth_headers)
    assert r_outer.status_code == 422

    # Server assigns risk_class & requires_approval from registry
    r_ok = client.post("/api/v1/actions", json={
        "action_type": "inventory_status_update", "title": "Restock marker", "outlet_id": oid,
        "payload": {"inventory_id": inv.id, "warehouse_status": "in_stock"},
    }, headers=auth_headers)
    assert r_ok.status_code == 201, r_ok.text
    assert r_ok.json()["risk_class"] == "medium"
    assert r_ok.json()["requires_approval"] is True
    assert r_ok.json()["status"] == "draft"


# ---------------------------------------------------------------------------
# 2. Approval Enforcement, Tamper Detection, RBAC & Cross-Outlet Isolation
# ---------------------------------------------------------------------------

def test_approval_boundary_tamper_rbac_and_outlet_isolation(client, auth_headers, db):
    oid_s = _create_outlet(client, auth_headers, "South Act", "SA-44", "South")
    oid_n = _create_outlet(client, auth_headers, "North Act", "NA-44", "North")
    sup, prod, inv, _, _ = _seed_domain_fixtures(db, oid_s, "sec")

    rm_s_headers, _, _ = _register(client, "rm_s44@test.com", "regional_manager", region="South")
    om_s_headers, _, _ = _register(client, "om_s44@test.com", "outlet_manager", outlet_id=oid_s)
    om_n_headers, _, _ = _register(client, "om_n44@test.com", "outlet_manager", outlet_id=oid_n)

    # OM creates inventory_status_update & submits -> pending_approval
    cr = client.post("/api/v1/actions", json={
        "action_type": "inventory_status_update",
        "title": "Mark In Stock",
        "outlet_id": oid_s,
        "payload": {"inventory_id": inv.id, "warehouse_status": "in_stock"},
        "auto_submit": True,
    }, headers=om_s_headers)
    assert cr.status_code == 201, cr.text
    aid = cr.json()["id"]
    apr_id = cr.json()["approval_request_id"]
    assert cr.json()["status"] == "pending_approval"
    assert apr_id is not None

    # Cannot execute while pending_approval (409)
    assert client.post(f"/api/v1/actions/{aid}/execute", headers=auth_headers).status_code == 409

    # Cross-outlet OM cannot view, execute, or cancel (403)
    assert client.get(f"/api/v1/actions/{aid}", headers=om_n_headers).status_code == 403
    assert client.post(f"/api/v1/actions/{aid}/execute", headers=om_n_headers).status_code == 403
    assert client.post(f"/api/v1/actions/{aid}/cancel", headers=om_n_headers).status_code == 403

    # Self-approval blocked for OM requester (403)
    assert client.post(f"/api/v1/approvals/{apr_id}/approve", json={}, headers=om_s_headers).status_code == 403

    # Cannot execute an action requiring approval with missing approval_request_id
    bypass_payload, _ = ar.validate_action_payload(
        "inventory_status_update", {"inventory_id": inv.id, "warehouse_status": "out_of_stock"},
    )
    no_apr = ActionRecord(
        outlet_id=oid_s, action_type="inventory_status_update", title="Bypass attempt",
        requester_id=None, correlation_id="bypass-1", status="ready", risk_class="medium",
        requires_approval=True,
        payload_json=bypass_payload,
        payload_hash=ar.compute_payload_hash("inventory_status_update", oid_s, bypass_payload),
    )
    db.add(no_apr)
    db.commit()
    assert client.post(f"/api/v1/actions/{no_apr.id}/execute", headers=auth_headers).status_code == 403

    # RM approves inventory_status_update -> action becomes `approved`
    ap = client.post(f"/api/v1/approvals/{apr_id}/approve", json={"comments": "OK"}, headers=rm_s_headers)
    assert ap.status_code == 200, ap.text
    assert client.get(f"/api/v1/actions/{aid}", headers=rm_s_headers).json()["status"] == "approved"

    # Tamper payload directly in DB -> execute MUST reject with 409 (payload_hash mismatch)
    row = db.query(ActionRecord).filter(ActionRecord.id == aid).first()
    row.payload_json = {"inventory_id": inv.id, "warehouse_status": "out_of_stock"}
    db.commit()
    r_tamper = client.post(f"/api/v1/actions/{aid}/execute", headers=rm_s_headers)
    assert r_tamper.status_code == 409, r_tamper.text

    # Purchase order draft role restriction: OM cannot execute even if approved
    po_cr = client.post("/api/v1/actions", json={
        "action_type": "purchase_order_draft", "title": "Small PO Draft", "outlet_id": oid_s,
        "payload": {
            "supplier_id": sup.id,
            "items": [{"product_id": prod.id, "quantity": 10, "unit_cost": "1000.00"}],
        },
        "auto_submit": True,
    }, headers=auth_headers)
    assert po_cr.status_code == 201, po_cr.text
    po_aid = po_cr.json()["id"]
    po_apr = po_cr.json()["approval_request_id"]
    assert client.post(f"/api/v1/approvals/{po_apr}/approve", json={}, headers=rm_s_headers).status_code == 200
    assert client.post(f"/api/v1/actions/{po_aid}/execute", headers=om_s_headers).status_code == 403

    # Expired approval blocks execution
    exp_apr = db.query(ApprovalRequest).filter(ApprovalRequest.id == po_apr).first()
    exp_apr.expires_at = datetime.now(timezone.utc) - timedelta(hours=1)
    db.commit()
    assert client.post(f"/api/v1/actions/{po_aid}/execute", headers=rm_s_headers).status_code == 403


# ---------------------------------------------------------------------------
# 3. All 5 Domain Actions: Execute, Verify, Compensate & Drift Check
# ---------------------------------------------------------------------------

def test_inventory_status_update_execute_compensate_and_drift(client, auth_headers, db):
    oid = _create_outlet(client, auth_headers, "Inv Act", "INV-44", "South")
    _, _, inv, _, _ = _seed_domain_fixtures(db, oid, "inv")
    rm_headers, _, _ = _register(client, "rm_inv44@test.com", "regional_manager", region="South")
    om_headers, _, _ = _register(client, "om_inv44@test.com", "outlet_manager", outlet_id=oid)

    # Create -> submit -> approve -> execute
    r = client.post("/api/v1/actions", json={
        "action_type": "inventory_status_update", "title": "Update Beans Status", "outlet_id": oid,
        "payload": {"inventory_id": inv.id, "warehouse_status": "in_stock", "reason": "Received"},
        "auto_submit": True,
    }, headers=om_headers)
    assert r.status_code == 201
    aid, apr_id = r.json()["id"], r.json()["approval_request_id"]
    assert client.post(f"/api/v1/approvals/{apr_id}/approve", json={}, headers=rm_headers).status_code == 200

    ex = client.post(f"/api/v1/actions/{aid}/execute", headers=rm_headers)
    assert ex.status_code == 200, ex.text
    assert ex.json()["status"] == "completed"
    assert ex.json()["executions"][0]["verification_result"]["verified"] is True

    db.expire_all()
    assert db.query(Inventory).filter(Inventory.id == inv.id).first().warehouse_status == "in_stock"

    # Re-execution of completed action rejected (409)
    assert client.post(f"/api/v1/actions/{aid}/execute", headers=rm_headers).status_code == 409

    # Compensate restores original status
    comp = client.post(f"/api/v1/actions/{aid}/compensate", json={"reason": "Wrong batch"}, headers=rm_headers)
    assert comp.status_code == 200, comp.text
    assert comp.json()["status"] == "compensated"
    db.expire_all()
    assert db.query(Inventory).filter(Inventory.id == inv.id).first().warehouse_status == "low_stock"

    # Drift test: execute a second action, mutate DB externally, compensate -> manual_intervention_required
    r2 = client.post("/api/v1/actions", json={
        "action_type": "inventory_status_update", "title": "Drift test", "outlet_id": oid,
        "payload": {"inventory_id": inv.id, "warehouse_status": "overstock"},
        "auto_submit": True,
    }, headers=om_headers)
    a2, ap2 = r2.json()["id"], r2.json()["approval_request_id"]
    assert client.post(f"/api/v1/approvals/{ap2}/approve", json={}, headers=rm_headers).status_code == 200
    assert client.post(f"/api/v1/actions/{a2}/execute", headers=rm_headers).json()["status"] == "completed"

    db.expire_all()
    inv_row = db.query(Inventory).filter(Inventory.id == inv.id).first()
    inv_row.warehouse_status = "out_of_stock"
    db.commit()

    c2 = client.post(f"/api/v1/actions/{a2}/compensate", json={"reason": "Revert"}, headers=rm_headers)
    assert c2.status_code == 200
    assert c2.json()["status"] == "failed"
    assert c2.json()["manual_intervention_required"] is True
    db.expire_all()
    # External value preserved (NOT blindly overwritten!)
    assert db.query(Inventory).filter(Inventory.id == inv.id).first().warehouse_status == "out_of_stock"


def test_staff_shift_assignment_overlap_and_compensation(client, auth_headers, db):
    oid = _create_outlet(client, auth_headers, "Shift Act", "SHF-44", "South")
    _, _, _, emp, _ = _seed_domain_fixtures(db, oid, "shf")
    rm_headers, _, _ = _register(client, "rm_shf44@test.com", "regional_manager", region="South")
    om_headers, _, _ = _register(client, "om_shf44@test.com", "outlet_manager", outlet_id=oid)

    shift_day = (date.today() + timedelta(days=2)).isoformat()
    r = client.post("/api/v1/actions", json={
        "action_type": "staff_shift_assignment", "title": "Morning Shift", "outlet_id": oid,
        "payload": {
            "employee_id": emp.id, "shift_date": shift_day,
            "start_time": "09:00", "end_time": "17:00",
        },
        "auto_submit": True,
    }, headers=om_headers)
    assert r.status_code == 201
    aid, apr_id = r.json()["id"], r.json()["approval_request_id"]
    assert client.post(f"/api/v1/approvals/{apr_id}/approve", json={}, headers=rm_headers).status_code == 200
    ex = client.post(f"/api/v1/actions/{aid}/execute", headers=rm_headers)
    assert ex.status_code == 200 and ex.json()["status"] == "completed"
    shift_id = ex.json()["executions"][0]["result"]["shift_id"]

    # Overlapping shift rejected cleanly during execution (permanent validation error)
    r_ov = client.post("/api/v1/actions", json={
        "action_type": "staff_shift_assignment", "title": "Overlap Shift", "outlet_id": oid,
        "payload": {
            "employee_id": emp.id, "shift_date": shift_day,
            "start_time": "12:00", "end_time": "18:00",
        },
        "auto_submit": True,
    }, headers=om_headers)
    a_ov, ap_ov = r_ov.json()["id"], r_ov.json()["approval_request_id"]
    assert client.post(f"/api/v1/approvals/{ap_ov}/approve", json={}, headers=rm_headers).status_code == 200
    ex_ov = client.post(f"/api/v1/actions/{a_ov}/execute", headers=rm_headers)
    assert ex_ov.status_code == 200
    assert ex_ov.json()["status"] == "failed"
    assert ex_ov.json()["executions"][0]["error_code"] == "validation_error"

    # Compensate cancels assigned shift
    comp = client.post(f"/api/v1/actions/{aid}/compensate", json={"reason": "Swap"}, headers=rm_headers)
    assert comp.status_code == 200 and comp.json()["status"] == "compensated"
    db.expire_all()
    assert db.query(Shift).filter(Shift.id == shift_id).first().status == "cancelled"


def test_low_risk_actions_recommendation_and_notification(client, auth_headers, db):
    oid = _create_outlet(client, auth_headers, "Low Risk", "LOW-44", "South")
    _, _, _, _, rec = _seed_domain_fixtures(db, oid, "low")
    om_headers, _, _ = _register(client, "om_low44@test.com", "outlet_manager", outlet_id=oid)

    # Recommendation status update is low-risk -> auto-ready on submit
    r_rec = client.post("/api/v1/actions", json={
        "action_type": "recommendation_status_update", "title": "Accept Rec",
        "outlet_id": oid, "source_recommendation_id": rec.id,
        "payload": {"recommendation_id": rec.id, "status": "in_progress"},
        "auto_submit": True,
    }, headers=om_headers)
    assert r_rec.status_code == 201 and r_rec.json()["status"] == "ready"
    assert r_rec.json()["requires_approval"] is False

    ex_rec = client.post(f"/api/v1/actions/{r_rec.json()['id']}/execute", headers=om_headers)
    assert ex_rec.status_code == 200 and ex_rec.json()["status"] == "completed"
    db.expire_all()
    assert db.query(Recommendation).filter(Recommendation.id == rec.id).first().status == "in_progress"

    # Compensate restores recommendation to `open`
    comp_rec = client.post(f"/api/v1/actions/{r_rec.json()['id']}/compensate", json={}, headers=auth_headers)
    assert comp_rec.status_code == 200 and comp_rec.json()["status"] == "compensated"
    db.expire_all()
    assert db.query(Recommendation).filter(Recommendation.id == rec.id).first().status == "open"

    # Internal notification (in_app_only, non-reversible)
    r_notif = client.post("/api/v1/actions", json={
        "action_type": "internal_notification", "title": "Internal Ping", "outlet_id": oid,
        "payload": {"title": "Shift Check", "message": "Confirm opening roster.", "severity": "low"},
        "auto_submit": True,
    }, headers=om_headers)
    assert r_notif.status_code == 201 and r_notif.json()["status"] == "ready"
    ex_n = client.post(f"/api/v1/actions/{r_notif.json()['id']}/execute", headers=om_headers)
    assert ex_n.status_code == 200 and ex_n.json()["status"] == "completed"
    assert ex_n.json()["executions"][0]["result"]["delivery_channel"] == "in_app_only"
    assert ex_n.json()["executions"][0]["result"]["notifications_created"] >= 1

    # Non-reversible compensation rejected cleanly (400)
    assert client.post(
        f"/api/v1/actions/{r_notif.json()['id']}/compensate", json={}, headers=auth_headers,
    ).status_code == 400


def test_purchase_order_draft_thresholds_and_compensation(client, auth_headers, db):
    oid = _create_outlet(client, auth_headers, "PO Act", "PO-44", "South")
    sup, prod, _, _, _ = _seed_domain_fixtures(db, oid, "po")
    rm_headers, _, _ = _register(client, "rm_po44@test.com", "regional_manager", region="South")
    om_headers, _, _ = _register(client, "om_po44@test.com", "outlet_manager", outlet_id=oid)

    # PO <= INR 50,000 -> 1-level RM approval
    r_small = client.post("/api/v1/actions", json={
        "action_type": "purchase_order_draft", "title": "Beans Restock 30k", "outlet_id": oid,
        "payload": {
            "supplier_id": sup.id,
            "items": [{"product_id": prod.id, "quantity": 100, "unit_cost": "300.00"}],
            "notes": "Standard restock",
        },
        "auto_submit": True,
    }, headers=om_headers)
    assert r_small.status_code == 201, r_small.text
    assert r_small.json()["estimated_cost"] == 30000.0
    a_small, ap_small = r_small.json()["id"], r_small.json()["approval_request_id"]
    assert client.post(f"/api/v1/approvals/{ap_small}/approve", json={}, headers=rm_headers).status_code == 200
    ex_small = client.post(f"/api/v1/actions/{a_small}/execute", headers=rm_headers)
    assert ex_small.status_code == 200 and ex_small.json()["status"] == "completed"
    res = ex_small.json()["executions"][0]["result"]
    assert res["external_submission_status"] == "not_connected"
    assert res["total_cost"] == 30000.0

    # PO > INR 50,000 -> 2-level RM -> Admin approval
    r_big = client.post("/api/v1/actions", json={
        "action_type": "purchase_order_draft", "title": "Beans Bulk 75k", "outlet_id": oid,
        "payload": {
            "supplier_id": sup.id,
            "items": [{"product_id": prod.id, "quantity": 250, "unit_cost": "300.00"}],
        },
        "auto_submit": True,
    }, headers=om_headers)
    assert r_big.status_code == 201
    a_big, ap_big = r_big.json()["id"], r_big.json()["approval_request_id"]
    # After L1 RM approval -> action MUST remain pending_approval!
    assert client.post(f"/api/v1/approvals/{ap_big}/approve", json={}, headers=rm_headers).status_code == 200
    assert client.get(f"/api/v1/actions/{a_big}", headers=rm_headers).json()["status"] == "pending_approval"
    assert client.post(f"/api/v1/actions/{a_big}/execute", headers=rm_headers).status_code == 409

    # Admin L2 approval -> action becomes `approved`
    assert client.post(f"/api/v1/approvals/{ap_big}/approve", json={}, headers=auth_headers).status_code == 200
    assert client.get(f"/api/v1/actions/{a_big}", headers=auth_headers).json()["status"] == "approved"
    ex_big = client.post(f"/api/v1/actions/{a_big}/execute", headers=auth_headers)
    assert ex_big.status_code == 200 and ex_big.json()["status"] == "completed"
    po_id = ex_big.json()["executions"][0]["result"]["purchase_order_draft_id"]

    # List PO drafts endpoint shows both drafts with not_connected status
    drafts = client.get("/api/v1/actions/purchase-order-drafts", headers=rm_headers)
    assert drafts.status_code == 200 and len(drafts.json()) == 2
    assert all(d["external_submission_status"] == "not_connected" for d in drafts.json())

    # Compensate cancels the big PO draft
    assert client.post(f"/api/v1/actions/{a_big}/compensate", json={"reason": "Budget hold"}, headers=auth_headers).json()["status"] == "compensated"
    db.expire_all()
    assert db.query(PurchaseOrderDraft).filter(PurchaseOrderDraft.id == po_id).first().status == "cancelled"


# ---------------------------------------------------------------------------
# 4. Idempotency & Two-Thread Concurrent Claim Protection
# ---------------------------------------------------------------------------

def test_idempotency_key_and_concurrent_execution_claim(client, auth_headers, tmp_path):
    # Use a real file-backed DB when running on SQLite in-memory StaticPool so worker threads don't share connections
    is_pg = cf.engine.dialect.name == "postgresql"
    if is_pg:
        sess_factory = cf.TestingSessionLocal
    else:
        db_file = tmp_path / "p44_concurrent.db"
        file_eng = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(bind=file_eng)
        sess_factory = sessionmaker(bind=file_eng, autocommit=False, autoflush=False)

    setup_db = sess_factory()
    try:
        role = setup_db.query(Role).filter(Role.name == "admin").first()
        if not role:
            role = Role(name="admin")
            setup_db.add(role)
            setup_db.flush()
        reg = setup_db.query(Region).filter(Region.name == "West").first()
        if not reg:
            reg = Region(name="West")
            setup_db.add(reg)
            setup_db.flush()
        outlet = Outlet(name="Conc Store", code=f"CONC-{int(time.time()*1000)%99999}", city="City", state="ST", region="West")
        setup_db.add(outlet)
        setup_db.flush()
        user = setup_db.query(User).filter(User.email == "conc_admin44@test.com").first()
        if not user:
            user = User(full_name="Conc Admin", email="conc_admin44@test.com", hashed_password="x", role_id=role.id)
            setup_db.add(user)
            setup_db.flush()
        ensure_default_policies(setup_db)
        rec = Recommendation(outlet_id=outlet.id, title="Conc Rec", priority="low", status="open", risk_class="low_risk_auto_eligible")
        setup_db.add(rec)
        setup_db.commit()

        a1, created1 = ae.create_action_record(
            setup_db, action_type="recommendation_status_update", title="Conc Rec Update",
            payload={"recommendation_id": rec.id, "status": "resolved"},
            requester_id=user.id, outlet_id=outlet.id, idempotency_key=f"conc-{rec.id}",
            auto_submit=True,
        )
        a2, created2 = ae.create_action_record(
            setup_db, action_type="recommendation_status_update", title="Conc Rec Update",
            payload={"recommendation_id": rec.id, "status": "resolved"},
            requester_id=user.id, outlet_id=outlet.id, idempotency_key=f"conc-{rec.id}",
            auto_submit=True,
        )
        assert created1 is True and created2 is False and a1.id == a2.id
        target_id = a1.id
    finally:
        setup_db.close()

    # Race two threads calling execute_action simultaneously
    barrier = threading.Barrier(2)
    results = []
    lock = threading.Lock()

    def _race():
        s = sess_factory()
        try:
            u = s.query(User).filter(User.email == "conc_admin44@test.com").first()
            barrier.wait(timeout=5)
            try:
                done = ae.execute_action(s, target_id, user=u)
                with lock:
                    results.append(("ok", done.status))
            except ae.ActionConflictError:
                with lock:
                    results.append(("conflict", None))
        finally:
            s.close()

    t1 = threading.Thread(target=_race)
    t2 = threading.Thread(target=_race)
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)

    assert sorted(r[0] for r in results) == ["conflict", "ok"], f"Unexpected race outcome: {results}"
    assert any(r == ("ok", "completed") for r in results)

    check_db = sess_factory()
    try:
        exec_count = check_db.query(ActionExecution).filter(ActionExecution.action_id == target_id).count()
        assert exec_count == 1
    finally:
        check_db.close()


# ---------------------------------------------------------------------------
# 5. Timeout Isolation & Startup Crash Recovery
# ---------------------------------------------------------------------------

def test_timeout_isolation_and_startup_recovery(db, tmp_path):
    is_pg = cf.engine.dialect.name == "postgresql"
    if is_pg:
        sess_factory = cf.TestingSessionLocal
    else:
        db_file = tmp_path / "p44_timeout.db"
        file_eng = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(bind=file_eng)
        sess_factory = sessionmaker(bind=file_eng, autocommit=False, autoflush=False)

    wdb = sess_factory()
    try:
        reg = wdb.query(Region).filter(Region.name == "East").first()
        if not reg:
            reg = Region(name="East")
            wdb.add(reg)
            wdb.flush()
        outlet = Outlet(name="Timeout Store", code=f"TMO-{int(time.time()*1000)%99999}", city="C", state="S", region="East")
        wdb.add(outlet)
        wdb.flush()
        rec = Recommendation(outlet_id=outlet.id, title="Timeout Rec", priority="low", status="open")
        wdb.add(rec)
        wdb.commit()

        rec_id = rec.id
        action, _ = ae.create_action_record(
            wdb, action_type="recommendation_status_update", title="Slow Rec Update",
            payload={"recommendation_id": rec_id, "status": "resolved"},
            requester_id=None, outlet_id=outlet.id, auto_submit=True,
        )

        # Register temporary slow executor spec via monkeypatch
        orig_spec = ar.ACTION_REGISTRY["recommendation_status_update"]
        worker_finished = threading.Event()

        def _slow_exec(s, act, payload):
            r = s.query(Recommendation).filter(Recommendation.id == payload["recommendation_id"]).first()
            r.status = "resolved"
            s.flush()
            time.sleep(1.3)
            worker_finished.set()
            return {"recommendation_id": r.id, "new_status": "resolved"}, {}

        slow_spec = ar.ActionSpec(
            action_type=orig_spec.action_type, description=orig_spec.description,
            schema=orig_spec.schema, risk_class=orig_spec.risk_class,
            requires_approval=orig_spec.requires_approval,
            approval_request_type=orig_spec.approval_request_type,
            allowed_roles=orig_spec.allowed_roles,
            max_retries=0, timeout_seconds=1, reversible=orig_spec.reversible,
            executor=_slow_exec, verifier=orig_spec.verifier, compensator=orig_spec.compensator,
        )
        with patch.dict(ar.ACTION_REGISTRY, {"recommendation_status_update": slow_spec}):
            done = ae.execute_action(wdb, action.id, user=None)

        assert done.status == "failed"
        assert done.executions[0].execution_status == "timed_out"
        worker_finished.wait(timeout=5)
        time.sleep(0.1)

        # Phantom write MUST NOT have committed!
        wdb.expire_all()
        assert wdb.query(Recommendation).filter(Recommendation.id == rec_id).first().status == "open"

        # Startup crash recovery marks stranded `executing` actions for manual intervention
        stranded = ActionRecord(
            outlet_id=outlet.id, action_type="internal_notification", title="Stranded",
            correlation_id="stranded-1", status="executing", risk_class="low",
            requires_approval=False, payload_json={"title": "X", "message": "Y"},
            payload_hash="abc",
        )
        wdb.add(stranded)
        wdb.flush()
        wdb.add(ActionExecution(
            action_id=stranded.id, attempt_number=1, executor_type="execute",
            execution_status="running", worker_id="dead-worker",
        ))
        wdb.commit()

        recovered = ae.recover_interrupted_actions(wdb)
        assert recovered >= 1
        wdb.expire_all()
        st = wdb.query(ActionRecord).filter(ActionRecord.id == stranded.id).first()
        assert st.status == "failed"
        assert st.manual_intervention_required is True
    finally:
        wdb.close()


# ---------------------------------------------------------------------------
# 6. Workflow Engine Integration (`action_execution` step)
# ---------------------------------------------------------------------------

def test_workflow_action_execution_approval_pause_resume_and_rejection(client, auth_headers, db):
    oid = _create_outlet(client, auth_headers, "WF Act", "WFA-44", "South")
    sup, prod, inv, _, rec = _seed_domain_fixtures(db, oid, "wf")
    rm_headers, _, _ = _register(client, "rm_wf44@test.com", "regional_manager", region="South")
    om_headers, _, _ = _register(client, "om_wf44@test.com", "outlet_manager", outlet_id=oid)

    # A) Low-risk action_execution step runs straight through
    low_def = client.post("/api/v1/workflows/definitions", json={
        "key": "wf_low_action_44", "name": "Low Risk Action Flow", "category": "general",
        "steps": [{
            "step_key": "upd_rec", "name": "Mark Rec In Progress", "step_type": "action_execution",
            "configuration": {
                "action_type": "recommendation_status_update",
                "title": "WF Rec Update",
                "payload": {"recommendation_id": rec.id, "status": "in_progress"},
            },
            "sequence": 1,
        }],
    }, headers=auth_headers)
    assert low_def.status_code == 201, low_def.text
    wf_low = client.post("/api/v1/workflows", json={
        "workflow_definition_id": low_def.json()["id"], "outlet_id": oid, "auto_start": True,
    }, headers=om_headers)
    assert wf_low.status_code == 201, wf_low.text
    assert wf_low.json()["status"] == "completed"
    db.expire_all()
    assert db.query(Recommendation).filter(Recommendation.id == rec.id).first().status == "in_progress"

    # B) High-risk PO > 50k workflow pauses -> L1 stays paused -> L2 executes PO draft & resumes ONCE
    po_def = client.post("/api/v1/workflows/definitions", json={
        "key": "wf_po_action_44", "name": "PO Action Flow", "category": "purchase_order",
        "steps": [
            {
                "step_key": "create_po", "name": "Create Bulk PO Draft", "step_type": "action_execution",
                "configuration": {
                    "action_type": "purchase_order_draft",
                    "title": "WF Bulk PO 60k",
                    "payload": {
                        "supplier_id": sup.id,
                        "items": [{"product_id": prod.id, "quantity": 200, "unit_cost": "300.00"}],
                    },
                },
                "sequence": 1,
            },
            {
                "step_key": "notify_done", "name": "Notify Completed", "step_type": "internal_notification",
                "configuration": {"title": "PO Draft Ready"},
                "sequence": 2,
            },
        ],
    }, headers=auth_headers)
    assert po_def.status_code == 201, po_def.text

    wf_po = client.post("/api/v1/workflows", json={
        "workflow_definition_id": po_def.json()["id"], "outlet_id": oid, "auto_start": True,
    }, headers=om_headers)
    assert wf_po.status_code == 201, wf_po.text
    wf_po_id = wf_po.json()["id"]
    assert wf_po.json()["status"] == "paused"

    aprs = client.get(f"/api/v1/approvals?workflow_instance_id={wf_po_id}", headers=auth_headers).json()
    assert len(aprs) == 1
    apr_id = aprs[0]["id"]

    # L1 RM approve -> workflow MUST remain paused
    assert client.post(f"/api/v1/approvals/{apr_id}/approve", json={}, headers=rm_headers).status_code == 200
    assert client.get(f"/api/v1/workflows/{wf_po_id}", headers=rm_headers).json()["status"] == "paused"

    # L2 Admin approve -> action executes, PO draft created, workflow resumes & completes
    assert client.post(f"/api/v1/approvals/{apr_id}/approve", json={}, headers=auth_headers).status_code == 200
    wf_after = client.get(f"/api/v1/workflows/{wf_po_id}", headers=auth_headers).json()
    assert wf_after["status"] == "completed"

    db.expire_all()
    po_rows = db.query(PurchaseOrderDraft).filter(PurchaseOrderDraft.workflow_instance_id == wf_po_id).all()
    assert len(po_rows) == 1
    assert po_rows[0].external_submission_status == "not_connected"

    # C) Rejection cancels linked action and fails paused workflow (no DB change!)
    inv_def = client.post("/api/v1/workflows/definitions", json={
        "key": "wf_inv_rej_44", "name": "Inv Reject Flow", "category": "inventory",
        "steps": [{
            "step_key": "upd_inv", "name": "Mark Out of Stock", "step_type": "action_execution",
            "configuration": {
                "action_type": "inventory_status_update",
                "title": "WF Reject Test",
                "payload": {"inventory_id": inv.id, "warehouse_status": "out_of_stock"},
            },
            "sequence": 1,
        }],
    }, headers=auth_headers).json()
    wf_rej = client.post("/api/v1/workflows", json={
        "workflow_definition_id": inv_def["id"], "outlet_id": oid, "auto_start": True,
    }, headers=om_headers).json()
    wf_rej_id = wf_rej["id"]
    apr_rej = client.get(f"/api/v1/approvals?workflow_instance_id={wf_rej_id}", headers=auth_headers).json()[0]["id"]

    assert client.post(f"/api/v1/approvals/{apr_rej}/reject", json={"comments": "Not needed"}, headers=rm_headers).status_code == 200
    assert client.get(f"/api/v1/workflows/{wf_rej_id}", headers=rm_headers).json()["status"] == "failed"
    db.expire_all()
    linked_act = db.query(ActionRecord).filter(ActionRecord.source_workflow_instance_id == wf_rej_id).first()
    assert linked_act.status == "cancelled"
    assert db.query(Inventory).filter(Inventory.id == inv.id).first().warehouse_status == "low_stock"


# ---------------------------------------------------------------------------
# 7. Audit Trail, Summary & Commit-Before-Broadcast Events
# ---------------------------------------------------------------------------

def test_audit_trail_summary_and_realtime_events(client, auth_headers, db):
    oid = _create_outlet(client, auth_headers, "Evt Act", "EVT-44", "South")
    _, _, _, _, rec = _seed_domain_fixtures(db, oid, "evt")
    events: list[str] = []

    orig_publish = ae.broker.publish

    def _capture(event_type, payload, **kwargs):
        events.append(event_type)
        return orig_publish(event_type, payload, **kwargs)

    with patch.object(ae.broker, "publish", side_effect=_capture):
        cr = client.post("/api/v1/actions", json={
            "action_type": "recommendation_status_update", "title": "Event Trace",
            "outlet_id": oid, "source_recommendation_id": rec.id,
            "payload": {"recommendation_id": rec.id, "status": "resolved"},
            "auto_submit": True,
        }, headers=auth_headers)
        assert cr.status_code == 201
        aid = cr.json()["id"]
        assert client.post(f"/api/v1/actions/{aid}/execute", headers=auth_headers).json()["status"] == "completed"

    assert "action.created" in events
    assert "action.ready" in events
    assert "action.execution_started" in events
    assert "action.execution_completed" in events

    # Append-only logs & DecisionAuditLog entries exist
    logs = client.get(f"/api/v1/actions/{aid}/logs", headers=auth_headers).json()
    assert any(lg["event_name"] == "action.execution_completed" for lg in logs)
    audits = db.query(DecisionAuditLog).filter(
        DecisionAuditLog.entity_type == "action", DecisionAuditLog.entity_id == aid,
    ).all()
    assert {a.event_name for a in audits} >= {"action.created", "action.ready", "action.execution_started", "action.execution_completed"}

    # Summary reflects persisted state
    summary = client.get("/api/v1/actions/summary", headers=auth_headers).json()
    assert summary["total"] >= 1 and summary["completed"] >= 1
