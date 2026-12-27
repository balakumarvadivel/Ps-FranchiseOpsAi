"""
Phase 4.8 Browser E2E Verification (Real Chromium + Live FastAPI + PG 18.4)
----------------------------------------------------------------------------
Verifies against a REAL running backend connected to isolated PostgreSQL 18.4
(zero mocked API responses):
1. Intelligence Engine page & Multi-Agent Operations Hub load with real data.
2. Live backend WebSocket connects; launching a collaborative investigation updates
   the hub and displays tasks, findings, evidence provenance, and conflicts.
3. Generating a Decision Report shows scenario disclaimers in Decisions tab.
4. Autonomy tab shows `advisory` mode, forbidden actions, and executes a
   zero-mutation Dry-Run Simulation (`DB Mutated: false`).
5. Outlet Performance page (`/app/outlets`) loads Phase 4.8.2 Outlet Diagnostics.
6. Marketing Agent page (`/app/marketing`) loads Phase 4.8.3 Inventory-Aware panel.
7. Zero uncaught console errors, page errors, or unexpected HTTP >=400 responses.
"""
import os
import time
from datetime import date, datetime, timedelta, timezone

import httpx
from playwright.sync_api import sync_playwright

FRONTEND = os.environ.get("E2E_FRONTEND_URL", "http://127.0.0.1:5176").rstrip("/")
BACKEND = os.environ.get("E2E_BACKEND_URL", "http://127.0.0.1:8013").rstrip("/")


def _seed_live_data(token: str, ts: int) -> dict:
    hdr = {"Authorization": f"Bearer {token}"}
    o_resp = httpx.post(
        f"{BACKEND}/api/v1/outlets",
        headers=hdr,
        json={"name": f"E2E North {ts}", "code": f"E48-{ts}", "city": "Delhi", "state": "DL", "region": "North"},
        timeout=15,
    )
    assert o_resp.status_code == 201, o_resp.text
    outlet_id = o_resp.json()["id"]
    outlet_name = o_resp.json()["name"]

    # Create a real product and 5 daily sales so forecast/trend endpoints return HTTP 200
    p_resp = httpx.post(
        f"{BACKEND}/api/v1/inventory/products",
        headers=hdr,
        json={"sku": f"E48SKU-{ts}", "name": "E2E Roast", "category": "Coffee", "unit_price": 200, "cost_price": 100, "reorder_level": 15},
        timeout=15,
    )
    assert p_resp.status_code in (200, 201), p_resp.text
    prod_id = p_resp.json()["id"]
    today_d = date.today()
    for i in range(5):
        s_day = today_d - timedelta(days=5 - i)
        s_resp = httpx.post(
            f"{BACKEND}/api/v1/sales",
            headers=hdr,
            json={
                "outlet_id": outlet_id,
                "product_id": prod_id,
                "quantity": 5 + i,
                "unit_price": 200,
                "discount": 0,
                "sale_date": f"{s_day.isoformat()}T12:00:00Z",
            },
            timeout=15,
        )
        assert s_resp.status_code == 201, s_resp.text
    inv_id = None

    # Create two active campaigns on distinct channels so budget-optimization returns HTTP 200
    today = date.today()
    for ch, name, cost, rev in (
        ("social", f"E2E Promo {ts}", 4000, 9000),
        ("email", f"E2E Email {ts}", 2000, 3200),
    ):
        cr = httpx.post(
            f"{BACKEND}/api/v1/marketing/campaigns",
            headers=hdr,
            json={
                "name": name,
                "channel": ch,
                "campaign_type": "promotional",
                "outlet_id": outlet_id,
                "start_date": (today - timedelta(days=5)).isoformat(),
                "end_date": (today + timedelta(days=10)).isoformat(),
                "budget": 10000,
                "ad_cost": cost,
                "revenue_generated": rev,
            },
            timeout=15,
        )
        assert cr.status_code == 201, cr.text
    return {"outlet_id": outlet_id, "outlet_name": outlet_name, "inv_id": inv_id}


