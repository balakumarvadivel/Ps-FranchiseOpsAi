import threading
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.database import Base
from app.models.approvals import ApprovalPolicy, ApprovalRequest
from app.models.user import Outlet, Region, Role, User
from app.models.workflows import WorkflowInstance, WorkflowStepExecution
from app.services import approval_engine as ae
import tests.conftest as cf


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


def test_policy_selection_snapshot_and_admin_only_management(client, auth_headers):
    oid = _create_outlet(client, auth_headers, "Pol Store", "POL-1", "South")
    rm_headers, _, _ = _register(client, "rm_pol@test.com", "regional_manager", region="South")

    # Policies auto-seeded; RM cannot create or modify policies
    policies = client.get("/api/v1/approvals/policies", headers=auth_headers).json()
    assert len(policies) >= 6
    assert client.post("/api/v1/approvals/policies", json={
        "name": "Hack", "request_type": "purchase_order",
        "required_approval_levels": 1, "approver_roles": ["outlet_manager"],
    }, headers=rm_headers).status_code == 403

    # PO <= 50k selects 1-level RM policy
    r_low = client.post("/api/v1/approvals", json={
        "title": "Small PO", "request_type": "purchase_order",
        "outlet_id": oid, "estimated_cost": 25000, "auto_submit": True,
    }, headers=auth_headers)
    assert r_low.status_code == 201, r_low.text
    assert r_low.json()["required_approval_levels"] == 1
    assert r_low.json()["policy_snapshot"]["approver_roles"] == ["regional_manager"]

    # PO > 50k selects 2-level RM -> Admin policy and snapshots version 1
    r_high = client.post("/api/v1/approvals", json={
        "title": "Large PO", "request_type": "purchase_order",
        "outlet_id": oid, "estimated_cost": 75000, "auto_submit": True,
    }, headers=auth_headers)
    assert r_high.status_code == 201, r_high.text
    high_id = r_high.json()["id"]
    pol_id = r_high.json()["approval_policy_id"]
    assert r_high.json()["required_approval_levels"] == 2
    assert r_high.json()["policy_snapshot"]["version"] == 1

    # Editing policy later does NOT alter existing request's snapshot
    upd = client.put(f"/api/v1/approvals/policies/{pol_id}", json={"sla_hours": 12}, headers=auth_headers)
    assert upd.status_code == 200 and upd.json()["version"] == 2
    after = client.get(f"/api/v1/approvals/{high_id}", headers=auth_headers).json()
    assert after["policy_snapshot"]["version"] == 1
    assert after["policy_snapshot"]["sla_hours"] == 48


def test_multilevel_approval_workflow_resume_and_self_approval_block(client, auth_headers):
    oid = _create_outlet(client, auth_headers, "Multi PO", "MPO-1", "South")
    rm_headers, _, rm_id = _register(client, "rm_mpo@test.com", "regional_manager", region="South")
    om_headers, _, _ = _register(client, "om_mpo@test.com", "outlet_manager", outlet_id=oid)

    # Create a workflow that pauses at approval_required (₹75,000 PO -> 2 levels)
    defn = client.post("/api/v1/workflows/definitions", json={
        "key": "po_2lvl_wf", "name": "Two-Level PO Flow", "category": "purchase_order",
        "steps": [
            {
                "step_key": "approval",
                "name": "Approve PO",
                "step_type": "approval_required",
                "configuration": {"request_type": "purchase_order", "estimated_cost": 75000},
                "sequence": 1,
            },
            {
                "step_key": "after_notify",
                "name": "Notify post-approval",
                "step_type": "internal_notification",
                "configuration": {"title": "PO Approved — Ready for Phase 4.4"},
                "sequence": 2,
            },
        ],
    }, headers=auth_headers).json()

    # OM initiates workflow -> pauses and creates ApprovalRequest
    wf = client.post("/api/v1/workflows", json={
        "workflow_definition_id": defn["id"], "outlet_id": oid, "auto_start": True,
    }, headers=om_headers)
    assert wf.status_code == 201, wf.text
    wf_id = wf.json()["id"]
    assert wf.json()["status"] == "paused"

    reqs = client.get(f"/api/v1/approvals?workflow_instance_id={wf_id}", headers=auth_headers).json()
    assert len(reqs) == 1
    req_id = reqs[0]["id"]
    assert reqs[0]["required_approval_levels"] == 2
    assert reqs[0]["status"] == "pending"

    # OM cannot approve RM-level L1
    assert client.post(f"/api/v1/approvals/{req_id}/approve", json={}, headers=om_headers).status_code == 403

    # RM approves L1 -> partially_approved; workflow MUST remain paused!
    l1 = client.post(f"/api/v1/approvals/{req_id}/approve", json={"comments": "Looks good"}, headers=rm_headers)
    assert l1.status_code == 200
    assert l1.json()["status"] == "partially_approved"
    assert l1.json()["current_approval_level"] == 2
    wf_mid = client.get(f"/api/v1/workflows/{wf_id}", headers=auth_headers).json()
    assert wf_mid["status"] == "paused"
    assert not any(se["step_key"] == "after_notify" for se in wf_mid["step_executions"])

    # RM cannot approve L2 (requires admin!)
    assert client.post(f"/api/v1/approvals/{req_id}/approve", json={}, headers=rm_headers).status_code == 403

    # Admin approves L2 -> approved; workflow resumes & completes EXACTLY ONCE!
    l2 = client.post(f"/api/v1/approvals/{req_id}/approve", json={"comments": "Final sign-off"}, headers=auth_headers)
    assert l2.status_code == 200 and l2.json()["status"] == "approved"
    wf_done = client.get(f"/api/v1/workflows/{wf_id}", headers=auth_headers).json()
    assert wf_done["status"] == "completed"
    after_runs = [se for se in wf_done["step_executions"] if se["step_key"] == "after_notify"]
    assert len(after_runs) == 1 and after_runs[0]["status"] == "completed"

    # Terminal state cannot be re-decided
    assert client.post(f"/api/v1/approvals/{req_id}/reject", json={"comments": "Too late"}, headers=auth_headers).status_code == 409

    # Self-approval strictly blocked on a request initiated by RM
    self_req = client.post("/api/v1/approvals", json={
        "title": "RM Self PO", "request_type": "purchase_order",
        "outlet_id": oid, "estimated_cost": 10000, "auto_submit": True,
    }, headers=rm_headers).json()
    assert client.post(f"/api/v1/approvals/{self_req['id']}/approve", json={}, headers=rm_headers).status_code == 403


