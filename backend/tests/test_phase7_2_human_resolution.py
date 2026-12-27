"""
Module 7, Phase 7.2 — Human Conflict Resolution, Reanalysis & Controlled
Action Proposal Tests.

Covers:
1. Conflict resolution: authorized, unauthorized (401), cross-outlet (403),
   missing reason (422), invalid/foreign result_uid (400), reviewer spoofing
   blocked (`extra="forbid"` -> 422), duplicate/already-resolved (409),
   idempotent replay, rejection (`REJECT_AGENT_RESULT`), mark unresolved
   (`MARK_UNRESOLVED`), original results preserved, zero actions executed.
2. Reanalysis: valid request creates linked run, original run/results preserved,
   attempt limit enforced (`MAX_REANALYSIS_ATTEMPTS_PER_CONFLICT = 2`),
   recursive loop depth limit enforced (`MAX_REANALYSIS_DEPTH = 2`),
   invalid conflict reference (404), idempotent replay.
3. Action proposals: valid approval-required proposal (`purchase_order_draft`
   creates `ActionRecord(pending_approval)` + `ApprovalRequest(pending)`,
   zero `PurchaseOrderDraft` executed!), valid low-risk proposal
   (`internal_notification` enters `ready`, NOT executed), unsupported action
   type (400), malformed payload (400), missing evidence (422), unauthorized
   role for privileged action (`outlet_manager` proposing
   `purchase_order_draft` -> 403), duplicate proposal (409), unresolved
   conflict blocks proposal (409), cross-outlet read (403).
"""
from datetime import date, datetime, timedelta, timezone

from app.models.actions import ActionRecord, PurchaseOrderDraft
from app.models.ai import Notification
from app.models.approvals import ApprovalRequest
from app.models.governance import DecisionAuditLog
from app.models.inventory import Inventory, Product
from app.models.marketing_audit import MarketingCampaign
from app.models.orchestration import (
    OrchestrationActionProposal,
    OrchestrationConflict,
    OrchestrationConflictResolution,
    OrchestrationReanalysisRequest,
    OrchestrationResult,
    OrchestrationRun,
)
from app.models.sales import Sale
from app.models.user import Outlet


def _get_db():
    from app.database import get_db
    from app.main import app
    gen = app.dependency_overrides[get_db]()
    return next(gen)


def _seed_conflict_scenario(client, admin_headers):
    db = _get_db()
    try:
        o_a = Outlet(name="P72 Alpha", code="P72-A", city="Chennai", state="Tamil Nadu", region="South", status="active")
        o_b = Outlet(name="P72 Beta", code="P72-B", city="Mumbai", state="Maharashtra", region="West", status="active")
        db.add_all([o_a, o_b])
        db.flush()

        prod = Product(name="Arabica", sku="P72-SKU-1", category="Beverages", unit_price=300.0, cost_price=150.0, reorder_level=15)
        db.add(prod)
        db.flush()

        # Out-of-stock + high-ROI campaign triggers real stockout_risk vs promote conflict
        db.add(Inventory(outlet_id=o_a.id, product_id=prod.id, quantity=0, warehouse_status="out_of_stock"))
        db.add(Sale(outlet_id=o_a.id, product_id=prod.id, quantity=5, unit_price=300.0, total_amount=1500.0))
        db.add(MarketingCampaign(
            name="P72 Promo", channel="instagram", outlet_id=o_a.id,
            budget=5000, ad_cost=2000, revenue_generated=9000,
            status="active", start_date=date.today() - timedelta(days=3), end_date=date.today() + timedelta(days=10),
        ))
        db.commit()

        client.post("/api/v1/auth/register", json={
            "full_name": "P72 Mgr A", "email": "mgr_p72_a@test.com",
            "password": "MgrPass123", "role": "outlet_manager", "outlet_id": o_a.id,
        })
        client.post("/api/v1/auth/register", json={
            "full_name": "P72 Mgr B", "email": "mgr_p72_b@test.com",
            "password": "MgrPass123", "role": "outlet_manager", "outlet_id": o_b.id,
        })
        tok_a = client.post("/api/v1/auth/login-json", json={"email": "mgr_p72_a@test.com", "password": "MgrPass123"}).json()["access_token"]
        tok_b = client.post("/api/v1/auth/login-json", json={"email": "mgr_p72_b@test.com", "password": "MgrPass123"}).json()["access_token"]
        o_a_id, o_b_id, prod_id = o_a.id, o_b.id, prod.id
    finally:
        db.close()

    run_resp = client.post("/api/v1/orchestration/runs", headers=admin_headers, json={
        "title": "P72 Conflict Run",
        "objective": "Check outlet performance, inventory stock, marketing ROI, and audit risk.",
        "outlet_id": o_a_id,
        "execute_immediately": True,
    })
    assert run_resp.status_code == 201, run_resp.text
    run = run_resp.json()
    assert run["status"] == "NEEDS_HUMAN_REVIEW"

    conflicts = client.get(f"/api/v1/orchestration/runs/{run['run_uid']}/conflicts", headers=admin_headers).json()["conflicts"]
    assert len(conflicts) == 1
    results = client.get(f"/api/v1/orchestration/runs/{run['run_uid']}/results", headers=admin_headers).json()["results"]
    return {
        "o_a_id": o_a_id,
        "o_b_id": o_b_id,
        "prod_id": prod_id,
        "mgr_a": {"Authorization": f"Bearer {tok_a}"},
        "mgr_b": {"Authorization": f"Bearer {tok_b}"},
        "run": run,
        "conflict": conflicts[0],
        "results": results,
    }


