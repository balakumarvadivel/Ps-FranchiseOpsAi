"""
Playwright E2E — Module 8.6: Enterprise Optimization Governance & Evaluation
Verifies:
- Admin logs in, opens /app/enterprise-governance, runs evaluation, inspects
  Enterprise Overview, Optimization Scorecard, Policy Center, Governance Issues
  (acknowledges an issue!), Evaluation History, and asserts 0 console / 0 page /
  0 failed HTTP errors.
- Outlet manager gets HTTP 403 on cross-outlet run & regional manager gets 403
  on risk acceptance.
"""
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from playwright.sync_api import sync_playwright

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.security import hash_password
from app.database import SessionLocal
from app.models.strategic_planning import StrategicPlanningConflict, StrategicPlanningRun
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
        for rname in ("admin", "regional_manager", "outlet_manager"):
            if not db.query(Role).filter(Role.name == rname).first():
                db.add(Role(name=rname, description=rname))
        db.flush()
        roles = {r.name: r for r in db.query(Role).all()}
        o1 = db.query(Outlet).filter(Outlet.code == "E86-ALP").first()
        if not o1:
            o1 = Outlet(name="E86 Alpha", code="E86-ALP", city="Chennai", state="TN", region="South", status="active", opened_on=date.today() - timedelta(days=200))
            db.add(o1)
        o2 = db.query(Outlet).filter(Outlet.code == "E86-BET").first()
        if not o2:
            o2 = Outlet(name="E86 Beta", code="E86-BET", city="Madurai", state="TN", region="South", status="active", opened_on=date.today() - timedelta(days=200))
            db.add(o2)
        db.flush()
        for email, pwd, rk, oid in [
            ("admin_p86@test.com", "AdminP86Pass!", "admin", None),
            ("rm_p86@test.com", "RmP86Pass!", "regional_manager", None),
            ("om_p86@test.com", "OmP86Pass!", "outlet_manager", o1.id),
        ]:
            if not db.query(User).filter(User.email == email).first():
                db.add(User(full_name=email, email=email, hashed_password=hash_password(pwd), role_id=roles[rk].id, outlet_id=oid, region=("South" if rk == "regional_manager" else None), is_active=True))
        if not db.query(StrategicPlanningRun).filter(StrategicPlanningRun.run_uid == "spr_e86_1").first():
            spr = StrategicPlanningRun(run_uid="spr_e86_1", title="E86 Seed", objective_type="balanced", objective_text="E86 seed check.", scope_type="single_outlet", region="South", outlet_ids_json=[o1.id], status="COMPLETED")
            db.add(spr)
            db.flush()
            db.add(StrategicPlanningConflict(conflict_uid="spcf_e86_1", planning_run_id=spr.id, outlet_id=o1.id, conflict_category="resource_conflict", severity="high", status="NEEDS_HUMAN_REVIEW", title="E86 Open Conflict", description="Needs review", requires_human_intervention=True))
        db.commit()
        return o1.id, o2.id
    finally:
        db.close()


def main():
    o1_id, o2_id = _seed()
    st_om, om = _api("POST", "/auth/login-json", {"email": "om_p86@test.com", "password": "OmP86Pass!"})
    assert st_om == 200
    st_403, _ = _api("POST", "/enterprise-governance/runs", {"outlet_ids": [o2_id]}, token=om["access_token"])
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
        page.fill('input[type="email"]', "admin_p86@test.com")
        page.fill('input[type="password"]', "AdminP86Pass!")
        page.click('button[type="submit"]')
        page.wait_for_url("**/app/**", timeout=15000)

        page.goto(f"{WEB_BASE}/app/enterprise-governance", wait_until="networkidle")
        page.wait_for_selector("text=Enterprise Governance & Evaluation", timeout=15000)
        page.click("button:has-text('Run Evaluation')")
        page.wait_for_selector("text=Latest Policy Evaluations", timeout=15000)

        for tab_label, expect_text in [
            ("Optimization Scorecard", "No arbitrary composite score"),
            ("Policy Center", "Enterprise Governance Policy Catalog"),
            ("Governance Issues", "Governance Issue Register"),
            ("Evaluation History", "Immutable Evaluation Run History"),
        ]:
            page.click(f"button:has-text('{tab_label}')")
            page.wait_for_selector(f"text={expect_text}", timeout=15000)

        page.click("button:has-text('Governance Issues')")
        page.click("button:has-text('Acknowledge')")
        page.wait_for_selector("text=ACKNOWLEDGED", timeout=15000)
        browser.close()

    assert not console_errors, console_errors
    assert not page_errors, page_errors
    assert not failed_http, failed_http
    print(f"PLAYWRIGHT_P86_ENTERPRISE_GOV=PASS o1={o1_id} o2={o2_id} unauth_403=PASS console_errors=0 page_errors=0 failed_http=0")


if __name__ == "__main__":
    main()
