import threading
import time
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.database import Base
from app.models.agents import ActionWorkflow
from app.models.ai import Alert, Recommendation
from app.models.governance import DecisionAuditLog
from app.models.user import Role
from app.models.workflows import WorkflowDefinition, WorkflowInstance, WorkflowStepExecution
from app.services import workflow_engine as wf_eng
import tests.conftest as cf


def _create_outlet(client, headers, name, code, region):
    r = client.post("/api/v1/outlets", json={
        "name": name, "code": code, "city": "City", "state": "State", "region": region,
    }, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _register_rm(client, email, region):
    r = client.post("/api/v1/auth/register", json={
        "full_name": f"RM {region}", "email": email,
        "password": "Password123!", "role": "regional_manager", "region": region,
    })
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _make_iso_factory(tmp_path: Path):
    if cf.engine.dialect.name != "sqlite" or not isinstance(cf.engine.pool, StaticPool):
        return cf.TestingSessionLocal, lambda: None
    db_file = tmp_path / "wf_iso.db"
    eng = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False, "timeout": 15})
    Base.metadata.create_all(bind=eng)
    Sf = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    s = Sf()
    try:
        s.add(Role(name="admin", description="admin"))
        s.commit()
    finally:
        s.close()
    return Sf, eng.dispose


def test_workflow_definition_crud_and_validation(client, auth_headers):
    # Reject unsafe/invalid step configs
    bad = client.post("/api/v1/workflows/definitions", json={
        "key": "bad_exec", "name": "Bad", "steps": [
            {"step_key": "s1", "name": "Shell", "step_type": "shell_exec", "sequence": 1},
        ],
    }, headers=auth_headers)
    assert bad.status_code == 400

    bad_agent = client.post("/api/v1/workflows/definitions", json={
        "key": "bad_ag", "name": "Bad Agent", "steps": [
            {"step_key": "s1", "name": "Ag", "step_type": "agent_execution", "configuration": {"agent_key": "ghost"}},
        ],
    }, headers=auth_headers)
    assert bad_agent.status_code == 400

    bad_cond = client.post("/api/v1/workflows/definitions", json={
        "key": "bad_cond", "name": "Bad Cond", "steps": [
            {"step_key": "s1", "name": "Cond", "step_type": "condition",
             "configuration": {"field": "input.x", "op": "eval", "value": 1}},
        ],
    }, headers=auth_headers)
    assert bad_cond.status_code == 400

    # Valid definition creation
    payload = {
        "key": "ops_check",
        "name": "Operations Check",
        "description": "Validates data and notifies admins.",
        "version": 1,
        "category": "operations",
        "steps": [
            {
                "step_key": "validate",
                "name": "Validate rows",
                "step_type": "data_validation",
                "configuration": {"dataset_type": "inventory"},
                "sequence": 1,
            },
            {
                "step_key": "notify",
                "name": "Notify admins",
                "step_type": "internal_notification",
                "configuration": {"title": "Validation complete", "severity": "low"},
                "sequence": 2,
            },
        ],
    }
    r1 = client.post("/api/v1/workflows/definitions", json=payload, headers=auth_headers)
    assert r1.status_code == 201, r1.text
    def_id = r1.json()["id"]
    assert r1.json()["step_count"] == 2

    # Duplicate (key, version) rejected with 409
    assert client.post("/api/v1/workflows/definitions", json=payload, headers=auth_headers).status_code == 409

    # List & get detail
    listed = client.get("/api/v1/workflows/definitions?category=operations", headers=auth_headers)
    assert listed.status_code == 200 and any(d["id"] == def_id for d in listed.json())
    detail = client.get(f"/api/v1/workflows/definitions/{def_id}", headers=auth_headers)
    assert detail.status_code == 200 and len(detail.json()["steps"]) == 2

    # Deactivate blocks instance creation
    tog = client.put(f"/api/v1/workflows/definitions/{def_id}/status", json={"is_active": False}, headers=auth_headers)
    assert tog.status_code == 200 and tog.json()["is_active"] is False
    blocked = client.post("/api/v1/workflows", json={"workflow_definition_id": def_id}, headers=auth_headers)
    assert blocked.status_code == 400


