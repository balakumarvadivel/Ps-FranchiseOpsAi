"""
Playwright E2E test for Module 7.5 — Risk-Aware Autonomous Execution Center.

Verifies:
1. Seed Outlet A & B, admin + outlet B manager.
2. Create an active bounded LOW-risk policy (`internal_notification`), run:
   - Allowlisted LOW-risk action -> AUTO_EXECUTE (completed via Phase 4.4 Safe Action Engine)
   - High-risk PO draft -> REQUIRE_HUMAN_APPROVAL (pending_approval, NOT executed)
   - Invalid/unregistered action -> REJECT
   - Verify outlet B isolation (403)
3. Open /app/orchestration -> Risk & Autonomy tab as admin:
   - Verify KPI cards, policy list, decisions (AUTO_EXECUTE, REQUIRE_HUMAN_APPROVAL, REJECT), audit timeline render.
   - Activate global Emergency Stop via UI (with confirmation bar) -> status EMERGENCY_STOP.
   - Confirm API blocks autonomy while halted.
   - Click Resume Autonomy via UI (with confirmation bar) -> status POLICY_GOVERNED.
4. Verify zero PurchaseOrderDraft mutations, zero console errors, zero page errors, zero failed HTTP responses.
"""
import json
import os
import sys
import urllib.request

from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.security import hash_password
from app.database import SessionLocal
from app.models.actions import PurchaseOrderDraft
from app.models.inventory import Product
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

        o_a = db.query(Outlet).filter(Outlet.code == "P75E-A").first()
        if not o_a:
            o_a = Outlet(name="P75E Alpha", code="P75E-A", city="Chennai", state="Tamil Nadu", region="South", status="active")
            db.add(o_a)
        o_b = db.query(Outlet).filter(Outlet.code == "P75E-B").first()
        if not o_b:
            o_b = Outlet(name="P75E Beta", code="P75E-B", city="Mumbai", state="Maharashtra", region="West", status="active")
            db.add(o_b)
        prod = db.query(Product).filter(Product.sku == "P75E-SKU-1").first()
        if not prod:
            prod = Product(name="Matcha Latte", sku="P75E-SKU-1", category="Beverages", unit_price=300.0, cost_price=150.0, reorder_level=10)
            db.add(prod)
        db.commit()

        def _ensure_user(email, pw, name, role, outlet_id=None):
            if not db.query(User).filter(User.email == email).first():
                db.add(User(
                    full_name=name, email=email, hashed_password=hash_password(pw),
                    role_id=role.id, outlet_id=outlet_id, is_active=True,
                ))

        _ensure_user("admin_p75e@test.com", "AdminP75Pass!", "P75E Admin", admin_role)
        _ensure_user("mgr_p75e_b@test.com", "MgrP75Pass!", "P75E Mgr B", mgr_role, o_b.id)
        db.commit()
        return o_a.id, prod.id
    finally:
        db.close()


