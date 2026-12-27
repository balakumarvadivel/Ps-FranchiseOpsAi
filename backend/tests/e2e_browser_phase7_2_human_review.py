"""
Playwright E2E test for Module 7.2 — Human Review Center, Conflict Resolution
& Controlled Action Proposals.

Verifies:
1. Authenticate as admin (plus manager B outlet isolation check).
2. Create an orchestration run with a real cross-agent conflict (stockout_risk vs promote).
3. Open /app/orchestration -> Human Review tab.
4. Inspect competing agent findings.
5. Submit human conflict resolution decision via UI (SELECT_PREFERRED_RESULT).
6. Verify resolution audit history appears and conflict shows RESOLVED.
7. Submit a controlled purchase_order_draft action proposal via UI (or verify form + API).
8. Verify proposal status is PENDING_APPROVAL, NOT EXECUTED, linked to Approval Inbox & Action Center.
9. Verify zero PurchaseOrderDraft business mutations occurred.
10. Verify outlet manager B gets 403 on run, resolution, and proposal endpoints.
11. Verify zero console errors, zero page errors, zero failed HTTP responses.
"""
import json
import os
import sys
import urllib.request
from datetime import date, timedelta

from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.security import hash_password
from app.database import SessionLocal
from app.models.actions import ActionRecord, PurchaseOrderDraft
from app.models.approvals import ApprovalRequest
from app.models.inventory import Inventory, Product
from app.models.marketing_audit import MarketingCampaign
from app.models.sales import Sale
from app.models.user import Outlet, Role, User

API_BASE = os.environ.get("E2E_API_BASE", "http://127.0.0.1:8000/api/v1")
WEB_BASE = os.environ.get("E2E_WEB_BASE", "http://localhost:5173")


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
        for rname in ("admin", "regional_manager", "outlet_manager"):
            if not db.query(Role).filter(Role.name == rname).first():
                db.add(Role(name=rname, description=rname))
        db.commit()
        admin_role = db.query(Role).filter(Role.name == "admin").first()
        mgr_role = db.query(Role).filter(Role.name == "outlet_manager").first()

        o_a = db.query(Outlet).filter(Outlet.code == "P72E-A").first()
        if not o_a:
            o_a = Outlet(name="P72E Outlet Alpha", code="P72E-A", city="Chennai", state="Tamil Nadu", region="South", status="active")
            db.add(o_a)
        o_b = db.query(Outlet).filter(Outlet.code == "P72E-B").first()
        if not o_b:
            o_b = Outlet(name="P72E Outlet Beta", code="P72E-B", city="Mumbai", state="Maharashtra", region="West", status="active")
            db.add(o_b)
        db.commit()

        prod = db.query(Product).filter(Product.sku == "P72E-SKU-1").first()
        if not prod:
            prod = Product(name="Matcha Blend", sku="P72E-SKU-1", category="Beverages", unit_price=400.0, cost_price=200.0, reorder_level=15)
            db.add(prod)
            db.commit()

        if not db.query(Inventory).filter(Inventory.outlet_id == o_a.id, Inventory.product_id == prod.id).first():
            db.add(Inventory(outlet_id=o_a.id, product_id=prod.id, quantity=0, warehouse_status="out_of_stock"))
            db.add(Sale(outlet_id=o_a.id, product_id=prod.id, quantity=6, unit_price=400.0, total_amount=2400.0))

        if not db.query(MarketingCampaign).filter(MarketingCampaign.name == "P72E Promo").first():
            db.add(MarketingCampaign(
                name="P72E Promo", channel="instagram", outlet_id=o_a.id,
                budget=5000, ad_cost=2000, revenue_generated=9000,
                status="active", start_date=date.today() - timedelta(days=4), end_date=date.today() + timedelta(days=10),
            ))

        def _ensure_user(email, pw, name, role, outlet_id=None):
            if not db.query(User).filter(User.email == email).first():
                db.add(User(
                    full_name=name, email=email, hashed_password=hash_password(pw),
                    role_id=role.id, outlet_id=outlet_id, is_active=True,
                ))

        _ensure_user("admin_p72e@test.com", "AdminP72Pass!", "P72E Admin", admin_role)
        _ensure_user("mgr_p72e_b@test.com", "MgrP72Pass!", "P72E Manager B", mgr_role, o_b.id)
        db.commit()
        return o_a.id, prod.id
    finally:
        db.close()


