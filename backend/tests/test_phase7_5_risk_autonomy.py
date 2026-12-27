"""
Module 7, Phase 7.5 — Risk-Aware Autonomous Execution Tests.

Covers:
- Risk levels (LOW, MEDIUM, HIGH, CRITICAL)
- Missing evidence metrics NEVER treated as zero risk
- Stale evidence, low-confidence evidence, conflicting evidence, financial thresholds
- Degraded Phase 7.4 learning evaluation raises risk & blocks autonomy
- Decision engine: low-risk allowlisted AUTO_EXECUTE, non-allowlisted REQUIRE_HUMAN_APPROVAL,
  missing/disabled/expired policy, daily frequency cap, critical-risk REJECT,
  unregistered action REJECT, role & cross-outlet isolation REJECT/403
- Policy governance: NEVER_AUTONOMOUS_ACTIONS cannot be configured autonomous,
  version history recorded in autonomy_policy_versions, admin-only controls
- Safe-action execution safety: real Phase 4.4 execute_action() invoked ONLY on
  fresh AUTO_EXECUTE, idempotent replay prevents duplicate execution,
  emergency stop & global approval-only mode block autonomy immediately,
  zero autonomous PurchaseOrderDraft mutations
"""
from datetime import datetime, timedelta, timezone

from app.models.actions import ActionRecord, PurchaseOrderDraft
from app.models.governance import DecisionAuditLog
from app.models.intelligence import AutonomyPolicy
from app.models.inventory import Product
from app.models.learning import AgentLearningEvaluation
from app.models.risk_autonomy import (
    AutonomyPolicyVersion,
    ExecutionDecision,
    ExecutionRiskAuditEvent,
    RiskAssessment,
)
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
        o_a = Outlet(name="P75 Alpha", code="P75-A", city="Chennai", state="Tamil Nadu", region="South", status="active")
        o_b = Outlet(name="P75 Beta", code="P75-B", city="Mumbai", state="Maharashtra", region="West", status="active")
        prod = Product(name="Espresso Blend", sku="P75-SKU-1", category="Beverages", unit_price=1000.0, cost_price=500.0, reorder_level=10)
        db.add_all([o_a, o_b, prod])
        db.commit()
        o_a_id, o_b_id, prod_id = o_a.id, o_b.id, prod.id
    finally:
        db.close()

    client.post("/api/v1/auth/register", json={
        "full_name": "P75 Mgr A", "email": "mgr_p75_a@test.com",
        "password": "MgrPass123", "role": "outlet_manager", "outlet_id": o_a_id,
    })
    client.post("/api/v1/auth/register", json={
        "full_name": "P75 Mgr B", "email": "mgr_p75_b@test.com",
        "password": "MgrPass123", "role": "outlet_manager", "outlet_id": o_b_id,
    })
    return (
        o_a_id,
        o_b_id,
        prod_id,
        _login(client, "mgr_p75_a@test.com", "MgrPass123"),
        _login(client, "mgr_p75_b@test.com", "MgrPass123"),
    )


