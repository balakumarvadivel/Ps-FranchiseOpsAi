"""
Playwright E2E test for Module 7.3 — Agent Collaboration & Delegation Center.

Verifies:
1. Authenticate as admin (plus manager B outlet isolation).
2. Create an orchestration run on outlet A with out-of-stock inventory + strong-ROI campaign.
3. Open /app/orchestration -> Collaboration tab.
4. Request a policy-validated delegation (marketing -> inventory, stockout_detection) via UI.
5. Accept & Run the delegation via UI -> executes real read-only inventory agent, emits messages & finding.
6. Verify Delegation Graph, Collaborative Findings, Shared Context Inspector, and Communication Timeline render.
7. Submit conflicting finding via API on a second delegation (inventory -> marketing, promote) and verify NEEDS_HUMAN_REVIEW escalation via Phase 7.1 conflict engine.
8. Verify outlet isolation (manager B gets 403) and zero business mutations (0 PO drafts, 0 ActionRecords).
9. Verify zero console errors, zero page errors, zero failed HTTP responses.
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

        o_a = db.query(Outlet).filter(Outlet.code == "P73E-A").first()
        if not o_a:
            o_a = Outlet(name="P73E Alpha", code="P73E-A", city="Chennai", state="Tamil Nadu", region="South", status="active")
            db.add(o_a)
        o_b = db.query(Outlet).filter(Outlet.code == "P73E-B").first()
        if not o_b:
            o_b = Outlet(name="P73E Beta", code="P73E-B", city="Mumbai", state="Maharashtra", region="West", status="active")
            db.add(o_b)
        db.commit()

        prod = db.query(Product).filter(Product.sku == "P73E-SKU-1").first()
        if not prod:
            prod = Product(name="Nitro Coffee", sku="P73E-SKU-1", category="Beverages", unit_price=250.0, cost_price=125.0, reorder_level=15)
            db.add(prod)
            db.commit()

        if not db.query(Inventory).filter(Inventory.outlet_id == o_a.id, Inventory.product_id == prod.id).first():
            db.add(Inventory(outlet_id=o_a.id, product_id=prod.id, quantity=0, warehouse_status="out_of_stock"))
            db.add(Sale(outlet_id=o_a.id, product_id=prod.id, quantity=5, unit_price=250.0, total_amount=1250.0))

        if not db.query(MarketingCampaign).filter(MarketingCampaign.name == "P73E Promo").first():
            db.add(MarketingCampaign(
                name="P73E Promo", channel="instagram", outlet_id=o_a.id,
                budget=5000, ad_cost=2000, revenue_generated=9000,
                status="active", start_date=date.today() - timedelta(days=4), end_date=date.today() + timedelta(days=10),
            ))

        def _ensure_user(email, pw, name, role, outlet_id=None):
            if not db.query(User).filter(User.email == email).first():
                db.add(User(
                    full_name=name, email=email, hashed_password=hash_password(pw),
                    role_id=role.id, outlet_id=outlet_id, is_active=True,
                ))

        _ensure_user("admin_p73e@test.com", "AdminP73Pass!", "P73E Admin", admin_role)
        _ensure_user("mgr_p73e_b@test.com", "MgrP73Pass!", "P73E Manager B", mgr_role, o_b.id)
        db.commit()
        return o_a.id
    finally:
        db.close()


def main():
    o_a_id = _seed()
    st, login_a = _api("POST", "/auth/login-json", {"email": "admin_p73e@test.com", "password": "AdminP73Pass!"})
    assert st == 200, login_a
    admin_tok = login_a["access_token"]

    st, login_b = _api("POST", "/auth/login-json", {"email": "mgr_p73e_b@test.com", "password": "MgrP73Pass!"})
    assert st == 200, login_b
    mgr_b_tok = login_b["access_token"]

    st, run = _api("POST", "/orchestration/runs", {
        "title": "P73E Collaboration Run",
        "objective": "Verify stockout and marketing campaign collaboration.",
        "outlet_id": o_a_id,
        "execute_immediately": False,
    }, admin_tok)
    assert st == 201, run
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
        page.fill("input[type='email']", "admin_p73e@test.com")
        page.fill("input[type='password']", "AdminP73Pass!")
        page.click("button[type='submit']")
        page.wait_for_url("**/app/**", timeout=15000)

        page.click("a[href='/app/orchestration']")
        page.wait_for_url("**/app/orchestration", timeout=15000)
        page.wait_for_selector("text=P73E Collaboration Run", timeout=15000)

        page.click("button:has-text('Collaboration')")
        page.wait_for_selector("text=Request Policy-Validated Delegation", timeout=10000)

        # Select marketing->inventory and request delegation
        page.select_option("select >> nth=0", "marketing->inventory")
        page.click("button:has-text('Request Delegation')")
        page.wait_for_selector("text=REQUESTED", timeout=10000)

        # Accept & Run real inventory agent delegation
        page.click("button:has-text('Accept & Run')")
        page.wait_for_selector("text=COMPLETED", timeout=10000)
        page.wait_for_selector("text=FINDING_SUBMITTED", timeout=10000)
        page.wait_for_selector("text=stockout_risk", timeout=10000)
        page.wait_for_selector("text=Shared Context Inspector", timeout=10000)

        browser.close()

    # Create second delegation (inventory -> marketing) and submit conflicting finding -> NEEDS_HUMAN_REVIEW
    st, d2 = _api("POST", f"/orchestration/runs/{run_uid}/delegations", {
        "requesting_agent_key": "inventory",
        "target_agent_key": "marketing",
        "requested_capability": "roi_monitoring",
        "purpose": "Check promo impact on stockout.",
    }, admin_tok)
    assert st == 201, d2
    st, f2 = _api("POST", f"/orchestration/delegations/{d2['delegation_uid']}/findings", {
        "originating_agent_key": "marketing",
        "finding_type": "recommendation",
        "signal_direction": "promote",
        "severity": "medium",
        "summary": "Campaign ROI is strong; expand promo.",
        "evidence_refs": [{"source": "marketing_campaigns", "record_ids": [1]}],
    }, admin_tok)
    assert st == 201, f2

    st, collab = _api("GET", f"/orchestration/runs/{run_uid}/collaboration", None, admin_tok)
    assert st == 200 and collab["collaboration"]["requires_human_review"] is True, collab
    assert collab["collaboration"]["status"] == "NEEDS_HUMAN_REVIEW"
    assert any(c["conflict_type"] == "promotion_vs_stockout_conflict" for c in collab["conflicts"])

    # Outlet isolation check
    st_iso, _ = _api("GET", f"/orchestration/runs/{run_uid}/collaboration", None, mgr_b_tok)
    assert st_iso == 403, f"Expected 403, got {st_iso}"

    # Zero direct operational mutations
    db = SessionLocal()
    try:
        assert db.query(PurchaseOrderDraft).count() == 0
        assert db.query(ActionRecord).count() == 0
    finally:
        db.close()

    assert len(console_errors) == 0, f"Console errors: {console_errors}"
    assert len(page_errors) == 0, f"Page errors: {page_errors}"
    assert len(failed_http) == 0, f"Failed HTTP: {failed_http}"
    print(f"PLAYWRIGHT_P73_COLLABORATION=PASS run_uid={run_uid} status=NEEDS_HUMAN_REVIEW console_errors=0 page_errors=0 failed_http=0")


if __name__ == "__main__":
    main()