def test_rejection_fails_workflow_and_outlet_isolation(client, auth_headers):
    north_id = _create_outlet(client, auth_headers, "Rej North", "RJN-1", "North")
    south_id = _create_outlet(client, auth_headers, "Rej South", "RJS-1", "South")
    rm_south, _, _ = _register(client, "rm_rjs@test.com", "regional_manager", region="South")
    rm_north, _, _ = _register(client, "rm_rjn@test.com", "regional_manager", region="North")

    defn = client.post("/api/v1/workflows/definitions", json={
        "key": "po_rej_wf", "name": "PO Reject Flow", "category": "purchase_order",
        "steps": [
            {"step_key": "ap", "name": "Approve", "step_type": "approval_required",
             "configuration": {"request_type": "purchase_order", "estimated_cost": 12000}, "sequence": 1},
            {"step_key": "post", "name": "Post", "step_type": "internal_notification",
             "configuration": {"title": "Never Run"}, "sequence": 2},
        ],
    }, headers=auth_headers).json()

    wf = client.post("/api/v1/workflows", json={
        "workflow_definition_id": defn["id"], "outlet_id": north_id, "auto_start": True,
    }, headers=auth_headers).json()
    req_id = client.get(f"/api/v1/approvals?workflow_instance_id={wf['id']}", headers=auth_headers).json()[0]["id"]

    # South RM blocked from North approval request
    assert client.get(f"/api/v1/approvals/{req_id}", headers=rm_south).status_code == 403
    assert client.post(f"/api/v1/approvals/{req_id}/reject", json={"comments": "No"}, headers=rm_south).status_code == 403

    # Empty rejection comment rejected with 422
    assert client.post(f"/api/v1/approvals/{req_id}/reject", json={"comments": ""}, headers=rm_north).status_code == 422

    # Valid rejection fails paused workflow without running downstream step
    rej = client.post(f"/api/v1/approvals/{req_id}/reject", json={"comments": "Budget exceeded"}, headers=rm_north)
    assert rej.status_code == 200 and rej.json()["status"] == "rejected"
    wf_after = client.get(f"/api/v1/workflows/{wf['id']}", headers=auth_headers).json()
    assert wf_after["status"] == "failed"
    assert not any(se["step_key"] == "post" for se in wf_after["step_executions"])


