"""
Playwright E2E — Module 8.3: Multi-Agent Strategic Planning
Verifies:
- Admin logs in, navigates to /app/strategic-planning, executes a strategic
  planning run, visits all 6 tabs (Strategic Overview, Planning Workspace,
  Agent Collaboration, Strategy Comparison, Scenario Analysis, Approval &
  Governance), runs an isolated scenario comparison, checks 0 console / 0 page /
  0 failed HTTP errors.
- Outlet manager gets HTTP 403 on cross-outlet planning attempt.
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
from app.models.staff import Attendance, Employee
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
        ensure_agents_seeded(db)
        if not db.query(Region).filter(Region.name == "South").first():
            db.add(Region(name="South", description="South"))
        for rname in ("admin", "outlet_manager"):
            if not db.query(Role).filter(Role.name == rname).first():
                db.add(Role(name=rname, description=rname))
        db.flush()
        roles = {r.name: r for r in db.query(Role).all()}
        o1 = db.query(Outlet).filter(Outlet.code == "E83-ALP").first()
        if not o1:
            o1 = Outlet(name="E83 Alpha", code="E83-ALP", city="Chennai", state="TN", region="South", status="active", opened_on=date.today() - timedelta(days=200))
            db.add(o1)
        o2 = db.query(Outlet).filter(Outlet.code == "E83-BET").first()
        if not o2:
            o2 = Outlet(name="E83 Beta", code="E83-BET", city="Madurai", state="TN", region="South", status="active", opened_on=date.today() - timedelta(days=200))
            db.add(o2)
        db.flush()
        for email, pwd, rk, oid in [
            ("admin_p83@test.com", "AdminP83Pass!", "admin", None),
            ("om_p83@test.com", "OmP83Pass!", "outlet_manager", o1.id),
        ]:
            if not db.query(User).filter(User.email == email).first():
                db.add(User(full_name=email, email=email, hashed_password=hash_password(pwd), role_id=roles[rk].id, outlet_id=oid, is_active=True))
        prod = db.query(Product).filter(Product.sku == "E83-SKU").first()
        if not prod:
            prod = Product(sku="E83-SKU", name="E83 Brew", category="Bev", unit_price=Decimal("100"), cost_price=Decimal("40"), reorder_level=20)
            db.add(prod)
            db.flush()
        if not db.query(Sale).filter(Sale.outlet_id == o1.id).first():
            db.add(Sale(outlet_id=o1.id, product_id=prod.id, quantity=10, unit_price=Decimal("100"), discount=Decimal("0"), total_amount=Decimal("1000"), sale_date=datetime.now(timezone.utc) - timedelta(days=2)))
            db.add(Inventory(outlet_id=o1.id, product_id=prod.id, quantity=5, warehouse_status="low_stock"))
            db.add(Audit(outlet_id=o1.id, scheduled_date=date.today() - timedelta(days=3), status="overdue"))
            emp = Employee(outlet_id=o1.id, full_name="E83 Emp", designation="Staff", status="active")
            db.add(emp)
            db.flush()
            for i in range(12, 0, -1):
                db.add(Attendance(employee_id=emp.id, date=date.today() - timedelta(days=i), status="present" if i % 3 else "absent"))
        db.commit()
        return o1.id, o2.id
    finally:
        db.close()


def main():
    o1_id, o2_id = _seed()
    st, adm = _api("POST", "/auth/login-json", {"email": "admin_p83@test.com", "password": "AdminP83Pass!"})
    assert st == 200, adm
    st_om, om = _api("POST", "/auth/login-json", {"email": "om_p83@test.com", "password": "OmP83Pass!"})
    assert st_om == 200, om

    st_403, _ = _api("POST", "/strategic-planning/runs", {"outlet_ids": [o2_id], "objective_text": "Cross-outlet blocked test."}, token=om["access_token"])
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
        page.fill('input[type="email"]', "admin_p83@test.com")
        page.fill('input[type="password"]', "AdminP83Pass!")
        page.click('button[type="submit"]')
        page.wait_for_url("**/app/**", timeout=15000)

        page.goto(f"{WEB_BASE}/app/strategic-planning", wait_until="networkidle")
        page.wait_for_selector("text=Multi-Agent Strategic Planning", timeout=15000)

        page.click("button:has-text('Run Strategic Plan')")
        page.wait_for_selector("text=Balanced Multi-Objective", timeout=25000)

        for tab_label, expect_text in [
            ("Planning Workspace", "Create Strategic Planning Run"),
            ("Agent Collaboration", "Participating Agent Contributions"),
            ("Strategy Comparison", "Candidate Strategy Weighted Score"),
            ("Scenario Analysis", "Simulation-only comparison"),
            ("Approval & Governance", "Strategic Plans Lifecycle"),
        ]:
            page.click(f"button:has-text('{tab_label}')")
            page.wait_for_selector(f"text={expect_text}", timeout=15000)

        page.click("button:has-text('Scenario Analysis')")
        page.click("button:has-text('Compare Isolated Scenarios')")
        page.wait_for_selector("text=SIMULATION ONLY", timeout=15000)
        browser.close()

    assert not console_errors, console_errors
    assert not page_errors, page_errors
    assert not failed_http, failed_http
    print(f"PLAYWRIGHT_P83_STRATEGIC_PLANNING=PASS o1={o1_id} o2={o2_id} unauth_403=PASS console_errors=0 page_errors=0 failed_http=0")


if __name__ == "__main__":
    main()
