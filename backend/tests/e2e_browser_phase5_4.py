"""
Module 5, Phase 5.4 — Forecast Intelligence Playwright E2E
----------------------------------------------------------
Verifies `/app/predictive` -> `Forecast Intelligence` tab against a REAL live
FastAPI backend + isolated PostgreSQL 18.4:
1. Predictive Center loads and existing tabs remain accessible.
2. Forecast Intelligence empty state displays honestly (`No actualized forecast observations yet`).
3. Running actualization & governance updates KPIs, trend chart, model comparison,
   governance decisions, and drift monitoring panels.
4. RBAC & outlet isolation verified via API (South OM blocked from North).
5. Zero console errors, page errors, or unexpected HTTP >=400 responses.
"""
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone

import httpx
from playwright.sync_api import sync_playwright
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.security import hash_password
from app.models.inventory import Product
from app.models.predictive import SalesForecastPoint, SalesForecastRun
from app.models.sales import Sale
from app.models.user import Outlet, Role, User

FRONTEND = os.environ.get("E2E_FRONTEND_URL", "http://127.0.0.1:5179").rstrip("/")
BACKEND = os.environ.get("E2E_BACKEND_URL", "http://127.0.0.1:8016").rstrip("/")
DB_URL = os.environ["DATABASE_URL"]


def _seed(ts: int, om_email: str) -> dict:
    eng = create_engine(DB_URL, pool_pre_ping=True)
    Session = sessionmaker(bind=eng)
    db = Session()
    try:
        north = Outlet(name=f"E2E Gov North {ts}", code=f"E54N-{ts}", city="Delhi", state="DL", region="North", address="1 Rd")
        south = Outlet(name=f"E2E Gov South {ts}", code=f"E54S-{ts}", city="Chennai", state="TN", region="South", address="2 Rd")
        db.add_all([north, south])
        db.flush()

        prod = Product(sku=f"E54P-{ts}", name=f"E2E Roast {ts}", category="Coffee", unit_price=100, cost_price=50, reorder_level=10)
        db.add(prod)
        db.flush()

        today = datetime.now(timezone.utc).date()
        # Two completed forecast runs in the past 10..3 days so actuals are strictly completed!
        r1 = SalesForecastRun(
            forecast_uid=f"e54-r1-{ts}", outlet_id=north.id, frequency="daily", horizon=4,
            status="completed", selected_model="moving_average", selected_model_version="v1.0",
            training_start=today - timedelta(days=30), training_end=today - timedelta(days=11),
        )
        r2 = SalesForecastRun(
            forecast_uid=f"e54-r2-{ts}", outlet_id=north.id, frequency="daily", horizon=4,
            status="completed", selected_model="moving_average", selected_model_version="v1.0",
            training_start=today - timedelta(days=30), training_end=today - timedelta(days=7),
        )
        db.add_all([r1, r2])
        db.flush()

        for i in range(4):
            d = today - timedelta(days=10 - i)
            db.add(SalesForecastPoint(forecast_run_id=r1.id, outlet_id=north.id, step_index=i + 1, target_period_date=d, predicted_sales=100.0, raw_predicted_sales=100.0))
            db.add(Sale(outlet_id=north.id, product_id=prod.id, quantity=1, unit_price=100.0, total_amount=100.0, discount=0.0, sale_date=datetime(d.year, d.month, d.day, 12, 0, tzinfo=timezone.utc)))

        for i in range(4):
            d = today - timedelta(days=6 - i)
            db.add(SalesForecastPoint(forecast_run_id=r2.id, outlet_id=north.id, step_index=i + 1, target_period_date=d, predicted_sales=200.0, raw_predicted_sales=200.0))
            db.add(Sale(outlet_id=north.id, product_id=prod.id, quantity=1, unit_price=100.0, total_amount=100.0, discount=0.0, sale_date=datetime(d.year, d.month, d.day, 12, 0, tzinfo=timezone.utc)))

        om_role = db.query(Role).filter(Role.name == "outlet_manager").first()
        db.add(User(
            full_name="E2E Gov South OM", email=om_email,
            hashed_password=hash_password("OmP54Pass123!"),
            role_id=om_role.id, outlet_id=south.id, is_active=True,
        ))
        db.commit()
        return {"north_id": north.id, "south_id": south.id}
    finally:
        db.close()
        eng.dispose()


def main():
    ts = int(time.time())
    admin_email = f"p54_admin_{ts}@test.com"
    admin_pw = "AdminP54Pass123!"
    om_email = f"p54_om_{ts}@test.com"

    reg = httpx.post(
        f"{BACKEND}/api/v1/auth/register",
        json={"full_name": "P54 Admin", "email": admin_email, "password": admin_pw, "role": "admin"},
        timeout=15,
    )
    assert reg.status_code == 201, reg.text
    seeded = _seed(ts, om_email)
    om_tok = httpx.post(
        f"{BACKEND}/api/v1/auth/login-json",
        json={"email": om_email, "password": "OmP54Pass123!"},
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

        # Verify existing tabs still present
        page.wait_for_selector("text=Sales Forecasting", timeout=10000)
        page.wait_for_selector("text=Inventory Demand", timeout=10000)

        # Open Forecast Intelligence tab (empty state first)
        page.get_by_role("button", name="Forecast Intelligence").click()
        page.wait_for_selector("text=No actualized forecast observations yet", timeout=10000)

        # Trigger actualization & governance check
        with page.expect_response(lambda r: r.url.endswith("/forecast-evaluations/run") and r.request.method == "POST") as resp:
            page.get_by_role("button", name="Run Actualization & Governance").click()
        assert resp.value.status == 200

        # Verify performance chart, model comparison, governance, and drift display
        page.wait_for_selector("text=Actual vs. Predicted Forecast Accuracy Trend", timeout=10000)
        page.wait_for_selector("text=Real-World Model Comparison", timeout=10000)
        page.wait_for_selector("text=under_review", timeout=10000)
        page.wait_for_selector("text=error_increase", timeout=10000)

        browser.close()

    # Cross-outlet RBAC check
    om_hdr = {"Authorization": f"Bearer {om_tok}"}
    assert httpx.get(f"{BACKEND}/api/v1/predictive/forecast-performance/outlets/{seeded['north_id']}", headers=om_hdr, timeout=15).status_code == 403
    assert httpx.post(f"{BACKEND}/api/v1/predictive/forecast-evaluations/run", headers=om_hdr, json={"outlet_id": seeded["north_id"]}, timeout=15).status_code == 403

    assert not page_errors, f"Page errors: {page_errors}"
    assert not console_errors, f"Console errors: {console_errors}"
    assert not bad_http, f"Unexpected HTTP >=400 responses: {bad_http}"
    print("PLAYWRIGHT_P54_E2E=PASS")


if __name__ == "__main__":
    main()
