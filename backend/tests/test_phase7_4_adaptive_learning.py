"""
Module 7, Phase 7.4 — Adaptive Learning & Feedback Tests.

Covers:
- Unauthenticated 401 and cross-outlet 403 isolation
- Feedback ingestion (always starts UNVERIFIED), validation, idempotency,
  secret redaction, and duplicate evidence detection
- Delayed outcome recording (PENDING_OBSERVATION), verification guard against
  'pending' alignment, missing/unverified outcomes excluded from denominator
- Historical evaluation: <3 samples -> INSUFFICIENT_EVIDENCE,
  single-user dominance -> EVALUATION_ONLY, low confidence -> EVALUATION_ONLY,
  independent verified samples -> SUFFICIENT, degradation detection (>=15 pt drop)
- Profile governance: blocked on non-SUFFICIENT evaluation, forbidden parameter
  keys blocked, out-of-bounds parameter rejected, role gate (outlet_manager 403),
  self-approval blocked (403), independent approval & supersession, rejection,
  and clean rollback restoring prior ACTIVE profile
- Immutable audit events in agent_learning_audit_events and decision_audit_log
- Zero autonomous business mutations (0 PurchaseOrderDraft, 0 ActionRecord)
"""
from app.models.actions import ActionRecord, PurchaseOrderDraft
from app.models.governance import DecisionAuditLog
from app.models.learning import (
    AgentLearningAuditEvent,
    AgentLearningEvaluation,
    AgentLearningFeedback,
    AgentLearningOutcome,
    AgentLearningProfile,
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
        o_a = Outlet(name="P74 Alpha", code="P74-A", city="Chennai", state="Tamil Nadu", region="South", status="active")
        o_b = Outlet(name="P74 Beta", code="P74-B", city="Mumbai", state="Maharashtra", region="West", status="active")
        db.add_all([o_a, o_b])
        db.commit()
        o_a_id, o_b_id = o_a.id, o_b.id
    finally:
        db.close()

    users = [
        ("P74 Mgr A1", "mgr_p74_a1@test.com", "MgrPass123", "outlet_manager", o_a_id, None),
        ("P74 Mgr A2", "mgr_p74_a2@test.com", "MgrPass123", "outlet_manager", o_a_id, None),
        ("P74 Mgr A3", "mgr_p74_a3@test.com", "MgrPass123", "outlet_manager", o_a_id, None),
        ("P74 Mgr B", "mgr_p74_b@test.com", "MgrPass123", "outlet_manager", o_b_id, None),
        ("P74 Regional", "reg_p74@test.com", "RegPass123", "regional_manager", None, "South"),
    ]
    for name, email, pw, role, oid, reg in users:
        payload = {"full_name": name, "email": email, "password": pw, "role": role}
        if oid is not None:
            payload["outlet_id"] = oid
        if reg is not None:
            payload["region"] = reg
        r = client.post("/api/v1/auth/register", json=payload)
        assert r.status_code in (200, 201), r.text

    return (
        o_a_id,
        o_b_id,
        _login(client, "mgr_p74_a1@test.com", "MgrPass123"),
        _login(client, "mgr_p74_a2@test.com", "MgrPass123"),
        _login(client, "mgr_p74_a3@test.com", "MgrPass123"),
        _login(client, "mgr_p74_b@test.com", "MgrPass123"),
        _login(client, "reg_p74@test.com", "RegPass123"),
    )


def test_feedback_validation_idempotency_redaction_and_isolation(client, auth_headers):
    o_a_id, o_b_id, mgr_a1, _, _, mgr_b, _ = _seed(client)

    # Auth required
    assert client.get("/api/v1/orchestration/learning/feedback").status_code == 401
    assert client.post("/api/v1/orchestration/learning/evaluations", json={"agent_key": "inventory"}).status_code == 401

    # Global scope requires admin
    assert client.get("/api/v1/orchestration/learning/metrics/inventory", headers=mgr_a1).status_code == 403
    assert client.post("/api/v1/orchestration/learning/feedback", headers=mgr_a1, json={
        "agent_key": "inventory", "feedback_type": "positive", "notes": "Global attempt should fail.",
    }).status_code == 403

    # Unknown agent & extra forbidden field rejected
    assert client.post("/api/v1/orchestration/learning/feedback", headers=mgr_a1, json={
        "agent_key": "nonexistent_agent", "outlet_id": o_a_id, "feedback_type": "positive", "notes": "Bad agent key.",
    }).status_code == 400
    assert client.post("/api/v1/orchestration/learning/feedback", headers=mgr_a1, json={
        "agent_key": "inventory", "outlet_id": o_a_id, "feedback_type": "positive",
        "notes": "Extra field check.", "unexpected": True,
    }).status_code == 422

    # Submit valid feedback with secret inside evidence_refs & correction (must redact)
    f1 = client.post("/api/v1/orchestration/learning/feedback", headers=mgr_a1, json={
        "agent_key": "inventory",
        "outlet_id": o_a_id,
        "feedback_type": "positive",
        "notes": "Stockout alert prevented lost sales.",
        "confidence": 85,
        "correction": {"api_key": "sk-SUPERSECRET98765", "hint": "ok"},
        "evidence_refs": [{"source": "inventory", "record_ids": [101], "token": "tok-SECRET"}],
        "idempotency_key": "p74-fb-1",
    })
    assert f1.status_code == 201, f1.text
    b1 = f1.json()
    assert b1["verification_status"] == "UNVERIFIED"
    assert b1["is_duplicate_evidence"] is False
    assert "tok-SECRET" not in str(b1["evidence_refs"])

    # Idempotent replay
    f1_rep = client.post("/api/v1/orchestration/learning/feedback", headers=mgr_a1, json={
        "agent_key": "inventory", "outlet_id": o_a_id, "feedback_type": "positive",
        "notes": "Stockout alert prevented lost sales.", "idempotency_key": "p74-fb-1",
    })
    assert f1_rep.status_code == 201 and f1_rep.json()["idempotent_replay"] is True

    # Duplicate evidence detection
    f_dup = client.post("/api/v1/orchestration/learning/feedback", headers=mgr_a1, json={
        "agent_key": "inventory", "outlet_id": o_a_id, "feedback_type": "positive",
        "notes": "Repeating the same evidence record.",
        "evidence_refs": [{"source": "inventory", "record_ids": [101], "token": "tok-SECRET"}],
    })
    assert f_dup.status_code == 201 and f_dup.json()["is_duplicate_evidence"] is True

    # Cross-outlet isolation: manager B cannot verify or read outlet A feedback
    assert client.post(
        f"/api/v1/orchestration/learning/feedback/{b1['feedback_uid']}/verify",
        headers=mgr_b,
        json={"decision": "VERIFIED", "reason": "Unauthorized attempt"},
    ).status_code == 403
    assert client.get(f"/api/v1/orchestration/learning/feedback?outlet_id={o_a_id}", headers=mgr_b).status_code == 403
    assert client.get("/api/v1/orchestration/learning/feedback", headers=mgr_b).json()["total"] == 0

    # Verify feedback once -> double verify blocked with 409
    vf = client.post(
        f"/api/v1/orchestration/learning/feedback/{b1['feedback_uid']}/verify",
        headers=auth_headers,
        json={"decision": "VERIFIED", "reason": "Matched actual stockout log."},
    )
    assert vf.status_code == 200 and vf.json()["verification_status"] == "VERIFIED"
    assert client.post(
        f"/api/v1/orchestration/learning/feedback/{b1['feedback_uid']}/verify",
        headers=auth_headers,
        json={"decision": "REJECTED", "reason": "Double transition attempt."},
    ).status_code == 409


def test_outcomes_evaluation_gates_dominance_and_degradation(client, auth_headers):
    o_a_id, _, mgr_a1, mgr_a2, mgr_a3, _, _ = _seed(client)

    # Record pending outcome without observed data -> cannot verify while alignment is pending
    o_pend = client.post("/api/v1/orchestration/learning/outcomes", headers=mgr_a1, json={
        "agent_key": "marketing",
        "outlet_id": o_a_id,
        "expected_summary": "Promo lift expected >= 15%",
        "expected_metric_value": 15.0,
        "linked_outcome_table": "recommendation_outcomes",
        "linked_outcome_id": 1,
        "idempotency_key": "p74-out-1",
    })
    assert o_pend.status_code == 201, o_pend.text
    out_uid = o_pend.json()["outcome_uid"]
    assert o_pend.json()["verification_status"] == "PENDING_OBSERVATION"
    assert o_pend.json()["outcome_alignment"] == "pending"

    # Bad linked table rejected
    assert client.post("/api/v1/orchestration/learning/outcomes", headers=mgr_a1, json={
        "agent_key": "marketing", "outlet_id": o_a_id,
        "expected_summary": "Bad link table", "linked_outcome_table": "users",
    }).status_code == 400

    # Verify with pending alignment rejected
    assert client.post(f"/api/v1/orchestration/learning/outcomes/{out_uid}/verify", headers=auth_headers, json={
        "verification_status": "VERIFIED",
    }).status_code == 400

    # Evaluation with 0 verified samples -> INSUFFICIENT_EVIDENCE (missing outcome excluded!)
    ev0 = client.post("/api/v1/orchestration/learning/evaluations", headers=auth_headers, json={
        "agent_key": "marketing", "outlet_id": o_a_id, "window_days": 30,
    })
    assert ev0.status_code == 201
    assert ev0.json()["evidence_quality_status"] == "INSUFFICIENT_EVIDENCE"
    assert ev0.json()["sample_size_total"] == 0
    assert ev0.json()["unverified_or_missing_count"] == 1
    assert ev0.json()["metrics"]["outcome_missing_excluded"] == 1

    # Single-user dominance: 3 verified positive feedback items from mgr_a1 only -> EVALUATION_ONLY
    for idx in range(3):
        fb = client.post("/api/v1/orchestration/learning/feedback", headers=mgr_a1, json={
            "agent_key": "marketing", "outlet_id": o_a_id,
            "feedback_type": "positive", "notes": f"Single user feedback #{idx + 1}",
            "confidence": 85, "evidence_refs": [{"source": "campaign", "id": 100 + idx}],
        }).json()
        client.post(f"/api/v1/orchestration/learning/feedback/{fb['feedback_uid']}/verify", headers=auth_headers, json={
            "decision": "VERIFIED", "reason": "Verified for skew test.",
        })

    ev_skew = client.post("/api/v1/orchestration/learning/evaluations", headers=auth_headers, json={
        "agent_key": "marketing", "outlet_id": o_a_id, "window_days": 30,
    }).json()
    assert ev_skew["evidence_quality_status"] == "EVALUATION_ONLY"
    assert ev_skew["dominant_user_ratio"] == 1.0

    # Proposal blocked on EVALUATION_ONLY evaluation!
    assert client.post("/api/v1/orchestration/learning/profiles/propose", headers=mgr_a1, json={
        "agent_key": "marketing", "outlet_id": o_a_id, "evaluation_uid": ev_skew["evaluation_uid"],
        "parameters": {"ranking_weight": 1.1}, "rationale": "Attempt on skewed evaluation.",
    }).status_code == 409

    # Low confidence test on workforce agent (3 distinct users, avg conf = 40 < 60 -> EVALUATION_ONLY)
    for hdr, idx in ((mgr_a1, 1), (mgr_a2, 2), (mgr_a3, 3)):
        fb = client.post("/api/v1/orchestration/learning/feedback", headers=hdr, json={
            "agent_key": "workforce", "outlet_id": o_a_id,
            "feedback_type": "positive", "notes": f"Low conf feedback {idx}",
            "confidence": 40, "evidence_refs": [{"source": "shift", "id": idx}],
        }).json()
        client.post(f"/api/v1/orchestration/learning/feedback/{fb['feedback_uid']}/verify", headers=auth_headers, json={
            "decision": "VERIFIED", "reason": "Low confidence test.",
        })
    ev_low = client.post("/api/v1/orchestration/learning/evaluations", headers=auth_headers, json={
        "agent_key": "workforce", "outlet_id": o_a_id, "window_days": 30,
    }).json()
    assert ev_low["evidence_quality_status"] == "EVALUATION_ONLY"

    # Now add 2 independent negative feedbacks (mgr_a2, mgr_a3) + verify delayed outcome as inaccurate on marketing
    for hdr, idx in ((mgr_a2, 201), (mgr_a3, 202)):
        fb = client.post("/api/v1/orchestration/learning/feedback", headers=hdr, json={
            "agent_key": "marketing", "outlet_id": o_a_id,
            "feedback_type": "negative", "notes": f"Independent negative signal {idx}",
            "confidence": 85, "evidence_refs": [{"source": "campaign", "id": idx}],
        }).json()
        client.post(f"/api/v1/orchestration/learning/feedback/{fb['feedback_uid']}/verify", headers=auth_headers, json={
            "decision": "VERIFIED", "reason": "Verified negative outcome.",
        })

    vo = client.post(f"/api/v1/orchestration/learning/outcomes/{out_uid}/verify", headers=auth_headers, json={
        "verification_status": "VERIFIED",
        "observed_summary": "Actual lift was only 2%",
        "observed_metric_value": 2.0,
        "outcome_alignment": "inaccurate",
        "reason": "Measured after 14 days.",
    })
    assert vo.status_code == 200 and vo.json()["verification_status"] == "VERIFIED"

    # Re-evaluate marketing: dominant_user_ratio drops to 3/5 = 0.6 <= 0.65 -> SUFFICIENT, score drops 100 -> 50 -> degradation_detected!
    ev_deg = client.post("/api/v1/orchestration/learning/evaluations", headers=auth_headers, json={
        "agent_key": "marketing", "outlet_id": o_a_id, "window_days": 30,
    }).json()
    assert ev_deg["evidence_quality_status"] == "SUFFICIENT"
    assert ev_deg["baseline_score"] == 100.0
    assert ev_deg["performance_score"] == 50.0
    assert ev_deg["degradation_detected"] is True


def test_profile_governance_approval_self_block_rejection_rollback_and_audit(client, auth_headers):
    o_a_id, _, mgr_a1, mgr_a2, mgr_a3, mgr_b, regional = _seed(client)

    # Seed 3 independent verified positive feedbacks on inventory
    for hdr, idx in ((mgr_a1, 1), (mgr_a2, 2), (mgr_a3, 3)):
        fb = client.post("/api/v1/orchestration/learning/feedback", headers=hdr, json={
            "agent_key": "inventory", "outlet_id": o_a_id,
            "feedback_type": "positive", "notes": f"Independent inventory feedback {idx}",
            "confidence": 85, "evidence_refs": [{"source": "inventory_check", "id": idx}],
        }).json()
        vf = client.post(f"/api/v1/orchestration/learning/feedback/{fb['feedback_uid']}/verify", headers=auth_headers, json={
            "decision": "VERIFIED", "reason": "Verified against stock ledger.",
        })
        assert vf.status_code == 200

    ev = client.post("/api/v1/orchestration/learning/evaluations", headers=auth_headers, json={
        "agent_key": "inventory", "outlet_id": o_a_id, "window_days": 30,
    })
    assert ev.status_code == 201 and ev.json()["evidence_quality_status"] == "SUFFICIENT"
    ev_uid = ev.json()["evaluation_uid"]

    # Forbidden governance parameter keys MUST be rejected
    for forbidden in (
        {"allowed_roles": ["outlet_manager"]},
        {"bypass_approval": True},
        {"auto_execute": True},
        {"max_retries": 99},
        {"is_enabled": False},
        {"ranking_weight": 5.0},  # out of bounds [0.5, 1.5]
        {"advisory_mode": "yolo"},
        {"unknown_key": 1},
    ):
        resp = client.post("/api/v1/orchestration/learning/profiles/propose", headers=regional, json={
            "agent_key": "inventory", "outlet_id": o_a_id, "evaluation_uid": ev_uid,
            "parameters": forbidden, "rationale": "Should be blocked by governance.",
        })
        assert resp.status_code == 400, f"Expected 400 for {forbidden}, got {resp.status_code}: {resp.text}"

    # Propose v1 by regional_manager
    p1 = client.post("/api/v1/orchestration/learning/profiles/propose", headers=regional, json={
        "agent_key": "inventory", "outlet_id": o_a_id, "evaluation_uid": ev_uid,
        "parameters": {"ranking_weight": 1.15, "advisory_mode": "normal", "notes": "Slightly boost verified alerts"},
        "rationale": "Three independent verified positive reviews.",
    })
    assert p1.status_code == 201, p1.text
    p1_uid = p1.json()["profile_uid"]
    assert p1.json()["status"] == "PROPOSED" and p1.json()["version"] == 1

    # Self-approval BLOCKED (403)
    assert client.post(f"/api/v1/orchestration/learning/profiles/{p1_uid}/approve", headers=regional, json={
        "reason": "Self approval must fail.",
    }).status_code == 403

    # Non-approver role (outlet_manager) BLOCKED (403)
    assert client.post(f"/api/v1/orchestration/learning/profiles/{p1_uid}/approve", headers=mgr_a1, json={
        "reason": "Outlet manager cannot approve.",
    }).status_code == 403

    # Cross-outlet manager B BLOCKED (403)
    assert client.post(f"/api/v1/orchestration/learning/profiles/{p1_uid}/approve", headers=mgr_b, json={
        "reason": "Cross outlet attempt.",
    }).status_code == 403

    # Independent admin approves v1 -> ACTIVE
    ap1 = client.post(f"/api/v1/orchestration/learning/profiles/{p1_uid}/approve", headers=auth_headers, json={
        "reason": "Independent admin approval after review.",
    })
    assert ap1.status_code == 200 and ap1.json()["status"] == "ACTIVE"

    # Propose v2 & reject
    p2 = client.post("/api/v1/orchestration/learning/profiles/propose", headers=mgr_a1, json={
        "agent_key": "inventory", "outlet_id": o_a_id, "evaluation_uid": ev_uid,
        "parameters": {"ranking_weight": 1.3}, "rationale": "Aggressive boost test.",
    }).json()
    rj2 = client.post(f"/api/v1/orchestration/learning/profiles/{p2['profile_uid']}/reject", headers=auth_headers, json={
        "reason": "Too aggressive without longer window.",
    })
    assert rj2.status_code == 200 and rj2.json()["status"] == "REJECTED"

    # Propose v3 by mgr_a1, approve by admin -> v3 ACTIVE, v1 SUPERSEDED
    p3 = client.post("/api/v1/orchestration/learning/profiles/propose", headers=mgr_a1, json={
        "agent_key": "inventory", "outlet_id": o_a_id, "evaluation_uid": ev_uid,
        "parameters": {"ranking_weight": 1.2, "freshness_bias": 1.1},
        "rationale": "Balanced adjustment after review.",
    }).json()
    assert p3["version"] == 3
    ap3 = client.post(f"/api/v1/orchestration/learning/profiles/{p3['profile_uid']}/approve", headers=auth_headers, json={
        "reason": "Approved v3 for canary.",
    })
    assert ap3.status_code == 200 and ap3.json()["status"] == "ACTIVE"

    # Rollback v3 -> v3 ROLLED_BACK, v1 restored to ACTIVE
    rb = client.post(f"/api/v1/orchestration/learning/profiles/{p3['profile_uid']}/rollback", headers=auth_headers, json={
        "reason": "Reverting to v1 baseline.",
    })
    assert rb.status_code == 200, rb.text
    assert rb.json()["rolled_back"]["status"] == "ROLLED_BACK"
    assert rb.json()["restored_profile"]["profile_uid"] == p1_uid
    assert rb.json()["restored_profile"]["status"] == "ACTIVE"

    # Audit trail & DecisionAuditLog mirrored + zero autonomous business mutations
    aud = client.get(f"/api/v1/orchestration/learning/audit?outlet_id={o_a_id}", headers=auth_headers)
    assert aud.status_code == 200 and aud.json()["total"] >= 8
    event_types = {e["event_type"] for e in aud.json()["items"]}
    assert "learning.profile.proposed" in event_types
    assert "learning.profile.approved" in event_types
    assert "learning.profile.rejected" in event_types
    assert "learning.profile.rolled_back" in event_types

    db = _get_db()
    try:
        assert db.query(AgentLearningFeedback).count() == 3
        assert db.query(AgentLearningEvaluation).count() == 1
        assert db.query(AgentLearningProfile).count() == 3
        assert db.query(AgentLearningAuditEvent).count() >= 8
        assert db.query(DecisionAuditLog).filter(DecisionAuditLog.entity_type == "learning_profile").count() >= 5
        assert db.query(PurchaseOrderDraft).count() == 0
        assert db.query(ActionRecord).count() == 0
    finally:
        db.close()
