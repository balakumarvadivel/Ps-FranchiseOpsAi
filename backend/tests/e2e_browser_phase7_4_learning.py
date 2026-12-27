"""
Playwright E2E test for Module 7.4 — Adaptive Learning & Feedback Center.

Verifies:
1. Seed Outlet A & B, plus 3 distinct outlet A operators (proposers/submitters),
   an independent admin approver, and an isolated outlet B manager.
2. Submit 3 independent feedback items and verify them via API so evaluation
   achieves SUFFICIENT quality (non-skewed, confidence >= 60).
3. Run 30d evaluation & propose profile v1 (as operator 1) and v2 (as operator 1)
   after verifying self-approval is blocked (403) and outlet B is isolated (403).
4. Open /app/orchestration -> Adaptive Learning tab as independent admin:
   - Verify KPI cards, feedback history, evaluation history, and audit trail render.
   - Submit a new feedback item via the UI form and confirm it appears as UNVERIFIED.
   - Approve v1 via UI -> ACTIVE.
   - Approve v2 via UI -> v2 ACTIVE, v1 SUPERSEDED.
   - Rollback v2 via UI -> v2 ROLLED_BACK, v1 restored to ACTIVE.
5. Verify zero direct business mutations (0 PurchaseOrderDraft, 0 ActionRecord),
   zero console errors, zero page errors, zero failed HTTP responses.
"""
import json
import os
import sys
import urllib.request

from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.security import hash_password
from app.database import SessionLocal
from app.models.actions import ActionRecord, PurchaseOrderDraft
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
        mgr_role = db.query(Role).filter(Role.name == "outlet_manager").first()

        o_a = db.query(Outlet).filter(Outlet.code == "P74E-A").first()
        if not o_a:
            o_a = Outlet(name="P74E Alpha", code="P74E-A", city="Chennai", state="Tamil Nadu", region="South", status="active")
            db.add(o_a)
        o_b = db.query(Outlet).filter(Outlet.code == "P74E-B").first()
        if not o_b:
            o_b = Outlet(name="P74E Beta", code="P74E-B", city="Mumbai", state="Maharashtra", region="West", status="active")
            db.add(o_b)
        db.commit()

        def _ensure_user(email, pw, name, role, outlet_id=None, region=None):
            if not db.query(User).filter(User.email == email).first():
                db.add(User(
                    full_name=name, email=email, hashed_password=hash_password(pw),
                    role_id=role.id, outlet_id=outlet_id, region=region, is_active=True,
                ))

        _ensure_user("admin_p74e@test.com", "AdminP74Pass!", "P74E Admin", admin_role)
        _ensure_user("reg_p74e_a1@test.com", "RegP74Pass!", "P74E Regional A1", reg_role, None, "South")
        _ensure_user("mgr_p74e_a2@test.com", "MgrP74Pass!", "P74E Mgr A2", mgr_role, o_a.id)
        _ensure_user("mgr_p74e_a3@test.com", "MgrP74Pass!", "P74E Mgr A3", mgr_role, o_a.id)
        _ensure_user("mgr_p74e_b@test.com", "MgrP74Pass!", "P74E Mgr B", mgr_role, o_b.id)
        db.commit()
        return o_a.id
    finally:
        db.close()


