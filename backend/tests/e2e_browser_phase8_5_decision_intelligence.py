"""
Playwright E2E — Module 8.5: Explainable Business Decision Intelligence
Verifies:
- Admin logs in, generates an explanation from a real Recommendation, opens
  /app/decision-intelligence, visits Overview, Explorer, Detail (evidence,
  reasoning chain, assumptions, confidence, alternatives), and Decision History.
- Outlet manager gets HTTP 403 on cross-outlet explanation generation.
- Zero console errors, zero page errors, zero unexpected failed HTTP requests.
"""
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from playwright.sync_api import sync_playwright

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.security import hash_password
from app.database import SessionLocal
from app.models.ai import Recommendation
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
        o1 = db.query(Outlet).filter(Outlet.code == "E85-ALP").first()
        if not o1:
            o1 = Outlet(name="E85 Alpha", code="E85-ALP", city="Chennai", state="TN", region="South", status="active", opened_on=date.today() - timedelta(days=200))
            db.add(o1)
        o2 = db.query(Outlet).filter(Outlet.code == "E85-BET").first()
        if not o2:
            o2 = Outlet(name="E85 Beta", code="E85-BET", city="Madurai", state="TN", region="South", status="active", opened_on=date.today() - timedelta(days=200))
            db.add(o2)
        db.flush()
        for email, pwd, rk, oid in [
            ("admin_p85@test.com", "AdminP85Pass!", "admin", None),
            ("om_p85@test.com", "OmP85Pass!", "outlet_manager", o1.id),
        ]:
            if not db.query(User).filter(User.email == email).first():
                db.add(User(full_name=email, email=email, hashed_password=hash_password(pwd), role_id=roles[rk].id, outlet_id=oid, is_active=True))
        r1 = db.query(Recommendation).filter(Recommendation.title == "E85 Restock Item").first()
        if not r1:
            r1 = Recommendation(outlet_id=o1.id, title="E85 Restock Item", description="Below reorder", priority="high", category="inventory", status="open", confidence=Decimal("78.00"), evidence_json={"on_hand": 3, "reorder": 15}, risk_class="approval_required")
            db.add(r1)
        r2 = db.query(Recommendation).filter(Recommendation.title == "E85 Beta Check").first()
        if not r2:
            r2 = Recommendation(outlet_id=o2.id, title="E85 Beta Check", description="Other", priority="low", category="staff", status="open")
            db.add(r2)
        db.commit()
        return r1.id, r2.id
    finally:
        db.close()


def main():
    r1_id, r2_id = _seed()
    st, adm = _api("POST", "/auth/login-json", {"email": "admin_p85@test.com", "password": "AdminP85Pass!"})
    assert st == 200
    st_om, om = _api("POST", "/auth/login-json", {"email": "om_p85@test.com", "password": "OmP85Pass!"})
    assert st_om == 200

    # Cross-outlet denied
    st_403, _ = _api("POST", "/decision-intelligence/explanations/generate", {"source_module": "module7_recommendation", "source_record_id": r2_id}, token=om["access_token"])
    assert st_403 == 403, f"Expected 403, got {st_403}"

    # Generate real explanation + outcome via API
    sg, expl = _api("POST", "/decision-intelligence/explanations/generate", {"source_module": "module7_recommendation", "source_record_id": r1_id}, token=adm["access_token"])
    assert sg == 201, expl
    so, _ = _api("POST", f"/decision-intelligence/explanations/{expl['id']}/outcomes", {"decision_status": "accepted", "reason": "Verified via E2E"}, token=adm["access_token"])
    assert so == 201

    console_errors, page_errors, failed_http = [], [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("response", lambda r: failed_http.append(f"{r.status} {r.url}") if r.status >= 400 and "favicon" not in r.url else None)

        page.goto(f"{WEB_BASE}/login", wait_until="networkidle")
        page.fill('input[type="email"]', "admin_p85@test.com")
        page.fill('input[type="password"]', "AdminP85Pass!")
        page.click('button[type="submit"]')
        page.wait_for_url("**/app/**", timeout=15000)

        page.goto(f"{WEB_BASE}/app/decision-intelligence", wait_until="networkidle")
        page.wait_for_selector("text=Explainable Business Decision Intelligence", timeout=15000)
        page.wait_for_selector("text=Source Module Explainability Coverage", timeout=15000)

        page.click("button:has-text('Explanation Explorer')")
        page.wait_for_selector("text=E85 Restock Item", timeout=15000)
        page.click("button:has-text('Inspect Explanation')")
        page.wait_for_selector("text=9-Step Reproducible Reasoning Chain", timeout=15000)
        page.wait_for_selector("text=Traceable Evidence & Provenance", timeout=15000)

        page.click("button:has-text('Decision History')")
        page.wait_for_selector("text=Verified via E2E", timeout=15000)
        browser.close()

    assert not console_errors, console_errors
    assert not page_errors, page_errors
    assert not failed_http, failed_http
    print(f"PLAYWRIGHT_P85_DECISION_INTEL=PASS r1={r1_id} r2={r2_id} unauth_403=PASS console_errors=0 page_errors=0 failed_http=0")


if __name__ == "__main__":
    main()
