"""
Module 7, Phase 7.6 — Agent Performance Evaluation & Governance Tests.

Covers:
- Empty agent history -> INSUFFICIENT_DATA, overall_score=None, percentages=None
- Sufficient real history -> SUFFICIENT, reproducible scores, run comparison delta
- Idempotent evaluation replay
- Direct transitions (ACTIVE <-> MONITORED <-> RESTRICTED), direct SUSPENDED/RETIRED blocked
- Request/approve workflow with self-approval blocked (403) & role enforcement (403)
- Suspension automatically cancels queued PENDING orchestration tasks
- Suspended agent blocked in orchestration planning, delegation, and background run_agent()
- Restricted agent capability allowlist enforced
- Retirement is terminal (illegal transitions -> 409) & preserves historical records
- Outlet isolation (403), immutable audit trail + DecisionAuditLog, zero PO drafts
"""
from app.agents.runtime import run_agent
from app.models.actions import ActionRecord, PurchaseOrderDraft
from app.models.agents import AgentExecution
from app.models.governance import DecisionAuditLog
from app.models.governance_eval import (
    AgentEvaluationResult,
    AgentEvaluationRun,
    AgentGovernanceAuditEvent,
    AgentGovernanceRequest,
    AgentGovernanceState,
)
from app.models.orchestration import OrchestrationTask
from app.models.user import Outlet


def _get_db():
    from app.database import get_db
    from app.main import app
    gen = app.dependency_overrides[get_db]()
    return next(gen)


