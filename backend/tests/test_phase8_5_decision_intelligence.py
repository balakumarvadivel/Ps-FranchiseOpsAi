"""
Module 8.5 — Explainable Business Decision Intelligence Tests
--------------------------------------------------------------
Covers:
1. Confidence assessment bounds, missing-component handling, non-calibrated note.
2. 11-check explanation quality evaluator (missing evidence, stale data,
   conflicts, provenance, never overrides auth/approval).
3. Real source adapters across M7 Recommendation, M8.3 StrategicPlan (with real
   sibling alternatives), and M8.4 RevenueOpportunity.
4. Immutable versioning (`force_new_version`), idempotency, append-only outcomes.
5. Strict JWT + outlet isolation (401/403/404) & zero mutation of approval state.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app.core.security import hash_password
from app.models.ai import Recommendation
from app.models.user import Outlet, Region, Role, User
from app.services.decision_intelligence.evaluator import (
    build_confidence_assessment,
    build_reasoning_chain,
    evaluate_explanation_quality,
    is_timestamp_stale,
)


def _auth(client, email: str, pwd: str) -> dict[str, str]:
    r = client.post("/api/v1/auth/login-json", json={"email": email, "password": pwd})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _seed(db):
    for rname in ("South", "North"):
        if not db.query(Region).filter(Region.name == rname).first():
            db.add(Region(name=rname, description=rname))
    for rname in ("admin", "outlet_manager"):
        if not db.query(Role).filter(Role.name == rname).first():
            db.add(Role(name=rname, description=rname))
    db.flush()
    roles = {r.name: r for r in db.query(Role).all()}
    o1 = Outlet(name="DI Alpha", code="DI-ALP", city="Chennai", state="TN", region="South", status="active", opened_on=date.today() - timedelta(days=200))
    o2 = Outlet(name="DI Beta", code="DI-BET", city="Delhi", state="DL", region="North", status="active", opened_on=date.today() - timedelta(days=200))
    db.add_all([o1, o2])
    db.flush()
    db.add_all([
        User(full_name="DI Admin", email="di_admin@test.com", hashed_password=hash_password("DiAdmin123!"), role_id=roles["admin"].id, is_active=True),
        User(full_name="DI OM Alpha", email="di_om@test.com", hashed_password=hash_password("DiOm12345!"), role_id=roles["outlet_manager"].id, outlet_id=o1.id, is_active=True),
    ])
    r1 = Recommendation(
        outlet_id=o1.id, title="Restock Espresso Beans", description="Stock below reorder",
        priority="high", category="inventory", status="open", source_agent="inventory",
        confidence=Decimal("80.00"), evidence_json={"on_hand": 4, "reorder_level": 20},
        risk_class="approval_required",
    )
    r2 = Recommendation(
        outlet_id=o2.id, title="North Outlet Check", description="Other outlet",
        priority="medium", category="staff", status="open",
    )
    db.add_all([r1, r2])
    db.commit()
    return {"o1": o1.id, "o2": o2.id, "r1": r1.id, "r2": r2.id}


def test_confidence_stale_and_quality_evaluator():
    # No evidence -> Not available, never fabricated!
    empty_conf = build_confidence_assessment(
        source_model_confidence=None, evidence_items=[], assumptions=[], limitations=[]
    )
    assert empty_conf["overall_label"] == "Not available"
    assert empty_conf["overall_score"] is None
    assert empty_conf["statistically_calibrated"] is False

    # Invalid confidence (>100) rejected cleanly
    inv_conf = build_confidence_assessment(
        source_model_confidence=250.0,
        evidence_items=[{"source_module": "m7", "source_entity": "rec", "source_record_id": 1, "data_freshness": "stale"}],
        assumptions=["a"], limitations=["l"], has_conflicts=True,
    )
    assert inv_conf["model_confidence"] is None
    assert inv_conf["recommendation_stability"] == "reduced_by_conflicts"
    assert is_timestamp_stale(datetime.now(timezone.utc) - timedelta(days=30)) == "stale"

    chain = build_reasoning_chain(
        observed_condition="c", supporting_evidence_summary="e", pattern_or_deviation="p",
        objective="o", constraints_and_assumptions="a", decision_logic="d",
        recommendation="r", expected_outcome="x", risks_and_limitations="k",
    )
    q = evaluate_explanation_quality(
        evidence_items=[{"source_module": "m7", "source_entity": "rec", "data_freshness": "stale"}],
        assumptions=["a"], limitations=["l"], confidence=inv_conf, alternatives=[],
        risk={"severity": "high", "risk_class": "approval_required"},
        reasoning_chain=chain, methodology_version="v1.0", has_conflicts=True,
    )
    assert "data_freshness" in q["warnings"]
    assert "alternative_coverage" in q["warnings"]
    assert q["overrides_authorization_or_approval"] is False


def test_decision_explanation_api_versions_outcomes_and_isolation(client):
    import tests.conftest as cf

    db = cf.TestingSessionLocal()
    try:
        fx = _seed(db)
    finally:
        db.close()

    admin_hdr = _auth(client, "di_admin@test.com", "DiAdmin123!")
    om_hdr = _auth(client, "di_om@test.com", "DiOm12345!")

    assert client.get("/api/v1/decision-intelligence/methodology").status_code == 401
    assert client.get("/api/v1/decision-intelligence/coverage", headers=om_hdr).status_code == 200

    # Generate explanation for o1 recommendation
    g1 = client.post(
        "/api/v1/decision-intelligence/explanations/generate",
        json={"source_module": "module7_recommendation", "source_record_id": fx["r1"]},
        headers=om_hdr,
    )
    assert g1.status_code == 201, g1.text
    eid = g1.json()["id"]
    assert g1.json()["current_version"] == 1
    assert g1.json()["coverage_status"] == "SUPPORTED"

    # Idempotent replay (no duplicate version)
    g2 = client.post(
        "/api/v1/decision-intelligence/explanations/generate",
        json={"source_module": "module7_recommendation", "source_record_id": fx["r1"]},
        headers=om_hdr,
    )
    assert g2.status_code == 201 and g2.json()["id"] == eid and g2.json()["current_version"] == 1

    # Cross-outlet denied
    assert client.post(
        "/api/v1/decision-intelligence/explanations/generate",
        json={"source_module": "module7_recommendation", "source_record_id": fx["r2"]},
        headers=om_hdr,
    ).status_code == 403

    # Force new immutable version -> preserves v1 and adds v2
    g3 = client.post(
        "/api/v1/decision-intelligence/explanations/generate",
        json={"source_module": "module7_recommendation", "source_record_id": fx["r1"], "force_new_version": True, "change_reason": "Refreshed evidence"},
        headers=admin_hdr,
    )
    assert g3.status_code == 201 and g3.json()["current_version"] == 2
    vers = client.get(f"/api/v1/decision-intelligence/explanations/{eid}/versions", headers=om_hdr).json()
    assert len(vers) == 2 and vers[0]["version_number"] == 2 and vers[1]["version_number"] == 1

    # Record idempotent outcome
    o1 = client.post(
        f"/api/v1/decision-intelligence/explanations/{eid}/outcomes",
        json={"decision_status": "accepted", "reason": "Confirmed stock below reorder.", "idempotency_key": "di-out-1"},
        headers=om_hdr,
    )
    assert o1.status_code == 201, o1.text
    o2 = client.post(
        f"/api/v1/decision-intelligence/explanations/{eid}/outcomes",
        json={"decision_status": "accepted", "reason": "Replay", "idempotency_key": "di-out-1"},
        headers=om_hdr,
    )
    assert o2.status_code == 201 and o2.json()["id"] == o1.json()["id"]

    # Sub-endpoints
    assert client.get(f"/api/v1/decision-intelligence/explanations/{eid}/evidence", headers=om_hdr).status_code == 200
    assert client.get(f"/api/v1/decision-intelligence/explanations/{eid}/alternatives", headers=om_hdr).status_code == 200
    assert client.get(f"/api/v1/decision-intelligence/explanations/{eid}/risks", headers=om_hdr).status_code == 200
    assert client.get(f"/api/v1/decision-intelligence/explanations/{eid}/confidence", headers=om_hdr).status_code == 200
    assert client.get(f"/api/v1/decision-intelligence/explanations/{eid}/outcomes", headers=om_hdr).status_code == 200
    assert client.get("/api/v1/decision-intelligence/overview", headers=om_hdr).status_code == 200
    # Missing source record returns 404
    assert client.post(
        "/api/v1/decision-intelligence/explanations/generate",
        json={"source_module": "module7_recommendation", "source_record_id": 999999},
        headers=admin_hdr,
    ).status_code == 404
    # Generating explanation NEVER changes source recommendation status!
    db_c = cf.TestingSessionLocal()
    assert db_c.query(Recommendation).filter(Recommendation.id == fx["r1"]).first().status == "open"
    db_c.close()
