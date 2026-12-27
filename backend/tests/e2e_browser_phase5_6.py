"""
Module 5, Phase 5.6 — Outcome Intelligence Playwright E2E
----------------------------------------------------------
Verifies `/app/predictive` -> `Outcome Intelligence` tab against live
FastAPI + isolated PostgreSQL 18.4:
1. Empty state before starting any outcome measurement.
2. Start measurement computes baseline vs follow-up from real sales records.
3. Detail panel displays expected-vs-observed, completeness, and non-causal disclaimer.
4. Evaluate Sustained Impact records `insufficient_history` when only 1 window exists.
5. Effectiveness breakdown displays exact denominator note.
6. Cross-outlet RBAC verified via API (`403`/`404`).
7. Zero console errors, page errors, or unexpected HTTP >=400 responses.
"""
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import httpx
from playwright.sync_api import sync_playwright
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.core.security import hash_password
from app.models.inventory import Product
from app.models.predictive import PrescriptiveRecommendation
from app.models.sales import Sale
from app.models.user import Outlet, Role, User

FRONTEND = os.environ.get("E2E_FRONTEND_URL", "http://127.0.0.1:5181").rstrip("/")
BACKEND = os.environ.get("E2E_BACKEND_URL", "http://127.0.0.1:8018").rstrip("/")
DB_URL = os.environ["DATABASE_URL"]


def _seed(ts: int, om_email: str) -> dict:
    eng = create_engine(DB_URL, pool_pre_ping=True)
    Session = sessionmaker(bind=eng)
    db = Session()
    try:
        north = Outlet(name=f"E2E Out North {ts}", code=f"E56N-{ts}", city="Delhi", state="DL", region="North", address="1 Rd")
        south = Outlet(name=f"E2E Out South {ts}", code=f"E56S-{ts}", city="Chennai", state="TN", region="South", address="2 Rd")
        db.add_all([north, south])
        db.flush()

        prod = Product(sku=f"E56P-{ts}", name=f"E2E Latte {ts}", category="Coffee", unit_price=100, cost_price=40, reorder_level=15)
        db.add(prod)
        db.flush()

        today = datetime.now(timezone.utc).date()
        # Anchor recommendation reviewed_at at today - 8 days so default initial(7d) window
        # baseline=[today-15..today-9], followup=[today-8..today-2] are ALL completed!
        anchor = datetime(today.year, today.month, today.day, 8, 0, tzinfo=timezone.utc) - timedelta(days=8)
        for i in range(7):
            d_base = today - timedelta(days=15 - i)
            d_foll = today - timedelta(days=8 - i)
            db.add(Sale(
                outlet_id=north.id, product_id=prod.id, quantity=1, unit_price=100, total_amount=100,
                sale_date=datetime(d_base.year, d_base.month, d_base.day, 12, 0, tzinfo=timezone.utc),
            ))
            db.add(Sale(
                outlet_id=north.id, product_id=prod.id, quantity=2, unit_price=70, total_amount=140,
                sale_date=datetime(d_foll.year, d_foll.month, d_foll.day, 12, 0, tzinfo=timezone.utc),
            ))

        rec = PrescriptiveRecommendation(
            recommendation_uid=f"e56-rec-{ts}", dedup_key=f"e56-key-{ts}",
            category="sales", outlet_id=north.id, product_id=prod.id,
            title=f"E2E Promote Latte {ts}", description="Promote latte morning combo",
            recommended_action="Run morning combo review", status="completed",
            priority="high", priority_score=72, priority_explanation="test",
            confidence_level="medium", governance_status="healthy",
            expected_impact_json={"expected_value": 20.0, "expected_unit": "pct"},
            uncertainty_note="Advisory only", is_advisory_only=True,
            reviewed_at=anchor,
        )
        db.add(rec)
        db.flush()

        om_role = db.query(Role).filter(Role.name == "outlet_manager").first()
        db.add(User(
            full_name="E2E Out South OM", email=om_email,
            hashed_password=hash_password("OmP56Pass123!"),
            role_id=om_role.id, outlet_id=south.id, is_active=True,
        ))
        db.commit()
        return {"north_id": north.id, "rec_id": rec.id}
    finally:
        db.close()
        eng.dispose()


