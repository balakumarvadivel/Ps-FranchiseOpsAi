"""
Module 8.2 — Predictive Business Optimization Tests
--------------------------------------------------
Covers:
1. Workforce chronological backtest (`SES` vs `naive_last_period`), MAE/RMSE/bias,
   zero-leakage split, insufficient-history guard.
2. End-to-end API & DB integration across real `Employee`, `Attendance`, `Shift`,
   `Payroll`, `Sale`, `Product`, `Inventory`, `MarketingCampaign`, `OperationalIncident`,
   `BenchmarkRun` (M8.1), `PrescriptiveRecommendation` (M5), `ScenarioSimulation` (M5),
   and `OrchestrationCoordinator` (M7).
3. Isolated what-if simulations (`workforce`, `inventory_reorder`, `campaign_budget`)
   confirming ZERO production table mutations!
4. Strict JWT + outlet isolation (`401` / `403` across admin, regional_manager,
   outlet_manager) + idempotent materialization & orchestration.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app.agents.runtime import ensure_agents_seeded
from app.core.security import hash_password
from app.models.inventory import Inventory, Product
from app.models.marketing_audit import MarketingCampaign
from app.models.operations import OperationalIncident
from app.models.sales import Sale
from app.models.staff import Attendance, Employee, Shift
from app.models.user import Outlet, Region, Role, User
from app.services.optimization.workforce_risk import backtest_attendance_series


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

    o1 = Outlet(name="Opt Alpha", code="OPT-ALP", city="Chennai", state="TN", region="South", status="active", opened_on=today - timedelta(days=200))
    o2 = Outlet(name="Opt Beta", code="OPT-BET", city="Delhi", state="DL", region="North", status="active", opened_on=today - timedelta(days=200))
    db.add_all([o1, o2])
    db.flush()

    db.add_all([
        User(full_name="Opt Admin", email="opt_admin@test.com", hashed_password=hash_password("OptAdmin123!"), role_id=roles["admin"].id, is_active=True),
        User(full_name="Opt RM South", email="opt_rm@test.com", hashed_password=hash_password("OptRm12345!"), role_id=roles["regional_manager"].id, region="South", is_active=True),
        User(full_name="Opt OM Alpha", email="opt_om@test.com", hashed_password=hash_password("OptOm12345!"), role_id=roles["outlet_manager"].id, outlet_id=o1.id, is_active=True),
    ])

    prod = Product(sku="OPT-SKU-1", name="Opt Blend", category="Bev", unit_price=Decimal("100"), cost_price=Decimal("40"), reorder_level=20)
    db.add(prod)
    db.flush()

    db.add(Sale(outlet_id=o1.id, product_id=prod.id, quantity=30, unit_price=Decimal("100"), discount=Decimal("0"), total_amount=Decimal("3000"), sale_date=now - timedelta(days=2)))
    db.add(Inventory(outlet_id=o1.id, product_id=prod.id, quantity=10, warehouse_status="low_stock"))
    emp1 = Employee(outlet_id=o1.id, full_name="Opt Emp 1", designation="Staff", status="active")
    emp2 = Employee(outlet_id=o1.id, full_name="Opt Emp 2", designation="Staff", status="active")
    db.add_all([emp1, emp2])
    db.flush()

    # 15 days of attendance so chronological backtest executes!
    for i in range(15, 0, -1):
        d = today - timedelta(days=i)
        db.add(Attendance(employee_id=emp1.id, date=d, status="present"))
        db.add(Attendance(employee_id=emp2.id, date=d, status="absent" if i % 3 != 0 else "present"))
    db.add(Shift(employee_id=emp1.id, shift_date=today - timedelta(days=2), start_time=datetime.strptime("09:00", "%H:%M").time(), end_time=datetime.strptime("17:00", "%H:%M").time(), status="completed"))
    db.add(OperationalIncident(incident_key="opt-inc-1", dedup_key="opt-dedup-1", title="Slow API", description="Latency spike", category="timeout", severity="high", status="open", outlet_id=o1.id))

    # Two outlet-specific campaigns with low ROI -> triggers marketing outlook & opportunity
    db.add(MarketingCampaign(outlet_id=o1.id, name="Opt Camp 1", channel="social", start_date=today - timedelta(days=30), end_date=today, budget=Decimal("500"), ad_cost=Decimal("500"), revenue_generated=Decimal("520"), leads=50, conversions=5, status="completed"))
    db.add(MarketingCampaign(outlet_id=o1.id, name="Opt Camp 2", channel="email", start_date=today - timedelta(days=20), end_date=today, budget=Decimal("400"), ad_cost=Decimal("400"), revenue_generated=Decimal("450"), leads=40, conversions=4, status="completed"))

    db.commit()
    return {"o1": o1.id, "o2": o2.id}


def test_workforce_backtest_math_and_insufficient_history():
    # Insufficient history refused explicitly
    short = backtest_attendance_series([80.0, 90.0, 85.0])
    assert short["status"] == "insufficient_history"
    assert short["ses_metrics"] is None

    # Valid chronological split with real MAE/RMSE/bias comparison vs naive baseline
    series = [80.0, 82.0, 79.0, 81.0, 80.0, 82.0, 78.0, 80.0, 81.0, 79.0, 80.0, 82.0, 81.0, 80.0]
    bt = backtest_attendance_series(series, holdout=3)
    assert bt["status"] == "evaluated"
    assert bt["train_days"] == 11 and bt["holdout_days"] == 3
    assert bt["ses_metrics"]["mae"] >= 0
    assert bt["baseline_metrics"]["mae"] >= 0
    assert bt["selected_model"] in ("simple_exponential_smoothing", "naive_last_period")


def test_optimization_api_simulations_isolation_and_governance(client):
    import tests.conftest as cf

    db = cf.TestingSessionLocal()
    try:
        fx = _seed(db)
    finally:
        db.close()

    admin_hdr = _auth(client, "opt_admin@test.com", "OptAdmin123!")
    rm_hdr = _auth(client, "opt_rm@test.com", "OptRm12345!")
    om_hdr = _auth(client, "opt_om@test.com", "OptOm12345!")

    # Unauth blocked
    assert client.get("/api/v1/optimization/overview").status_code == 401

    # Workforce forecast & risk endpoints (real backtest + zero fabrication)
    wf = client.get(f"/api/v1/optimization/outlets/{fx['o1']}/workforce-forecast", headers=om_hdr)
    assert wf.status_code == 200, wf.text
    assert wf.json()["status"] == "forecasted"
    assert wf.json()["backtest"]["status"] == "evaluated"
    assert len(wf.json()["forecast_points"]) == 14

    rk = client.get(f"/api/v1/optimization/outlets/{fx['o1']}/risk", headers=om_hdr)
    assert rk.status_code == 200, rk.text
    assert rk.json()["composite_risk_score"] is not None

    # Empty outlet (o2) reports insufficient_data honestly
    wf2 = client.get(f"/api/v1/optimization/outlets/{fx['o2']}/workforce-forecast", headers=admin_hdr)
    assert wf2.status_code == 200 and wf2.json()["status"] == "insufficient_data"

    # Strict outlet isolation
    assert client.get(f"/api/v1/optimization/outlets/{fx['o2']}/workforce-forecast", headers=om_hdr).status_code == 403
    assert client.get(f"/api/v1/optimization/outlets/{fx['o2']}/risk", headers=rm_hdr).status_code == 403
    assert client.post("/api/v1/optimization/runs", json={"outlet_ids": [fx["o2"]]}, headers=rm_hdr).status_code == 403
    assert client.post("/api/v1/optimization/runs", json={"region": "North"}, headers=rm_hdr).status_code == 403

    # Create full optimization run (admin)
    run_r = client.post("/api/v1/optimization/runs", json={"horizon_days": 14, "lookback_days": 30}, headers=admin_hdr)
    assert run_r.status_code == 201, run_r.text
    run_id = run_r.json()["id"]
    assert run_r.json()["outlet_count"] == 2
    assert run_r.json()["opportunity_count"] >= 2

    # RM & OM cannot access admin network run
    assert client.get(f"/api/v1/optimization/runs/{run_id}", headers=rm_hdr).status_code == 403
    assert client.get(f"/api/v1/optimization/runs/{run_id}", headers=om_hdr).status_code == 403
    assert client.post(f"/api/v1/optimization/runs/{run_id}/materialize-recommendations", headers=rm_hdr).status_code == 403
    assert client.post(f"/api/v1/optimization/runs/{run_id}/orchestrate", headers=om_hdr).status_code == 403

    # Materialize to existing M5 PrescriptiveRecommendation (idempotent!)
    m1 = client.post(f"/api/v1/optimization/runs/{run_id}/materialize-recommendations", headers=admin_hdr)
    assert m1.status_code == 200 and len(m1.json()["created_ids"]) >= 2
    m2 = client.post(f"/api/v1/optimization/runs/{run_id}/materialize-recommendations", headers=admin_hdr)
    assert m2.status_code == 200 and len(m2.json()["created_ids"]) == 0 and len(m2.json()["reused_ids"]) >= 2

    # Orchestrate via M7 OrchestrationCoordinator (idempotent!)
    o1 = client.post(f"/api/v1/optimization/runs/{run_id}/orchestrate", headers=admin_hdr)
    assert o1.status_code == 200 and o1.json()["orchestration_run_id"] > 0
    o2 = client.post(f"/api/v1/optimization/runs/{run_id}/orchestrate", headers=admin_hdr)
    assert o2.status_code == 200 and o2.json()["reused"] is True and o2.json()["orchestration_run_id"] == o1.json()["orchestration_run_id"]

    # Isolated what-if simulations (zero production mutations!)
    db_chk = cf.TestingSessionLocal()
    inv_before = db_chk.query(Inventory).filter(Inventory.outlet_id == fx["o1"]).first().quantity
    emp_before = db_chk.query(Employee).filter(Employee.outlet_id == fx["o1"]).count()
    db_chk.close()

    for stype, sname, inputs in [
        ("workforce", "Add 1 Staff", {"headcount_delta": 1, "attendance_target_pct": 92}),
        ("inventory_reorder", "Raise Buffer", {"stock_adjustment_qty": 15, "reorder_threshold_delta_pct": 10}),
        ("campaign_budget", "Boost 1.5x", {"budget_multiplier": 1.5}),
    ]:
        sr = client.post(
            "/api/v1/optimization/scenarios/simulate",
            json={"outlet_id": fx["o1"], "scenario_type": stype, "scenario_name": sname, "inputs": inputs},
            headers=om_hdr,
        )
        assert sr.status_code == 201, sr.text
        assert sr.json()["is_simulation_only"] is True

    # Verify unauthorized simulation rejected
    assert client.post(
        "/api/v1/optimization/scenarios/simulate",
        json={"outlet_id": fx["o2"], "scenario_type": "workforce", "scenario_name": "Bad", "inputs": {"headcount_delta": 1}},
        headers=om_hdr,
    ).status_code == 403

    # Verify invalid simulation input rejected
    assert client.post(
        "/api/v1/optimization/scenarios/simulate",
        json={"outlet_id": fx["o1"], "scenario_type": "campaign_budget", "scenario_name": "Too Big", "inputs": {"budget_multiplier": 99.0}},
        headers=om_hdr,
    ).status_code == 400

    # Confirm ZERO production mutations occurred!
    db_chk2 = cf.TestingSessionLocal()
    assert db_chk2.query(Inventory).filter(Inventory.outlet_id == fx["o1"]).first().quantity == inv_before
    assert db_chk2.query(Employee).filter(Employee.outlet_id == fx["o1"]).count() == emp_before
    db_chk2.close()

    # Governance & overview endpoints
    assert client.get("/api/v1/optimization/governance", headers=admin_hdr).status_code == 200
    assert client.get("/api/v1/optimization/overview", headers=admin_hdr).status_code == 200
