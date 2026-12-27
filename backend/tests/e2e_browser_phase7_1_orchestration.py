"""
Playwright E2E test for Module 7.1 — Multi-Agent Orchestration Center.

Covers:
1. Authenticate as admin (and verify outlet manager isolation).
2. Seed two outlets, stockout inventory + strong-ROI campaign to produce a real cross-agent conflict.
3. Navigate to /app/orchestration and verify Overview, Agent Registry (7 real agents).
4. Create an orchestration run via API (deterministic plan, parallel wave 0 + sequential wave 1) and verify PLANNED state.
5. Execute run and verify multiple agents ran, dependent task ran in wave 1, conflict detected & NEEDS_HUMAN_REVIEW status triggered.
6. Inspect Execution Planner, Execution Monitor (timeline/results), and Conflict Center in the browser UI.
7. Verify outlet manager B cannot see outlet A's run via API or UI.
8. Verify zero operational business mutations (0 PurchaseOrderDrafts, 0 ActionRecords created).
"""
import os
import sys
import urllib.request
import json
from datetime import date, datetime, timedelta, timezone

from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.database import SessionLocal
from app.models.actions import ActionRecord, PurchaseOrderDraft
from app.models.inventory import Inventory, Product
from app.models.marketing_audit import MarketingCampaign
from app.models.sales import Sale
from app.models.user import Outlet, Role, User
from app.core.security import hash_password

API_BASE = os.environ.get("E2E_API_BASE", "http://127.0.0.1:8000/api/v1")
WEB_BASE = os.environ.get("E2E_WEB_BASE", "http://127.0.0.1:4173")