def main():
    ts = int(time.time())
    admin_email = f"p56_admin_{ts}@test.com"
    admin_pw = "AdminP56Pass123!"
    om_email = f"p56_om_{ts}@test.com"

    reg = httpx.post(
        f"{BACKEND}/api/v1/auth/register",
        json={"full_name": "P56 Admin", "email": admin_email, "password": admin_pw, "role": "admin"},
        timeout=15,
    )
    assert reg.status_code == 201, reg.text
    seeded = _seed(ts, om_email)
    om_tok = httpx.post(
        f"{BACKEND}/api/v1/auth/login-json",
        json={"email": om_email, "password": "OmP56Pass123!"},
        timeout=15,
    ).json()["access_token"]

    page_errors: list[str] = []
    console_errors: list[str] = []
    bad_http: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("response", lambda r: bad_http.append(f"{r.status} {r.url}") if r.status >= 400 else None)

        page.goto(f"{FRONTEND}/login", wait_until="networkidle")
        page.fill('input[type="email"]', admin_email)
        page.fill('input[type="password"]', admin_pw)
        page.click('button[type="submit"]')
        page.wait_for_url("**/app/dashboard", timeout=15000)

        page.get_by_role("link", name="Predictive Data", exact=True).click()
        page.wait_for_url("**/app/predictive", timeout=15000)

        page.get_by_role("button", name="Outcome Intelligence").click()
        page.wait_for_selector("text=No recommendation outcomes tracked yet", timeout=10000)
        page.wait_for_selector("text=NOT proven causal impact", timeout=10000)

        # Start measurement
        with page.expect_response(lambda r: r.url.endswith("/outcomes/start") and r.request.method == "POST") as resp:
            page.get_by_role("button", name="Start Measurement").click()
        assert resp.value.status == 201
        outcome_data = resp.value.json()["outcome"]
        outcome_id = outcome_data["id"]
        assert outcome_data["outcome_status"] == "positive_observed_outcome", outcome_data

        page.locator("span", has_text="positive_observed_outcome").first.wait_for(state="visible", timeout=10000)
        page.wait_for_selector("text=Expected vs Observed (compared)", timeout=10000)
        page.wait_for_selector("text=Denominator = measurable outcomes only", timeout=10000)

        # Evaluate sustained impact (1 window -> insufficient_history)
        with page.expect_response(lambda r: "/sustained-impact/evaluate" in r.url and r.request.method == "POST") as sresp:
            page.get_by_role("button", name="Evaluate Sustained Impact").click()
        assert sresp.value.status == 200
        assert sresp.value.json()["sustained_status"] == "insufficient_history"
        page.locator("span", has_text="insufficient_history").first.wait_for(state="visible", timeout=10000)

        browser.close()

    # Cross-outlet RBAC check
    om_hdr = {"Authorization": f"Bearer {om_tok}"}
    assert httpx.get(f"{BACKEND}/api/v1/predictive/outcomes/{outcome_id}", headers=om_hdr, timeout=15).status_code == 404
    assert httpx.get(
        f"{BACKEND}/api/v1/predictive/outcomes/effectiveness",
        headers=om_hdr, params={"outlet_id": seeded["north_id"]}, timeout=15,
    ).status_code == 403

    assert not page_errors, f"Page errors: {page_errors}"
    assert not console_errors, f"Console errors: {console_errors}"
    assert not bad_http, f"Unexpected HTTP >=400 responses: {bad_http}"
    print("PLAYWRIGHT_P56_E2E=PASS")


if __name__ == "__main__":
    main()