def test_sla_reminder_escalation_expiry_and_reassign(client, auth_headers):
    oid = _create_outlet(client, auth_headers, "SLA Store", "SLA-1", "East")
    rm_headers, _, rm_id = _register(client, "rm_sla@test.com", "regional_manager", region="East")
    rm2_headers, _, rm2_id = _register(client, "rm2_sla@test.com", "regional_manager", region="East")

    req = client.post("/api/v1/approvals", json={
        "title": "SLA PO", "request_type": "purchase_order",
        "outlet_id": oid, "estimated_cost": 5000, "auto_submit": True,
    }, headers=auth_headers).json()
    req_id = req["id"]

    # Reassign to rm2 (authorized)
    re = client.post(f"/api/v1/approvals/{req_id}/reassign", json={
        "target_user_id": rm2_id, "reason": "Vacation cover",
    }, headers=auth_headers)
    assert re.status_code == 200

    # Reminder at >= 75% SLA elapsed
    db = cf.TestingSessionLocal()
    try:
        row = db.query(ApprovalRequest).filter(ApprovalRequest.id == req_id).one()
        now = datetime.now(timezone.utc)
        row.submitted_at = now - timedelta(hours=40)
        row.due_at = now + timedelta(hours=8)
        row.expires_at = now + timedelta(hours=120)
        db.commit()
        r1 = ae.process_approval_slas(db, now=now)
        assert r1["reminded"] == 1
        # Idempotent: second scan does NOT duplicate reminder notification
        r1_dup = ae.process_approval_slas(db, now=now)
        assert r1_dup["reminded"] == 0

        # Escalation when due_at passed
        row = db.query(ApprovalRequest).filter(ApprovalRequest.id == req_id).one()
        row.due_at = now - timedelta(minutes=5)
        db.commit()
        r2 = ae.process_approval_slas(db, now=now)
        assert r2["escalated"] == 1
        db.expire_all()
        assert db.query(ApprovalRequest).filter(ApprovalRequest.id == req_id).one().status == "escalated"

        # Expiry when expires_at passed
        row = db.query(ApprovalRequest).filter(ApprovalRequest.id == req_id).one()
        row.expires_at = now - timedelta(minutes=1)
        db.commit()
        r3 = ae.process_approval_slas(db, now=now)
        assert r3["expired"] == 1
        db.expire_all()
        assert db.query(ApprovalRequest).filter(ApprovalRequest.id == req_id).one().status == "expired"
    finally:
        db.close()

    # Expired request cannot be approved
    assert client.post(f"/api/v1/approvals/{req_id}/approve", json={}, headers=rm_headers).status_code == 409


def test_concurrent_approval_decisions_single_winner(tmp_path):
    if cf.engine.dialect.name != "sqlite" or not isinstance(cf.engine.pool, StaticPool):
        Sf = cf.TestingSessionLocal
        dispose = lambda: None
    else:
        db_file = tmp_path / "apr_conc.db"
        eng = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False, "timeout": 15})
        Base.metadata.create_all(bind=eng)
        Sf = sessionmaker(autocommit=False, autoflush=False, bind=eng)
        dispose = eng.dispose

    db = Sf()
    try:
        role = db.query(Role).filter(Role.name == "admin").first()
        if not role:
            role = Role(name="admin", description="admin")
            db.add(role)
            db.flush()
        u1 = db.query(User).filter(User.email == "c1@apr.test").first()
        if not u1:
            u1 = User(full_name="A1", email="c1@apr.test", hashed_password="x", role_id=role.id, is_active=True)
            db.add(u1)
        u2 = db.query(User).filter(User.email == "c2@apr.test").first()
        if not u2:
            u2 = User(full_name="A2", email="c2@apr.test", hashed_password="x", role_id=role.id, is_active=True)
            db.add(u2)
        db.commit()
        db.refresh(u1); db.refresh(u2)
        req, _ = ae.create_approval_request(
            db, title="Race PO", request_type="audit_corrective_action",
            requested_by=None, auto_submit=True,
        )
        req_id, u1_id, u2_id = req.id, u1.id, u2.id
    finally:
        db.close()

    barrier = threading.Barrier(2)
    outcomes = []
    lock = threading.Lock()

    def decide(uid):
        s = Sf()
        try:
            u = s.query(User).filter(User.id == uid).one()
            barrier.wait(timeout=5)
            ae.decide_approval_request(s, req_id, user=u, decision="approved", comments="Race ok")
            with lock:
                outcomes.append("won")
        except ae.ApprovalTransitionError:
            with lock:
                outcomes.append("conflict")
        finally:
            s.close()

    t1 = threading.Thread(target=decide, args=(u1_id,))
    t2 = threading.Thread(target=decide, args=(u2_id,))
    t1.start(); t2.start()
    t1.join(timeout=10); t2.join(timeout=10)
    dispose()

    assert outcomes.count("won") == 1
    assert outcomes.count("conflict") == 1
