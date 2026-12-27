"""
Module 5, Phase 5.3 — Inventory Demand Playwright E2E
-----------------------------------------------------
Tests `/app/predictive` -> `Inventory Demand` tab against a REAL live FastAPI
backend connected to isolated PostgreSQL 18.4:
1. Empty state before generating a demand forecast.
2. Normal demand forecast generation + chart + risk assessment + advisory basis.
3. Insufficient-data product explanation (`no forecast fabricated`).
4. Cross-outlet isolation / RBAC (South OM cannot see North demand forecast).
5. Zero console errors, page errors, or unexpected HTTP >=400 responses.
"""
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import httpx
from playwright.sync_api import sync_playwright
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.security import hash_password
from app.models.inventory import Inventory, Product
from app.models.sales import Sale
from app.models.user import Outlet, Role, User

FRONTEND = os.environ.get("E2E_FRONTEND_URL", "http://127.0.0.1:5178").rstrip("/")
BACKEND = os.environ.get("E2E_BACKEND_URL", "http://127.0.0.1:8015").rstrip("/")
DB_URL = os.environ["DATABASE_URL"]


def _seed(ts: int, om_email: str) -> dict:
    eng = create_engine(DB_URL, pool_pre_ping=True)
    Session = sessionmaker(bind=eng)
    db = Session()
    try:
        north = Outlet(name=f"E2E Dem North {ts}", code=f"EN53-{ts}", city="Delhi", state="DL", region="North", address="1 Rd")
        south = Outlet(name=f"E2E Dem South {ts}", code=f"ES53-{ts}", city="Chennai", state="TN", region="South", address="2 Rd")
        db.add_all([north, south])
        db.flush()

        p_fast = Product(sku=f"E53F-{ts}", name=f"E2E Beans {ts}", category="Coffee", unit_price=150, cost_price=80, reorder_level=15)
        p_sparse = Product(sku=f"E53S-{ts}", name=f"E2E Rare {ts}", category="Coffee", unit_price=250, cost_price=100, reorder_level=5)
        db.add_all([p_fast, p_sparse])
        db.flush()

        db.add(Inventory(outlet_id=north.id, product_id=p_fast.id, quantity=20, warehouse_status="in_stock"))
        db.add(Inventory(outlet_id=north.id, product_id=p_sparse.id, quantity=0, warehouse_status="out_of_stock"))

        now = datetime.now(timezone.utc)
        for i in range(21):
            dt = now - timedelta(days=21 - i)
            qty = 6 + (i % 4)
            db.add(Sale(
                outlet_id=north.id, product_id=p_fast.id,
                quantity=qty, unit_price=150.0, total_amount=float(qty * 150), discount=0.0,
                sale_date=dt,
            ))
        for i in range(2):
            dt = now - timedelta(days=2 - i)
            db.add(Sale(
                outlet_id=north.id, product_id=p_sparse.id,
                quantity=1, unit_price=250.0, total_amount=250.0, discount=0.0,
                sale_date=dt,
            ))

        om_role = db.query(Role).filter(Role.name == "outlet_manager").first()
        db.add(User(
            full_name="E2E South OM",
            email=om_email,
            hashed_password=hash_password("OmP53Pass123!"),
            role_id=om_role.id,
            outlet_id=south.id,
            is_active=True,
        ))
        db.commit()
        return {
            "north_id": north.id,
            "south_id": south.id,
            "p_fast_id": p_fast.id,
            "p_sparse_id": p_sparse.id,
        }
    finally:
        db.close()
        eng.dispose()


def main():
    ts = int(time.time())
    admin_email = f"p53_admin_{ts}@test.com"
    admin_pw = "AdminP53Pass123!"
    om_email = f"p53_om_{ts}@test.com"

    reg = httpx.post(
        f"{BACKEND}/api/v1/auth/register",
        json={"full_name": "P53 Admin", "email": admin_email, "password": admin_pw, "role": "admin"},
        timeout=15,
    )
    assert reg.status_code == 201, reg.text
    seeded = _seed(ts, om_email)
    om_tok = httpx.post(
        f"{BACKEND}/api/v1/auth/login-json",
        json={"email": om_email, "password": "OmP53Pass123!"},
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

        # 1. Login & navigate to /app/predictive -> Inventory Demand tab (empty state)
        page.goto(f"{FRONTEND}/login", wait_until="networkidle")
        page.fill('input[type="email"]', admin_email)
        page.fill('input[type="password"]', admin_pw)
        page.click('button[type="submit"]')
        page.wait_for_url("**/app/dashboard", timeout=15000)

        page.get_by_role("link", name="Predictive Data", exact=True).click()
        page.wait_for_url("**/app/predictive", timeout=15000)
        page.get_by_role("button", name="Inventory Demand").click()
        page.wait_for_selector("text=No inventory demand forecasts yet", timeout=10000)

        # 2. Normal demand forecast
        page.locator('select[aria-label="Demand Outlet"]').select_option(str(seeded["north_id"]))
        page.locator('select[aria-label="Demand Product"]').select_option(str(seeded["p_fast_id"]))
        with page.expect_response(lambda r: r.url.endswith("/api/v1/predictive/demand") and r.request.method == "POST") as resp1:
            page.get_by_role("button", name="Generate Demand Forecast").click()
        assert resp1.value.status == 201
        north_dem_id = resp1.value.json()["demand_forecast"]["id"]
        page.wait_for_selector("text=Actual Historical Units Sold vs. Predicted Demand", timeout=10000)
        page.wait_for_selector("text=Censored Demand Notice:", timeout=10000)
        page.wait_for_selector("text=Advisory Basis:", timeout=10000)

        # 3. Insufficient-data product
        page.locator('select[aria-label="Demand Product"]').select_option(str(seeded["p_sparse_id"]))
        with page.expect_response(lambda r: r.url.endswith("/api/v1/predictive/demand") and r.request.method == "POST") as resp2:
            page.get_by_role("button", name="Generate Demand Forecast").click()
        assert resp2.value.status == 201
        page.wait_for_selector("text=Insufficient Product Demand History", timeout=10000)

        browser.close()

    # 4. Authorization / cross-outlet isolation
    om_hdr = {"Authorization": f"Bearer {om_tok}"}
    assert httpx.get(f"{BACKEND}/api/v1/predictive/demand/{north_dem_id}", headers=om_hdr, timeout=15).status_code == 404
    assert httpx.post(
        f"{BACKEND}/api/v1/predictive/demand",
        headers=om_hdr,
        json={"outlet_id": seeded["north_id"], "product_id": seeded["p_fast_id"], "frequency": "daily", "horizon": 7},
        timeout=15,
    ).status_code == 403

    assert not page_errors, f"Page errors: {page_errors}"
    assert not console_errors, f"Console errors: {console_errors}"
    assert not bad_http, f"Unexpected HTTP >=400 responses: {bad_http}"
    print("PLAYWRIGHT_P53_E2E=PASS")


if __name__ == "__main__":
    main()
