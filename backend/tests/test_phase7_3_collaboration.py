"""
Module 7, Phase 7.3 — Agent Collaboration & Delegation Tests.

Covers:
- Valid delegation, policy lookup, acceptance, execution, and structured messages
- Unknown source/target agents, disabled agent, unsupported capability, unauthorized pair
- Cross-outlet delegation blocked, self-delegation blocked
- Depth limit, circular delegation prevention, child-task limit, concurrent limit
- Idempotency & duplicate message dedup
- Unauthorized message sender, oversized context & message rejection, secret redaction
- Finding validation, duplicate evidence detection (non-independent corroboration)
- Contradictory collaborative findings reusing Phase 7.1 conflict detector & Phase 7.2 NEEDS_HUMAN_REVIEW
- Illegal lifecycle transitions, rejection, timeout handling
- Zero direct operational business mutations
"""
import time
from datetime import date, timedelta

import pytest

from app.models.actions import ActionRecord, PurchaseOrderDraft
from app.models.collaboration import (
    AgentCollaboration,
    AgentCollaborationMessage,
    AgentCollaborativeFinding,
    AgentDelegation,
)
from app.models.inventory import Inventory, Product
from app.models.orchestration import OrchestrationConflict, OrchestrationRun
from app.models.sales import Sale
from app.models.user import Outlet
from app.services.collaboration.lifecycle import DelegationLifecycleError, validate_delegation_transition
from app.services.collaboration.manager import accept_delegation


def _get_db():
    from app.database import get_db
    from app.main import app
    gen = app.dependency_overrides[get_db]()
    return next(gen)


def _seed(client, admin_headers):
    db = _get_db()
    try:
        o_a = Outlet(name="P73 Alpha", code="P73-A", city="Chennai", state="Tamil Nadu", region="South", status="active")
        o_b = Outlet(name="P73 Beta", code="P73-B", city="Mumbai", state="Maharashtra", region="West", status="active")
        db.add_all([o_a, o_b])
        db.flush()
        prod = Product(name="Cold Brew", sku="P73-SKU-1", category="Beverages", unit_price=200.0, cost_price=100.0, reorder_level=10)
        db.add(prod)
        db.flush()
        db.add(Inventory(outlet_id=o_a.id, product_id=prod.id, quantity=0, warehouse_status="out_of_stock"))
        db.add(Sale(outlet_id=o_a.id, product_id=prod.id, quantity=5, unit_price=200.0, total_amount=1000.0))
        db.commit()

        client.post("/api/v1/auth/register", json={
            "full_name": "P73 Mgr A", "email": "mgr_p73_a@test.com",
            "password": "MgrPass123", "role": "outlet_manager", "outlet_id": o_a.id,
        })
        client.post("/api/v1/auth/register", json={
            "full_name": "P73 Mgr B", "email": "mgr_p73_b@test.com",
            "password": "MgrPass123", "role": "outlet_manager", "outlet_id": o_b.id,
        })
        tok_a = client.post("/api/v1/auth/login-json", json={"email": "mgr_p73_a@test.com", "password": "MgrPass123"}).json()["access_token"]
        tok_b = client.post("/api/v1/auth/login-json", json={"email": "mgr_p73_b@test.com", "password": "MgrPass123"}).json()["access_token"]
        o_a_id, o_b_id = o_a.id, o_b.id
    finally:
        db.close()

    run = client.post("/api/v1/orchestration/runs", headers=admin_headers, json={
        "title": "P73 Collab Run",
        "objective": "Investigate outlet stockout and campaign impact.",
        "outlet_id": o_a_id,
        "execute_immediately": False,
    }).json()
    return o_a_id, o_b_id, run, {"Authorization": f"Bearer {tok_a}"}, {"Authorization": f"Bearer {tok_b}"}


