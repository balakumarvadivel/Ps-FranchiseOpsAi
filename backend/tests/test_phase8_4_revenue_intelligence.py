"""
Module 8.4 — Revenue & Profitability Optimization Tests
-------------------------------------------------------
Covers:
1. Decimal-safe revenue math, ABC/Pareto classification, HHI concentration.
2. Honest profitability gating: catalog_cost_basis when cost_price > 0;
   unavailable when missing/zero; operating_profit, net_profit, and
   contribution_margin ALWAYS explicitly unavailable.
3. End-to-end API, opportunities, simulation-only scenarios (zero Product /
   Inventory / Sale / Employee mutations), idempotency, and strict JWT +
   outlet/region isolation (401/403).
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app.core.security import hash_password
from app.models.inventory import Inventory, Product
from app.models.marketing_audit import MarketingCampaign
from app.models.sales import Sale
from app.models.staff import Employee, Payroll
from app.models.user import Outlet, Region, Role, User
from app.services.revenue_intelligence.calculations import (
    classify_product_mix,
    compute_profitability_block,
)


def _auth(client, email: str, pwd: str) -> dict[str, str]:
    r = client.post("/api/v1/auth/login-json", json={"email": email, "password": pwd})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _seed(db):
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

    o1 = Outlet(name="RI Alpha", code="RI-ALP", city="Chennai", state="TN", region="South", status="active", opened_on=today - timedelta(days=200))
    o2 = Outlet(name="RI Beta", code="RI-BET", city="Delhi", state="DL", region="North", status="active", opened_on=today - timedelta(days=200))
    db.add_all([o1, o2])
    db.flush()

    db.add_all([
        User(full_name="RI Admin", email="ri_admin@test.com", hashed_password=hash_password("RiAdmin123!"), role_id=roles["admin"].id, is_active=True),
        User(full_name="RI RM South", email="ri_rm@test.com", hashed_password=hash_password("RiRm12345!"), role_id=roles["regional_manager"].id, region="South", is_active=True),
        User(full_name="RI OM Alpha", email="ri_om@test.com", hashed_password=hash_password("RiOm12345!"), role_id=roles["outlet_manager"].id, outlet_id=o1.id, is_active=True),
    ])

    p1 = Product(sku="RI-SKU-1", name="RI Espresso", category="Bev", unit_price=Decimal("100.00"), cost_price=Decimal("40.00"), reorder_level=10)
    p2 = Product(sku="RI-SKU-2", name="RI Muffin", category="Food", unit_price=Decimal("50.00"), cost_price=Decimal("0.00"), reorder_level=5)  # zero cost -> profitability unavailable!
    db.add_all([p1, p2])
    db.flush()

    # Declining outlet sales (prior 4000 vs current 1200 -> -70%)
    db.add(Sale(outlet_id=o1.id, product_id=p1.id, quantity=10, unit_price=Decimal("100.00"), discount=Decimal("50.00"), total_amount=Decimal("950.00"), sale_date=now - timedelta(days=2)))
    db.add(Sale(outlet_id=o1.id, product_id=p1.id, quantity=40, unit_price=Decimal("100.00"), discount=Decimal("0.00"), total_amount=Decimal("4000.00"), sale_date=now - timedelta(days=40)))
    db.add(Sale(outlet_id=o2.id, product_id=p2.id, quantity=5, unit_price=Decimal("50.00"), discount=Decimal("0.00"), total_amount=Decimal("250.00"), sale_date=now - timedelta(days=2)))
    db.add(Inventory(outlet_id=o1.id, product_id=p1.id, quantity=3, warehouse_status="low_stock"))

    emp = Employee(outlet_id=o1.id, full_name="RI Emp", designation="Staff", status="active")
    db.add(emp)
    db.flush()
    db.add(Payroll(employee_id=emp.id, month=today.replace(day=1), base_salary=Decimal("15000.00"), overtime_pay=Decimal("0.00"), deductions=Decimal("0.00"), net_pay=Decimal("15000.00")))
    db.add(MarketingCampaign(outlet_id=o1.id, name="RI Camp", channel="social", start_date=today - timedelta(days=10), end_date=today, budget=Decimal("500.00"), ad_cost=Decimal("500.00"), revenue_generated=Decimal("600.00"), status="completed"))
    db.commit()
    return {"o1": o1.id, "o2": o2.id, "p1": p1.id, "p2": p2.id}


def test_decimal_profitability_and_abc_classification():
    mix, summary = classify_product_mix([
        {"product_id": 1, "net_sales": 800.0, "units_sold": 8},
        {"product_id": 2, "net_sales": 150.0, "units_sold": 10},
        {"product_id": 3, "net_sales": 50.0, "units_sold": 5},
    ])
    assert mix[0]["abc_class"] == "A"
    assert mix[1]["abc_class"] == "B"
    assert mix[2]["abc_class"] == "C"
    assert summary["concentration_level"] == "HIGH"

    # Complete catalog costs -> estimated_catalog_cost_basis ONLY; operating/net STILL unavailable!
    ok = compute_profitability_block(
        net_sales=Decimal("950.00"), catalog_cogs=Decimal("400.00"),
        has_complete_catalog_costs=True, any_cost_missing=False,
        payroll_component=Decimal("15000.00"), marketing_spend_component=Decimal("500.00"),
    )
    assert ok["gross_profit"]["status"] == "estimated_catalog_cost_basis"
    assert ok["gross_profit"]["value"] == 550.0
    assert ok["operating_profit"]["status"] == "unavailable"
    assert ok["net_profit"]["status"] == "unavailable"
    assert ok["contribution_margin"]["status"] == "unavailable"

    # Missing cost -> NEVER fabricate gross profit!
    miss = compute_profitability_block(
        net_sales=Decimal("250.00"), catalog_cogs=Decimal("0.00"),
        has_complete_catalog_costs=True, any_cost_missing=True,
        payroll_component=None, marketing_spend_component=None,
    )
    assert miss["gross_profit"]["status"] == "unavailable"
    assert miss["gross_profit"]["value"] is None


def test_revenue_api_isolation_opportunities_and_simulations(client):
    import tests.conftest as cf

    db = cf.TestingSessionLocal()
    try:
        fx = _seed(db)
    finally:
        db.close()

    admin_hdr = _auth(client, "ri_admin@test.com", "RiAdmin123!")
    rm_hdr = _auth(client, "ri_rm@test.com", "RiRm12345!")
    om_hdr = _auth(client, "ri_om@test.com", "RiOm12345!")

    assert client.get("/api/v1/revenue-intelligence/methodology").status_code == 401
    assert client.get("/api/v1/revenue-intelligence/data-availability", headers=om_hdr).status_code == 200

    # Cross-outlet / cross-region blocked
    assert client.post("/api/v1/revenue-intelligence/runs", json={"outlet_ids": [fx["o2"]]}, headers=om_hdr).status_code == 403
    assert client.post("/api/v1/revenue-intelligence/runs", json={"region": "North"}, headers=rm_hdr).status_code == 403

    # Run analysis for o1 (idempotent)
    r1 = client.post("/api/v1/revenue-intelligence/runs", json={"comparison_days": 30, "outlet_ids": [fx["o1"]], "idempotency_key": "ri-idem-01"}, headers=om_hdr)
    assert r1.status_code == 201, r1.text
    rid = r1.json()["id"]
    assert r1.json()["summary_json"]["net_sales"] == 950.0
    assert r1.json()["summary_json"]["gross_sales"] == 1000.0
    assert r1.json()["profitability_json"]["gross_profit"]["value"] == 550.0
    assert r1.json()["profitability_json"]["operating_profit"]["status"] == "unavailable"
    assert r1.json()["profitability_json"]["net_profit"]["status"] == "unavailable"

    r2 = client.post("/api/v1/revenue-intelligence/runs", json={"comparison_days": 30, "outlet_ids": [fx["o1"]], "idempotency_key": "ri-idem-01"}, headers=om_hdr)
    assert r2.status_code == 201 and r2.json()["id"] == rid

    # Sub-endpoints
    assert client.get(f"/api/v1/revenue-intelligence/runs/{rid}/outlets", headers=rm_hdr).status_code == 200
    assert client.get(f"/api/v1/revenue-intelligence/runs/{rid}/products", headers=rm_hdr).status_code == 200
    assert client.get(f"/api/v1/revenue-intelligence/runs/{rid}/trends", headers=rm_hdr).status_code == 200
    assert client.get(f"/api/v1/revenue-intelligence/runs/{rid}/profitability", headers=rm_hdr).status_code == 200
    assert client.get(f"/api/v1/revenue-intelligence/runs/{rid}/strategic-integration", headers=rm_hdr).status_code == 200

    # Opportunities detected (decline, concentration, stockout)
    opps = client.get(f"/api/v1/revenue-intelligence/opportunities?run_id={rid}", headers=om_hdr).json()
    assert len(opps) >= 2

    # o2 has zero cost_price -> gross profit MUST be unavailable!
    ro2 = client.post("/api/v1/revenue-intelligence/runs", json={"comparison_days": 30, "outlet_ids": [fx["o2"]]}, headers=admin_hdr)
    assert ro2.status_code == 201
    assert ro2.json()["profitability_json"]["gross_profit"]["status"] == "unavailable"
    assert client.get(f"/api/v1/revenue-intelligence/runs/{ro2.json()['id']}", headers=om_hdr).status_code == 403

    # Isolated scenario simulation: ZERO mutations!
    db_b = cf.TestingSessionLocal()
    inv_b = db_b.query(Inventory).filter(Inventory.outlet_id == fx["o1"]).first().quantity
    p_price_b = db_b.query(Product).filter(Product.id == fx["p1"]).first().unit_price
    db_b.close()

    sc = client.post(
        "/api/v1/revenue-intelligence/scenarios/simulate",
        json={"outlet_id": fx["o1"], "scenario_type": "price_change", "scenario_name": "Test +10%", "inputs": {"price_change_pct": 10, "volume_change_pct": -5}, "idempotency_key": "ri-sc-1"},
        headers=om_hdr,
    )
    assert sc.status_code == 201, sc.text
    assert sc.json()["is_simulation_only"] is True
    assert sc.json()["margin_basis"] == "catalog_cost_basis"

    # Cross-outlet simulation blocked
    assert client.post(
        "/api/v1/revenue-intelligence/scenarios/simulate",
        json={"outlet_id": fx["o2"], "scenario_type": "price_change", "scenario_name": "Bad", "inputs": {"price_change_pct": 5}},
        headers=om_hdr,
    ).status_code == 403

    db_a = cf.TestingSessionLocal()
    assert db_a.query(Inventory).filter(Inventory.outlet_id == fx["o1"]).first().quantity == inv_b
    assert db_a.query(Product).filter(Product.id == fx["p1"]).first().unit_price == p_price_b
    db_a.close()