def _login(client, email, password):
    r = client.post("/api/v1/auth/login-json", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _seed(client):
    db = _get_db()
    try:
        o_a = Outlet(name="P76 Alpha", code="P76-A", city="Chennai", state="Tamil Nadu", region="South", status="active")
        o_b = Outlet(name="P76 Beta", code="P76-B", city="Mumbai", state="Maharashtra", region="West", status="active")
        db.add_all([o_a, o_b])
        db.commit()
        o_a_id, o_b_id = o_a.id, o_b.id
    finally:
        db.close()

    client.post("/api/v1/auth/register", json={
        "full_name": "P76 Regional", "email": "reg_p76@test.com",
        "password": "RegPass123", "role": "regional_manager", "region": "South",
    })
    client.post("/api/v1/auth/register", json={
        "full_name": "P76 Mgr B", "email": "mgr_p76_b@test.com",
        "password": "MgrPass123", "role": "outlet_manager", "outlet_id": o_b_id,
    })
    return (
        o_a_id,
        o_b_id,
        _login(client, "reg_p76@test.com", "RegPass123"),
        _login(client, "mgr_p76_b@test.com", "MgrPass123"),
    )


def test_evaluation_empty_sufficient_reproducible_and_compare(client, auth_headers):
    o_a_id, _, _, mgr_b = _seed(client)

    # Auth required
    assert client.get("/api/v1/orchestration/governance/overview").status_code == 401

    # Empty history -> INSUFFICIENT_DATA, NEVER fabricated score!
    e0 = client.post("/api/v1/orchestration/governance/evaluations", headers=auth_headers, json={
        "scope_type": "system", "window_days": 30, "idempotency_key": "p76-eval-empty",
    })
    assert e0.status_code == 201, e0.text
    b0 = e0.json()
    assert b0["evaluation"]["status"] == "INSUFFICIENT_DATA"
    assert all(r["overall_score"] is None for r in b0["results"])
    assert all(r["operational"]["task_success_rate_pct"] is None for r in b0["results"])

    # Idempotent replay
    e0_rep = client.post("/api/v1/orchestration/governance/evaluations", headers=auth_headers, json={
        "scope_type": "system", "window_days": 30, "idempotency_key": "p76-eval-empty",
    })
    assert e0_rep.status_code == 201 and e0_rep.json()["idempotent_replay"] is True

    # Seed 4 real executions for inventory (3 succeeded, 1 failed -> 75% task success)
    db = _get_db()
    try:
        for i, st in enumerate(("succeeded", "succeeded", "succeeded", "failed"), start=1):
            db.add(AgentExecution(
                agent_key="inventory", trigger_type="manual", correlation_id=f"corr-{i}",
                outlet_id=o_a_id, status=st, attempt=1, duration_ms=100.0, analysis_method="deterministic_rules",
            ))
        db.commit()
    finally:
        db.close()

    e1 = client.post("/api/v1/orchestration/governance/evaluations", headers=auth_headers, json={
        "scope_type": "agent", "agent_key": "inventory", "outlet_id": o_a_id, "window_days": 30,
    })
    assert e1.status_code == 201, e1.text
    res1 = e1.json()["results"][0]
    assert res1["evidence_status"] == "SUFFICIENT"
    assert res1["overall_score"] == 75.0
    assert res1["operational"]["task_success_rate_pct"] == 75.0

    # Compare run 0 vs run 1
    cmp_r = client.get(
        f"/api/v1/orchestration/governance/evaluations/compare?run_a={b0['evaluation']['eval_run_uid']}&run_b={e1.json()['evaluation']['eval_run_uid']}",
        headers=auth_headers,
    )
    assert cmp_r.status_code == 200
    inv_cmp = next(c for c in cmp_r.json()["comparisons"] if c["agent_key"] == "inventory")
    assert inv_cmp["score_a"] is None and inv_cmp["score_b"] == 75.0

    # Outlet isolation: mgr_b cannot inspect outlet_a eval run
    assert client.get(
        f"/api/v1/orchestration/governance/evaluations/{e1.json()['evaluation']['eval_run_uid']}",
        headers=mgr_b,
    ).status_code == 403


def test_governance_lifecycle_approvals_enforcement_and_retirement(client, auth_headers):
    o_a_id, _, reg, mgr_b = _seed(client)

    # Unauthorized role cannot request or update governance
    assert client.post("/api/v1/orchestration/governance/states/inventory", headers=mgr_b, json={
        "target_status": "MONITORED", "reason": "Unauthorized attempt",
    }).status_code == 403
    assert client.post("/api/v1/orchestration/governance/requests", headers=mgr_b, json={
        "agent_key": "inventory", "requested_status": "SUSPENDED", "reason": "Unauthorized request",
    }).status_code == 403

    # Direct transition to SUSPENDED/RETIRED blocked (approval workflow mandatory!)
    assert client.post("/api/v1/orchestration/governance/states/inventory", headers=auth_headers, json={
        "target_status": "SUSPENDED", "reason": "Direct suspend must fail",
    }).status_code == 400

    # Direct transition to RESTRICTED blocking stockout_detection
    rs = client.post("/api/v1/orchestration/governance/states/inventory", headers=auth_headers, json={
        "target_status": "RESTRICTED",
        "reason": "Temporarily restrict stockout capability",
        "restrictions": {"blocked_capabilities": ["stockout_detection"]},
    })
    assert rs.status_code == 200 and rs.json()["lifecycle_status"] == "RESTRICTED"

    # Restricted agent blocked in orchestration planning for blocked capability
    plan_blk = client.post("/api/v1/orchestration/runs", headers=auth_headers, json={
        "title": "Blocked Stockout Check",
        "objective": "Verify restricted capability enforcement.",
        "outlet_id": o_a_id,
        "tasks": [{
            "task_key": "inv_1", "title": "Inv Check", "task_type": "inventory_analysis",
            "agent_key": "inventory", "required_capabilities": ["stockout_detection"],
        }],
        "execute_immediately": False,
    })
    assert plan_blk.status_code in (400, 409)

    # Create a valid orchestration run with a queued PENDING marketing task to verify cancellation on suspension
    run_resp = client.post("/api/v1/orchestration/runs", headers=auth_headers, json={
        "title": "Queued Mkt Run",
        "objective": "Verify pending task cancellation on suspend.",
        "outlet_id": o_a_id,
        "tasks": [{
            "task_key": "mkt_1", "title": "Mkt Check", "task_type": "marketing_analysis",
            "agent_key": "marketing", "required_capabilities": ["roi_monitoring"],
        }],
        "execute_immediately": False,
    })
    assert run_resp.status_code == 201, run_resp.text
    run_uid = run_resp.json()["run_uid"]

    # Regional manager requests SUSPENDED on marketing -> admin tries self-approval (if admin requested) vs independent approval
    req_admin = client.post("/api/v1/orchestration/governance/requests", headers=auth_headers, json={
        "agent_key": "marketing", "requested_status": "SUSPENDED",
        "outlet_id": o_a_id, "reason": "Self approval test",
    }).json()
    assert client.post(
        f"/api/v1/orchestration/governance/requests/{req_admin['request_uid']}/approve",
        headers=auth_headers, json={"reason": "Self approve must fail"},
    ).status_code == 403

    req_reg = client.post("/api/v1/orchestration/governance/requests", headers=reg, json={
        "agent_key": "marketing", "requested_status": "SUSPENDED",
        "outlet_id": o_a_id, "reason": "Repeated policy warnings",
    })
    assert req_reg.status_code == 201
    ap = client.post(
        f"/api/v1/orchestration/governance/requests/{req_reg.json()['request_uid']}/approve",
        headers=auth_headers, json={"reason": "Confirmed by admin review"},
    )
    assert ap.status_code == 200, ap.text
    assert ap.json()["state"]["lifecycle_status"] == "SUSPENDED"
    assert ap.json()["cancelled_queued_tasks"] == 1

    # Confirm queued task is now CANCELLED
    db = _get_db()
    try:
        t = db.query(OrchestrationTask).filter(OrchestrationTask.assigned_agent_key == "marketing").first()
        assert t and t.status == "CANCELLED"
        # Confirm runtime background execution is ALSO blocked!
        ex = run_agent(db, "marketing", trigger_type="scheduled", outlet_id=o_a_id)
        assert ex.status == "failed" and "SUSPENDED" in (ex.error_message or "")
    finally:
        db.close()

    # Suspended agent blocked in delegation!
    deleg_blk = client.post(f"/api/v1/orchestration/runs/{run_uid}/delegations", headers=auth_headers, json={
        "requesting_agent_key": "intelligence_orchestrator",
        "target_agent_key": "marketing",
        "requested_capability": "roi_monitoring",
        "purpose": "Should fail while suspended",
    })
    assert deleg_blk.status_code == 409

    # Retire audit agent via request + independent approval -> terminal!
    r_ret = client.post("/api/v1/orchestration/governance/requests", headers=reg, json={
        "agent_key": "audit", "requested_status": "RETIRED",
        "outlet_id": o_a_id, "reason": "Decommissioning test agent",
    }).json()
    ap_ret = client.post(
        f"/api/v1/orchestration/governance/requests/{r_ret['request_uid']}/approve",
        headers=auth_headers, json={"reason": "Retirement approved"},
    )
    assert ap_ret.status_code == 200 and ap_ret.json()["state"]["lifecycle_status"] == "RETIRED"

    # Cannot transition out of RETIRED (terminal state!)
    assert client.post("/api/v1/orchestration/governance/states/audit", headers=auth_headers, json={
        "target_status": "ACTIVE", "reason": "Cannot resurrect retired agent",
    }).status_code == 409

    # Audit & zero operational mutations check
    db = _get_db()
    try:
        assert db.query(AgentGovernanceAuditEvent).count() >= 5
        assert db.query(DecisionAuditLog).filter(DecisionAuditLog.entity_type == "agent_governance").count() >= 5
        assert db.query(PurchaseOrderDraft).count() == 0
        assert db.query(ActionRecord).count() == 0
    finally:
        db.close()
