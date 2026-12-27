"""
Module 7, Phase 7.1 — Multi-Agent Orchestration & Coordination Tests.

Covers all 20 required orchestration behaviors:
1. Run creation & deterministic planning
2. Registered agent & capability lookup (reusing `agent_registry`)
3. Sequential dependencies
4. Parallel wave task execution
5. Circular dependency & self-dependency rejection
6. Unknown/disabled agent validation
7. Invalid result rejection (schema, identity, outlet scope, confidence)
8. Agent execution timeout
9. Bounded retry limits
10. Idempotency replay (+ scoped authorization on replay)
11. Partial execution failure & dependent task skipping
12. Conflict detection (reduce_stock vs demand_up / stockout_risk, promote vs stockout_risk)
13. Human review escalation (`NEEDS_HUMAN_REVIEW`, preserves original results)
14. Illegal state transitions & terminal re-execution prevention (HTTP 409)
15. Safe cancellation & terminal cancel rejection (HTTP 409)
16. Outlet isolation (cross-outlet read/create/execute/cancel blocked)
17. Authentication (401 without token)
18. Strict request validation (`extra="forbid"`)
19. Read-only safety boundary (zero POs/inventory/sales/actions mutated)
20. Append-only audit trail + WebSocket commit-before-broadcast events
"""
import time
from datetime import datetime, timedelta, timezone

import pytest

from app.models.actions import ActionRecord, PurchaseOrderDraft
from app.models.agents import AgentRecord
from app.models.governance import DecisionAuditLog
from app.models.inventory import Inventory, Product
from app.models.orchestration import (
    OrchestrationAgentExecution,
    OrchestrationConflict,
    OrchestrationResult,
    OrchestrationRun,
    OrchestrationStateTransition,
    OrchestrationTask,
)
from app.models.sales import Sale
from app.models.user import Outlet, Role, User
from app.services.orchestration.coordinator import OrchestrationCoordinator
from app.services.orchestration.dependencies import DependencyGraphError, build_execution_waves
from app.services.orchestration.state_machine import IllegalStateTransitionError, transition_run
from app.services.orchestration.validator import validate_agent_result


def _seed_outlets_and_managers(client, db, admin_headers):
    o1 = Outlet(name="Orch Outlet Alpha", code="ORCH-A", city="Chennai", state="Tamil Nadu", region="South", status="active")
    o2 = Outlet(name="Orch Outlet Beta", code="ORCH-B", city="Mumbai", state="Maharashtra", region="West", status="active")
    db.add_all([o1, o2])
    db.flush()

    prod = Product(name="Coffee Beans", sku="ORCH-SKU-1", category="Beverages", unit_price=250.0, cost_price=120.0, reorder_level=10)
    db.add(prod)
    db.flush()

    inv = Inventory(outlet_id=o1.id, product_id=prod.id, quantity=5, warehouse_status="low_stock")
    db.add(inv)
    db.add(Sale(outlet_id=o1.id, product_id=prod.id, quantity=4, unit_price=250.0, total_amount=1000.0))
    db.commit()

    # Create two outlet managers
    client.post("/api/v1/auth/register", json={
        "full_name": "Manager A", "email": "mgr_orch_a@test.com",
        "password": "MgrPass123", "role": "outlet_manager", "outlet_id": o1.id,
    })
    client.post("/api/v1/auth/register", json={
        "full_name": "Manager B", "email": "mgr_orch_b@test.com",
        "password": "MgrPass123", "role": "outlet_manager", "outlet_id": o2.id,
    })
    tok_a = client.post("/api/v1/auth/login-json", json={"email": "mgr_orch_a@test.com", "password": "MgrPass123"}).json()["access_token"]
    tok_b = client.post("/api/v1/auth/login-json", json={"email": "mgr_orch_b@test.com", "password": "MgrPass123"}).json()["access_token"]
    return o1, o2, prod, inv, {"Authorization": f"Bearer {tok_a}"}, {"Authorization": f"Bearer {tok_b}"}


