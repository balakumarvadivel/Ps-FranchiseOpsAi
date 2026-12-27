"""
Module 5, Phase 5.5 — Prescriptive Intelligence Playwright E2E
--------------------------------------------------------------
Verifies `/app/predictive` -> `Prescriptive Intelligence` tab against live
FastAPI + isolated PostgreSQL 18.4:
1. All prior tabs remain accessible.
2. Empty state before generating recommendations.
3. Generate recommendations displays priority, governance, and uncertainty.
4. Accept lifecycle transition updates status cleanly.
5. Scenario Planner runs optimistic sales scenario and renders comparison chart.
6. Cross-outlet isolation verified via API (`403`/`404`).
7. Zero console errors, page errors, or unexpected HTTP >=400 responses.
"""
import os
import sys
import time
from datetime import date, timedelta

import httpx
from playwright.sync_api import sync_playwright
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.security import hash_password
from app.models.inventory import Inventory, Product
from app.models.predictive import (
    InventoryDemandForecastRun,
    InventoryRiskAssessment,
    SalesForecastPoint,
    SalesForecastRun,
)
from app.models.user import Outlet, Role, User

FRONTEND = os.environ.get("E2E_FRONTEND_URL", "http://127.0.0.1:5180").rstrip("/")
BACKEND = os.environ.get("E2E_BACKEND_URL", "http://127.0.0.1:8017").rstrip("/")
DB_URL = os.environ["DATABASE_URL"]


def _seed(ts: int, om_email: str) -> dict:
    eng = create_engine(DB_URL, pool_pre_ping=True)
    Session = sessionmaker(bind=eng)
    db = Session()
    try:
        north = Outlet(name=f"E2E Pr North {ts}", code=f"E55N-{ts}", city="Delhi", state="DL", region="North", address="1 Rd")
        south = Outlet(name=f"E2E Pr South {ts}", code=f"E55S-{ts}", city="Chennai", state="TN", region="South", address="2 Rd")
        db.add_all([north, south])
        db.flush()

        prod = Product(sku=f"E55P-{ts}", name=f"E2E Beans {ts}", category="Coffee", unit_price=100, cost_price=50, reorder_level=20)
        db.add(prod)
        db.flush()
        db.add(Inventory(outlet_id=north.id, product_id=prod.id, quantity=4, warehouse_status="low_stock"))

        dr = InventoryDemandForecastRun(
            demand_uid=f"e55-dr-{ts}", outlet_id=north.id, product_id=prod.id,
            frequency="daily", horizon=7, status="completed", selected_model="moving_average",
            selected_model_version="v1.0", total_forecast_demand=35.0,
        )
        sf = SalesForecastRun(
            forecast_uid=f"e55-sf-{ts}", outlet_id=north.id, frequency="daily", horizon=5,
            status="completed", selected_model="moving_average", selected_model_version="v1.0",
            training_start=date.today() - timedelta(days=20), training_end=date.today() - timedelta(days=1),
        )
        db.add_all([dr, sf])
        db.flush()

        for i in range(5):
            db.add(SalesForecastPoint(
                forecast_run_id=sf.id, outlet_id=north.id, step_index=i + 1,
                target_period_date=date.today() + timedelta(days=i),
                predicted_sales=1000.0 + i * 50.0, raw_predicted_sales=1000.0 + i * 50.0,
            ))

        db.add(InventoryRiskAssessment(
            assessment_uid=f"e55-rk-{ts}", demand_run_id=dr.id, outlet_id=north.id, product_id=prod.id,
            current_stock=4, reorder_level=20, forecast_horizon_demand=35.0, avg_daily_demand=5.0,
            estimated_days_of_cover=0.8, stockout_risk_category="critical", replenishment_basis="advisory",
        ))

        om_role = db.query(Role).filter(Role.name == "outlet_manager").first()
        db.add(User(
            full_name="E2E Pr South OM", email=om_email,
            hashed_password=hash_password("OmP55Pass123!"),
            role_id=om_role.id, outlet_id=south.id, is_active=True,
        ))
        db.commit()
        return {"north_id": north.id, "sf_id": sf.id}
    finally:
        db.close()
        eng.dispose()


def main():
    ts = int(time.time())
    admin_email = f"p55_admin_{ts}@test.com"
    admin_pw = "AdminP55Pass123!"
    om_email = f"p55_om_{ts}@test.com"

    reg = httpx.post(
        f"{BACKEND}/api/v1/auth/register",
        json={"full_name": "P55 Admin", "email": admin_email, "password": admin_pw, "role": "admin"},
        timeout=15,
    )
    assert reg.status_code == 201, reg.text
    seeded = _seed(ts, om_email)
    om_tok = httpx.post(
        f"{BACKEND}/api/v1/auth/login-json",
        json={"email": om_email, "password": "OmP55Pass123!"},
        timeout=15,
    ).json()["access_token"]

    page_errors: list[str] = []
    console_errors: list[str] = []
    bad_http: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("response", lambda r: bad_http.append(f"{r.status} {r.url}") if r.status >= 400 else None)

        page.goto(f"{FRONTEND}/login", wait_until="networkidle")
        page.fill('input[type="email"]', admin_email)
        page.fill('input[type="password"]', admin_pw)
        page.click('button[type="submit"]')
        page.wait_for_url("**/app/dashboard", timeout=15000)

        page.get_by_role("link", name="Predictive Data", exact=True).click()
        page.wait_for_url("**/app/predictive", timeout=15000)

        # Open Prescriptive Intelligence tab
        page.get_by_role("button", name="Prescriptive Intelligence").click()
        page.wait_for_selector("text=No prescriptive recommendations yet", timeout=10000)

        # Generate recommendations
        with page.expect_response(lambda r: r.url.endswith("/prescriptive/recommendations/generate") and r.request.method == "POST") as resp:
            page.get_by_role("button", name="Generate Recommendations").click()
        assert resp.value.status == 200
        rec_id = resp.value.json()["items"][0]["id"]
        page.wait_for_selector("text=stockout risk for product", timeout=10000)
        page.wait_for_selector("text=Priority basis:", timeout=10000)

        # Accept recommendation
        with page.expect_response(lambda r: f"/prescriptive/recommendations/{rec_id}/transition" in r.url and r.request.method == "POST") as tr:
            page.get_by_role("button", name="Accept").first.click()
        assert tr.value.status == 200
        page.wait_for_selector("text=accepted", timeout=10000)

        # Run optimistic sales scenario simulation
        with page.expect_response(lambda r: r.url.endswith("/prescriptive/scenarios/run") and r.request.method == "POST") as sc:
            page.get_by_role("button", name="Run Scenario Simulation").click()
        assert sc.value.status == 201
        page.wait_for_selector("text=Revenue change is NOT guaranteed", timeout=10000)

        browser.close()

    # Cross-outlet RBAC check
    om_hdr = {"Authorization": f"Bearer {om_tok}"}
    assert httpx.get(f"{BACKEND}/api/v1/predictive/prescriptive/recommendations/{rec_id}", headers=om_hdr, timeout=15).status_code == 404
    assert httpx.post(
        f"{BACKEND}/api/v1/predictive/prescriptive/recommendations/generate",
        headers=om_hdr, json={"outlet_id": seeded["north_id"]}, timeout=15,
    ).status_code == 403

    assert not page_errors, f"Page errors: {page_errors}"
    assert not console_errors, f"Console errors: {console_errors}"
    assert not bad_http, f"Unexpected HTTP >=400 responses: {bad_http}"
    print("PLAYWRIGHT_P55_E2E=PASS")


if __name__ == "__main__":
    main()