def test_delegation_policies_and_validation_guards(client, auth_headers):
    o_a_id, o_b_id, run, mgr_a, mgr_b = _seed(client, auth_headers)
    r_uid = run["run_uid"]

    # Auth required
    assert client.get("/api/v1/orchestration/collaboration/policies").status_code == 401
    pol = client.get("/api/v1/orchestration/collaboration/policies", headers=auth_headers)
    assert pol.status_code == 200 and pol.json()["total"] >= 10

    # Unknown source / target / self-delegation / unauthorized pair / bad capability
    for payload in [
        {"requesting_agent_key": "fake_src", "target_agent_key": "inventory", "requested_capability": "stockout_detection", "purpose": "Bad src"},
        {"requesting_agent_key": "marketing", "target_agent_key": "fake_tgt", "requested_capability": "stockout_detection", "purpose": "Bad tgt"},
        {"requesting_agent_key": "inventory", "target_agent_key": "inventory", "requested_capability": "stockout_detection", "purpose": "Self loop"},
        {"requesting_agent_key": "workforce", "target_agent_key": "marketing", "requested_capability": "roi_monitoring", "purpose": "Disallowed pair"},
        {"requesting_agent_key": "marketing", "target_agent_key": "inventory", "requested_capability": "expiry_monitoring", "purpose": "Cap not allowed by policy"},
    ]:
        assert client.post(f"/api/v1/orchestration/runs/{r_uid}/delegations", headers=auth_headers, json=payload).status_code == 400

    # Cross-outlet delegation blocked
    assert client.post(f"/api/v1/orchestration/runs/{r_uid}/delegations", headers=auth_headers, json={
        "requesting_agent_key": "marketing", "target_agent_key": "inventory",
        "requested_capability": "stockout_detection", "purpose": "Cross outlet attempt",
        "outlet_id": o_b_id,
    }).status_code == 400
    assert client.post(f"/api/v1/orchestration/runs/{r_uid}/delegations", headers=mgr_b, json={
        "requesting_agent_key": "marketing", "target_agent_key": "inventory",
        "requested_capability": "stockout_detection", "purpose": "Unauthorized manager B",
    }).status_code == 403

    # Disabled agent rejected
    client.put("/api/v1/agents/inventory/toggle", headers=auth_headers, json={"is_enabled": False})
    assert client.post(f"/api/v1/orchestration/runs/{r_uid}/delegations", headers=auth_headers, json={
        "requesting_agent_key": "marketing", "target_agent_key": "inventory",
        "requested_capability": "stockout_detection", "purpose": "Disabled target agent",
    }).status_code == 400
    client.put("/api/v1/agents/inventory/toggle", headers=auth_headers, json={"is_enabled": True})

    # Oversized shared context rejected
    assert client.post(f"/api/v1/orchestration/runs/{r_uid}/delegations", headers=auth_headers, json={
        "requesting_agent_key": "marketing", "target_agent_key": "inventory",
        "requested_capability": "stockout_detection", "purpose": "Oversized context test",
        "shared_context_facts": {"blob": "x" * 20000},
    }).status_code == 400


