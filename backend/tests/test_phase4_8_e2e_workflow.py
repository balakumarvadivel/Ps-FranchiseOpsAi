"""
Phase 4.8.8 End-to-End Governed Business Workflow Verification
---------------------------------------------------------------
Exercises the complete 12-step governed loop on real DB + FastAPI APIs:
1. Create collaborative investigation.
2. Run outlet performance analysis.
3. Run inventory analysis.
4. Run marketing analysis.
5. Collect structured agent findings & evidence provenance.
6. Detect deterministic cross-agent business conflict.
7. Generate structured decision report (with blocked promotion & disclaimers).
8. Retrieve persisted recommendation.
9. Create governed `purchase_order_draft` action -> submit through Approval Engine.
10. Verify approval enforcement (execution blocked HTTP 403 prior to approval,
    self-approval blocked HTTP 403, second authorized user approves).
11. Execute ONLY through Safe Action Execution Engine (creates internal PO draft,
    never submitted externally).
12. Verify append-only `DecisionAuditLog` entries + `RecommendationOutcome` tracking
    and causal attribution safeguard + cross-outlet FK reference protection.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app.core.security import hash_password
from app.models.actions import PurchaseOrderDraft
from app.models.ai import Recommendation
from app.models.governance import DecisionAuditLog
from app.models.inventory import Inventory, Product, Supplier
from app.models.marketing_audit import MarketingCampaign
from app.models.sales import Sale
from app.models.user import Outlet, Role, User
from tests.conftest import TestingSessionLocal


def _seed_governed_scenario():
    db = TestingSessionLocal()
    try:
        o1 = Outlet(name="Gov North", code="GN-01", city="Delhi", state="DL", region="North", address="10 Ring Rd")
        o2 = Outlet(name="Gov South", code="GS-02", city="Chennai", state="TN", region="South", address="20 Mount Rd")
        sup = Supplier(name="Verified Roasters", contact_person="Ops Lead")
        db.add_all([o1, o2, sup])
        db.flush()

        p1 = Product(
            sku="GOV-SKU-1", name="House Blend", category="Coffee",
            unit_price=Decimal("300"), cost_price=Decimal("150"),
            reorder_level=20, supplier_id=sup.id,
        )
        db.add(p1)
        db.flush()

        inv1 = Inventory(outlet_id=o1.id, product_id=p1.id, quantity=0, warehouse_status="out_of_stock")
        inv2 = Inventory(outlet_id=o2.id, product_id=p1.id, quantity=90, warehouse_status="in_stock")
        db.add_all([inv1, inv2])

        today = date.today()
        for i in range(8):
            d = today - timedelta(days=8 - i)
            amt = Decimal("900") if i == 7 else Decimal(str(4500 - i * 250))
            db.add(Sale(
                outlet_id=o1.id, product_id=p1.id, quantity=5,
                unit_price=amt / 5, total_amount=amt,
                sale_date=datetime(d.year, d.month, d.day, tzinfo=timezone.utc),
            ))
        prev_d = today - timedelta(days=40)
        db.add(Sale(
            outlet_id=o1.id, product_id=p1.id, quantity=50,
            unit_price=Decimal("900"), total_amount=Decimal("45000"),
            sale_date=datetime(prev_d.year, prev_d.month, prev_d.day, tzinfo=timezone.utc),
        ))

        db.add(MarketingCampaign(
            outlet_id=o1.id, name="Weekend Boost", channel="social", status="active",
            start_date=today - timedelta(days=7), end_date=today + timedelta(days=14),
            budget=Decimal("12000"), ad_cost=Decimal("4000"), revenue_generated=Decimal("9600"),
            leads=0, conversions=0,
        ))

        admin_role = db.query(Role).filter(Role.name == "admin").first()
        om_role = db.query(Role).filter(Role.name == "outlet_manager").first()
        approver = User(
            full_name="Second Admin Approver", email="approver2@test.com",
            hashed_password=hash_password("ApproverPass123!"),
            role_id=admin_role.id, is_active=True,
        )
        south_mgr = User(
            full_name="South Outlet Manager", email="south_fk@test.com",
            hashed_password=hash_password("SouthPass123!"),
            role_id=om_role.id, outlet_id=o2.id, is_active=True,
        )
        db.add_all([approver, south_mgr])
        db.commit()

        # Ensure approval policy exists for purchase_order
        from app.services.approval_engine import ensure_default_policies
        ensure_default_policies(db)
        db.commit()
        return {"o1": o1.id, "o2": o2.id, "p1": p1.id, "sup": sup.id}
    finally:
        db.close()


def test_complete_12_step_governed_business_workflow(client, admin_token):
    ids = _seed_governed_scenario()
    admin_hdr = {"Authorization": f"Bearer {admin_token}"}
    approver_tok = client.post(
        "/api/v1/auth/login-json",
        json={"email": "approver2@test.com", "password": "ApproverPass123!"},
    ).json()["access_token"]
    approver_hdr = {"Authorization": f"Bearer {approver_tok}"}
    south_tok = client.post(
        "/api/v1/auth/login-json",
        json={"email": "south_fk@test.com", "password": "SouthPass123!"},
    ).json()["access_token"]
    south_hdr = {"Authorization": f"Bearer {south_tok}"}

    # Steps 1–6: Collaborative investigation across outlet, inventory & marketing -> conflict detected
    inv_resp = client.post("/api/v1/intelligence/investigations", headers=admin_hdr, json={
        "objective": "Investigate revenue drop and stockout collision at Gov North",
        "outlet_id": ids["o1"],
        "participating_agents": ["outlet_performance", "inventory", "marketing"],
    })
    assert inv_resp.status_code == 201, inv_resp.text
    inv_uid = inv_resp.json()["investigation_id"]
    inv_db_id = inv_resp.json()["id"]

    detail = client.get(f"/api/v1/intelligence/investigations/{inv_uid}", headers=admin_hdr).json()
    assert len(detail["tasks"]) == 3
    assert {t["assigned_agent"] for t in detail["tasks"]} == {"outlet_performance", "inventory", "marketing"}
    assert len(detail["findings"]) >= 3
    assert len(detail["evidence"]) >= 3
    assert any(c["conflict_type"] == "promotion_vs_stock_constraint" for c in detail["conflicts"])

    # Verify individual domain diagnostic endpoints agree
    assert client.get(f"/api/v1/intelligence/outlets/{ids['o1']}/analysis", headers=admin_hdr).status_code == 200
    assert client.get(f"/api/v1/intelligence/marketing/analysis?outlet_id={ids['o1']}", headers=admin_hdr).status_code == 200

    # Step 7: Decision report generated with blocked promotion action
    rep_resp = client.post(f"/api/v1/intelligence/investigations/{inv_uid}/decision-report", headers=admin_hdr)
    assert rep_resp.status_code == 201, rep_resp.text
    report = rep_resp.json()
    assert any(d["action_type"] == "purchase_order_draft" for d in report["proposed_decisions"])
    assert any(
        d["blocked_by_conflict"] for d in report["proposed_decisions"]
        if d["action_type"] == "promotion_spend_increase"
    )

    # Step 8: Retrieve recommendation persisted by Outlet Performance Agent
    db = TestingSessionLocal()
    try:
        rec = db.query(Recommendation).filter(Recommendation.outlet_id == ids["o1"]).first()
        assert rec is not None
        rec_id = rec.id
    finally:
        db.close()

    # Step 9: Create governed purchase_order_draft action & submit to Approval Engine
    act_resp = client.post("/api/v1/actions", headers=admin_hdr, json={
        "action_type": "purchase_order_draft",
        "title": "Replenish House Blend at Gov North",
        "outlet_id": ids["o1"],
        "source_recommendation_id": rec_id,
        "payload": {
            "supplier_id": ids["sup"],
            "currency": "INR",
            "items": [{"product_id": ids["p1"], "quantity": 40, "unit_cost": 150}],
            "notes": f"Linked to investigation {inv_uid}",
        },
        "auto_submit": True,
    })
    assert act_resp.status_code == 201, act_resp.text
    action = act_resp.json()
    assert action["status"] == "pending_approval"
    assert action["requires_approval"] is True
    apr_id = action["approval_request_id"]
    assert apr_id is not None

    # Step 10: Enforce approvals — unapproved execution blocked & self-approval blocked
    pre_exec = client.post(f"/api/v1/actions/{action['id']}/execute", headers=admin_hdr)
    assert pre_exec.status_code in (403, 409), pre_exec.text

    self_approve = client.post(f"/api/v1/approvals/{apr_id}/approve", headers=admin_hdr, json={
        "comments": "Attempted self-approval",
    })
    assert self_approve.status_code == 403, self_approve.text

    # Authorized second admin approves (multi-level policies may need final check)
    apr_detail = client.get(f"/api/v1/approvals/{apr_id}", headers=approver_hdr).json()
    for _ in range(max(1, int(apr_detail.get("required_levels", 1)))):
        st = client.get(f"/api/v1/approvals/{apr_id}", headers=approver_hdr).json()["status"]
        if st == "approved":
            break
        dec = client.post(f"/api/v1/approvals/{apr_id}/approve", headers=approver_hdr, json={
            "comments": "Approved after stockout evidence verification",
        })
        assert dec.status_code == 200, dec.text

    assert client.get(f"/api/v1/actions/{action['id']}", headers=admin_hdr).json()["status"] == "approved"

    # Step 11: Execute ONLY through Safe Action Execution Engine
    exec_resp = client.post(f"/api/v1/actions/{action['id']}/execute", headers=admin_hdr)
    assert exec_resp.status_code == 200, exec_resp.text
    assert exec_resp.json()["status"] == "completed"

    # Step 12: Verify PO draft (never submitted externally), audit trail & outcome tracking
    db = TestingSessionLocal()
    try:
        po = db.query(PurchaseOrderDraft).filter(PurchaseOrderDraft.action_record_id == action["id"]).first()
        assert po is not None
        assert po.status == "draft_approved_internal"
        assert po.external_submission_status == "not_connected"

        audit_types = {
            a.event_name for a in db.query(DecisionAuditLog).filter(
                DecisionAuditLog.entity_type.in_(["investigation", "decision_report", "action"]),
            ).all()
        }
        assert "investigation.completed" in audit_types
        assert "decision_report.generated" in audit_types
        assert "action.execution_completed" in audit_types
    finally:
        db.close()

    oc_resp = client.post("/api/v1/intelligence/outcomes", headers=admin_hdr, json={
        "recommendation_id": rec_id,
        "investigation_id": inv_db_id,
        "decision_report_id": report["id"],
        "action_record_id": action["id"],
        "metric_name": "revenue",
        "evaluation_horizon_days": 14,
        "baseline_value": 15000.0,
        "implemented_at": (datetime.now(timezone.utc) - timedelta(days=15)).isoformat(),
    })
    assert oc_resp.status_code == 201, oc_resp.text
    ev_resp = client.post(f"/api/v1/intelligence/outcomes/{oc_resp.json()['id']}/evaluate", headers=admin_hdr, json={
        "followup_value": 18200.0,
    })
    assert ev_resp.status_code == 200, ev_resp.text
    assert ev_resp.json()["outcome_status"] == "evaluated"
    assert "does NOT prove direct causation" in ev_resp.json()["notes"]

    # Security closure: South manager CANNOT link North investigation/report/action to an outcome!
    db = TestingSessionLocal()
    try:
        south_rec = Recommendation(
            outlet_id=ids["o2"], title="South rec", priority="low", category="finance", status="open",
        )
        db.add(south_rec)
        db.commit()
        south_rec_id = south_rec.id
    finally:
        db.close()

    for bad_field in (
        {"investigation_id": inv_db_id},
        {"decision_report_id": report["id"]},
        {"action_record_id": action["id"]},
    ):
        fk_probe = client.post("/api/v1/intelligence/outcomes", headers=south_hdr, json={
            "recommendation_id": south_rec_id,
            "metric_name": "revenue",
            **bad_field,
        })
        assert fk_probe.status_code == 404, f"Cross-outlet FK leak for {bad_field}: {fk_probe.text}"