def main():
    o_a_id = _seed()
    st, la = _api("POST", "/auth/login-json", {"email": "admin_p74e@test.com", "password": "AdminP74Pass!"})
    assert st == 200, la
    admin_tok = la["access_token"]

    st, lr = _api("POST", "/auth/login-json", {"email": "reg_p74e_a1@test.com", "password": "RegP74Pass!"})
    assert st == 200, lr
    reg_tok = lr["access_token"]

    st, lm2 = _api("POST", "/auth/login-json", {"email": "mgr_p74e_a2@test.com", "password": "MgrP74Pass!"})
    assert st == 200, lm2
    mgr2_tok = lm2["access_token"]

    st, lm3 = _api("POST", "/auth/login-json", {"email": "mgr_p74e_a3@test.com", "password": "MgrP74Pass!"})
    assert st == 200, lm3
    mgr3_tok = lm3["access_token"]

    st, lmb = _api("POST", "/auth/login-json", {"email": "mgr_p74e_b@test.com", "password": "MgrP74Pass!"})
    assert st == 200, lmb
    mgrb_tok = lmb["access_token"]

    # Seed 3 independent verified positive feedbacks
    for idx, tok in enumerate((reg_tok, mgr2_tok, mgr3_tok), start=1):
        st, fb = _api("POST", "/orchestration/learning/feedback", {
            "agent_key": "inventory",
            "outlet_id": o_a_id,
            "feedback_type": "positive",
            "notes": f"Verified E2E stockout signal #{idx}",
            "confidence": 85,
            "evidence_refs": [{"source": "inventory_e2e", "id": idx}],
        }, tok)
        assert st == 201, fb
        st, vf = _api("POST", f"/orchestration/learning/feedback/{fb['feedback_uid']}/verify", {
            "decision": "VERIFIED",
            "reason": "Matched E2E stockout ledger.",
        }, admin_tok)
        assert st == 200 and vf["verification_status"] == "VERIFIED", vf

    # Run evaluation -> SUFFICIENT
    st, ev = _api("POST", "/orchestration/learning/evaluations", {
        "agent_key": "inventory",
        "outlet_id": o_a_id,
        "window_days": 30,
    }, admin_tok)
    assert st == 201 and ev["evidence_quality_status"] == "SUFFICIENT", ev

    # Propose v1 by regional manager (cannot self-approve!)
    st, p1 = _api("POST", "/orchestration/learning/profiles/propose", {
        "agent_key": "inventory",
        "outlet_id": o_a_id,
        "evaluation_uid": ev["evaluation_uid"],
        "parameters": {"ranking_weight": 1.15, "advisory_mode": "normal"},
        "rationale": "Initial E2E governed profile proposal.",
    }, reg_tok)
    assert st == 201 and p1["version"] == 1, p1

    st_self, _ = _api("POST", f"/orchestration/learning/profiles/{p1['profile_uid']}/approve", {
        "reason": "Self approval must be rejected.",
    }, reg_tok)
    assert st_self == 403, f"Expected 403 self-approval block, got {st_self}"

    st_iso, _ = _api("GET", f"/orchestration/learning/feedback?outlet_id={o_a_id}", None, mgrb_tok)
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
        page.fill("input[type='email']", "admin_p74e@test.com")
        page.fill("input[type='password']", "AdminP74Pass!")
        page.click("button[type='submit']")
        page.wait_for_url("**/app/**", timeout=15000)

        page.click("a[href='/app/orchestration']")
        page.wait_for_url("**/app/orchestration", timeout=15000)
        page.click("button:has-text('Adaptive Learning')")
        page.wait_for_selector("text=Governed Adaptive Learning", timeout=10000)
        page.wait_for_selector("text=SUFFICIENT", timeout=10000)
        page.wait_for_selector("text=inventory v1", timeout=10000)

        # Submit a feedback item through UI form
        page.fill("textarea[placeholder*='evidence-backed feedback']", "UI E2E feedback recorded safely.")
        page.click("button:has-text('Submit Feedback')")
        page.wait_for_selector("text=UI E2E feedback recorded safely.", timeout=10000)
        page.wait_for_selector("text=UNVERIFIED", timeout=10000)

        # Approve v1 via UI -> ACTIVE
        page.fill("input[placeholder='Decision reason...']", "Independent admin UI approval v1.")
        page.click("button:has-text('Approve')")
        page.wait_for_selector("text=ACTIVE", timeout=10000)
        page.wait_for_selector("button:has-text('Rollback')", timeout=10000)

        # Propose v2 via API (regional), reload UI, approve v2, then rollback v2 -> restores v1
        st, p2 = _api("POST", "/orchestration/learning/profiles/propose", {
            "agent_key": "inventory",
            "outlet_id": o_a_id,
            "evaluation_uid": ev["evaluation_uid"],
            "parameters": {"ranking_weight": 1.25, "freshness_bias": 1.05},
            "rationale": "Canary v2 proposal for rollback verification.",
        }, reg_tok)
        assert st == 201 and p2["version"] == 2, p2

        page.reload(wait_until="networkidle")
        page.click("button:has-text('Adaptive Learning')")
        page.wait_for_selector("text=inventory v2", timeout=10000)
        page.fill("input[placeholder='Decision reason...']", "Independent admin UI approval v2.")
        page.click("button:has-text('Approve')")
        page.wait_for_selector("text=SUPERSEDED", timeout=10000)

        page.fill("input[placeholder='Decision reason...']", "Rollback v2 to restore v1.")
        page.click("button:has-text('Rollback')")
        page.wait_for_selector("text=ROLLED_BACK", timeout=10000)
        page.wait_for_selector("text=learning.profile.rolled_back", timeout=10000)

        browser.close()

    # Final backend state check
    st, profs = _api("GET", f"/orchestration/learning/profiles?outlet_id={o_a_id}", None, admin_tok)
    assert st == 200
    by_ver = {x["version"]: x["status"] for x in profs["items"]}
    assert by_ver[1] == "ACTIVE" and by_ver[2] == "ROLLED_BACK", by_ver

    db = SessionLocal()
    try:
        assert db.query(PurchaseOrderDraft).count() == 0
        assert db.query(ActionRecord).count() == 0
    finally:
        db.close()

    assert len(console_errors) == 0, f"Console errors: {console_errors}"
    assert len(page_errors) == 0, f"Page errors: {page_errors}"
    assert len(failed_http) == 0, f"Failed HTTP: {failed_http}"
    print(f"PLAYWRIGHT_P74_LEARNING=PASS v1={by_ver[1]} v2={by_ver[2]} console_errors=0 page_errors=0 failed_http=0")


if __name__ == "__main__":
    main()