def test_conflict_resolution_auth_validation_and_immutability(client, auth_headers):
    ctx = _seed_conflict_scenario(client, auth_headers)
    run_uid = ctx["run"]["run_uid"]
    c_uid = ctx["conflict"]["conflict_uid"]
    inv_uid = next(r["result_uid"] for r in ctx["results"] if r["agent_key"] == "inventory")
    audit_uid = next(r["result_uid"] for r in ctx["results"] if r["agent_key"] == "audit")

    # 1. Unauthenticated blocked
    assert client.post(f"/api/v1/orchestration/runs/{run_uid}/conflicts/{c_uid}/resolve", json={
        "decision_type": "MARK_UNRESOLVED", "reason": "No token provided",
    }).status_code == 401

    # 2. Cross-outlet blocked
    assert client.post(f"/api/v1/orchestration/runs/{run_uid}/conflicts/{c_uid}/resolve", headers=ctx["mgr_b"], json={
        "decision_type": "MARK_UNRESOLVED", "reason": "Trying to review another outlet",
    }).status_code == 403
    assert client.get(f"/api/v1/orchestration/runs/{run_uid}/resolutions", headers=ctx["mgr_b"]).status_code == 403

    # 3. Spoofed reviewer identity rejected by extra="forbid"
    assert client.post(f"/api/v1/orchestration/runs/{run_uid}/conflicts/{c_uid}/resolve", headers=ctx["mgr_a"], json={
        "decision_type": "ACCEPT_AGENT_RESULT", "selected_result_uid": inv_uid,
        "reason": "Spoofing reviewer", "reviewer_email": "ceo@fake.com",
    }).status_code == 422

    # 4. Missing/too-short reason rejected
    assert client.post(f"/api/v1/orchestration/runs/{run_uid}/conflicts/{c_uid}/resolve", headers=ctx["mgr_a"], json={
        "decision_type": "MARK_UNRESOLVED", "reason": "no",
    }).status_code == 422

    # 5. Selecting result NOT belonging to this conflict rejected
    assert client.post(f"/api/v1/orchestration/runs/{run_uid}/conflicts/{c_uid}/resolve", headers=ctx["mgr_a"], json={
        "decision_type": "SELECT_PREFERRED_RESULT", "selected_result_uid": audit_uid,
        "reason": "Audit result is not part of this conflict.",
    }).status_code == 400

    # 6. Mark unresolved keeps conflict NEEDS_HUMAN_REVIEW
    r_un = client.post(f"/api/v1/orchestration/runs/{run_uid}/conflicts/{c_uid}/resolve", headers=ctx["mgr_a"], json={
        "decision_type": "MARK_UNRESOLVED", "reason": "Waiting on supplier ETA confirmation.",
    })
    assert r_un.status_code == 200
    assert r_un.json()["conflict"]["status"] == "NEEDS_HUMAN_REVIEW"
    assert r_un.json()["resolution"]["reviewer_email"] == "mgr_p72_a@test.com"
    assert r_un.json()["actions_executed"] is False

    # 7. Authorized resolution with idempotency key resolves conflict & transitions run to COMPLETED
    r_ok = client.post(f"/api/v1/orchestration/runs/{run_uid}/conflicts/{c_uid}/resolve", headers=ctx["mgr_a"], json={
        "decision_type": "SELECT_PREFERRED_RESULT",
        "selected_result_uid": inv_uid,
        "reason": "Prioritize stockout safety over running discount promotion.",
        "idempotency_key": "res-idem-1",
    })
    assert r_ok.status_code == 200, r_ok.text
    body = r_ok.json()
    assert body["conflict"]["status"] == "RESOLVED"
    assert body["run_status"] == "COMPLETED"
    assert body["resolution"]["reviewer_email"] == "mgr_p72_a@test.com"
    assert body["resolution"]["selected_agent_key"] == "inventory"
    assert body["actions_executed"] is False

    # 8. Idempotent replay returns existing decision
    r_rep = client.post(f"/api/v1/orchestration/runs/{run_uid}/conflicts/{c_uid}/resolve", headers=ctx["mgr_a"], json={
        "decision_type": "SELECT_PREFERRED_RESULT",
        "selected_result_uid": inv_uid,
        "reason": "Prioritize stockout safety over running discount promotion.",
        "idempotency_key": "res-idem-1",
    })
    assert r_rep.status_code == 200 and r_rep.json()["idempotent_replay"] is True

    # 9. Duplicate/already-resolved conflict rejected (409)
    r_dup = client.post(f"/api/v1/orchestration/runs/{run_uid}/conflicts/{c_uid}/resolve", headers=auth_headers, json={
        "decision_type": "REJECT_AGENT_RESULT",
        "selected_result_uid": inv_uid,
        "reason": "Attempt to overwrite already resolved conflict.",
    })
    assert r_dup.status_code == 409

    # 10. Verify original agent results preserved & zero operational mutations
    db = _get_db()
    try:
        assert db.query(OrchestrationResult).filter(OrchestrationResult.run_id == ctx["run"]["id"]).count() == len(ctx["results"])
        assert db.query(PurchaseOrderDraft).count() == 0
        assert db.query(ActionRecord).count() == 0
        assert db.query(DecisionAuditLog).filter(DecisionAuditLog.entity_type == "orchestration_conflict").count() >= 2
    finally:
        db.close()