def main():
    o_a_id, prod_id = _seed()
    st, la = _api("POST", "/auth/login-json", {"email": "admin_p75e@test.com", "password": "AdminP75Pass!"})
    assert st == 200, la
    admin_tok = la["access_token"]

    st, lmb = _api("POST", "/auth/login-json", {"email": "mgr_p75e_b@test.com", "password": "MgrP75Pass!"})
    assert st == 200, lmb
    mgrb_tok = lmb["access_token"]

    # Policy for LOW-risk internal_notification
    st, pol = _api("POST", "/orchestration/autonomy/policies", {
        "policy_key": "p75e_notif_policy",
        "name": "P75E Low Risk Notifications",
        "action_type": "internal_notification",
        "outlet_id": o_a_id,
        "risk_category": "LOW",
        "autonomy_level": "restricted_low_risk_auto",
        "requires_approval": False,
        "is_enabled": True,
        "limits": {"min_evidence_confidence": 80.0, "max_per_day": 10},
        "change_reason": "Enable bounded E2E policy",
    }, admin_tok)
    assert st == 201, pol

    # 1. Safe allowlisted AUTO_EXECUTE
    st, ex_ok = _api("POST", "/orchestration/autonomy/execute", {
        "action_type": "internal_notification",
        "title": "E2E Safe Auto Notice",
        "payload": {"title": "OK", "message": "Routine verified note.", "severity": "low"},
        "outlet_id": o_a_id,
        "evidence_confidence": 95.0,
        "evidence_freshness_hours": 1.0,
    }, admin_tok)
    assert st == 200 and ex_ok["executed"] is True and ex_ok["decision"]["decision"] == "AUTO_EXECUTE", ex_ok

    # 2. High-risk PO draft -> REQUIRE_HUMAN_APPROVAL (not executed)
    st, ex_po = _api("POST", "/orchestration/autonomy/execute", {
        "action_type": "purchase_order_draft",
        "title": "E2E Approval PO",
        "payload": {"items": [{"product_id": prod_id, "quantity": 5, "unit_cost": "400.00"}]},
        "outlet_id": o_a_id,
        "evidence_confidence": 90.0,
        "evidence_freshness_hours": 1.0,
    }, admin_tok)
    assert st == 200 and ex_po["executed"] is False and ex_po["decision"]["decision"] == "REQUIRE_HUMAN_APPROVAL", ex_po

    # 3. Unregistered action -> REJECT
    st, ex_rej = _api("POST", "/orchestration/autonomy/decide", {
        "action_type": "unsafe_unregistered",
        "payload": {},
        "outlet_id": o_a_id,
    }, admin_tok)
    assert st == 201 and ex_rej["decision"] == "REJECT", ex_rej

    # 4. Outlet B isolation -> 403
    st_iso, _ = _api("GET", f"/orchestration/autonomy/decisions?outlet_id={o_a_id}", None, mgrb_tok)
    assert st_iso == 403, f"Expected 403 outlet isolation, got {st_iso}"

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
        page.fill("input[type='email']", "admin_p75e@test.com")
        page.fill("input[type='password']", "AdminP75Pass!")
        page.click("button[type='submit']")
        page.wait_for_url("**/app/**", timeout=15000)

        page.click("a[href='/app/orchestration']")
        page.wait_for_url("**/app/orchestration", timeout=15000)
        page.click("button:has-text('Risk & Autonomy')")
        page.wait_for_selector("text=Effective Mode: POLICY_GOVERNED", timeout=10000)
        page.wait_for_selector("text=p75e_notif_policy", timeout=10000)
        page.wait_for_selector("text=AUTO_EXECUTE", timeout=10000)
        page.wait_for_selector("text=REQUIRE_HUMAN_APPROVAL", timeout=10000)
        page.wait_for_selector("text=REJECT", timeout=10000)

        # Activate Emergency Stop via UI with confirmation
        page.fill("input[placeholder*='Audit reason']", "E2E emergency stop drill")
        page.click("button:has-text('Emergency Stop')")
        page.wait_for_selector("text=Activate global Emergency Stop?", timeout=5000)
        page.click("button:has-text('Confirm Action')")
        page.wait_for_selector("text=Effective Mode: EMERGENCY_STOP", timeout=10000)

        # Confirm autonomy is blocked while emergency stop is active
        st_blk, ex_blk = _api("POST", "/orchestration/autonomy/decide", {
            "action_type": "internal_notification",
            "payload": {"title": "Blocked", "message": "During stop.", "severity": "low"},
            "outlet_id": o_a_id,
            "evidence_confidence": 95.0,
            "evidence_freshness_hours": 1.0,
        }, admin_tok)
        assert st_blk == 201 and "emergency_stop_active" in ex_blk["blocking_gates"], ex_blk

        # Resume autonomy via UI with confirmation
        page.fill("input[placeholder*='Audit reason']", "E2E resume after drill")
        page.click("button:has-text('Resume Autonomy')")
        page.wait_for_selector("text=Resume policy-governed autonomy?", timeout=5000)
        page.click("button:has-text('Confirm Action')")
        page.wait_for_selector("text=Effective Mode: POLICY_GOVERNED", timeout=10000)

        browser.close()

    db = SessionLocal()
    try:
        assert db.query(PurchaseOrderDraft).count() == 0
    finally:
        db.close()

    assert len(failed_http) == 0, f"Failed HTTP: {failed_http}"
    assert len(console_errors) == 0, f"Console errors: {console_errors}"
    assert len(page_errors) == 0, f"Page errors: {page_errors}"
    print("PLAYWRIGHT_P75_AUTONOMY=PASS mode=POLICY_GOVERNED console_errors=0 page_errors=0 failed_http=0")


if __name__ == "__main__":
    main()
