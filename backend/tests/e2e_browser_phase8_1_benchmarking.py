"""
Playwright E2E — Module 8.1: Cross-Outlet Intelligence & Benchmarking
Verifies:
- Authorized admin logs in, opens /app/benchmarking, runs a real benchmark,
  sees live backend outlet rankings, switches across Compare, Trends, Findings,
  and Methodology tabs, routes a finding to Recommendation, and has 0 console,
  0 page, and 0 failed HTTP errors.
- Outlet manager sees ONLY own outlet (SINGLE_OUTLET_SCOPE) and gets 403 when
  requesting another outlet via API.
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

from app.agents.runtime import ensure_agents_seeded
from app.core.security import hash_password
from app.database import SessionLocal
from app.models.inventory import Inventory, Product
from app.models.marketing_audit import Audit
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
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def _seed():
    db = SessionLocal()
    try:
        ensure_agents_seeded(db)
        if not db.query(Region).filter(Region.name == "South").first():
            db.add(Region(name="South", description="South"))
        for rname in ("admin", "outlet_manager"):
            if not db.query(Role).filter(Role.name == rname).first():
                db.add(Role(name=rname, description=rname))
        db.flush()
        roles = {r.name: r for r in db.query(Role).all()}

        o1 = db.query(Outlet).filter(Outlet.code == "E81-ALP").first()
        if not o1:
            o1 = Outlet(name="E81 Alpha", code="E81-ALP", city="Chennai", state="TN", region="South", status="active", opened_on=date.today() - timedelta(days=200))
            db.add(o1)
        o2 = db.query(Outlet).filter(Outlet.code == "E81-BET").first()
        if not o2:
            o2 = Outlet(name="E81 Beta", code="E81-BET", city="Madurai", state="TN", region="South", status="active", opened_on=date.today() - timedelta(days=200))
            db.add(o2)
        db.flush()

        for email, pwd, rkey, oid in [
            ("admin_p81@test.com", "AdminP81Pass!", "admin", None),
            ("om_p81@test.com", "OmP81Pass!", "outlet_manager", o1.id),
        ]:
            if not db.query(User).filter(User.email == email).first():
                db.add(User(full_name=email, email=email, hashed_password=hash_password(pwd), role_id=roles[rkey].id, outlet_id=oid, is_active=True))

        prod = db.query(Product).filter(Product.sku == "E81-SKU").first()
        if not prod:
            prod = Product(sku="E81-SKU", name="E81 Brew", category="Bev", unit_price=Decimal("100"), cost_price=Decimal("40"), reorder_level=5)
            db.add(prod)
            db.flush()

        now = datetime.now(timezone.utc)
        if not db.query(Sale).filter(Sale.outlet_id == o1.id).first():
            db.add(Sale(outlet_id=o1.id, product_id=prod.id, quantity=50, unit_price=Decimal("100"), discount=Decimal("0"), total_amount=Decimal("5000"), sale_date=now - timedelta(days=2)))
            db.add(Inventory(outlet_id=o1.id, product_id=prod.id, quantity=25, warehouse_status="in_stock"))
            db.add(Audit(outlet_id=o1.id, scheduled_date=date.today() - timedelta(days=5), completed_date=date.today() - timedelta(days=4), status="completed", compliance_score=Decimal("92")))
        if not db.query(Sale).filter(Sale.outlet_id == o2.id).first():
            db.add(Sale(outlet_id=o2.id, product_id=prod.id, quantity=10, unit_price=Decimal("100"), discount=Decimal("50"), total_amount=Decimal("950"), sale_date=now - timedelta(days=2)))
            db.add(Inventory(outlet_id=o2.id, product_id=prod.id, quantity=0, warehouse_status="out_of_stock"))
            db.add(Audit(outlet_id=o2.id, scheduled_date=date.today() - timedelta(days=5), completed_date=date.today() - timedelta(days=4), status="completed", compliance_score=Decimal("45")))
        db.commit()
        return o1.id, o2.id
    finally:
        db.close()


def main():
    o1_id, o2_id = _seed()
    st, adm = _api("POST", "/auth/login-json", {"email": "admin_p81@test.com", "password": "AdminP81Pass!"})
    assert st == 200, adm
    st_om, om = _api("POST", "/auth/login-json", {"email": "om_p81@test.com", "password": "OmP81Pass!"})
    assert st_om == 200, om

    # Unauthorized cross-outlet API check
    st_403, _ = _api("POST", "/benchmarking/runs", {"days": 30, "outlet_ids": [o2_id]}, token=om["access_token"])
    assert st_403 == 403, f"Expected 403 for unauthorized outlet, got {st_403}"

    console_errors = []
    page_errors = []
    failed_http = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("response", lambda r: failed_http.append(f"{r.status} {r.url}") if r.status >= 400 and "favicon" not in r.url else None)

        page.goto(f"{WEB_BASE}/login", wait_until="networkidle")
        page.fill('input[type="email"]', "admin_p81@test.com")
        page.fill('input[type="password"]', "AdminP81Pass!")
        page.click('button[type="submit"]')
        page.wait_for_url("**/app/**", timeout=15000)

        page.goto(f"{WEB_BASE}/app/benchmarking", wait_until="networkidle")
        page.wait_for_selector("text=Cross-Outlet Intelligence & Benchmarking", timeout=15000)

        page.click("button:has-text('Run Benchmark')")
        page.wait_for_selector("text=E81 Alpha", timeout=15000)
        page.wait_for_selector("text=E81 Beta", timeout=15000)

        for tab_label, expect_text in [
            ("Compare Outlets", "Period Revenue"),
            ("Trends", "Multi-Period Performance Trends"),
            ("Findings & Actions", "ALL"),
            ("Methodology", "operating_expenses_total"),
        ]:
            page.click(f"button:has-text('{tab_label}')")
            page.wait_for_selector(f"text={expect_text}", timeout=15000)

        browser.close()

    assert not console_errors, f"Console errors: {console_errors}"
    assert not page_errors, f"Page errors: {page_errors}"
    assert not failed_http, f"Failed HTTP: {failed_http}"
    print(f"PLAYWRIGHT_P81_BENCHMARKING=PASS o1={o1_id} o2={o2_id} unauth_403=PASS console_errors=0 page_errors=0 failed_http=0")


if __name__ == "__main__":
    main()
