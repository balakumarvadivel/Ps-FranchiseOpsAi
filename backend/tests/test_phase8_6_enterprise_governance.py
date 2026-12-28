"""
Module 8.6 — Enterprise Optimization Governance & Evaluation Tests
------------------------------------------------------------------
Covers:
1. Default policy seeding & versioned admin-only policy updates.
2. Deterministic evaluation: missing data -> INSUFFICIENT_DATA (never PASS!),
   unresolved strategic conflict -> BLOCKED + deduplicated issue creation.
3. No arbitrary composite score invented; critical violations stay visible.
4. Governance issue lifecycle (acknowledge -> resolve; admin-only risk
   acceptance; illegal transition 409; append-only history).
5. Strict JWT + RBAC + cross-outlet/region isolation (401/403).
"""
from datetime import date, timedelta

from app.agents.runtime import ensure_agents_seeded
from app.core.security import hash_password
from app.models.strategic_planning import StrategicPlanningConflict, StrategicPlanningRun
from app.models.user import Outlet, Region, Role, User


def _auth(client, email: str, pwd: str) -> dict[str, str]:
    r = client.post("/api/v1/auth/login-json", json={"email": email, "password": pwd})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _seed(db):
    ensure_agents_seeded(db)
    for rname in ("South", "North"):
        if not db.query(Region).filter(Region.name == rname).first():
            db.add(Region(name=rname, description=rname))
    for rname in ("admin", "regional_manager", "outlet_manager"):
        if not db.query(Role).filter(Role.name == rname).first():
            db.add(Role(name=rname, description=rname))
    db.flush()
    roles = {r.name: r for r in db.query(Role).all()}
    o1 = Outlet(name="EG Alpha", code="EG-ALP", city="Chennai", state="TN", region="South", status="active", opened_on=date.today() - timedelta(days=200))
    o2 = Outlet(name="EG Beta", code="EG-BET", city="Delhi", state="DL", region="North", status="active", opened_on=date.today() - timedelta(days=200))
    db.add_all([o1, o2])
    db.flush()
    db.add_all([
        User(full_name="EG Admin", email="eg_admin@test.com", hashed_password=hash_password("EgAdmin123!"), role_id=roles["admin"].id, is_active=True),
        User(full_name="EG RM South", email="eg_rm@test.com", hashed_password=hash_password("EgRm12345!"), role_id=roles["regional_manager"].id, region="South", is_active=True),
        User(full_name="EG OM Alpha", email="eg_om@test.com", hashed_password=hash_password("EgOm12345!"), role_id=roles["outlet_manager"].id, outlet_id=o1.id, is_active=True),
    ])
    # Unresolved strategic conflict -> triggers BLOCKED policy + issue!
    spr = StrategicPlanningRun(
        run_uid="spr_eg_seed_1", title="Seeded Run", objective_type="balanced",
        objective_text="Seeded strategic conflict check.", scope_type="single_outlet",
        region="South", outlet_ids_json=[o1.id], status="COMPLETED",
    )
    db.add(spr)
    db.flush()
    db.add(StrategicPlanningConflict(
        conflict_uid="spcf_eg_seed_1", planning_run_id=spr.id, outlet_id=o1.id,
        conflict_category="resource_conflict", severity="high", status="NEEDS_HUMAN_REVIEW",
        title="Unresolved seed conflict", description="Inventory vs promo",
        requires_human_intervention=True,
    ))
    db.commit()
    return {"o1": o1.id, "o2": o2.id}