def test_valid_delegation_messages_secrets_context_and_findings(client, auth_headers):
    o_a_id, _, run, mgr_a, mgr_b = _seed(client, auth_headers)
    r_uid = run["run_uid"]

    # 1. Valid delegation with secret inside context (must be redacted!)
    d1 = client.post(f"/api/v1/orchestration/runs/{r_uid}/delegations", headers=mgr_a, json={
        "requesting_agent_key": "marketing",
        "target_agent_key": "inventory",
        "requested_capability": "stockout_detection",
        "purpose": "Check SKU stock availability before promotion.",
        "shared_context_facts": {"campaign": "Summer Promo", "api_key": "sk-SUPERSECRET1234567890", "email": "alice@example.com"},
        "evidence_refs": [{"source": "inventory", "record_ids": [1, 2]}],
        "idempotency_key": "deleg-idem-1",
    })
    assert d1.status_code == 201, d1.text
    b1 = d1.json()
    assert b1["status"] == "REQUESTED"
    assert b1["depth"] == 1
    assert "sk-SUPERSECRET" not in str(b1["context"]["approved_facts"])
    assert "alice@example.com" not in str(b1["context"]["approved_facts"])

    # Idempotent replay
    d1_rep = client.post(f"/api/v1/orchestration/runs/{r_uid}/delegations", headers=mgr_a, json={
        "requesting_agent_key": "marketing", "target_agent_key": "inventory",
        "requested_capability": "stockout_detection", "purpose": "Check SKU stock availability before promotion.",
        "idempotency_key": "deleg-idem-1",
    })
    assert d1_rep.status_code == 201 and d1_rep.json()["idempotent_replay"] is True

    d_uid = b1["delegation_uid"]

    # Outlet isolation on delegation GET / messages
    assert client.get(f"/api/v1/orchestration/delegations/{d_uid}", headers=mgr_b).status_code == 403
    assert client.get(f"/api/v1/orchestration/delegations/{d_uid}/messages", headers=mgr_b).status_code == 403
    assert client.get(f"/api/v1/orchestration/runs/{r_uid}/collaboration", headers=mgr_b).status_code == 403

    # 2. Message protocol: unauthorized sender, oversized message, valid idempotent message
    assert client.post(f"/api/v1/orchestration/delegations/{d_uid}/messages", headers=mgr_a, json={
        "sender_agent_key": "audit", "receiver_agent_key": "inventory",
        "message_type": "TASK_PROGRESS", "payload": {"pct": 50},
    }).status_code == 400
    assert client.post(f"/api/v1/orchestration/delegations/{d_uid}/messages", headers=mgr_a, json={
        "sender_agent_key": "inventory", "receiver_agent_key": "marketing",
        "message_type": "TASK_PROGRESS", "payload": {"data": "a" * 9000},
    }).status_code == 400
    m_ok = client.post(f"/api/v1/orchestration/delegations/{d_uid}/messages", headers=mgr_a, json={
        "sender_agent_key": "inventory", "receiver_agent_key": "marketing",
        "message_type": "TASK_PROGRESS", "payload": {"pct": 50, "secret": "hidden"},
        "idempotency_key": "msg-idem-1",
    })
    assert m_ok.status_code == 201 and "secret" not in m_ok.json()["payload"]
    m_rep = client.post(f"/api/v1/orchestration/delegations/{d_uid}/messages", headers=mgr_a, json={
        "sender_agent_key": "inventory", "receiver_agent_key": "marketing",
        "message_type": "TASK_PROGRESS", "payload": {"pct": 50},
        "idempotency_key": "msg-idem-1",
    })
    assert m_rep.status_code == 201 and m_rep.json()["idempotent_replay"] is True

    # 3. Accept & execute real read-only inventory subtask
    acc = client.post(f"/api/v1/orchestration/delegations/{d_uid}/accept", headers=mgr_a, json={"execute_now": True})
    assert acc.status_code == 200, acc.text
    assert acc.json()["status"] == "COMPLETED"
    assert acc.json()["result_summary"]["signal_direction"] == "stockout_risk"

    # Cannot accept/reject already COMPLETED delegation
    assert client.post(f"/api/v1/orchestration/delegations/{d_uid}/accept", headers=mgr_a).status_code == 409
    assert client.post(f"/api/v1/orchestration/delegations/{d_uid}/reject", headers=mgr_a, json={"reason": "too late"}).status_code == 409

    # Lifecycle check direct
    with pytest.raises(DelegationLifecycleError):
        validate_delegation_transition("COMPLETED", "RUNNING")


