"""
Phase 4.7 Browser E2E Smoke Verification (/app/integrations)
-----------------------------------------------------------
Runs in real Chromium against a live FastAPI/Uvicorn backend connected to
isolated PostgreSQL 18.4 and the live Vite frontend server.

Verifies:
1. Admin navigates to /app/integrations via sidebar link.
2. Provider Catalog shows all 5 allowlisted providers with honest status labels.
3. Admin registers a contract-only `pos_inventory_base` connector via UI.
4. Connection test reports honest failure/not_configured (never falsely connected).
5. Credential reference attachment shows env var name only (`env_missing`), never a secret.
6. Disable connector updates lifecycle status to `disabled` and records audit trail entry.
7. Webhook & Event Log tab renders cleanly.
8. Zero uncaught page errors, console errors, or unexpected HTTP >=400 responses.
"""
import os
import time

from playwright.sync_api import sync_playwright

FRONTEND = os.environ.get("E2E_FRONTEND_URL", "http://127.0.0.1:5175").rstrip("/")
BACKEND = os.environ.get("E2E_BACKEND_URL", "http://127.0.0.1:8012").rstrip("/")


def main():
    ts = int(time.time())
    admin_email = os.environ.get("E2E_ADMIN_EMAIL") or f"p47_ui_admin_{ts}@test.com"
    pw = os.environ.get("E2E_ADMIN_PASSWORD") or "E2eP47Pass123!"
    import httpx

    if not os.environ.get("E2E_ADMIN_EMAIL"):
        r = httpx.post(
            f"{BACKEND}/api/v1/auth/register",
            json={"full_name": "P47 UI Admin", "email": admin_email, "password": pw, "role": "admin"},
            timeout=15,
        )
        assert r.status_code == 201, r.text
        tok = r.json()["access_token"]
        o_resp = httpx.post(
            f"{BACKEND}/api/v1/outlets",
            headers={"Authorization": f"Bearer {tok}"},
            json={"name": f"P47 UI Outlet {ts}", "code": f"P47U-{ts}", "city": "Delhi", "state": "DL", "region": "North"},
            timeout=15,
        )
        assert o_resp.status_code == 201, o_resp.text

    page_errors: list[str] = []
    console_errors: list[str] = []
    bad_http: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on(
            "console",
            lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
        )
        page.on(
            "response",
            lambda resp: bad_http.append(f"{resp.status} {resp.url}") if resp.status >= 400 else None,
        )

        # 1. Login
        page.goto(f"{FRONTEND}/login", wait_until="networkidle")
        page.fill('input[type="email"]', admin_email)
        page.fill('input[type="password"]', pw)
        page.click('button[type="submit"]')
        page.wait_for_url("**/app/dashboard", timeout=15000)

        # 2. Navigate via Sidebar to Integrations
        page.get_by_role("link", name="Integrations", exact=True).click()
        page.wait_for_url("**/app/integrations", timeout=15000)
        page.wait_for_selector("text=Integration Center", timeout=10000)
        assert page.locator("text=Security & Honesty Guarantee").is_visible()

        # 3. Check Provider Catalog tab
        page.get_by_role("button", name="Provider Catalog").click()
        page.wait_for_selector("text=generic_rest", timeout=10000)
        assert page.locator("text=pos_inventory_base").last.is_visible()
        assert page.locator("text=hr_workforce_base").last.is_visible()
        assert page.locator("text=smtp_email").last.is_visible()
        assert page.locator("text=generic_webhook").last.is_visible()

        # 4. Register a pos_inventory_base connector via UI
        page.get_by_role("button", name="Registered Connectors").click()
        page.get_by_role("button", name="Register Connector").click()
        conn_key = f"pos-ui-{ts}"
        page.fill('input[placeholder*="connector_key"]', conn_key)
        page.fill('input[placeholder="Display Name"]', f"POS UI Test {ts}")
        page.select_option("select", "pos_inventory_base")
        page.get_by_role("button", name="Register", exact=True).click()

        page.wait_for_selector(f"text={conn_key}", timeout=10000)
        assert page.locator("text=not_configured").first.is_visible()

        # 5. Test connection -> honest failure (vendor_not_connected)
        page.get_by_role("button", name="Test Connection").click()
        page.wait_for_selector("text=vendor_not_connected", timeout=10000)

        # 6. Attach credential reference (env var name only)
        page.fill('input[placeholder="ENV_VAR_NAME"]', f"UNSET_POS_KEY_{ts}")
        page.get_by_role("button", name="Attach / Rotate").click()
        page.wait_for_selector("text=env_missing", timeout=10000)
        assert page.locator(f"text=UNSET_POS_KEY_{ts}").first.is_visible()

        # 7. Disable connector via confirmation banner & check audit entry
        page.get_by_role("button", name="Disable", exact=True).click()
        page.get_by_role("button", name="Confirm", exact=True).click()
        page.wait_for_selector("text=connector.disabled", timeout=10000)

        # 8. Webhook & Event Log tab renders cleanly
        page.get_by_role("button", name="Webhook & Event Log").click()
        page.wait_for_selector("text=No connector webhook events received", timeout=10000)

        browser.close()

    assert not page_errors, f"Uncaught page errors: {page_errors}"
    assert not console_errors, f"Console errors: {console_errors}"
    assert not bad_http, f"Unexpected HTTP >=400 responses: {bad_http}"
    print("P47_INTEGRATION_UI_E2E=PASS (8/8 checks, 0 console/page/HTTP errors)")


if __name__ == "__main__":
    main()