def test_enterprise_governance_policies_evaluation_issues_and_security(client):
    import tests.conftest as cf

    db = cf.TestingSessionLocal()
    try:
        fx = _seed(db)
    finally:
        db.close()

    admin_hdr = _auth(client, "eg_admin@test.com", "EgAdmin123!")
    rm_hdr = _auth(client, "eg_rm@test.com", "EgRm12345!")
    om_hdr = _auth(client, "eg_om@test.com", "EgOm12345!")

    assert client.get("/api/v1/enterprise-governance/policies").status_code == 401
    pols = client.get("/api/v1/enterprise-governance/policies", headers=om_hdr)
    assert pols.status_code == 200 and len(pols.json()) == 6

    # Policy modification admin-only
    pid = pols.json()[0]["id"]
    assert client.put(f"/api/v1/enterprise-governance/policies/{pid}", json={"change_reason": "Unauthorized attempt"}, headers=rm_hdr).status_code == 403
    upd = client.put(
        f"/api/v1/enterprise-governance/policies/{pid}",
        json={"thresholds": {"require_historical_cogs": True, "require_gl_opex": True}, "change_reason": "Confirmed baseline strictness"},
        headers=admin_hdr,
    )
    assert upd.status_code == 200 and upd.json()["current_version"] == 2
    assert len(client.get(f"/api/v1/enterprise-governance/policies/{pid}/versions", headers=admin_hdr).json()) == 2

    # Cross-outlet / cross-region blocked
    assert client.post("/api/v1/enterprise-governance/runs", json={"outlet_ids": [fx["o2"]]}, headers=om_hdr).status_code == 403
    assert client.post("/api/v1/enterprise-governance/runs", json={"region": "North"}, headers=rm_hdr).status_code == 403

    # Run evaluation for o1 (idempotent!)
    r1 = client.post("/api/v1/enterprise-governance/runs", json={"outlet_ids": [fx["o1"]], "idempotency_key": "eg-idem-1"}, headers=om_hdr)
    assert r1.status_code == 201, r1.text
    assert r1.json()["policy_summary_json"]["BLOCKED"] >= 1
    assert r1.json()["policy_summary_json"]["INSUFFICIENT_DATA"] >= 1
    assert r1.json()["scorecard_json"]["composite_score_suppressed"] is True

    # Replay idempotency + zero duplicate issues
    r2 = client.post("/api/v1/enterprise-governance/runs", json={"outlet_ids": [fx["o1"]], "idempotency_key": "eg-idem-1"}, headers=om_hdr)
    assert r2.status_code == 201 and r2.json()["id"] == r1.json()["id"]
    client.post("/api/v1/enterprise-governance/runs", json={"outlet_ids": [fx["o1"]]}, headers=om_hdr)

    issues = client.get("/api/v1/enterprise-governance/issues", headers=om_hdr).json()
    assert len(issues) == 1  # deduplicated!
    iid = issues[0]["id"]

    # OM cannot acknowledge, RM cannot accept risk
    assert client.post(f"/api/v1/enterprise-governance/issues/{iid}/acknowledge", json={"reason": "OM attempt"}, headers=om_hdr).status_code == 403
    assert client.post(f"/api/v1/enterprise-governance/issues/{iid}/accept-risk", json={"reason": "RM attempt"}, headers=rm_hdr).status_code == 403

    # RM acknowledges -> resolves -> double resolve 409
    a1 = client.post(f"/api/v1/enterprise-governance/issues/{iid}/acknowledge", json={"reason": "Reviewed conflict."}, headers=rm_hdr)
    assert a1.status_code == 200 and a1.json()["status"] == "ACKNOWLEDGED"
    res1 = client.post(f"/api/v1/enterprise-governance/issues/{iid}/resolve", json={"reason": "Conflict resolved."}, headers=rm_hdr)
    assert res1.status_code == 200 and res1.json()["status"] == "RESOLVED"
    assert len(res1.json()["history_json"]) == 3
    assert client.post(f"/api/v1/enterprise-governance/issues/{iid}/resolve", json={"reason": "Duplicate resolve attempt."}, headers=rm_hdr).status_code == 409

    # Scorecard endpoint
    sc = client.get("/api/v1/enterprise-governance/scorecard", headers=om_hdr)
    assert sc.status_code == 200 and sc.json()["available"] is True