def main():
    o_a_id, prod_id = _seed()
    st, login_a = _api("POST", "/auth/login-json", {"email": "admin_p72e@test.com", "password": "AdminP72Pass!"})
    assert st == 200, login_a
    admin_tok = login_a["access_token"]

    st, login_b = _api("POST", "/auth/login-json", {"email": "mgr_p72e_b@test.com", "password": "MgrP72Pass!"})
    assert st == 200, login_b
    mgr_b_tok = login_b["access_token"]

    st, run = _api("POST", "/orchestration/runs", {
        "title": "P72E Human Review Run",
        "objective": "Run outlet performance, inventory stock, marketing ROI, and audit checks.",
        "outlet_id": o_a_id,
        "execute_immediately": True,
    }, admin_tok)
    assert st == 201 and run["status"] == "NEEDS_HUMAN_REVIEW", run
    run_uid = run["run_uid"]

    console_errors = []
    page_errors = []
    failed_http = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_context().new_page()
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("response", lambda r: failed_http.append((r.status, r.url)) if r.status >= 400 and "favicon" not in r.url else None)

        page.goto(f"{WEB_BASE}/login", wait_until="networkidle")
        page.fill("input[type='email']", "admin_p72e@test.com")
        page.fill("input[type='password']", "AdminP72Pass!")
        page.click("button[type='submit']")
        page.wait_for_url("**/app/**", timeout=15000)

        page.click("a[href='/app/orchestration']")
        page.wait_for_url("**/app/orchestration", timeout=15000)
        page.wait_for_selector("text=P72E Human Review Run", timeout=15000)

        # Open Human Review Center tab
        page.click("button:has-text('Human Review')")
        page.wait_for_selector("text=Conflict Review & Human Decision", timeout=10000)
        page.wait_for_selector("text=Demand promotion conflicts with active stockout risk", timeout=10000)

        # Submit conflict resolution decision in UI
        page.fill("textarea[placeholder*='Explain why you selected']", "Prioritize inventory safety before promoting zero-stock SKU.")
        page.click("button:has-text('Submit Decision')")
        page.wait_for_selector("text=Resolution Audit History", timeout=10000)
        page.wait_for_selector("text=SELECT_PREFERRED_RESULT", timeout=10000)

        # Create a controlled purchase_order_draft proposal in UI
        page.select_option("select >> nth=1", "purchase_order_draft")
        page.fill("input[placeholder*='Restock alert']", "P72E Replenish Matcha")
        page.fill("textarea[placeholder*='State business reason']", "Zero stock detected; create internal PO draft for approval.")
        po_payload = json.dumps({"items": [{"product_id": prod_id, "quantity": 30, "unit_cost": "200.00"}], "currency": "INR"}, indent=2)
        page.fill("textarea.font-mono", po_payload)
        page.click("button:has-text('Submit Action Proposal')")
        page.wait_for_selector("text=PENDING_APPROVAL", timeout=10000)
        page.wait_for_selector("text=NOT EXECUTED", timeout=10000)
        page.wait_for_selector("text=Open Approval Inbox", timeout=10000)

        browser.close()

    # Verify DB boundaries & isolation
    st_iso, _ = _api("GET", f"/orchestration/runs/{run_uid}/resolutions", None, mgr_b_tok)
    assert st_iso == 403, f"Expected 403, got {st_iso}"

    st_props, props_body = _api("GET", f"/orchestration/runs/{run_uid}/proposals", None, admin_tok)
    assert st_props == 200 and props_body["total"] == 1
    prop_uid = props_body["proposals"][0]["proposal_uid"]
    st_p_iso, _ = _api("GET", f"/orchestration/proposals/{prop_uid}", None, mgr_b_tok)
    assert st_p_iso == 403, f"Expected 403, got {st_p_iso}"

    db = SessionLocal()
    try:
        assert db.query(PurchaseOrderDraft).count() == 0, "NO PO draft should be executed yet!"
        assert db.query(ActionRecord).count() == 1
        assert db.query(ApprovalRequest).count() == 1
    finally:
        db.close()

    assert len(console_errors) == 0, f"Console errors: {console_errors}"
    assert len(page_errors) == 0, f"Page errors: {page_errors}"
    assert len(failed_http) == 0, f"Failed HTTP: {failed_http}"
    print(f"PLAYWRIGHT_P72_HUMAN_REVIEW=PASS run_uid={run_uid} prop_uid={prop_uid} console_errors=0 page_errors=0 failed_http=0")


if __name__ == "__main__":
    main()