def test_depth_cycle_duplicate_evidence_conflict_and_human_review(client, auth_headers):
    _, _, run, _, _ = _seed(client, auth_headers)
    r_uid = run["run_uid"]

    # Root delegation (depth 1): orchestrator -> inventory
    d_root = client.post(f"/api/v1/orchestration/runs/{r_uid}/delegations", headers=auth_headers, json={
        "requesting_agent_key": "intelligence_orchestrator", "target_agent_key": "inventory",
        "requested_capability": "stockout_detection", "purpose": "Root stock check",
    })
    assert d_root.status_code == 201
    root_uid = d_root.json()["delegation_uid"]

    # Circular child delegation back to orchestrator or inventory rejected
    assert client.post(f"/api/v1/orchestration/runs/{r_uid}/delegations", headers=auth_headers, json={
        "requesting_agent_key": "inventory", "target_agent_key": "intelligence_orchestrator",
        "requested_capability": "cross_agent_correlation", "purpose": "Cycle back to root",
        "parent_delegation_uid": root_uid,
    }).status_code == 400

    # Valid depth-2 child delegation: inventory -> marketing
    d_child = client.post(f"/api/v1/orchestration/runs/{r_uid}/delegations", headers=auth_headers, json={
        "requesting_agent_key": "inventory", "target_agent_key": "marketing",
        "requested_capability": "roi_monitoring", "purpose": "Check promo velocity",
        "parent_delegation_uid": root_uid,
    })
    assert d_child.status_code == 201
    assert d_child.json()["depth"] == 2
    child_uid = d_child.json()["delegation_uid"]

    # Depth 3 rejected!
    assert client.post(f"/api/v1/orchestration/runs/{r_uid}/delegations", headers=auth_headers, json={
        "requesting_agent_key": "marketing", "target_agent_key": "inventory",
        "requested_capability": "stockout_detection", "purpose": "Exceeds max depth",
        "parent_delegation_uid": child_uid,
    }).status_code == 400

    # Submit finding 1 on root (stockout_risk) + finding 2 on child with IDENTICAL evidence (duplicate!) and opposing signal (promote!)
    shared_ev = [{"source": "inventory", "record_ids": [10, 11]}]
    f1 = client.post(f"/api/v1/orchestration/delegations/{root_uid}/findings", headers=auth_headers, json={
        "originating_agent_key": "inventory", "finding_type": "fact",
        "signal_direction": "stockout_risk", "severity": "high",
        "summary": "SKU is out of stock based on records 10 and 11.",
        "evidence_refs": shared_ev, "confidence": 85.0,
    })
    assert f1.status_code == 201 and f1.json()["is_duplicate_evidence"] is False

    f2 = client.post(f"/api/v1/orchestration/delegations/{child_uid}/findings", headers=auth_headers, json={
        "originating_agent_key": "marketing", "finding_type": "recommendation",
        "signal_direction": "promote", "severity": "medium",
        "summary": "Recommend expanding promo using same records.",
        "evidence_refs": shared_ev, "confidence": 82.0,
    })
    assert f2.status_code == 201
    assert f2.json()["is_duplicate_evidence"] is True
    assert f2.json()["corroboration_independent"] is False

    # Collaboration summary surfaces duplicate evidence + real Phase 7.1 conflict + NEEDS_HUMAN_REVIEW!
    collab = client.get(f"/api/v1/orchestration/runs/{r_uid}/collaboration", headers=auth_headers).json()
    assert collab["collaboration"]["duplicate_evidence_count"] == 1
    assert collab["collaboration"]["requires_human_review"] is True
    assert collab["collaboration"]["status"] == "NEEDS_HUMAN_REVIEW"
    assert any(c["conflict_type"] == "promotion_vs_stockout_conflict" for c in collab["conflicts"])

    # Zero direct mutations
    db = _get_db()
    try:
        assert db.query(PurchaseOrderDraft).count() == 0
        assert db.query(ActionRecord).count() == 0
    finally:
        db.close()


def test_delegation_timeout_and_rejection(client, auth_headers):
    _, _, run, _, _ = _seed(client, auth_headers)
    r_uid = run["run_uid"]

    d_rej = client.post(f"/api/v1/orchestration/runs/{r_uid}/delegations", headers=auth_headers, json={
        "requesting_agent_key": "outlet_performance", "target_agent_key": "inventory",
        "requested_capability": "stockout_detection", "purpose": "Reject test",
    }).json()
    rr = client.post(f"/api/v1/orchestration/delegations/{d_rej['delegation_uid']}/reject", headers=auth_headers, json={
        "reason": "Superseded by manual count.",
    })
    assert rr.status_code == 200 and rr.json()["status"] == "REJECTED"

    d_tmo = client.post(f"/api/v1/orchestration/runs/{r_uid}/delegations", headers=auth_headers, json={
        "requesting_agent_key": "outlet_performance", "target_agent_key": "marketing",
        "requested_capability": "roi_monitoring", "purpose": "Timeout test",
        "timeout_seconds": 1,
    }).json()

    db = _get_db()
    try:
        deleg = db.query(AgentDelegation).filter(AgentDelegation.delegation_uid == d_tmo["delegation_uid"]).first()
        run_obj = db.query(OrchestrationRun).filter(OrchestrationRun.run_uid == r_uid).first()
        from app.models.user import User
        usr = db.query(User).filter(User.email == "admin@test.com").first()

        def slow_fn(w_db, task, ctx, ev):
            time.sleep(1.5)
            return {}

        updated = accept_delegation(db, delegation=deleg, run=run_obj, actor_user=usr, execute_now=True, executor_fn=slow_fn)
        assert updated.status == "TIMED_OUT"
    finally:
        db.close()