def test_sequential_execution_branching_and_output_propagation(client, auth_headers):
    oid = _create_outlet(client, auth_headers, "Branch Store", "BR-1", "South")
    defn = client.post("/api/v1/workflows/definitions", json={
        "key": "branch_val",
        "name": "Validate and Branch",
        "steps": [
            {
                "step_key": "val",
                "name": "Validate",
                "step_type": "data_validation",
                "configuration": {"dataset_type": "inventory"},
                "sequence": 1,
            },
            {
                "step_key": "branch",
                "name": "Check Score",
                "step_type": "condition",
                "configuration": {
                    "field": "steps.val.data_quality_score",
                    "op": "gte",
                    "value": 90,
                    "on_true": "ok_note",
                    "on_false": "bad_note",
                },
                "sequence": 2,
            },
            {
                "step_key": "ok_note",
                "name": "Clean notice",
                "step_type": "internal_notification",
                "configuration": {"title": "Clean Data", "severity": "low"},
                "sequence": 3,
                "next_step_key": "finish_agent",
            },
            {
                "step_key": "bad_note",
                "name": "Bad notice",
                "step_type": "internal_notification",
                "configuration": {"title": "Dirty Data", "severity": "high"},
                "sequence": 4,
                "next_step_key": "finish_agent",
            },
            {
                "step_key": "finish_agent",
                "name": "Run inventory agent",
                "step_type": "agent_execution",
                "configuration": {"agent_key": "inventory"},
                "sequence": 5,
            },
        ],
    }, headers=auth_headers).json()

    inst = client.post("/api/v1/workflows", json={
        "workflow_definition_id": defn["id"],
        "outlet_id": oid,
        "idempotency_key": "branch-run-1",
        "input_data": {"rows": [{"outlet_id": oid, "product_id": 1, "quantity": 10}]},
    }, headers=auth_headers)
    assert inst.status_code == 201
    inst_id = inst.json()["id"]
    assert inst.json()["status"] == "draft"

    # Duplicate idempotency_key returns existing instance (no duplicate created)
    dup = client.post("/api/v1/workflows", json={
        "workflow_definition_id": defn["id"],
        "outlet_id": oid,
        "idempotency_key": "branch-run-1",
    }, headers=auth_headers)
    assert dup.json()["id"] == inst_id and dup.json()["deduplicated"] is True

    started = client.post(f"/api/v1/workflows/{inst_id}/start", headers=auth_headers)
    assert started.status_code == 200, started.text
    assert started.json()["status"] == "completed"
    steps = started.json()["result_data"]["steps"]
    assert steps["branch"]["matched"] is True
    assert "ok_note" in steps
    assert "bad_note" not in steps
    assert steps["finish_agent"]["agent_key"] == "inventory"

    # Completed workflow CANNOT restart
    assert client.post(f"/api/v1/workflows/{inst_id}/start", headers=auth_headers).status_code == 409
    assert client.post(f"/api/v1/workflows/{inst_id}/cancel", headers=auth_headers).status_code == 409


def test_recommendation_linkage_and_approval_pause(client, auth_headers):
    oid = _create_outlet(client, auth_headers, "Pause Store", "PS-1", "East")
    db = cf.TestingSessionLocal()
    try:
        rec = Recommendation(
            outlet_id=oid, title="Reorder Beans", priority="high", status="open",
            correlation_id="corr-rec-42", source_agent="inventory",
        )
        db.add(rec)
        db.commit()
        db.refresh(rec)
        rec_id = rec.id
    finally:
        db.close()

    defn = client.post("/api/v1/workflows/definitions", json={
        "key": "po_approval_wf",
        "name": "PO Approval Flow",
        "steps": [
            {
                "step_key": "mark_prog",
                "name": "Mark in progress",
                "step_type": "recommendation_update",
                "configuration": {"status": "in_progress"},
                "sequence": 1,
            },
            {
                "step_key": "await_approval",
                "name": "Manager approval",
                "step_type": "approval_required",
                "configuration": {"required_role": "regional_manager"},
                "sequence": 2,
            },
            {
                "step_key": "after_approval",
                "name": "Should not run yet",
                "step_type": "internal_notification",
                "configuration": {"title": "Should not fire"},
                "sequence": 3,
            },
        ],
    }, headers=auth_headers).json()

    created = client.post("/api/v1/workflows", json={
        "workflow_definition_id": defn["id"],
        "recommendation_id": rec_id,
        "auto_start": True,
    }, headers=auth_headers)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "paused"
    assert body["current_step"] == "await_approval"
    assert body["correlation_id"] == "corr-rec-42"

    # Linked recommendation transitioned open -> proposed -> in_progress
    rec_after = client.get(f"/api/v1/recommendations/{rec_id}", headers=auth_headers).json()
    assert rec_after["status"] == "in_progress"

    # Paused approval workflow CANNOT be bypassed via /start or /retry
    assert client.post(f"/api/v1/workflows/{body['id']}/start", headers=auth_headers).status_code == 409
    assert client.post(f"/api/v1/workflows/{body['id']}/retry", headers=auth_headers).status_code == 409

    # Downstream step never executed
    step_execs = client.get(f"/api/v1/workflows/{body['id']}/steps", headers=auth_headers).json()
    assert not any(se["step_key"] == "after_approval" for se in step_execs)

    # Can cancel paused workflow cleanly
    cancelled = client.post(f"/api/v1/workflows/{body['id']}/cancel", json={"reason": "No longer needed"}, headers=auth_headers)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert client.post(f"/api/v1/workflows/{body['id']}/start", headers=auth_headers).status_code == 409