def test_conflict_reject_agent_result(client, auth_headers):
    ctx = _seed_conflict_scenario(client, auth_headers)
    run_uid = ctx["run"]["run_uid"]
    c_uid = ctx["conflict"]["conflict_uid"]
    mkt_uid = next(r["result_uid"] for r in ctx["results"] if r["agent_key"] == "marketing")

    r = client.post(f"/api/v1/orchestration/runs/{run_uid}/conflicts/{c_uid}/resolve", headers=auth_headers, json={
        "decision_type": "REJECT_AGENT_RESULT",
        "selected_result_uid": mkt_uid,
        "reason": "Rejecting promotion suggestion due to zero stock on hand.",
    })
    assert r.status_code == 200
    assert r.json()["conflict"]["status"] == "RESOLVED"
    assert r.json()["resolution"]["selected_agent_key"] == "marketing"
    assert r.json()["actions_executed"] is False


def test_reanalysis_linkage_attempt_cap_and_depth_limit(client, auth_headers):
    ctx = _seed_conflict_scenario(client, auth_headers)
    run_uid = ctx["run"]["run_uid"]
    c_uid = ctx["conflict"]["conflict_uid"]

    # Invalid conflict ref -> 404
    assert client.post(f"/api/v1/orchestration/runs/{run_uid}/conflicts/bad-uid/reanalyze", headers=auth_headers, json={
        "reason": "Reanalyze missing conflict",
    }).status_code == 404

    # Attempt #1 (executed immediately -> depth 1)
    r1 = client.post(f"/api/v1/orchestration/runs/{run_uid}/conflicts/{c_uid}/reanalyze", headers=auth_headers, json={
        "reason": "Recheck stockout and campaign after manual verification.",
        "execute_immediately": True,
        "idempotency_key": "re-idem-1",
    })
    assert r1.status_code == 201, r1.text
    b1 = r1.json()
    assert b1["reanalysis_request"]["attempt_number"] == 1
    assert b1["reanalysis_request"]["reanalysis_depth"] == 1
    new_run_1 = b1["new_run"]
    assert new_run_1["execution_plan"]["reanalysis_metadata"]["parent_run_uid"] == run_uid

    # Idempotent replay
    r1_rep = client.post(f"/api/v1/orchestration/runs/{run_uid}/conflicts/{c_uid}/reanalyze", headers=auth_headers, json={
        "reason": "Recheck stockout and campaign after manual verification.",
        "idempotency_key": "re-idem-1",
    })
    assert r1_rep.status_code == 201 and r1_rep.json()["idempotent_replay"] is True

    # Attempt #2 succeeds (cap is 2)
    r2 = client.post(f"/api/v1/orchestration/runs/{run_uid}/conflicts/{c_uid}/reanalyze", headers=auth_headers, json={
        "reason": "Second authorized reanalysis attempt.",
        "execute_immediately": False,
    })
    assert r2.status_code == 201
    assert r2.json()["reanalysis_request"]["attempt_number"] == 2

    # Attempt #3 rejected (409)
    r3 = client.post(f"/api/v1/orchestration/runs/{run_uid}/conflicts/{c_uid}/reanalyze", headers=auth_headers, json={
        "reason": "Exceeds max reanalysis attempt limit.",
    })
    assert r3.status_code == 409

    # Depth limit check: if child run also produces conflict, depth 2 allowed and depth 3 blocked!
    child_conflicts = client.get(f"/api/v1/orchestration/runs/{new_run_1['run_uid']}/conflicts", headers=auth_headers).json()["conflicts"]
    assert len(child_conflicts) == 1
    rd2 = client.post(
        f"/api/v1/orchestration/runs/{new_run_1['run_uid']}/conflicts/{child_conflicts[0]['conflict_uid']}/reanalyze",
        headers=auth_headers,
        json={"reason": "Depth 2 reanalysis.", "execute_immediately": True},
    )
    assert rd2.status_code == 201
    assert rd2.json()["reanalysis_request"]["reanalysis_depth"] == 2
    d2_uid = rd2.json()["new_run"]["run_uid"]
    d2_conflicts = client.get(f"/api/v1/orchestration/runs/{d2_uid}/conflicts", headers=auth_headers).json()["conflicts"]
    assert len(d2_conflicts) == 1
    rd3 = client.post(
        f"/api/v1/orchestration/runs/{d2_uid}/conflicts/{d2_conflicts[0]['conflict_uid']}/reanalyze",
        headers=auth_headers,
        json={"reason": "Should be blocked by recursion depth limit."},
    )
    assert rd3.status_code == 409
    assert "recursion depth" in (rd3.json().get("detail") or rd3.json().get("message") or "").lower()

    # Original run results remain intact
    orig_results = client.get(f"/api/v1/orchestration/runs/{run_uid}/results", headers=auth_headers).json()["results"]
    assert len(orig_results) == len(ctx["results"])