def test_risk_assessment_levels_missing_stale_conflict_and_financial(client, auth_headers):
    o_a_id, o_b_id, prod_id, mgr_a, mgr_b = _seed(client)

    # Auth required
    assert client.get("/api/v1/orchestration/autonomy/status").status_code == 401

    # 1. LOW risk: internal_notification with complete fresh high-confidence evidence
    r_low = client.post("/api/v1/orchestration/autonomy/assess", headers=auth_headers, json={
        "action_type": "internal_notification",
        "payload": {"title": "Stock Note", "message": "Inventory checked.", "severity": "low"},
        "outlet_id": o_a_id,
        "evidence_confidence": 92.0,
        "evidence_freshness_hours": 1.0,
    })
    assert r_low.status_code == 201, r_low.text
    assert r_low.json()["risk_level"] == "LOW"
    assert r_low.json()["missing_metrics"] == []

    # 2. Missing evidence NEVER treated as zero risk!
    r_miss = client.post("/api/v1/orchestration/autonomy/assess", headers=auth_headers, json={
        "action_type": "internal_notification",
        "payload": {"title": "No Ev", "message": "Missing metrics.", "severity": "low"},
        "outlet_id": o_a_id,
    })
    assert r_miss.status_code == 201
    assert set(r_miss.json()["missing_metrics"]) >= {"evidence_confidence", "evidence_freshness_hours"}
    assert r_miss.json()["risk_score"] >= 45.0
    assert r_miss.json()["risk_level"] in ("MEDIUM", "HIGH")

    # 3. Stale + low confidence + conflict -> HIGH/CRITICAL
    r_stale = client.post("/api/v1/orchestration/autonomy/assess", headers=auth_headers, json={
        "action_type": "internal_notification",
        "payload": {"title": "Conflict Note", "message": "Stale conflict.", "severity": "low"},
        "outlet_id": o_a_id,
        "evidence_confidence": 40.0,
        "evidence_freshness_hours": 72.0,
        "has_conflict": True,
    })
    assert r_stale.status_code == 201
    assert r_stale.json()["risk_level"] == "CRITICAL"

    # 4. Financial impact threshold -> CRITICAL on large PO draft
    r_po = client.post("/api/v1/orchestration/autonomy/assess", headers=auth_headers, json={
        "action_type": "purchase_order_draft",
        "payload": {"items": [{"product_id": prod_id, "quantity": 100, "unit_cost": "600.00"}]},
        "outlet_id": o_a_id,
        "evidence_confidence": 90.0,
        "evidence_freshness_hours": 2.0,
    })
    assert r_po.status_code == 201
    assert r_po.json()["estimated_cost"] == 60000.0
    assert r_po.json()["risk_level"] == "CRITICAL"

    # 5. Unregistered action -> CRITICAL
    r_unk = client.post("/api/v1/orchestration/autonomy/assess", headers=auth_headers, json={
        "action_type": "drop_all_tables",
        "payload": {},
        "outlet_id": o_a_id,
    })
    assert r_unk.status_code == 201 and r_unk.json()["risk_level"] == "CRITICAL"

    # 6. Cross-outlet isolation -> 403
    assert client.post("/api/v1/orchestration/autonomy/assess", headers=mgr_b, json={
        "action_type": "internal_notification",
        "payload": {"title": "X", "message": "Cross outlet.", "severity": "low"},
        "outlet_id": o_a_id,
    }).status_code == 403
    assert client.get(f"/api/v1/orchestration/autonomy/assessments?outlet_id={o_a_id}", headers=mgr_b).status_code == 403