def test_step_retry_and_timeout_isolation_with_late_worker(tmp_path, monkeypatch):
    IsoSession, dispose = _make_iso_factory(tmp_path)
    orig_handler = wf_eng.STEP_HANDLERS["internal_notification"]
    attempts = {"n": 0}
    worker_finished = threading.Event()
    marker_msg = "WF_PHANTOM_LATE_WRITE"

    def flaky_timeout_handler(ctx):
        attempts["n"] += 1
        if attempts["n"] == 1:
            ctx.db.add(Alert(outlet_id=None, type="wf_late", message=marker_msg, severity="high"))
            ctx.db.flush()
            time.sleep(1.3)
            worker_finished.set()
            return {"should": "rollback"}
        return {"recovered": True, "attempt": attempts["n"]}

    monkeypatch.setitem(wf_eng.STEP_HANDLERS, "internal_notification", flaky_timeout_handler)
    db = IsoSession()
    try:
        defn = WorkflowDefinition(key="retry_timeout_wf", name="Retry Timeout", version=1, is_active=True)
        db.add(defn)
        db.flush()
        from app.models.workflows import WorkflowStep
        db.add(WorkflowStep(
            workflow_definition_id=defn.id, step_key="s1", name="Step 1",
            step_type="internal_notification", configuration_json={"title": "Test"},
            sequence=1, timeout_seconds=1, retry_limit=1,
        ))
        db.commit()
        db.refresh(defn)

        inst, _ = wf_eng.create_workflow_instance(db, definition=defn, initiated_by=None)
        res = wf_eng.run_workflow_instance(db, inst.id)
        assert res.status == "completed"
        assert res.result_data_json["steps"]["s1"]["recovered"] is True
        assert worker_finished.wait(timeout=3.0)
        time.sleep(0.1)

        # Phantom write from timed-out attempt 1 was rolled back cleanly
        verify_db = IsoSession()
        try:
            assert verify_db.query(Alert).filter(Alert.message == marker_msg).all() == []
            step_rows = verify_db.query(WorkflowStepExecution).filter(
                WorkflowStepExecution.workflow_instance_id == inst.id,
            ).order_by(WorkflowStepExecution.attempt_number).all()
            assert [s.status for s in step_rows] == ["failed", "completed"]
        finally:
            verify_db.close()
    finally:
        monkeypatch.setitem(wf_eng.STEP_HANDLERS, "internal_notification", orig_handler)
        db.close()
        dispose()


def test_interrupted_recovery_and_authorized_retry(client, auth_headers):
    defn = client.post("/api/v1/workflows/definitions", json={
        "key": "recover_wf", "name": "Recoverable", "steps": [
            {"step_key": "n1", "name": "Notify", "step_type": "internal_notification", "configuration": {"title": "Recovered"}},
        ],
    }, headers=auth_headers).json()
    inst = client.post("/api/v1/workflows", json={"workflow_definition_id": defn["id"]}, headers=auth_headers).json()

    db = cf.TestingSessionLocal()
    try:
        row = db.query(WorkflowInstance).filter(WorkflowInstance.id == inst["id"]).one()
        row.status = "running"
        db.commit()
        recovered = wf_eng.recover_interrupted_workflows(db)
        assert recovered == 1
        db.expire_all()
        assert db.query(WorkflowInstance).filter(WorkflowInstance.id == inst["id"]).one().status == "failed"
    finally:
        db.close()

    # Authorized retry succeeds
    retried = client.post(f"/api/v1/workflows/{inst['id']}/retry", headers=auth_headers)
    assert retried.status_code == 200 and retried.json()["status"] == "completed"