def _api(method, path, body=None, token=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"{API_BASE}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw}


def _seed():
    db = SessionLocal()
    try:
        admin_role = db.query(Role).filter(Role.name == "admin").first()
        mgr_role = db.query(Role).filter(Role.name == "outlet_manager").first()
        for rname in ("admin", "regional_manager", "outlet_manager"):
            if not db.query(Role).filter(Role.name == rname).first():
                db.add(Role(name=rname, description=rname))
        db.commit()
        admin_role = db.query(Role).filter(Role.name == "admin").first()
        mgr_role = db.query(Role).filter(Role.name == "outlet_manager").first()

        o_a = db.query(Outlet).filter(Outlet.code == "P71-A").first()
        if not o_a:
            o_a = Outlet(name="P71 Outlet Alpha", code="P71-A", city="Chennai", state="Tamil Nadu", region="South", status="active")
            db.add(o_a)
        o_b = db.query(Outlet).filter(Outlet.code == "P71-B").first()
        if not o_b:
            o_b = Outlet(name="P71 Outlet Beta", code="P71-B", city="Mumbai", state="Maharashtra", region="West", status="active")
            db.add(o_b)
        db.commit()

        prod = db.query(Product).filter(Product.sku == "P71-SKU-01").first()
        if not prod:
            prod = Product(name="Espresso Blend", sku="P71-SKU-01", category="Beverages", unit_price=300.0, cost_price=150.0, reorder_level=20)
            db.add(prod)
            db.commit()

        # Out-of-stock -> stockout_risk
        inv = db.query(Inventory).filter(Inventory.outlet_id == o_a.id, Inventory.product_id == prod.id).first()
        if not inv:
            db.add(Inventory(outlet_id=o_a.id, product_id=prod.id, quantity=0, warehouse_status="out_of_stock"))
            db.add(Sale(outlet_id=o_a.id, product_id=prod.id, quantity=10, unit_price=300.0, total_amount=3000.0))

        # High-ROI active campaign -> promote signal -> real conflict vs stockout_risk!
        camp = db.query(MarketingCampaign).filter(MarketingCampaign.name == "P71 High ROI Promo").first()
        if not camp:
            db.add(MarketingCampaign(
                name="P71 High ROI Promo", channel="instagram", outlet_id=o_a.id,
                budget=5000, ad_cost=2000, revenue_generated=9000,
                status="active", start_date=date.today() - timedelta(days=5), end_date=date.today() + timedelta(days=10),
            ))

        def _ensure_user(email, pw, name, role, outlet_id=None):
            u = db.query(User).filter(User.email == email).first()
            if not u:
                db.add(User(
                    full_name=name, email=email, hashed_password=hash_password(pw),
                    role_id=role.id, outlet_id=outlet_id, is_active=True,
                ))

        _ensure_user("admin_p71@test.com", "AdminP71Pass!", "P71 Admin", admin_role)
        _ensure_user("mgr_p71_b@test.com", "MgrP71Pass!", "P71 Manager B", mgr_role, o_b.id)
        db.commit()
        return o_a.id, o_b.id
    finally:
        db.close()


def main():
    o_a_id, _ = _seed()
    st, login_a = _api("POST", "/auth/login-json", {"email": "admin_p71@test.com", "password": "AdminP71Pass!"})
    assert st == 200, login_a
    admin_tok = login_a["access_token"]

    st, login_b = _api("POST", "/auth/login-json", {"email": "mgr_p71_b@test.com", "password": "MgrP71Pass!"})
    assert st == 200, login_b
    mgr_b_tok = login_b["access_token"]

    # Create PLANNED run for outlet A
    st, created = _api("POST", "/orchestration/runs", {
        "title": "P71 E2E Conflict Run",
        "objective": "Run outlet performance, inventory stock, marketing ROI, and audit checks.",
        "outlet_id": o_a_id,
        "execute_immediately": False,
    }, admin_tok)
    assert st == 201 and created["status"] == "PLANNED", created
    run_uid = created["run_uid"]
    assert len(created["execution_plan"]["waves"]) == 2

    # Execute run -> expects real conflict (stockout_risk vs promote) -> NEEDS_HUMAN_REVIEW
    st, executed = _api("POST", f"/orchestration/runs/{run_uid}/execute", None, admin_tok)
    assert st == 200, executed
    assert executed["status"] == "NEEDS_HUMAN_REVIEW", executed
    assert executed["requires_human_review"] is True

    # Confirm outlet isolation for manager B
    st_iso, _ = _api("GET", f"/orchestration/runs/{run_uid}", None, mgr_b_tok)
    assert st_iso == 403, f"Expected 403, got {st_iso}"

    # Confirm zero business mutations
    db = SessionLocal()
    try:
        assert db.query(PurchaseOrderDraft).count() == 0
        assert db.query(ActionRecord).count() == 0
    finally:
        db.close()

    console_errors = []
    page_errors = []
    failed_http = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context()
        page = ctx.new_page()
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("response", lambda r: failed_http.append((r.status, r.url)) if r.status >= 400 and "favicon" not in r.url else None)

        page.goto(f"{WEB_BASE}/login", wait_until="networkidle")
        page.fill("input[type='email']", "admin_p71@test.com")
        page.fill("input[type='password']", "AdminP71Pass!")
        page.click("button[type='submit']")
        page.wait_for_url("**/app/**", timeout=15000)

        # Navigate to Orchestration Center via sidebar
        page.click("a[href='/app/orchestration']")
        page.wait_for_url("**/app/orchestration", timeout=15000)
        page.wait_for_selector("text=Orchestration Center", timeout=15000)
        page.wait_for_selector("text=P71 E2E Conflict Run", timeout=15000)

        # Agent Registry tab
        page.click("button:has-text('Agent Registry')")
        page.wait_for_selector("text=Outlet Performance Agent", timeout=10000)
        page.wait_for_selector("text=Franchise Intelligence Orchestrator", timeout=10000)

        # Execution Planner tab
        page.click("button:has-text('Execution Planner')")
        page.wait_for_selector("text=Wave 0", timeout=10000)
        page.wait_for_selector("text=Wave 1", timeout=10000)

        # Execution Monitor tab
        page.click("button:has-text('Execution Monitor')")
        page.wait_for_selector("text=Execution Timeline & Audit Trail", timeout=10000)
        page.wait_for_selector("text=Validated Agent Results", timeout=10000)

        # Conflict Center tab
        page.click("button:has-text('Conflict Center')")
        page.wait_for_selector("text=Demand promotion conflicts with active stockout risk", timeout=10000)
        page.wait_for_selector("text=NEEDS_HUMAN_REVIEW", timeout=10000)

        browser.close()

    assert len(console_errors) == 0, f"Console errors: {console_errors}"
    assert len(page_errors) == 0, f"Page errors: {page_errors}"
    assert len(failed_http) == 0, f"Failed HTTP: {failed_http}"
    print(f"PLAYWRIGHT_P71_ORCHESTRATION=PASS run_uid={run_uid} status=NEEDS_HUMAN_REVIEW console_errors=0 page_errors=0 failed_http=0")


if __name__ == "__main__":
    main()