def test_policy_governance_and_decision_engine_matrix(client, auth_headers):
    o_a_id, _, prod_id, mgr_a, _ = _seed(client)

    # Non-admin cannot create policies or flip kill switches
    assert client.post("/api/v1/orchestration/autonomy/policies", headers=mgr_a, json={
        "policy_key": "p_unauth", "name": "Unauth", "action_type": "internal_notification",
    }).status_code == 403
    assert client.post("/api/v1/orchestration/autonomy/controls/emergency-stop", headers=mgr_a, json={
        "active": True, "reason": "Unauthorized attempt",
    }).status_code == 403

    # NEVER_AUTONOMOUS_ACTIONS permanently blocked from restricted_low_risk_auto
    for forbidden_action in ("purchase_order_draft", "email_notification", "inventory_status_update", "staff_shift_assignment"):
        r_bad = client.post("/api/v1/orchestration/autonomy/policies", headers=auth_headers, json={
            "policy_key": f"bad_{forbidden_action}",
            "name": f"Bad {forbidden_action}",
            "action_type": forbidden_action,
            "risk_category": "LOW",
            "autonomy_level": "restricted_low_risk_auto",
            "requires_approval": False,
            "change_reason": "Should fail safety check",
        })
        assert r_bad.status_code == 400, f"Expected 400 for {forbidden_action}, got {r_bad.status_code}: {r_bad.text}"

    # No policy configured -> REQUIRE_HUMAN_APPROVAL (even for LOW risk action!)
    d_nopol = client.post("/api/v1/orchestration/autonomy/decide", headers=auth_headers, json={
        "action_type": "internal_notification",
        "payload": {"title": "No Policy", "message": "Should require approval.", "severity": "low"},
        "outlet_id": o_a_id,
        "evidence_confidence": 95.0,
        "evidence_freshness_hours": 1.0,
    }).json()
    assert d_nopol["decision"] == "REQUIRE_HUMAN_APPROVAL"
    assert "policy_missing" in d_nopol["blocking_gates"]

    # Expired policy -> REQUIRE_HUMAN_APPROVAL
    client.post("/api/v1/orchestration/autonomy/policies", headers=auth_headers, json={
        "policy_key": "notif_outlet_a",
        "name": "Outlet A Internal Notifications",
        "action_type": "internal_notification",
        "outlet_id": o_a_id,
        "risk_category": "LOW",
        "autonomy_level": "restricted_low_risk_auto",
        "requires_approval": False,
        "is_enabled": True,
        "limits": {"min_evidence_confidence": 80.0, "max_per_day": 1},
        "expires_at": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
        "change_reason": "Expired policy test",
    })
    d_exp = client.post("/api/v1/orchestration/autonomy/decide", headers=auth_headers, json={
        "action_type": "internal_notification",
        "payload": {"title": "Expired", "message": "Policy expired.", "severity": "low"},
        "outlet_id": o_a_id,
        "evidence_confidence": 95.0,
        "evidence_freshness_hours": 1.0,
    }).json()
    assert d_exp["decision"] == "REQUIRE_HUMAN_APPROVAL" and "policy_expired" in d_exp["blocking_gates"]

    # Unregistered action -> REJECT
    d_unk = client.post("/api/v1/orchestration/autonomy/decide", headers=auth_headers, json={
        "action_type": "arbitrary_shell",
        "payload": {},
        "outlet_id": o_a_id,
    }).json()
    assert d_unk["decision"] == "REJECT"

    # Unauthorized role for purchase_order_draft -> REJECT
    d_role = client.post("/api/v1/orchestration/autonomy/decide", headers=mgr_a, json={
        "action_type": "purchase_order_draft",
        "payload": {"items": [{"product_id": prod_id, "quantity": 1, "unit_cost": "100.00"}]},
        "outlet_id": o_a_id,
    }).json()
    assert d_role["decision"] == "REJECT" and "role_unauthorized" in d_role["blocking_gates"]

    # Update policy to unexpired (version becomes 2) -> AUTO_EXECUTE allowed!
    pol_v2 = client.post("/api/v1/orchestration/autonomy/policies", headers=auth_headers, json={
        "policy_key": "notif_outlet_a",
        "name": "Outlet A Internal Notifications",
        "action_type": "internal_notification",
        "outlet_id": o_a_id,
        "risk_category": "LOW",
        "autonomy_level": "restricted_low_risk_auto",
        "requires_approval": False,
        "is_enabled": True,
        "limits": {"min_evidence_confidence": 80.0, "max_per_day": 1},
        "expires_at": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat(),
        "change_reason": "Activate for bounded low-risk notifications",
    })
    assert pol_v2.status_code == 201 and pol_v2.json()["version"] == 2

    # Critical risk via conflict + stale evidence -> REJECT
    d_crit = client.post("/api/v1/orchestration/autonomy/decide", headers=auth_headers, json={
        "action_type": "internal_notification",
        "payload": {"title": "Critical", "message": "Conflict + stale.", "severity": "low"},
        "outlet_id": o_a_id,
        "evidence_confidence": 30.0,
        "evidence_freshness_hours": 100.0,
        "has_conflict": True,
    }).json()
    assert d_crit["decision"] == "REJECT" and d_crit["risk_level"] == "CRITICAL"