def test_action_proposals_bridge_and_safety_boundaries(client, auth_headers):
    ctx = _seed_conflict_scenario(client, auth_headers)
    run_uid = ctx["run"]["run_uid"]
    c_uid = ctx["conflict"]["conflict_uid"]
    inv_uid = next(r["result_uid"] for r in ctx["results"] if r["agent_key"] == "inventory")

    # 1. Unresolved conflict blocks creating a proposal linked to it (409)
    assert client.post(f"/api/v1/orchestration/runs/{run_uid}/proposals", headers=auth_headers, json={
        "source_result_uid": inv_uid,
        "conflict_uid": c_uid,
        "action_type": "internal_notification",
        "payload": {"title": "Alert", "message": "Check stockout", "severity": "high"},
        "business_justification": "Attempt proposal before conflict is resolved.",
        "evidence_refs": [{"source": "inventory", "result_uid": inv_uid}],
    }).status_code == 409

    # Resolve conflict first
    assert client.post(f"/api/v1/orchestration/runs/{run_uid}/conflicts/{c_uid}/resolve", headers=auth_headers, json={
        "decision_type": "SELECT_PREFERRED_RESULT",
        "selected_result_uid": inv_uid,
        "reason": "Prioritize replenishment draft over discount promo.",
    }).status_code == 200

    # 2. Unsupported action type rejected (400)
    assert client.post(f"/api/v1/orchestration/runs/{run_uid}/proposals", headers=auth_headers, json={
        "source_result_uid": inv_uid,
        "action_type": "wire_transfer_funds",
        "payload": {"amount": 99999},
        "business_justification": "Should be rejected because not registered.",
        "evidence_refs": [{"source": "inventory"}],
    }).status_code == 400

    # 3. Malformed payload rejected (400)
    assert client.post(f"/api/v1/orchestration/runs/{run_uid}/proposals", headers=auth_headers, json={
        "source_result_uid": inv_uid,
        "action_type": "purchase_order_draft",
        "payload": {"items": [], "bad_field": 1},
        "business_justification": "Malformed PO payload should be rejected.",
        "evidence_refs": [{"source": "inventory"}],
    }).status_code == 400

    # 4. Missing evidence rejected (422)
    assert client.post(f"/api/v1/orchestration/runs/{run_uid}/proposals", headers=auth_headers, json={
        "source_result_uid": inv_uid,
        "action_type": "internal_notification",
        "payload": {"title": "Alert", "message": "Msg"},
        "business_justification": "Missing evidence should fail validation.",
        "evidence_refs": [],
    }).status_code == 422

    # 5. Unauthorized role for privileged action rejected (outlet_manager cannot propose PO draft -> 403)
    assert client.post(f"/api/v1/orchestration/runs/{run_uid}/proposals", headers=ctx["mgr_a"], json={
        "source_result_uid": inv_uid,
        "action_type": "purchase_order_draft",
        "payload": {"items": [{"product_id": ctx["prod_id"], "quantity": 25, "unit_cost": "150.00"}], "currency": "INR"},
        "business_justification": "Outlet manager attempting privileged PO draft proposal.",
        "evidence_refs": [{"source": "inventory", "result_uid": inv_uid}],
    }).status_code == 403

    # 6. Valid approval-required PO draft proposal enters existing ActionRecord + ApprovalRequest
    po_resp = client.post(f"/api/v1/orchestration/runs/{run_uid}/proposals", headers=auth_headers, json={
        "source_result_uid": inv_uid,
        "conflict_uid": c_uid,
        "action_type": "purchase_order_draft",
        "title": "Replenish Arabica Beans",
        "payload": {"items": [{"product_id": ctx["prod_id"], "quantity": 40, "unit_cost": "150.00"}], "currency": "INR"},
        "business_justification": "Zero units on hand with active demand requires replenishment draft.",
        "evidence_refs": [{"source": "inventory", "result_uid": inv_uid}],
        "idempotency_key": "prop-po-1",
    })
    assert po_resp.status_code == 201, po_resp.text
    po_prop = po_resp.json()
    assert po_prop["status"] == "PENDING_APPROVAL"
    assert po_prop["approval_required"] is True
    assert po_prop["risk_class"] == "high"
    assert po_prop["estimated_cost"] == 6000.0
    assert po_prop["action_record_id"] is not None
    assert po_prop["action_status"] == "pending_approval"
    assert po_prop["approval_request_id"] is not None
    assert po_prop["approval_status"] == "pending"
    assert po_prop["is_executed"] is False

    # 7. Duplicate proposal (same payload hash, no idempotency key) -> 409
    assert client.post(f"/api/v1/orchestration/runs/{run_uid}/proposals", headers=auth_headers, json={
        "source_result_uid": inv_uid,
        "action_type": "purchase_order_draft",
        "payload": {"items": [{"product_id": ctx["prod_id"], "quantity": 40, "unit_cost": "150.00"}], "currency": "INR"},
        "business_justification": "Duplicate PO proposal should be blocked.",
        "evidence_refs": [{"source": "inventory", "result_uid": inv_uid}],
    }).status_code == 409

    # 8. Cross-outlet access blocked on proposal GET
    assert client.get(f"/api/v1/orchestration/proposals/{po_prop['proposal_uid']}", headers=ctx["mgr_b"]).status_code == 403
    assert client.get(f"/api/v1/orchestration/proposals/{po_prop['proposal_uid']}", headers=ctx["mgr_a"]).status_code == 200

    # 9. Valid low-risk proposal enters READY_IN_ACTION_ENGINE (still NOT executed!)
    notif_resp = client.post(f"/api/v1/orchestration/runs/{run_uid}/proposals", headers=ctx["mgr_a"], json={
        "source_result_uid": inv_uid,
        "action_type": "internal_notification",
        "payload": {"title": "Stockout Follow-up", "message": "Track supplier ETA.", "severity": "high"},
        "business_justification": "Notify outlet team while replenishment PO awaits approval.",
        "evidence_refs": [{"source": "inventory", "result_uid": inv_uid}],
    })
    assert notif_resp.status_code == 201
    assert notif_resp.json()["status"] == "READY_IN_ACTION_ENGINE"
    assert notif_resp.json()["is_executed"] is False

    # 10. Confirm ZERO direct business mutations occurred (0 PO drafts created in DB!)
    db = _get_db()
    try:
        assert db.query(PurchaseOrderDraft).count() == 0
        assert db.query(ActionRecord).count() == 2
        assert db.query(ApprovalRequest).count() == 1
        assert db.query(DecisionAuditLog).filter(DecisionAuditLog.entity_type == "orchestration_proposal").count() == 2
    finally:
        db.close()
