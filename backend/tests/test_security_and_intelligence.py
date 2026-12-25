from datetime import date, datetime, time, timedelta

from app.services.ai.forecasting import evaluate_forecast_backtest
from app.services.ai.staff_ai import shift_optimization_suggestions
from app.models.inventory import Product, Inventory
from app.models.sales import Sale
from app.models.staff import Employee, Shift
from app.models.marketing_audit import Audit
from tests.conftest import TestingSessionLocal


def _register_and_headers(client, email, role, outlet_id=None, region=None):
    payload = {
        "full_name": email.split("@")[0],
        "email": email,
        "password": "StrongPassword123",
        "role": role,
    }
    if outlet_id is not None:
        payload["outlet_id"] = outlet_id
    if region is not None:
        payload["region"] = region
    r = client.post("/api/v1/auth/register", json=payload)
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _create_outlet(client, headers, name, code, region):
    r = client.post("/api/v1/outlets", json={
        "name": name, "code": code, "city": "City", "state": "State", "region": region,
    }, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_second_admin_self_registration_blocked(client, auth_headers):
    r = client.post("/api/v1/auth/register", json={
        "full_name": "Evil", "email": "evil@test.com", "password": "EvilPassword123", "role": "admin",
    })
    assert r.status_code == 403


def test_register_outlet_manager_rejects_missing_outlet(client):
    r = client.post("/api/v1/auth/register", json={
        "full_name": "No Outlet", "email": "nooutlet@test.com", "password": "Password123",
        "role": "outlet_manager", "outlet_id": 99999,
    })
    assert r.status_code == 400


def test_password_reset_flow_end_to_end(client, auth_headers):
    forgot = client.post("/api/v1/auth/forgot-password", json={"email": "admin@test.com"})
    assert forgot.status_code == 200
    token = forgot.json()["dev_reset_token"]

    reset = client.post("/api/v1/auth/reset-password", json={
        "token": token, "new_password": "NewAdminPassword123",
    })
    assert reset.status_code == 200

    old_login = client.post("/api/v1/auth/login-json", json={"email": "admin@test.com", "password": "AdminPass123"})
    assert old_login.status_code == 401
    new_login = client.post("/api/v1/auth/login-json", json={"email": "admin@test.com", "password": "NewAdminPassword123"})
    assert new_login.status_code == 200


def test_inventory_catalog_endpoints_require_auth_and_role(client, auth_headers):
    prod_payload = {
        "sku": "SEC-001", "name": "Protected Item", "category": "Food",
        "unit_price": 100, "cost_price": 50, "reorder_level": 10,
    }
    sup_payload = {"name": "Protected Supplier"}

    # Unauthenticated blocked
    assert client.post("/api/v1/inventory/products", json=prod_payload).status_code == 401
    assert client.post("/api/v1/inventory/suppliers", json=sup_payload).status_code == 401

    # Outlet manager blocked
    oid = _create_outlet(client, auth_headers, "Store A", "STA-1", "South")
    om_headers = _register_and_headers(client, "om@test.com", "outlet_manager", outlet_id=oid)
    assert client.post("/api/v1/inventory/products", json=prod_payload, headers=om_headers).status_code == 403
    assert client.post("/api/v1/inventory/suppliers", json=sup_payload, headers=om_headers).status_code == 403

    # Admin allowed
    assert client.post("/api/v1/inventory/products", json=prod_payload, headers=auth_headers).status_code == 201
    assert client.post("/api/v1/inventory/suppliers", json=sup_payload, headers=auth_headers).status_code == 201


def test_regional_manager_campaign_and_payroll_scoping(client, auth_headers):
    north_id = _create_outlet(client, auth_headers, "North Store", "N-1", "North")
    south_id = _create_outlet(client, auth_headers, "South Store", "S-1", "South")
    rm_south = _register_and_headers(client, "rmsouth@test.com", "regional_manager", region="South")

    # Cannot create network-wide campaign or north campaign
    base_camp = {"name": "Test", "channel": "social", "start_date": str(date.today()), "budget": 5000}
    assert client.post("/api/v1/marketing/campaigns", json={**base_camp, "outlet_id": None}, headers=rm_south).status_code == 403
    assert client.post("/api/v1/marketing/campaigns", json={**base_camp, "outlet_id": north_id}, headers=rm_south).status_code == 403
    assert client.post("/api/v1/marketing/campaigns", json={**base_camp, "outlet_id": south_id}, headers=rm_south).status_code == 201

    # Cannot record payroll for north employee
    emp_r = client.post("/api/v1/staff/employees", json={"outlet_id": north_id, "full_name": "North Staff"}, headers=auth_headers)
    emp_id = emp_r.json()["id"]
    payroll_r = client.post("/api/v1/staff/payroll", json={
        "employee_id": emp_id, "month": str(date.today().replace(day=1)), "base_salary": 20000,
    }, headers=rm_south)
    assert payroll_r.status_code == 403


def test_data_validation_commit_discount_and_status(client, auth_headers):
    oid = _create_outlet(client, auth_headers, "Val Store", "VAL-1", "East")
    prod = client.post("/api/v1/inventory/products", json={
        "sku": "VAL-SKU", "name": "Test SKU", "category": "Food",
        "unit_price": 100, "cost_price": 40, "reorder_level": 20,
    }, headers=auth_headers).json()

    # Commit sales with discount
    r_sales = client.post("/api/v1/data-validation/commit", json={
        "dataset_type": "sales",
        "rows": [{"outlet_id": oid, "product_id": prod["id"], "quantity": 2, "unit_price": 100, "discount": 30}],
    }, headers=auth_headers)
    assert r_sales.status_code == 200 and r_sales.json()["inserted"] == 1
    sales_list = client.get(f"/api/v1/sales?outlet_id={oid}", headers=auth_headers).json()
    assert sales_list[0]["total_amount"] == 170.0

    # Commit inventory below reorder level -> warehouse_status should be low_stock
    r_inv = client.post("/api/v1/data-validation/commit", json={
        "dataset_type": "inventory",
        "rows": [{"outlet_id": oid, "product_id": prod["id"], "quantity": 5}],
    }, headers=auth_headers)
    assert r_inv.status_code == 200 and r_inv.json()["inserted"] == 1
    inv_list = client.get(f"/api/v1/inventory?outlet_id={oid}", headers=auth_headers).json()
    assert inv_list[0]["warehouse_status"] == "low_stock"


def test_ai_demand_risk_root_cause_and_real_margin(client, auth_headers):
    oid = _create_outlet(client, auth_headers, "AI Store", "AI-1", "West")
    db = TestingSessionLocal()
    try:
        p = Product(sku="AI-P1", name="Widget", category="Food", unit_price=100, cost_price=50, reorder_level=10)
        db.add(p)
        db.commit()
        db.refresh(p)

        db.add(Inventory(outlet_id=oid, product_id=p.id, quantity=0, warehouse_status="out_of_stock"))
        # 50% real margin (unit_price=100, cost=50), NOT hardcoded 22%
        db.add(Sale(outlet_id=oid, product_id=p.id, quantity=4, unit_price=100, total_amount=400, discount=0,
                    sale_date=datetime.utcnow() - timedelta(days=1)))
        # Overdue audit
        db.add(Audit(outlet_id=oid, scheduled_date=date.today() - timedelta(days=40), status="pending"))
        db.commit()
    finally:
        db.close()

    # Executive summary uses real 50.0% profit margin
    summary = client.get("/api/v1/ai/executive-summary", headers=auth_headers)
    assert summary.status_code == 200
    assert summary.json()["profit_margin_percent"] == 50.0

    # Inventory demand forecast
    demand = client.get(f"/api/v1/ai/forecast/inventory-demand?outlet_id={oid}", headers=auth_headers)
    assert demand.status_code == 200
    assert demand.json()[0]["stockout_risk"] == "critical"
    assert demand.json()[0]["is_forecast"] is True

    # Risk predictions detect both inventory and audit risks
    risks = client.get(f"/api/v1/ai/risk-predictions?outlet_id={oid}", headers=auth_headers)
    assert risks.status_code == 200
    domains = {r["domain"] for r in risks.json()}
    assert "inventory" in domains and "audit" in domains

    # Root-cause analysis returns concrete causes
    rc = client.get(f"/api/v1/ai/root-cause/{oid}", headers=auth_headers)
    assert rc.status_code == 200
    assert len(rc.json()["causes"]) >= 1

    # Slow moving endpoint works
    slow = client.get(f"/api/v1/inventory/slow-moving?outlet_id={oid}", headers=auth_headers)
    assert slow.status_code == 200


def test_shift_optimization_uses_full_shift_interval():
    db = TestingSessionLocal()
    try:
        from app.models.user import Outlet
        o = Outlet(name="Shift Store", code="SH-1", city="C", state="S", region="North")
        p = Product(sku="SH-P1", name="Coffee", category="Bev", unit_price=50, cost_price=20, reorder_level=10)
        db.add_all([o, p])
        db.commit()
        db.refresh(o)
        db.refresh(p)

        e1 = Employee(outlet_id=o.id, full_name="Alice", status="active")
        e2 = Employee(outlet_id=o.id, full_name="Bob", status="active")
        db.add_all([e1, e2])
        db.commit()
        db.refresh(e1)
        db.refresh(e2)

        # Two shifts 09:00 -> 17:00 cover noon (12:00) even though they start at 09:00
        d = date.today() - timedelta(days=1)
        db.add(Shift(employee_id=e1.id, shift_date=d, start_time=time(9, 0), end_time=time(17, 0), status="completed"))
        db.add(Shift(employee_id=e2.id, shift_date=d, start_time=time(9, 0), end_time=time(17, 0), status="completed"))

        # Peak sales at 12:00
        for _ in range(5):
            db.add(Sale(outlet_id=o.id, product_id=p.id, quantity=1, unit_price=50, total_amount=50, discount=0,
                        sale_date=datetime.combine(d, time(12, 30))))
        db.commit()

        suggestions = shift_optimization_suggestions(db, o.id)
        assert suggestions == []
    finally:
        db.close()


def test_evaluate_forecast_backtest():
    history = [float(100 + i * 5) for i in range(20)]
    bt = evaluate_forecast_backtest(history, holdout=5)
    assert bt is not None
    assert bt["holdout_days"] == 5
    assert len(bt["actual"]) == 5 and len(bt["predicted"]) == 5
    assert bt["mae"] >= 0
    assert evaluate_forecast_backtest([1.0, 2.0, 3.0], holdout=5) is None