def test_execution_gate_idempotency_emergency_stop_approval_only_and_learning(client, auth_headers):
    o_a_id, _, prod_id, _, _ = _seed(client)

    # Create active low-risk policy with max_per_day=1
    client.post("/api/v1/orchestration/autonomy/policies", headers=auth_headers, json={
        "policy_key": "notif_auto_a",
        "name": "Low Risk Notif A",
        "action_type": "internal_notification",
        "outlet_id": o_a_id,
        "risk_category": "LOW",
        "autonomy_level": "restricted_low_risk_auto",
        "requires_approval": False,
        "is_enabled": True,
        "limits": {"min_evidence_confidence": 80.0, "max_per_day": 1},
        "change_reason": "Enable bounded test policy",
    })

    # 1. Valid LOW-risk allowlisted execution goes through Phase 4.4 Safe Action Engine!
    ex1 = client.post("/api/v1/orchestration/autonomy/execute", headers=auth_headers, json={
        "action_type": "internal_notification",
        "title": "Auto Low-Risk Alert",
        "payload": {"title": "Check Stock", "message": "Routine verified reminder.", "severity": "low"},
        "outlet_id": o_a_id,
        "evidence_confidence": 95.0,
        "evidence_freshness_hours": 0.5,
        "idempotency_key": "p75-exec-1",
    })
    assert ex1.status_code == 200, ex1.text
    assert ex1.json()["decision"]["decision"] == "AUTO_EXECUTE"
    assert ex1.json()["executed"] is True
    assert ex1.json()["action_status"] == "completed"

    # 2. Idempotent replay does NOT execute twice
    ex1_rep = client.post("/api/v1/orchestration/autonomy/execute", headers=auth_headers, json={
        "action_type": "internal_notification",
        "title": "Auto Low-Risk Alert",
        "payload": {"title": "Check Stock", "message": "Routine verified reminder.", "severity": "low"},
        "outlet_id": o_a_id,
        "evidence_confidence": 95.0,
        "evidence_freshness_hours": 0.5,
        "idempotency_key": "p75-exec-1",
    })
    assert ex1_rep.status_code == 200 and ex1_rep.json()["idempotent_replay"] is True

    # 3. Daily frequency cap (max_per_day=1) blocks second autonomous execution!
    ex_cap = client.post("/api/v1/orchestration/autonomy/execute", headers=auth_headers, json={
        "action_type": "internal_notification",
        "title": "Cap Test",
        "payload": {"title": "Cap", "message": "Second today.", "severity": "low"},
        "outlet_id": o_a_id,
        "evidence_confidence": 95.0,
        "evidence_freshness_hours": 0.5,
    }).json()
    assert ex_cap["decision"]["decision"] == "REQUIRE_HUMAN_APPROVAL"
    assert ex_cap["executed"] is False
    assert "daily_frequency_cap_reached" in ex_cap["decision"]["blocking_gates"]

    # Raise daily cap so we can test kill switch & approval-only mode cleanly
    client.post("/api/v1/orchestration/autonomy/policies", headers=auth_headers, json={
        "policy_key": "notif_auto_a",
        "name": "Low Risk Notif A",
        "action_type": "internal_notification",
        "outlet_id": o_a_id,
        "risk_category": "LOW",
        "autonomy_level": "restricted_low_risk_auto",
        "requires_approval": False,
        "is_enabled": True,
        "limits": {"min_evidence_confidence": 80.0, "max_per_day": 10},
        "change_reason": "Increase cap for control tests",
    })

    # 4. Emergency stop blocks autonomy immediately
    st_stop = client.post("/api/v1/orchestration/autonomy/controls/emergency-stop", headers=auth_headers, json={
        "active": True, "reason": "Incident response emergency halt",
    })
    assert st_stop.status_code == 200 and st_stop.json()["effective_mode"] == "EMERGENCY_STOP"
    ex_halt = client.post("/api/v1/orchestration/autonomy/execute", headers=auth_headers, json={
        "action_type": "internal_notification",
        "title": "Blocked During Halt",
        "payload": {"title": "Halt", "message": "Should not auto-run.", "severity": "low"},
        "outlet_id": o_a_id,
        "evidence_confidence": 95.0,
        "evidence_freshness_hours": 0.5,
    }).json()
    assert ex_halt["decision"]["decision"] == "REQUIRE_HUMAN_APPROVAL"
    assert "emergency_stop_active" in ex_halt["decision"]["blocking_gates"]
    assert ex_halt["executed"] is False

    # 5. Resume + Approval-Only mode blocks autonomy
    client.post("/api/v1/orchestration/autonomy/controls/resume", headers=auth_headers, json={
        "active": False, "reason": "Incident resolved, resuming",
    })
    ao = client.post("/api/v1/orchestration/autonomy/controls/approval-only", headers=auth_headers, json={
        "active": True, "reason": "Audit window requires manual approval",
    }).json()
    assert ao["effective_mode"] == "APPROVAL_ONLY"
    ex_ao = client.post("/api/v1/orchestration/autonomy/decide", headers=auth_headers, json={
        "action_type": "internal_notification",
        "payload": {"title": "AO", "message": "Approval only.", "severity": "low"},
        "outlet_id": o_a_id,
        "evidence_confidence": 95.0,
        "evidence_freshness_hours": 0.5,
    }).json()
    assert ex_ao["decision"] == "REQUIRE_HUMAN_APPROVAL" and "approval_only_mode" in ex_ao["blocking_gates"]

    # Disable approval-only mode, verify degraded Phase 7.4 learning evaluation blocks autonomy!
    client.post("/api/v1/orchestration/autonomy/controls/approval-only", headers=auth_headers, json={
        "active": False, "reason": "Audit window closed",
    })
    db = _get_db()
    try:
        from app.agents.runtime import ensure_agents_seeded
        ensure_agents_seeded(db)
        db.add(AgentLearningEvaluation(
            evaluation_uid="eval-deg-p75",
            agent_key="inventory",
            outlet_id=o_a_id,
            window_days=30,
            sample_size_total=4,
            verified_feedback_count=4,
            verified_outcome_count=0,
            evidence_quality_status="SUFFICIENT",
            confidence_score=85.0,
            performance_score=40.0,
            baseline_score=90.0,
            degradation_detected=True,
            explanation="Simulated degradation for P75 test.",
        ))
        db.commit()
    finally:
        db.close()

    ex_deg = client.post("/api/v1/orchestration/autonomy/decide", headers=auth_headers, json={
        "action_type": "internal_notification",
        "payload": {"title": "Deg", "message": "Degraded agent.", "severity": "low"},
        "outlet_id": o_a_id,
        "agent_key": "inventory",
        "evidence_confidence": 95.0,
        "evidence_freshness_hours": 0.5,
    }).json()
    assert ex_deg["decision"] == "REQUIRE_HUMAN_APPROVAL"
    assert "agent_learning_degraded" in ex_deg["blocking_gates"]

    # 6. Purchase order draft routes to approval, NEVER executes, ZERO PO drafts created!
    ex_po = client.post("/api/v1/orchestration/autonomy/execute", headers=auth_headers, json={
        "action_type": "purchase_order_draft",
        "title": "High Risk PO",
        "payload": {"items": [{"product_id": prod_id, "quantity": 5, "unit_cost": "500.00"}]},
        "outlet_id": o_a_id,
        "evidence_confidence": 90.0,
        "evidence_freshness_hours": 1.0,
    }).json()
    assert ex_po["decision"]["decision"] == "REQUIRE_HUMAN_APPROVAL"
    assert ex_po["executed"] is False
    assert ex_po["action_status"] == "pending_approval"

    db = _get_db()
    try:
        assert db.query(PurchaseOrderDraft).count() == 0
        assert db.query(AutonomyPolicy).count() == 1
        assert db.query(AutonomyPolicyVersion).count() == 2
        assert db.query(RiskAssessment).count() >= 6
        assert db.query(ExecutionDecision).count() >= 6
        assert db.query(ExecutionRiskAuditEvent).count() >= 10
        assert db.query(DecisionAuditLog).filter(DecisionAuditLog.entity_type == "risk_control").count() >= 4
    finally:
        db.close()
