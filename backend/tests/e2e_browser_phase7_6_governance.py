"""
Playwright E2E test for Module 7.6 — Agent Performance Evaluation & Governance Center.

Verifies:
1. Seed Outlet A, admin + regional manager (South).
2. Open /app/orchestration -> Performance & Governance tab as admin.
3. Click 'Run System Evaluation' -> verifies honest INSUFFICIENT_DATA rendering (no fabricated scores!).
4. Submit governance transition request (inventory -> SUSPENDED) as regional manager via API.
5. Reload UI -> approve transition via UI as independent admin -> verifies SUSPENDED badge & audit event.
6. Confirm suspended agent cannot be delegated to (409).
7. Confirm zero PurchaseOrderDraft mutations, zero console errors, zero page errors, zero failed HTTP responses.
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
        reg_role = db.query(Role).filter(Role.name == "regional_manager").first()

        o_a = db.query(Outlet).filter(Outlet.code == "P76E-A").first()
        if not o_a:
            o_a = Outlet(name="P76E Alpha", code="P76E-A", city="Chennai", state="Tamil Nadu", region="South", status="active")
            db.add(o_a)
            db.commit()

        def _ensure_user(email, pw, name, role, region=None):
            if not db.query(User).filter(User.email == email).first():
                db.add(User(
                    full_name=name, email=email, hashed_password=hash_password(pw),
                    role_id=role.id, region=region, is_active=True,
                ))

        _ensure_user("admin_p76e@test.com", "AdminP76Pass!", "P76E Admin", admin_role)
        _ensure_user("reg_p76e@test.com", "RegP76Pass!", "P76E Regional", reg_role, "South")
        db.commit()
        return o_a.id
    finally:
        db.close()


def main():
    o_a_id = _seed()
    st, la = _api("POST", "/auth/login-json", {"email": "admin_p76e@test.com", "password": "AdminP76Pass!"})
    assert st == 200, la
    admin_tok = la["access_token"]

    st, lr = _api("POST", "/auth/login-json", {"email": "reg_p76e@test.com", "password": "RegP76Pass!"})
    assert st == 200, lr
    reg_tok = lr["access_token"]

    # Create run so we can verify suspended delegation block after approval
    st, run = _api("POST", "/orchestration/runs", {
        "title": "P76E Governance Run",
        "objective": "Verify governance delegation enforcement.",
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
        page.fill("input[type='email']", "admin_p76e@test.com")
        page.fill("input[type='password']", "AdminP76Pass!")
        page.click("button[type='submit']")
        page.wait_for_url("**/app/**", timeout=15000)

        page.click("a[href='/app/orchestration']")
        page.wait_for_url("**/app/orchestration", timeout=15000)
        page.click("button:has-text('Performance & Governance')")
        page.wait_for_selector("text=Agent Performance Overview", timeout=10000)

        # Trigger system evaluation -> honest INSUFFICIENT_DATA (zero fabricated scores!)
        page.click("button:has-text('Run System Evaluation')")
        page.wait_for_selector("text=INSUFFICIENT_DATA", timeout=10000)
        page.wait_for_selector("text=evaluation.run.completed", timeout=10000)

        # Regional manager submits suspension request for inventory
        st, req = _api("POST", "/orchestration/governance/requests", {
            "agent_key": "inventory",
            "requested_status": "SUSPENDED",
            "outlet_id": o_a_id,
            "reason": "E2E governance suspension verification",
        }, reg_tok)
        assert st == 201, req

        page.reload(wait_until="networkidle")
        page.click("button:has-text('Performance & Governance')")
        page.wait_for_selector("text=inventory: ACTIVE → SUSPENDED", timeout=10000)
        page.fill("input[placeholder*='Approval/rejection reason']", "Approved via E2E admin review.")
        page.click("button:has-text('Approve')")
        page.wait_for_selector("text=SUSPENDED", timeout=10000)
        page.wait_for_selector("text=governance.status.suspended", timeout=10000)

        browser.close()

    # Verify suspended agent cannot accept delegation
    st_blk, _ = _api("POST", f"/orchestration/runs/{run_uid}/delegations", {
        "requesting_agent_key": "intelligence_orchestrator",
        "target_agent_key": "inventory",
        "requested_capability": "stockout_detection",
        "purpose": "Must be blocked while suspended",
    }, admin_tok)
    assert st_blk == 409, f"Expected 409 suspended delegation block, got {st_blk}"

    db = SessionLocal()
    try:
        assert db.query(PurchaseOrderDraft).count() == 0
    finally:
        db.close()

    assert len(failed_http) == 0, f"Failed HTTP: {failed_http}"
    assert len(console_errors) == 0, f"Console errors: {console_errors}"
    assert len(page_errors) == 0, f"Page errors: {page_errors}"
    print("PLAYWRIGHT_P76_GOVERNANCE=PASS inventory=SUSPENDED console_errors=0 page_errors=0 failed_http=0")


if __name__ == "__main__":
    main()
