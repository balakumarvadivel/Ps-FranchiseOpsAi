"""
Phase 6.1.1 — Cross-Center Navigation Playwright Regression E2E
-----------------------------------------------------------------
Verifies authenticated navigation across the integrated 91-table platform:
1. Unauthenticated /app/operations & /app/predictive redirect to /login.
2. Seeds realistic Outlet fixture (so Dashboard /api/v1/ai/executive-summary
   legitimately returns 200 instead of expected empty-DB 404).
3. Logs in as admin and verifies WebSocket live connection opens.
4. Opens Operations Center (/app/operations) and verifies primary content.
5. Navigates via sidebar to Predictive Center (/app/predictive) and opens
   all 9 phase tabs (covering Phases 5.1–5.6).
6. Returns via sidebar to Operations Center and verifies primary content.
7. Asserts ZERO console errors, ZERO page errors, and ZERO unexpected HTTP >=400.
"""
import os
import sys
import time

import httpx
from playwright.sync_api import sync_playwright
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.models.user import Outlet

FRONTEND = os.environ.get("E2E_FRONTEND_URL", "http://127.0.0.1:5190").rstrip("/")
BACKEND = os.environ.get("E2E_BACKEND_URL", "http://127.0.0.1:8027").rstrip("/")
DB_URL = os.environ["DATABASE_URL"]

PREDICTIVE_TABS = [
    "Sales Forecasting",
    "Inventory Demand",
    "Forecast Intelligence",
    "Prescriptive Intelligence",
    "Outcome Intelligence",
    "Data Coverage",
    "Datasets & Splits",
    "Feature Catalog",
    "Quality & Evaluations",
]


def _seed_outlet(ts: int) -> None:
    eng = create_engine(DB_URL, pool_pre_ping=True)
    Session = sessionmaker(bind=eng)
    db = Session()
    try:
        db.add(Outlet(
            name=f"P611 Nav Outlet {ts}",
            code=f"N611-{ts}",
            city="Delhi",
            state="DL",
            region="North",
            address="1 Nav Rd",
        ))
        db.commit()
    finally:
        db.close()
        eng.dispose()


def main():
    ts = int(time.time())
    admin_email = f"p611_nav_{ts}@test.com"
    admin_pw = "NavP611Pass123!"

    reg = httpx.post(
        f"{BACKEND}/api/v1/auth/register",
        json={"full_name": "P611 Nav Admin", "email": admin_email, "password": admin_pw, "role": "admin"},
        timeout=15,
    )
    assert reg.status_code == 201, reg.text
    _seed_outlet(ts)

    page_errors: list[str] = []
    console_errors: list[str] = []
    bad_http: list[str] = []
    ws_urls: list[str] = []
    exec_summary_statuses: list[int] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        def _on_resp(r):
            if "/api/v1/ai/executive-summary" in r.url and r.request.method == "GET":
                exec_summary_statuses.append(r.status)
            if r.status >= 400:
                bad_http.append(f"{r.status} {r.request.method} {r.url}")
        page.on("response", _on_resp)
        page.on("websocket", lambda ws: ws_urls.append(ws.url))

        # 1. Auth guard check (isolated unauthenticated page so Login state.from is clean)
        guard_page = ctx.new_page()
        guard_page.goto(f"{FRONTEND}/app/operations", wait_until="load")
        guard_page.wait_for_url("**/login", timeout=15000)
        guard_page.goto(f"{FRONTEND}/app/predictive", wait_until="load")
        guard_page.wait_for_url("**/login", timeout=15000)
        guard_page.close()

        # 2. Login cleanly via /login so ProtectedRoute lands on /app/dashboard
        #    and verify /api/v1/ai/executive-summary returns 200 with Outlet seeded.
        page.goto(f"{FRONTEND}/login", wait_until="load")
        page.wait_for_selector('input[type="email"]', timeout=10000)
        page.fill('input[type="email"]', admin_email)
        page.fill('input[type="password"]', admin_pw)
        page.click('button[type="submit"]')
        page.wait_for_url("**/app/dashboard", timeout=15000)
        # Explicitly verify executive-summary succeeded (no empty-DB 404)
        deadline = time.time() + 10.0
        while not exec_summary_statuses and time.time() < deadline:
            page.wait_for_timeout(150)
        assert exec_summary_statuses and all(s == 200 for s in exec_summary_statuses), f"executive-summary statuses={exec_summary_statuses}"

        # 3. Navigate to Operations Center
        with page.expect_response(lambda r: "/api/v1/operations/overview" in r.url and r.request.method == "GET") as op_resp:
            page.get_by_role("link", name="Operations Center", exact=True).click()
        assert op_resp.value.status == 200, op_resp.value.status
        page.wait_for_url("**/app/operations", timeout=15000)
        page.get_by_text("Operations Center").first.wait_for(state="visible", timeout=10000)

        # 4. Navigate to Predictive Center and verify all 9 tabs
        with page.expect_response(lambda r: "/api/v1/predictive/forecasts" in r.url and r.request.method == "GET") as pr_resp:
            page.get_by_role("link", name="Predictive Data", exact=True).click()
        assert pr_resp.value.status == 200, pr_resp.value.status
        page.wait_for_url("**/app/predictive", timeout=15000)
        for tab_name in PREDICTIVE_TABS:
            btn = page.get_by_role("button", name=tab_name, exact=True)
            btn.click()
            btn.wait_for(state="visible", timeout=10000)
        # Allow any final tab fetches to settle briefly without relying on networkidle
        page.wait_for_timeout(1200)

        # 5. Return to Operations Center
        with page.expect_response(lambda r: "/api/v1/operations/overview" in r.url and r.request.method == "GET") as op_back:
            page.get_by_role("link", name="Operations Center", exact=True).click()
        assert op_back.value.status == 200, op_back.value.status
        page.wait_for_url("**/app/operations", timeout=15000)
        page.get_by_text("Operations Center").first.wait_for(state="visible", timeout=10000)
        page.wait_for_timeout(800)

        browser.close()

    assert ws_urls, "Expected live WebSocket connection to open after authentication"
    assert not page_errors, f"Page errors: {page_errors}"
    assert not console_errors, f"Console errors: {console_errors}"
    assert not bad_http, f"Unexpected HTTP >=400 responses: {bad_http}"
    print(f"PLAYWRIGHT_P611_CROSS_CENTER=PASS WS_COUNT={len(ws_urls)}")


if __name__ == "__main__":
    main()