def test_concurrent_workflow_start_allows_single_winner(tmp_path):
    IsoSession, dispose = _make_iso_factory(tmp_path)
    db = IsoSession()
    try:
        defn = WorkflowDefinition(key="conc_wf", name="Concurrent", version=1, is_active=True)
        db.add(defn)
        db.flush()
        from app.models.workflows import WorkflowStep
        db.add(WorkflowStep(
            workflow_definition_id=defn.id, step_key="n1", name="Notify",
            step_type="internal_notification", configuration_json={"title": "Once"}, sequence=1,
        ))
        db.commit()
        db.refresh(defn)
        inst, _ = wf_eng.create_workflow_instance(db, definition=defn, initiated_by=None)
        inst_id = inst.id
    finally:
        db.close()

    barrier = threading.Barrier(2)
    outcomes = []
    lock = threading.Lock()

    def runner():
        s = IsoSession()
        try:
            barrier.wait(timeout=5)
            r = wf_eng.run_workflow_instance(s, inst_id)
            with lock:
                outcomes.append(("ok", r.status))
        except wf_eng.WorkflowTransitionError:
            with lock:
                outcomes.append(("conflict", None))
        finally:
            s.close()

    t1 = threading.Thread(target=runner)
    t2 = threading.Thread(target=runner)
    t1.start(); t2.start()
    t1.join(timeout=10); t2.join(timeout=10)
    dispose()

    assert sum(1 for k, _ in outcomes if k == "ok") == 1
    assert sum(1 for k, _ in outcomes if k == "conflict") == 1


def test_outlet_isolation_ws_delivery_and_legacy_guard(client, auth_headers, monkeypatch):
    import app.routers.agents as agents_router
    monkeypatch.setattr(agents_router, "SessionLocal", cf.TestingSessionLocal)

    north_id = _create_outlet(client, auth_headers, "WF North", "WFN-1", "North")
    south_id = _create_outlet(client, auth_headers, "WF South", "WFS-1", "South")
    rm_south = _register_rm(client, "rm_wf_south@test.com", "South")

    defn = client.post("/api/v1/workflows/definitions", json={
        "key": "ws_wf", "name": "WS Event Flow", "steps": [
            {"step_key": "n1", "name": "Notify", "step_type": "internal_notification", "configuration": {"title": "Live WF"}},
        ],
    }, headers=auth_headers).json()

    token = auth_headers["Authorization"].split(" ")[1]
    with client.websocket_connect(f"/api/v1/ws/live?token={token}") as ws:
        assert ws.receive_json()["event_type"] == "system.connected"
        created = client.post("/api/v1/workflows", json={
            "workflow_definition_id": defn["id"], "outlet_id": north_id, "auto_start": True,
        }, headers=auth_headers)
        assert created.status_code == 201 and created.json()["status"] == "completed"
        north_wf_id = created.json()["id"]

        seen_types = set()
        for _ in range(12):
            frame = ws.receive_json()
            seen_types.add(frame["event_type"])
            if {"workflow.created", "workflow.started", "workflow.step.completed", "workflow.completed"}.issubset(seen_types):
                break
        assert {"workflow.created", "workflow.started", "workflow.step.completed", "workflow.completed"}.issubset(seen_types)

    # South RM blocked from North workflow instance
    assert client.get(f"/api/v1/workflows/{north_wf_id}", headers=rm_south).status_code == 403
    assert client.post(f"/api/v1/workflows/{north_wf_id}/cancel", headers=rm_south).status_code == 403

    # Legacy ActionWorkflow S1/S2 hardening: no pending_approval->resolved bypass; RM cannot approve admin
    db = cf.TestingSessionLocal()
    try:
        wf_admin = ActionWorkflow(
            correlation_id="legacy-s1-s2", source_agent="audit", outlet_id=south_id,
            action_type="audit_corrective_action", title="Admin Only",
            priority="critical", requires_approval=True, status="pending_approval", assigned_role="admin",
        )
        db.add(wf_admin)
        db.commit()
        db.refresh(wf_admin)
        aw_id = wf_admin.id
    finally:
        db.close()

    assert client.put(f"/api/v1/agents/workflows/{aw_id}/decision", json={"decision": "resolved"}, headers=auth_headers).status_code == 409
    assert client.put(f"/api/v1/agents/workflows/{aw_id}/decision", json={"decision": "approved"}, headers=rm_south).status_code == 403
    ok = client.put(f"/api/v1/agents/workflows/{aw_id}/decision", json={"decision": "approved"}, headers=auth_headers)
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    # Cannot re-approve already approved workflow
    assert client.put(f"/api/v1/agents/workflows/{aw_id}/decision", json={"decision": "rejected"}, headers=auth_headers).status_code == 409
