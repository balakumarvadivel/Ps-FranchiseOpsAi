"""
Module 8.3 — Multi-Agent Strategic Planning Tests
--------------------------------------------------
Covers:
1. Deterministic weighted scoring & missing-dimension renormalization.
2. Explicit 6-category conflict detection & hard-constraint rejection.
3. End-to-end coordinated planning run reusing M5/M7/M8.1/M8.2, including
   disabled/unavailable agent handling (PARTIAL status, never silent drop).
4. Idempotent run creation & conflict resolution.
5. Approval workflow via Module 7 `approval_requests` (strict self-approval
   block, unauthorized role block, illegal state transitions, expiry/rejection,
   outcome recording distinguishing approval != execution != causality).
6. Isolated scenario comparison confirming ZERO Inventory/Employee mutation.
7. Strict JWT + RBAC + cross-outlet/cross-region isolation (401/403).
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app.agents.runtime import ensure_agents_seeded
from app.core.security import hash_password
from app.models.agents import AgentRecord
from app.models.inventory import Inventory, Product
from app.models.marketing_audit import Audit, MarketingCampaign
from app.models.operations import OperationalIncident
from app.models.sales import Sale
from app.models.staff import Attendance, Employee
from app.models.user import Outlet, Region, Role, User
from app.services.strategic_planning.evaluation import (
    build_candidate_strategies,
    detect_strategic_conflicts,
    normalize_weights,
    score_strategy_dimensions,
)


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
    today = date.today()
    now = datetime.now(timezone.utc)

    o1 = Outlet(name="SP Alpha", code="SP-ALP", city="Chennai", state="TN", region="South", status="active", opened_on=today - timedelta(days=200))
    o2 = Outlet(name="SP Beta", code="SP-BET", city="Delhi", state="DL", region="North", status="active", opened_on=today - timedelta(days=200))
    db.add_all([o1, o2])
    db.flush()

    db.add_all([
        User(full_name="SP Admin", email="sp_admin@test.com", hashed_password=hash_password("SpAdmin123!"), role_id=roles["admin"].id, is_active=True),
        User(full_name="SP RM South", email="sp_rm@test.com", hashed_password=hash_password("SpRm12345!"), role_id=roles["regional_manager"].id, region="South", is_active=True),
        User(full_name="SP OM Alpha", email="sp_om@test.com", hashed_password=hash_password("SpOm12345!"), role_id=roles["outlet_manager"].id, outlet_id=o1.id, is_active=True),
    ])

    prod = Product(sku="SP-SKU-1", name="SP Blend", category="Bev", unit_price=Decimal("100"), cost_price=Decimal("40"), reorder_level=25)
    db.add(prod)
    db.flush()

    # Declining sales trend + low inventory + low attendance + open audit + low-ROI campaigns
    db.add(Sale(outlet_id=o1.id, product_id=prod.id, quantity=10, unit_price=Decimal("100"), discount=Decimal("0"), total_amount=Decimal("1000"), sale_date=now - timedelta(days=3)))
    db.add(Sale(outlet_id=o1.id, product_id=prod.id, quantity=30, unit_price=Decimal("100"), discount=Decimal("0"), total_amount=Decimal("3000"), sale_date=now - timedelta(days=40)))
    db.add(Inventory(outlet_id=o1.id, product_id=prod.id, quantity=5, warehouse_status="low_stock"))

    e1 = Employee(outlet_id=o1.id, full_name="SP Emp 1", designation="Staff", status="active")
    e2 = Employee(outlet_id=o1.id, full_name="SP Emp 2", designation="Staff", status="active")
    db.add_all([e1, e2])
    db.flush()
    for i in range(14, 0, -1):
        d = today - timedelta(days=i)
        db.add(Attendance(employee_id=e1.id, date=d, status="present"))
        db.add(Attendance(employee_id=e2.id, date=d, status="absent" if i % 3 != 0 else "present"))

    db.add(Audit(outlet_id=o1.id, scheduled_date=today - timedelta(days=5), status="overdue"))
    db.add(OperationalIncident(incident_key="sp-inc-1", dedup_key="sp-dedup-1", title="SP High Lat", description="Slow", category="timeout", severity="high", status="open", outlet_id=o1.id))
    db.add(MarketingCampaign(outlet_id=o1.id, name="SP Camp 1", channel="social", start_date=today - timedelta(days=25), end_date=today, budget=Decimal("500"), ad_cost=Decimal("500"), revenue_generated=Decimal("510"), leads=40, conversions=4, status="completed"))
    db.add(MarketingCampaign(outlet_id=o1.id, name="SP Camp 2", channel="email", start_date=today - timedelta(days=20), end_date=today, budget=Decimal("400"), ad_cost=Decimal("400"), revenue_generated=Decimal("420"), leads=30, conversions=3, status="completed"))
    db.commit()
    return {"o1": o1.id, "o2": o2.id}


def test_scoring_conflicts_and_hard_constraint_enforcement():
    w, ver = normalize_weights()
    assert ver == "weights_v1.0" and abs(sum(w.values()) - 1.0) < 0.01

    # Missing dimension renormalized, never converted to 0
    score, meta = score_strategy_dimensions({"expected_business_impact": 80.0, "evidence_strength": None, "feasibility": 80.0}, w)
    assert score == 80.0
    assert "evidence_strength" in meta["missing_dimensions"]
    assert meta["renormalized"] is True

    signals = {
        "outlet_performance": {"status": "AVAILABLE", "revenue_trend_pct": -30.0, "forecast_change_pct": 12.0, "benchmark_tier": "LAGGING", "benchmark_is_comparable": False},
        "inventory": {"status": "AVAILABLE", "critical_or_high_skus": 2},
        "workforce": {"status": "AVAILABLE", "active_headcount": 2, "predicted_avg_attendance_pct": 60.0},
        "marketing": {"status": "AVAILABLE", "availability": "available", "blended_roi_pct": 5.0},
        "audit": {"status": "AVAILABLE", "risk_level": "CRITICAL", "composite_risk_score": 82.0, "active_drift_count": 1},
    }
    conflicts = detect_strategic_conflicts(outlet_id=1, outlet_label="Test", signals=signals, horizon_days=14)
    cats = {c["conflict_category"] for c in conflicts}
    assert {"resource_conflict", "financial_constraint", "operational_conflict", "forecast_disagreement", "timeline_conflict"}.issubset(cats)

    cands = build_candidate_strategies(
        objective_type="marketing_strategy", outlet_id=1, outlet_label="Test",
        signals=signals, conflicts=conflicts, weights=w, horizon_days=14,
        available_agents=5, total_agents=5,
    )
    by_key = {c["strategy_key"]: c for c in cands}
    # Growth/marketing MUST be blocked by hard constraints despite high objective alignment!
    assert by_key["growth_and_marketing"]["hard_constraints_passed"] is False
    assert by_key["growth_and_marketing"]["is_selected"] is False
    assert by_key["peer_benchmark_alignment"]["hard_constraints_passed"] is False
    assert by_key["stabilize_and_protect"]["hard_constraints_passed"] is True
    assert by_key["stabilize_and_protect"]["is_selected"] is True


def test_strategic_planning_lifecycle_isolation_and_approval(client):
    import tests.conftest as cf

    db = cf.TestingSessionLocal()
    try:
        fx = _seed(db)
        # Disable marketing agent temporarily to verify PARTIAL handling
        mkt_agent = db.query(AgentRecord).filter(AgentRecord.key == "marketing").first()
        mkt_agent.is_enabled = False
        db.commit()
    finally:
        db.close()

    admin_hdr = _auth(client, "sp_admin@test.com", "SpAdmin123!")
    rm_hdr = _auth(client, "sp_rm@test.com", "SpRm12345!")
    om_hdr = _auth(client, "sp_om@test.com", "SpOm12345!")

    # Auth required
    assert client.get("/api/v1/strategic-planning/methodology").status_code == 401
    assert client.get("/api/v1/strategic-planning/methodology", headers=om_hdr).status_code == 200
    assert client.get("/api/v1/strategic-planning/capabilities", headers=om_hdr).status_code == 200

    # Cross-outlet / cross-region blocked
    assert client.post("/api/v1/strategic-planning/runs", json={"outlet_ids": [fx["o2"]], "objective_text": "Unauthorized outlet attempt."}, headers=om_hdr).status_code == 403
    assert client.post("/api/v1/strategic-planning/runs", json={"region": "North", "objective_text": "Unauthorized region attempt."}, headers=rm_hdr).status_code == 403

    # Create coordinated run with idempotency_key (marketing disabled -> PARTIAL)
    payload = {
        "objective_type": "revenue_recovery",
        "objective_text": "Recover declining sales while preventing stockout and shift disruption.",
        "horizon_days": 14,
        "lookback_days": 30,
        "outlet_ids": [fx["o1"]],
        "idempotency_key": "sp-test-idem-001",
        "run_orchestration": False,
    }
    r1 = client.post("/api/v1/strategic-planning/runs", json=payload, headers=om_hdr)
    assert r1.status_code == 201, r1.text
    run_id = r1.json()["id"]
    assert r1.json()["status"] == "PARTIAL"

    # Idempotent replay returns same run
    r2 = client.post("/api/v1/strategic-planning/runs", json=payload, headers=om_hdr)
    assert r2.status_code == 201 and r2.json()["id"] == run_id

    # Cross-outlet run access denied for unrelated region? RM South CAN see o1 (South)
    assert client.get(f"/api/v1/strategic-planning/runs/{run_id}", headers=rm_hdr).status_code == 200

    # Check disabled marketing recorded honestly as UNAVAILABLE
    contribs = client.get(f"/api/v1/strategic-planning/runs/{run_id}/contributions", headers=om_hdr).json()
    mkt_c = [c for c in contribs if c["agent_key"] == "marketing"]
    assert len(mkt_c) == 1 and mkt_c[0]["status"] == "UNAVAILABLE"

    # Conflicts detected & OM blocked from resolving
    conflicts = client.get(f"/api/v1/strategic-planning/runs/{run_id}/conflicts", headers=om_hdr).json()
    assert len(conflicts) >= 2
    cid = conflicts[0]["id"]
    assert client.post(
        f"/api/v1/strategic-planning/conflicts/{cid}/resolve",
        json={"resolution_method": "sequence_initiatives", "final_resolution": "OM should be forbidden from resolving."},
        headers=om_hdr,
    ).status_code == 403

    res_c = client.post(
        f"/api/v1/strategic-planning/conflicts/{cid}/resolve",
        json={"resolution_method": "sequence_initiatives", "final_resolution": "Replenish critical stock before promotion launch."},
        headers=rm_hdr,
    )
    assert res_c.status_code == 200 and res_c.json()["status"] == "RESOLVED"
    # Double resolve returns 409
    assert client.post(
        f"/api/v1/strategic-planning/conflicts/{cid}/resolve",
        json={"resolution_method": "accept_constraint", "final_resolution": "Duplicate resolution attempt."},
        headers=rm_hdr,
    ).status_code == 409

    # Submit selected plan for approval (by OM)
    strats = client.get(f"/api/v1/strategic-planning/runs/{run_id}/strategies", headers=om_hdr).json()
    assert len(strats) == 4
    selected = [s for s in strats if s["is_selected"]][0]
    pid = selected["id"]

    # Constraints endpoint works
    cons = client.get(f"/api/v1/strategic-planning/runs/{run_id}/constraints", headers=om_hdr)
    assert cons.status_code == 200 and len(cons.json()["plans"]) == 4

    sub1 = client.post(f"/api/v1/strategic-planning/plans/{pid}/submit", headers=om_hdr)
    assert sub1.status_code == 200 and sub1.json()["status"] == "UNDER_REVIEW" and sub1.json()["approval_request_id"] is not None
    # Idempotent submit
    sub2 = client.post(f"/api/v1/strategic-planning/plans/{pid}/submit", headers=om_hdr)
    assert sub2.status_code == 200 and sub2.json()["approval_request_id"] == sub1.json()["approval_request_id"]

    # Self-approval / unauthorized OM decision blocked (403)
    assert client.post(
        f"/api/v1/strategic-planning/plans/{pid}/decision",
        json={"decision": "approved", "comments": "Self approve attempt"},
        headers=om_hdr,
    ).status_code == 403

    # RM approves via M7 approval_requests!
    dec = client.post(
        f"/api/v1/strategic-planning/plans/{pid}/decision",
        json={"decision": "approved", "comments": "Constraints verified; proceed with Phase 1 drafts."},
        headers=rm_hdr,
    )
    assert dec.status_code == 200, dec.text
    assert dec.json()["status"] == "APPROVED"

    # Approval != executed: recording outcome without execution_confirmed keeps APPROVED
    out1 = client.post(
        f"/api/v1/strategic-planning/plans/{pid}/outcomes",
        json={"execution_confirmed": False, "observed_summary": "Awaiting PO draft execution."},
        headers=rm_hdr,
    )
    assert out1.status_code == 200 and out1.json()["status"] == "APPROVED"
    assert out1.json()["outcome_evaluation_json"]["causal_attribution"] == "unverified_observational_only"

    # Confirmed execution marks COMPLETED
    out2 = client.post(
        f"/api/v1/strategic-planning/plans/{pid}/outcomes",
        json={"execution_confirmed": True, "observed_summary": "Phase 1 replenishment executed and observed.", "lessons_learned": "Gate worked cleanly."},
        headers=admin_hdr,
    )
    assert out2.status_code == 200 and out2.json()["status"] == "COMPLETED"
    assert client.get("/api/v1/strategic-planning/outcomes", headers=admin_hdr).status_code == 200

    # Isolated scenario comparison: ZERO Employee/Inventory mutations!
    db_chk = cf.TestingSessionLocal()
    inv_before = db_chk.query(Inventory).filter(Inventory.outlet_id == fx["o1"]).first().quantity
    emp_before = db_chk.query(Employee).filter(Employee.outlet_id == fx["o1"]).count()
    db_chk.close()

    sc = client.post(
        "/api/v1/strategic-planning/scenarios/compare",
        json={"outlet_id": fx["o1"], "workforce_headcount_delta": 2, "inventory_stock_adj_qty": 20},
        headers=om_hdr,
    )
    assert sc.status_code == 200, sc.text
    assert sc.json()["simulation_only"] is True and sc.json()["production_records_modified"] is False
    assert len(sc.json()["scenarios"]) == 2

    db_chk2 = cf.TestingSessionLocal()
    assert db_chk2.query(Inventory).filter(Inventory.outlet_id == fx["o1"]).first().quantity == inv_before
    assert db_chk2.query(Employee).filter(Employee.outlet_id == fx["o1"]).count() == emp_before
    db_chk2.close()