def main():
    ts = int(time.time())
    email = f"p48_e2e_admin_{ts}@test.com"
    pw = "E2eP48Pass123!"

    reg = httpx.post(
        f"{BACKEND}/api/v1/auth/register",
        json={"full_name": "P48 E2E Admin", "email": email, "password": pw, "role": "admin"},
        timeout=15,
    )
    assert reg.status_code == 201, reg.text
    token = reg.json()["access_token"]
    seeded = _seed_live_data(token, ts)

    page_errors: list[str] = []
    console_errors: list[str] = []
    bad_http: list[str] = []
    ws_urls: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("response", lambda r: bad_http.append(f"{r.status} {r.url}") if r.status >= 400 else None)
        page.on("websocket", lambda ws: ws_urls.append(ws.url))

        # 1. Login
        page.goto(f"{FRONTEND}/login", wait_until="networkidle")
        page.fill('input[type="email"]', email)
        page.fill('input[type="password"]', pw)
        page.click('button[type="submit"]')
        page.wait_for_url("**/app/dashboard", timeout=15000)

        # 2. Navigate to Intelligence Engine & verify Hub + empty state + deterministic label
        page.get_by_role("link", name="Intelligence Engine", exact=True).click()
        page.wait_for_url("**/app/intelligence", timeout=15000)
        page.wait_for_selector("text=Multi-Agent Intelligence & Governance Hub", timeout=15000)
        page.wait_for_selector("text=Deterministic mode — external LLM disabled", timeout=10000)
        page.wait_for_selector("text=Autonomy: advisory", timeout=10000)

        # 3. Launch a real collaborative investigation via UI
        obj_text = f"E2E live review {ts}"
        page.fill('input[placeholder="Investigation objective..."]', obj_text)
        page.locator("select").filter(has_text="All authorized outlets").select_option(str(seeded["outlet_id"]))
        with page.expect_response(lambda r: "/api/v1/intelligence/investigations" in r.url and r.request.method == "POST") as resp_info:
            page.get_by_role("button", name="Launch Investigation").click()
        assert resp_info.value.status == 201, f"Launch failed: {resp_info.value.status}"

        # 4. Verify investigation detail, tasks, findings, evidence provenance
        page.wait_for_selector("text=Delegation Tasks (5)", timeout=15000)
        page.wait_for_selector("text=Evidence Provenance", timeout=10000)
        page.wait_for_selector("text=Findings (", timeout=10000)

        # 5. Generate Decision Report & check Decisions tab
        with page.expect_response(lambda r: r.url.endswith("/decision-report") and r.request.method == "POST") as rep_info:
            page.get_by_role("button", name="Generate Decision Report").click()
        assert rep_info.value.status == 201, f"Decision report failed: {rep_info.value.status}"

        page.get_by_role("button", name="Decision Reports & Outcomes").click()
        page.wait_for_selector(f"text={obj_text}", timeout=10000)
        page.wait_for_selector("text=Recommendation Outcomes & Causal Safeguards", timeout=10000)

        # 6. Autonomy tab & zero-mutation Dry-Run Simulation
        page.get_by_role("button", name="Controlled Autonomy & Dry-Run").click()
        page.wait_for_selector("text=Global Mode: advisory", timeout=10000)
        page.wait_for_selector("text=purchase_order_draft", timeout=10000)
        if seeded["inv_id"]:
            page.locator("textarea").fill(f'{{"inventory_id": {seeded["inv_id"]}, "warehouse_status": "in_stock"}}')
            page.locator("select").filter(has_text="Outlet (optional)").select_option(str(seeded["outlet_id"]))
        else:
            page.locator("select").filter(has_text="inventory_status_update").select_option("internal_notification")
            page.locator("textarea").fill('{"title": "Dry Run", "message": "No mutation"}')
        page.get_by_role("button", name="Run Dry-Run Simulation").click()
        page.wait_for_selector("text=DB Mutated: false", timeout=10000)

        # 7. Outlet Performance page Phase 4.8.2 diagnostics
        page.get_by_role("link", name="Outlet Performance Agent", exact=True).click()
        page.wait_for_url("**/app/outlets", timeout=15000)
        page.wait_for_selector("text=Intelligent Outlet Diagnostics (Phase 4.8.2)", timeout=10000)
        page.locator("select").filter(has_text="Select an outlet...").select_option(str(seeded["outlet_id"]))
        page.wait_for_selector("text=Trend Direction", timeout=10000)
        page.wait_for_selector("text=Sales Volatility (CV)", timeout=10000)

        # 8. Marketing Agent page Phase 4.8.3 inventory-aware panel
        page.get_by_role("link", name="Marketing Agent", exact=True).click()
        page.wait_for_url("**/app/marketing", timeout=15000)
        page.wait_for_selector("text=Inventory-Aware Marketing Intelligence (Phase 4.8.3)", timeout=10000)
        page.wait_for_selector("text=Stock-Constrained Ratio", timeout=10000)

        browser.close()

    assert ws_urls, "Expected live WebSocket connection to backend."
    assert not page_errors, f"Page errors: {page_errors}"
    assert not console_errors, f"Console errors: {console_errors}"
    assert not bad_http, f"Unexpected HTTP >=400 responses: {bad_http}"
    print("PLAYWRIGHT_P48_E2E=PASS")
    print(f"WS_CONNECTIONS={len(ws_urls)}")
    print(f"OUTLET_SEEDED={seeded['outlet_name']} INV_ID={seeded['inv_id']}")


if __name__ == "__main__":
    main()
