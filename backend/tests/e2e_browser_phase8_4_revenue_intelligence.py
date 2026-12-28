"""
Playwright E2E — Module 8.4: Revenue & Profitability Optimization
Verifies:
- Admin logs in, navigates to /app/revenue-intelligence, executes analysis,
  visits all 7 tabs, verifies unavailable operating/net profit state, runs an
  isolated price simulation, and asserts 0 console / 0 page / 0 failed HTTP errors.
- Outlet manager gets HTTP 403 on cross-outlet analysis attempt.
"""
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from playwright.sync_api import sync_playwright

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.security import hash_password
from app.database import SessionLocal
from app.models.inventory import Inventory, Product
from app.models.sales import Sale
from app.models.user import Outlet, Region, Role, User

API_BASE = os.environ.get("E2E_API_BASE", "http://127.0.0.1:8000/api/v1")
WEB_BASE = os.environ.get("E2E_WEB_BASE", "http://localhost:5173")


def _api(method: str, path: str, body=None, token: str | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"{API_BASE}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def _seed():
    db = SessionLocal()
    try:
        if not db.query(Region).filter(Region.name == "South").first():
            db.add(Region(name="South", description="South"))
        for rname in ("admin", "outlet_manager"):
            if not db.query(Role).filter(Role.name == rname).first():
                db.add(Role(name=rname, description=rname))
        db.flush()
        roles = {r.name: r for r in db.query(Role).all()}
        o1 = db.query(Outlet).filter(Outlet.code == "E84-ALP").first()
        if not o1:
            o1 = Outlet(name="E84 Alpha", code="E84-ALP", city="Chennai", state="TN", region="South", status="active", opened_on=date.today() - timedelta(days=200))
            db.add(o1)
        o2 = db.query(Outlet).filter(Outlet.code == "E84-BET").first()
        if not o2:
            o2 = Outlet(name="E84 Beta", code="E84-BET", city="Madurai", state="TN", region="South", status="active", opened_on=date.today() - timedelta(days=200))
            db.add(o2)
        db.flush()
        for email, pwd, rk, oid in [
            ("admin_p84@test.com", "AdminP84Pass!", "admin", None),
            ("om_p84@test.com", "OmP84Pass!", "outlet_manager", o1.id),
        ]:
            if not db.query(User).filter(User.email == email).first():
                db.add(User(full_name=email, email=email, hashed_password=hash_password(pwd), role_id=roles[rk].id, outlet_id=oid, is_active=True))
        prod = db.query(Product).filter(Product.sku == "E84-SKU").first()
        if not prod:
            prod = Product(sku="E84-SKU", name="E84 Latte", category="Bev", unit_price=Decimal("100.00"), cost_price=Decimal("40.00"), reorder_level=10)
            db.add(prod)
            db.flush()
        if not db.query(Sale).filter(Sale.outlet_id == o1.id).first():
            db.add(Sale(outlet_id=o1.id, product_id=prod.id, quantity=12, unit_price=Decimal("100.00"), discount=Decimal("0.00"), total_amount=Decimal("1200.00"), sale_date=datetime.now(timezone.utc) - timedelta(days=2)))
            db.add(Inventory(outlet_id=o1.id, product_id=prod.id, quantity=4, warehouse_status="low_stock"))
        db.commit()
        return o1.id, o2.id
    finally:
        db.close()


def main():
    o1_id, o2_id = _seed()
    st, _ = _api("POST", "/auth/login-json", {"email": "admin_p84@test.com", "password": "AdminP84Pass!"})
    assert st == 200
    st_om, om = _api("POST", "/auth/login-json", {"email": "om_p84@test.com", "password": "OmP84Pass!"})
    assert st_om == 200
    st_403, _ = _api("POST", "/revenue-intelligence/runs", {"outlet_ids": [o2_id]}, token=om["access_token"])
    assert st_403 == 403, f"Expected 403, got {st_403}"

    console_errors, page_errors, failed_http = [], [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("response", lambda r: failed_http.append(f"{r.status} {r.url}") if r.status >= 400 and "favicon" not in r.url else None)

        page.goto(f"{WEB_BASE}/login", wait_until="networkidle")
        page.fill('input[type="email"]', "admin_p84@test.com")
        page.fill('input[type="password"]', "AdminP84Pass!")
        page.click('button[type="submit"]')
        page.wait_for_url("**/app/**", timeout=15000)

        page.goto(f"{WEB_BASE}/app/revenue-intelligence", wait_until="networkidle")
        page.wait_for_selector("text=Revenue & Profitability Intelligence", timeout=15000)

        page.click("button:has-text('Run Analysis')")
        page.wait_for_selector("text=No GL OpEx / taxes", timeout=20000)

        for tab_label, expect_text in [
            ("Outlet Performance", "E84 Alpha"),
            ("Product Intelligence", "E84 Latte"),
            ("Profitability Analysis", "Operating Profit"),
            ("Opportunities", "Protect top-selling SKU"),
            ("Scenario Simulator", "zero mutations"),
            ("Strategic Integration", "Open Strategic Planning Center"),
        ]:
            page.click(f"button:has-text('{tab_label}')")
            page.wait_for_selector(f"text={expect_text}", timeout=15000)

        page.click("button:has-text('Scenario Simulator')")
        page.click("button:has-text('Run Revenue Simulation')")
        page.wait_for_selector("text=SIMULATION ONLY", timeout=15000)
        browser.close()

    assert not console_errors, console_errors
    assert not page_errors, page_errors
    assert not failed_http, failed_http
    print(f"PLAYWRIGHT_P84_REVENUE_INTEL=PASS o1={o1_id} o2={o2_id} unauth_403=PASS console_errors=0 page_errors=0 failed_http=0")


if __name__ == "__main__":
    main()