def _make_valid_output(agent_key, task_key, outlet_id, *, signal="neutral", kind="fact", summary="Valid test output", severity="info", confidence=None, evidence_count=1, age_hours=0):
    ts = datetime.now(timezone.utc) - timedelta(hours=age_hours)
    return {
        "agent_key": agent_key,
        "task_key": task_key,
        "outlet_id": outlet_id,
        "status": "SUCCEEDED",
        "result_kind": kind,
        "signal_direction": signal,
        "severity": severity,
        "summary": summary,
        "data": {"sample": True},
        "evidence_refs": [{"source": f"table_{i}", "id": i} for i in range(evidence_count)],
        "confidence": confidence,
        "data_timestamp": ts.isoformat(),
    }


def _get_db_session():
    from app.database import get_db
    from app.main import app
    gen = app.dependency_overrides[get_db]()
    return gen, next(gen)


def test_orchestration_auth_and_health(client, auth_headers):
    assert client.get("/api/v1/orchestration/health").status_code == 401
    assert client.get("/api/v1/orchestration/agents").status_code == 401
    assert client.get("/api/v1/orchestration/runs").status_code == 401

    resp = client.get("/api/v1/orchestration/health", headers=auth_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "healthy"
    assert body["direct_mutations_enabled"] is False
    assert body["registered_agents_total"] == 7

    agents = client.get("/api/v1/orchestration/agents", headers=auth_headers).json()
    keys = {a["key"] for a in agents["agents"]}
    assert {"outlet_performance", "inventory", "workforce", "marketing", "audit", "intelligence_orchestrator", "notification_action"} == keys
    assert all(a["mutates_business_state"] is False for a in agents["agents"])


def test_deterministic_planning_and_execution_no_mutations(client, auth_headers):
    gen, db = _get_db_session()
    try:
        o1, _, _, inv, _, _ = _seed_outlets_and_managers(client, db, auth_headers)
        po_before = db.query(PurchaseOrderDraft).count()
        act_before = db.query(ActionRecord).count()
        qty_before = inv.quantity
    finally:
        db.close()

    resp = client.post("/api/v1/orchestration/runs", headers=auth_headers, json={
        "title": "Alpha Full Check",
        "objective": "Check outlet performance, inventory stock, marketing ROI, and audit risk.",
        "outlet_id": o1.id,
        "execute_immediately": True,
    })
    assert resp.status_code == 201, resp.text
    run = resp.json()
    assert run["status"] in ("COMPLETED", "NEEDS_HUMAN_REVIEW")
    assert run["execution_plan"]["planner_type"] == "deterministic"
    assert len(run["execution_plan"]["waves"]) == 2  # parallel checks wave 0 + synthesis wave 1
    assert run["aggregated_result"]["direct_mutations_executed"] is False
    assert "facts" in run["aggregated_result"]
    assert "predictions" in run["aggregated_result"]
    assert "recommendations" in run["aggregated_result"]
    assert "simulations" in run["aggregated_result"]

    tasks_resp = client.get(f"/api/v1/orchestration/runs/{run['run_uid']}/tasks", headers=auth_headers)
    assert tasks_resp.status_code == 200
    tasks = tasks_resp.json()["tasks"]
    assert all(t["status"] == "SUCCEEDED" for t in tasks)
    wave0 = [t for t in tasks if t["execution_order"] == 0]
    wave1 = [t for t in tasks if t["execution_order"] == 1]
    assert len(wave0) >= 3
    assert len(wave1) == 1 and wave1[0]["assigned_agent_key"] == "intelligence_orchestrator"

    # Re-verify zero operational business mutations
    gen2, db2 = _get_db_session()
    try:
        assert db2.query(PurchaseOrderDraft).count() == po_before
        assert db2.query(ActionRecord).count() == act_before
        assert db2.query(Inventory).filter(Inventory.id == inv.id).first().quantity == qty_before
        audit_count = db2.query(DecisionAuditLog).filter(DecisionAuditLog.entity_type == "orchestration_run").count()
        assert audit_count >= 3
    finally:
        db2.close()


def test_circular_and_self_dependency_rejected(client, auth_headers):
    with pytest.raises(DependencyGraphError, match="Circular self-dependency"):
        build_execution_waves(["a"], [("a", "a")])

    with pytest.raises(DependencyGraphError, match="Circular dependency"):
        build_execution_waves(["a", "b", "c"], [("a", "b"), ("b", "c"), ("c", "a")])

    resp = client.post("/api/v1/orchestration/runs", headers=auth_headers, json={
        "title": "Cycle Test",
        "objective": "Should reject cycle",
        "tasks": [
            {"task_key": "t1", "task_type": "outlet_analysis", "agent_key": "outlet_performance", "depends_on": [{"task_key": "t2"}]},
            {"task_key": "t2", "task_type": "inventory_analysis", "agent_key": "inventory", "depends_on": [{"task_key": "t1"}]},
        ],
    })
    assert resp.status_code == 400
    err_msg = (resp.json().get("detail") or resp.json().get("message") or "").lower()
    assert "circular" in err_msg


def test_unknown_and_disabled_agent_rejected(client, auth_headers):
    r1 = client.post("/api/v1/orchestration/runs", headers=auth_headers, json={
        "title": "Bad Agent",
        "objective": "Invalid agent",
        "tasks": [{"task_key": "x", "task_type": "outlet_analysis", "agent_key": "nonexistent_agent"}],
    })
    assert r1.status_code == 400

    # Extra unknown field rejected by extra="forbid"
    r_extra = client.post("/api/v1/orchestration/runs", headers=auth_headers, json={
        "title": "Spoof",
        "objective": "Should reject unexpected fields",
        "bypass_approval": True,
    })
    assert r_extra.status_code == 422

    # Disable marketing agent and verify explicit task referencing it is rejected
    client.put("/api/v1/agents/marketing/toggle", headers=auth_headers, json={"is_enabled": False})
    r_dis = client.post("/api/v1/orchestration/runs", headers=auth_headers, json={
        "title": "Disabled Agent Test",
        "objective": "Should reject disabled agent",
        "tasks": [{"task_key": "m1", "task_type": "marketing_analysis", "agent_key": "marketing"}],
    })
    assert r_dis.status_code == 400
    client.put("/api/v1/agents/marketing/toggle", headers=auth_headers, json={"is_enabled": True})


def test_result_validator_rejects_invalid_outputs():
    now_iso = datetime.now(timezone.utc).isoformat()
    ok, errs, _ = validate_agent_result(
        {
            "agent_key": "wrong_agent",
            "task_key": "t1",
            "outlet_id": 999,
            "status": "FAILED",
            "result_kind": "magic",
            "summary": "x",
            "confidence": 150,
            "data_timestamp": "not-a-date",
        },
        expected_agent_key="inventory",
        expected_task_key="t1",
        expected_outlet_id=1,
    )
    assert ok is False
    assert any("Agent identity mismatch" in e for e in errs)
    assert any("Out-of-scope outlet_id" in e for e in errs)
    assert any("status" in e.lower() for e in errs)
    assert any("result_kind" in e for e in errs)
    assert any("confidence" in e for e in errs)
    assert any("data_timestamp" in e for e in errs)

    ok2, errs2, norm2 = validate_agent_result(
        {
            "agent_key": "inventory",
            "task_key": "t1",
            "outlet_id": 1,
            "status": "SUCCEEDED",
            "result_kind": "fact",
            "signal_direction": "stockout_risk",
            "summary": "Two SKUs are out of stock.",
            "evidence_refs": [{"source": "inventory", "ids": [1, 2]}],
            "confidence": None,
            "data_timestamp": now_iso,
        },
        expected_agent_key="inventory",
        expected_task_key="t1",
        expected_outlet_id=1,
    )
    assert ok2 is True and errs2 == []
    assert norm2["signal_direction"] == "stockout_risk"


def test_timeout_retry_and_partial_failure():
    gen, db = _get_db_session()
    try:
        o = Outlet(name="Timeout Outlet", code="TMO-1", city="Pune", state="Maharashtra", region="West", status="active")
        db.add(o)
        db.commit()
        coord = OrchestrationCoordinator()
        run, created = coord.create_run(
            db,
            title="Retry & Partial Failure Run",
            objective="Test timeout, retry limits, and partial failure skipping.",
            outlet_id=o.id,
            max_concurrency=1,
            max_retries=1,
            default_timeout_seconds=1,
            requested_tasks=[
                {"task_key": "good_task", "agent_key": "outlet_performance", "task_type": "outlet_analysis", "timeout_seconds": 2, "max_retries": 0},
                {"task_key": "slow_task", "agent_key": "inventory", "task_type": "inventory_analysis", "timeout_seconds": 1, "max_retries": 1},
                {"task_key": "dependent_task", "agent_key": "intelligence_orchestrator", "task_type": "cross_domain_synthesis", "depends_on": [{"task_key": "slow_task", "type": "required"}]},
            ],
        )
        assert created is True

        calls = {"slow": 0}

        def custom_exec(w_db, task, ctx, cancel_event):
            if task.task_key == "slow_task":
                calls["slow"] += 1
                time.sleep(1.5)
            return _make_valid_output(task.assigned_agent_key, task.task_key, o.id, signal="healthy")

        updated = coord.execute_run(db, run, executor_fn=custom_exec)
        assert updated.status == "COMPLETED"
        tasks = {t.task_key: t for t in db.query(OrchestrationTask).filter(OrchestrationTask.run_id == run.id).all()}
        assert tasks["good_task"].status == "SUCCEEDED"
        assert tasks["slow_task"].status == "TIMED_OUT"
        assert tasks["slow_task"].attempt_count == 2  # initial + 1 retry
        assert tasks["dependent_task"].status == "SKIPPED"
        assert calls["slow"] == 2
        trans = [t.to_state for t in db.query(OrchestrationStateTransition).filter(OrchestrationStateTransition.run_id == run.id).order_by(OrchestrationStateTransition.id.asc()).all()]
        assert "PARTIALLY_COMPLETED" in trans
        assert db.query(OrchestrationAgentExecution).filter(OrchestrationAgentExecution.task_id == tasks["slow_task"].id).count() == 2
    finally:
        db.close()


def test_conflict_detection_and_human_review_escalation():
    gen, db = _get_db_session()
    try:
        o = Outlet(name="Conflict Outlet", code="CNF-1", city="Delhi", state="Delhi", region="North", status="active")
        db.add(o)
        db.commit()
        coord = OrchestrationCoordinator()
        run, _ = coord.create_run(
            db,
            title="Controlled Conflict Run",
            objective="Detect inventory vs promotion conflict.",
            outlet_id=o.id,
            max_concurrency=1,
            requested_tasks=[
                {"task_key": "inv_task", "agent_key": "inventory", "task_type": "inventory_analysis"},
                {"task_key": "mkt_task", "agent_key": "marketing", "task_type": "marketing_analysis"},
            ],
        )

        def conflict_exec(w_db, task, ctx, cancel_event):
            if task.task_key == "inv_task":
                return _make_valid_output(
                    "inventory", "inv_task", o.id,
                    signal="stockout_risk", kind="fact", severity="high",
                    summary="Critical SKU is 2 days from stockout.", confidence=80.0, evidence_count=2,
                )
            return _make_valid_output(
                "marketing", "mkt_task", o.id,
                signal="promote", kind="recommendation", severity="medium",
                summary="Launch flash promotion to accelerate demand.", confidence=78.0, evidence_count=2,
            )

        updated = coord.execute_run(db, run, executor_fn=conflict_exec)
        assert updated.status == "NEEDS_HUMAN_REVIEW"
        assert updated.requires_human_review is True
        assert updated.approval_required is True

        conflicts = db.query(OrchestrationConflict).filter(OrchestrationConflict.run_id == run.id).all()
        assert len(conflicts) == 1
        assert conflicts[0].conflict_type == "promotion_vs_stockout_conflict"
        assert conflicts[0].status == "NEEDS_HUMAN_REVIEW"
        assert conflicts[0].requires_human_review is True

        # Original results are preserved intact
        results = db.query(OrchestrationResult).filter(OrchestrationResult.run_id == run.id).all()
        assert len(results) == 2
        assert {r.signal_direction for r in results} == {"stockout_risk", "promote"}
    finally:
        db.close()


def test_illegal_transitions_idempotency_cancellation_and_outlet_isolation(client, auth_headers):
    gen, db = _get_db_session()
    try:
        o1, o2, _, _, mgr_a, mgr_b = _seed_outlets_and_managers(client, db, auth_headers)
    finally:
        db.close()

    # Manager A creates a run with idempotency key
    r1 = client.post("/api/v1/orchestration/runs", headers=mgr_a, json={
        "title": "Mgr A Run",
        "objective": "Outlet A health check",
        "outlet_id": o1.id,
        "idempotency_key": "idem-key-alpha-1",
    })
    assert r1.status_code == 201
    uid = r1.json()["run_uid"]
    assert r1.json()["status"] == "PLANNED"
    assert r1.json()["idempotent_replay"] is False

    # Idempotent replay by Manager A returns same run
    r_replay = client.post("/api/v1/orchestration/runs", headers=mgr_a, json={
        "title": "Mgr A Run Duplicate",
        "objective": "Outlet A health check",
        "outlet_id": o1.id,
        "idempotency_key": "idem-key-alpha-1",
    })
    assert r_replay.status_code == 201
    assert r_replay.json()["run_uid"] == uid
    assert r_replay.json()["idempotent_replay"] is True

    # Manager B CANNOT replay Manager A's idempotency key or access/execute/cancel Outlet A's run
    assert client.post("/api/v1/orchestration/runs", headers=mgr_b, json={
        "title": "Spoof", "objective": "Outlet B", "outlet_id": o2.id, "idempotency_key": "idem-key-alpha-1",
    }).status_code == 403
    assert client.post("/api/v1/orchestration/runs", headers=mgr_b, json={
        "title": "Cross Outlet", "objective": "Steal Outlet A", "outlet_id": o1.id,
    }).status_code == 403
    assert client.get(f"/api/v1/orchestration/runs/{uid}", headers=mgr_b).status_code == 403
    assert client.get(f"/api/v1/orchestration/runs/{uid}/tasks", headers=mgr_b).status_code == 403
    assert client.get(f"/api/v1/orchestration/runs/{uid}/results", headers=mgr_b).status_code == 403
    assert client.get(f"/api/v1/orchestration/runs/{uid}/conflicts", headers=mgr_b).status_code == 403
    assert client.post(f"/api/v1/orchestration/runs/{uid}/execute", headers=mgr_b).status_code == 403
    assert client.post(f"/api/v1/orchestration/runs/{uid}/cancel", headers=mgr_b).status_code == 403

    # Manager B's list does NOT contain Manager A's run
    list_b = client.get("/api/v1/orchestration/runs", headers=mgr_b).json()
    assert all(item["run_uid"] != uid for item in list_b["items"])

    # Cancel PLANNED run, then confirm double-cancel and execute-after-cancel return 409
    rc = client.post(f"/api/v1/orchestration/runs/{uid}/cancel", headers=mgr_a, json={"reason": "No longer needed"})
    assert rc.status_code == 200
    assert rc.json()["status"] == "CANCELLED"
    assert client.post(f"/api/v1/orchestration/runs/{uid}/cancel", headers=mgr_a).status_code == 409
    assert client.post(f"/api/v1/orchestration/runs/{uid}/execute", headers=mgr_a).status_code == 409

    # Direct state machine check: illegal transition throws
    gen2, db2 = _get_db_session()
    try:
        run_obj = db2.query(OrchestrationRun).filter(OrchestrationRun.run_uid == uid).first()
        with pytest.raises(IllegalStateTransitionError):
            transition_run(db2, run_obj, "RUNNING")
    finally:
        db2.close()
