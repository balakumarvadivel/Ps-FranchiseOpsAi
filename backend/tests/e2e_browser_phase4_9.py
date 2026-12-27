"""
Phase 4.9 Operations Center Browser E2E Verification
----------------------------------------------------
Runs against a REAL live FastAPI backend connected to an isolated PostgreSQL 18.4
database (zero mocked production data paths). Verifies all 12 required flows:

1.  Authentication and page loading (/app/operations via Sidebar).
2.  Operational overview displays real API-backed data.
3.  Agent monitoring and health states.
4.  Execution history (succeeded + failed runs, error summary).
5.  Incident listing and severity (triggered by real failed runs + stalled investigation).
6.  Authorized administrator incident acknowledgement.
7.  Incident resolution and DecisionAuditLog persistence.
8.  Recovery and circuit-breaker information (reset OPEN breaker + safe recovery cycle).
9.  WebSocket connection and live frame delivery on incident transition.
10. Loading/empty/error/retry states (empty filtered telemetry + transient 500 -> Retry).
11. Unauthorized access (401) and RBAC behavior (outlet_manager lacks admin controls, 403).
12. Outlet isolation (South outlet manager cannot see or fetch North outlet incident, 404).
"""
import json
import os
import time
from datetime import datetime, timedelta, timezone

import httpx
from playwright.sync_api import sync_playwright
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.agents.runtime import ensure_agents_seeded
from app.core.security import hash_password
from app.models.agents import AgentExecution
from app.models.governance import DecisionAuditLog
from app.models.intelligence import AgentInvestigation
from app.models.operations import CircuitBreakerState, OperationalIncident
from app.models.user import Outlet, Role, User

FRONTEND = os.environ.get("E2E_FRONTEND_URL", "http://127.0.0.1:5177").rstrip("/")
BACKEND = os.environ.get("E2E_BACKEND_URL", "http://127.0.0.1:8014").rstrip("/")
DB_URL = os.environ["DATABASE_URL"]


def _seed_isolated_db(admin_email: str, om_email: str, ts: int) -> dict:
    eng = create_engine(DB_URL, pool_pre_ping=True)
    Session = sessionmaker(bind=eng)
    db = Session()
    try:
        ensure_agents_seeded(db)
        north = Outlet(name=f"P49 North {ts}", code=f"N49-{ts}", city="Delhi", state="DL", region="North", address="1 Ops Rd")
        south = Outlet(name=f"P49 South {ts}", code=f"S49-{ts}", city="Chennai", state="TN", region="South", address="2 Ops Rd")
        db.add_all([north, south])
        db.flush()

        om_role = db.query(Role).filter(Role.name == "outlet_manager").first()
        assert om_role is not None, "outlet_manager role missing"
        db.add(User(
            full_name="P49 South OM",
            email=om_email,
            hashed_password=hash_password("OmP49Pass123!"),
            role_id=om_role.id,
            outlet_id=south.id,
            is_active=True,
        ))

        now = datetime.now(timezone.utc)
        # Seed real AgentExecution rows:
        # - outlet_performance: 1 succeeded -> `healthy`
        # - inventory: 1 succeeded + 2 consecutive failures -> `degraded` (66.7% fail, triggers incident!)
        db.add(AgentExecution(
            agent_key="outlet_performance",
            trigger_type="manual",
            correlation_id=f"p49-ok-{ts}",
            outlet_id=north.id,
            status="succeeded",
            attempt=1,
            duration_ms=145.0,
            summary="Outlet check succeeded",
            started_at=now - timedelta(minutes=5),
            finished_at=now - timedelta(minutes=4),
        ))
        db.add(AgentExecution(
            agent_key="inventory",
            trigger_type="scheduled",
            correlation_id=f"p49-inv-ok-{ts}",
            outlet_id=north.id,
            status="succeeded",
            attempt=1,
            duration_ms=95.0,
            summary="Inventory baseline ok",
            started_at=now - timedelta(minutes=10),
            finished_at=now - timedelta(minutes=10),
        ))
        for idx in range(2):
            db.add(AgentExecution(
                agent_key="inventory",
                trigger_type="scheduled",
                correlation_id=f"p49-fail-{ts}-{idx}",
                outlet_id=north.id,
                status="failed",
                attempt=1,
                duration_ms=80.0,
                error_message=f"Simulated socket reset #{idx}",
                started_at=now - timedelta(minutes=3 - idx),
                finished_at=now - timedelta(minutes=3 - idx),
            ))

        # Seed a stalled investigation on NORTH outlet (must NOT be visible to South OM)
        db.add(AgentInvestigation(
            investigation_id=f"p49-stalled-{ts}",
            correlation_id=f"p49-stalled-corr-{ts}",
            outlet_id=north.id,
            initiator_agent="intelligence_orchestrator",
            objective=f"North stalled diagnostic {ts}",
            status="investigating",
            updated_at=now - timedelta(minutes=45),
        ))

        # Seed an OPEN circuit breaker so admin can inspect and reset it
        db.add(CircuitBreakerState(
            breaker_key=f"ext_pos_{ts}",
            dependency_name=f"POS Sync Gateway {ts}",
            state="open",
            failure_count=3,
            success_count=0,
            failure_threshold=3,
            recovery_timeout_seconds=300,
            opened_at=now - timedelta(seconds=10),
            last_failure_at=now - timedelta(seconds=10),
            last_error_category="timeout",
        ))
        db.commit()
        return {
            "north_id": north.id,
            "south_id": south.id,
            "breaker_key": f"ext_pos_{ts}",
            "breaker_name": f"POS Sync Gateway {ts}",
            "stalled_inv_id": f"p49-stalled-{ts}",
        }
    finally:
        db.close()
        eng.dispose()


def _verify_incident_audit(incident_id: int) -> set[str]:
    eng = create_engine(DB_URL, pool_pre_ping=True)
    Session = sessionmaker(bind=eng)
    db = Session()
    try:
        rows = db.query(DecisionAuditLog).filter(
            DecisionAuditLog.entity_type == "operational_incident",
            DecisionAuditLog.entity_id == incident_id,
        ).all()
        return {r.event_name for r in rows}
    finally:
        db.close()
        eng.dispose()


def main():
    ts = int(time.time())
    admin_email = f"p49_e2e_admin_{ts}@test.com"
    admin_pw = "AdminP49Pass123!"
    om_email = f"p49_e2e_south_om_{ts}@test.com"
    om_pw = "OmP49Pass123!"

    reg = httpx.post(
        f"{BACKEND}/api/v1/auth/register",
        json={"full_name": "P49 E2E Admin", "email": admin_email, "password": admin_pw, "role": "admin"},
        timeout=15,
    )
    assert reg.status_code == 201, reg.text
    admin_token = reg.json()["access_token"]
    admin_hdr = {"Authorization": f"Bearer {admin_token}"}

    # 11a. Unauthenticated request MUST return 401
    unauth = httpx.get(f"{BACKEND}/api/v1/operations/overview", timeout=15)
    assert unauth.status_code == 401, f"Expected 401 unauthenticated, got {unauth.status_code}"

    seeded = _seed_isolated_db(admin_email, om_email, ts)

    om_login = httpx.post(
        f"{BACKEND}/api/v1/auth/login-json",
        json={"email": om_email, "password": om_pw},
        timeout=15,
    )
    assert om_login.status_code == 200, om_login.text
    om_hdr = {"Authorization": f"Bearer {om_login.json()['access_token']}"}

    page_errors: list[str] = []
    console_errors: list[str] = []
    bad_http: list[str] = []
    ws_urls: list[str] = []
    ws_frames: list[str] = []
    ignore_synthetic_500 = {"active": False}

    def _on_response(r):
        if r.status >= 400:
            if ignore_synthetic_500["active"] and r.status == 500 and "/api/v1/operations/overview" in r.url:
                return
            bad_http.append(f"{r.status} {r.url}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        # ---- Admin Browser Context ----
        ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" and "status of 500" not in m.text else None)
        page.on("response", _on_response)

        def _attach_ws(ws):
            ws_urls.append(ws.url)
            ws.on("framereceived", lambda payload: ws_frames.append(payload if isinstance(payload, str) else ""))

        page.on("websocket", _attach_ws)

        # 1. Login and navigate to /app/operations
        page.goto(f"{FRONTEND}/login", wait_until="networkidle")
        page.fill('input[type="email"]', admin_email)
        page.fill('input[type="password"]', admin_pw)
        page.click('button[type="submit"]')
        page.wait_for_url("**/app/dashboard", timeout=15000)

        page.get_by_role("link", name="Operations Center", exact=True).click()
        page.wait_for_url("**/app/operations", timeout=15000)
        page.wait_for_selector("text=Operational Intelligence Center", timeout=15000)

        # 2. Operational overview real API-backed data
        page.wait_for_selector("text=Platform:", timeout=10000)
        page.wait_for_selector("text=Open Circuit Breakers", timeout=10000)
        page.wait_for_selector("text=Active Incidents", timeout=10000)
        page.wait_for_selector("text=Broker: memory", timeout=10000)

        # 10b. Error & Retry state (temporary synthetic 500 on overview, then unroute + Retry)
        def _fail_once(route):
            route.fulfill(status=500, content_type="application/json", body=json.dumps({"detail": "Transient test fault"}))

        ignore_synthetic_500["active"] = True
        page.route("**/api/v1/operations/overview*", _fail_once)
        page.get_by_role("button", name="Refresh operations center").click()
        page.wait_for_selector("text=Couldn't load operational overview.", timeout=10000)
        page.unroute("**/api/v1/operations/overview*", _fail_once)
        ignore_synthetic_500["active"] = False
        with page.expect_response(lambda r: "/api/v1/operations/overview" in r.url and r.status == 200):
            page.get_by_role("button", name="Retry").click()
        page.wait_for_selector("text=Healthy / Total Agents", timeout=10000)

        # 3. Agent monitoring & real health states (healthy / degraded / unknown)
        with page.expect_response(lambda r: "/api/v1/operations/agents" in r.url and r.status == 200):
            page.get_by_role("button", name="Agent Monitoring").click()
        page.wait_for_selector("text=Outlet Performance Agent", timeout=10000)
        page.wait_for_selector("text=Inventory Agent", timeout=10000)
        page.wait_for_selector("text=healthy", timeout=10000)
        page.wait_for_selector("text=degraded", timeout=10000)
        page.wait_for_selector("text=unknown", timeout=10000)

        # 4. Execution history tab
        with page.expect_response(lambda r: "/api/v1/operations/executions" in r.url and r.status == 200):
            page.get_by_role("button", name="Execution History").click()
        page.wait_for_selector("text=Outlet check succeeded", timeout=10000)
        page.wait_for_selector("text=Simulated socket reset #1", timeout=10000)

        # 5. Incident listing & severity (evaluate real technical signals)
        page.get_by_role("button", name="Incident Center").click()
        with page.expect_response(lambda r: "/api/v1/operations/incidents/evaluate" in r.url and r.request.method == "POST") as ev_info:
            page.get_by_role("button", name="Evaluate Technical Incidents").click()
        assert ev_info.value.status == 200, f"Evaluate failed: {ev_info.value.status}"
        page.wait_for_selector("text=Stalled investigation", timeout=10000)
        page.wait_for_selector("text=critical", timeout=10000)
        page.wait_for_selector("text=high", timeout=10000)

        # Find the North-scoped stalled investigation incident ID via admin API
        inc_list = httpx.get(f"{BACKEND}/api/v1/operations/incidents", headers=admin_hdr, timeout=15).json()["items"]
        north_inc = next(i for i in inc_list if i["outlet_id"] == seeded["north_id"])
        north_inc_id = north_inc["id"]

        # 6. Admin acknowledges the North stalled incident in UI
        north_card = page.locator("div.rounded-xl").filter(has_text=f"Stalled investigation {seeded['stalled_inv_id'][:8]}").first
        with page.expect_response(lambda r: f"/api/v1/operations/incidents/{north_inc_id}/acknowledge" in r.url and r.request.method == "POST") as ack_info:
            north_card.get_by_role("button", name="Acknowledge").click()
        assert ack_info.value.status == 200, f"Ack failed: {ack_info.value.status}"
        north_card.wait_for(state="visible", timeout=10000)
        page.wait_for_selector("text=acknowledged", timeout=10000)

        # 7. Admin resolves the incident in UI & verify DecisionAuditLog
        with page.expect_response(lambda r: f"/api/v1/operations/incidents/{north_inc_id}/resolve" in r.url and r.request.method == "POST") as res_info:
            north_card.get_by_role("button", name="Resolve").click()
        assert res_info.value.status == 200, f"Resolve failed: {res_info.value.status}"
        page.wait_for_selector("text=resolved", timeout=10000)

        audit_events = _verify_incident_audit(north_inc_id)
        assert {"incident.created", "incident.acknowledged", "incident.resolved"}.issubset(audit_events), (
            f"Missing audit events: {audit_events}"
        )

        # 8. Recovery & Circuit Breakers (reset open breaker + run safe recovery cycle)
        with page.expect_response(lambda r: "/api/v1/operations/recovery" in r.url and r.status == 200):
            page.get_by_role("button", name="Recovery & Breakers").click()
        page.wait_for_selector(f"text={seeded['breaker_name']}", timeout=10000)
        breaker_card = page.locator("div.rounded-xl").filter(has_text=seeded["breaker_name"]).first
        with page.expect_response(lambda r: f"/api/v1/operations/recovery/breakers/{seeded['breaker_key']}/reset" in r.url and r.request.method == "POST") as br_info:
            breaker_card.get_by_role("button", name="Reset").click()
        assert br_info.value.status == 200, f"Breaker reset failed: {br_info.value.status}"
        page.wait_for_selector("text=State: closed", timeout=10000)

        with page.expect_response(lambda r: "/api/v1/operations/recovery/run" in r.url and r.request.method == "POST") as rec_info:
            page.get_by_role("button", name="Run Safe Recovery Cycle").click()
        assert rec_info.value.status == 200, f"Recovery cycle failed: {rec_info.value.status}"
        assert rec_info.value.json()["investigations_recovered"] >= 1
        assert rec_info.value.json()["non_idempotent_actions_replayed"] == 0

        # 10a. Empty state on Telemetry Events filter
        page.get_by_role("button", name="Telemetry Events").click()
        page.fill('input[placeholder="Filter by correlation_id..."]', "nonexistent-corr-49")
        page.wait_for_selector("text=No telemetry events recorded yet", timeout=10000)

        # ---- 9. Confirm WebSocket connected & received incident event frame ----
        assert ws_urls, "Expected live WebSocket connection to backend."
        ws_has_inc_event = any(
            ("operations.incident_acknowledged" in f or "operations.incident_resolved" in f)
            for f in ws_frames
        )

        # ---- 11b & 12. South Outlet Manager RBAC & Outlet Isolation ----
        om_ctx = browser.new_context(viewport={"width": 1440, "height": 900})
        om_page = om_ctx.new_page()
        om_page.on("pageerror", lambda err: page_errors.append(f"OM:{err}"))
        om_page.on("response", lambda r: bad_http.append(f"OM:{r.status} {r.url}") if r.status >= 400 else None)

        om_page.goto(f"{FRONTEND}/login", wait_until="networkidle")
        om_page.fill('input[type="email"]', om_email)
        om_page.fill('input[type="password"]', om_pw)
        om_page.click('button[type="submit"]')
        om_page.wait_for_url("**/app/dashboard", timeout=15000)

        om_page.get_by_role("link", name="Operations Center", exact=True).click()
        om_page.wait_for_url("**/app/operations", timeout=15000)
        om_page.wait_for_selector("text=Operational Intelligence Center", timeout=15000)

        om_page.get_by_role("button", name="Incident Center").click()
        om_page.wait_for_timeout(800)
        assert om_page.get_by_role("button", name="Evaluate Technical Incidents").count() == 0
        assert om_page.get_by_role("button", name="Acknowledge").count() == 0
        assert om_page.get_by_role("button", name="Resolve").count() == 0
        assert om_page.locator(f"text=Stalled investigation {seeded['stalled_inv_id'][:8]}").count() == 0

        om_page.get_by_role("button", name="Recovery & Breakers").click()
        om_page.wait_for_timeout(500)
        assert om_page.get_by_role("button", name="Run Safe Recovery Cycle").count() == 0

        browser.close()

    # API-level RBAC & isolation verification for South OM
    assert httpx.post(f"{BACKEND}/api/v1/operations/incidents/evaluate", headers=om_hdr, timeout=15).status_code == 403
    assert httpx.post(f"{BACKEND}/api/v1/operations/recovery/run", headers=om_hdr, timeout=15).status_code == 403
    assert httpx.post(f"{BACKEND}/api/v1/operations/incidents/{north_inc_id}/resolve", headers=om_hdr, timeout=15).status_code == 403
    assert httpx.get(f"{BACKEND}/api/v1/operations/incidents/{north_inc_id}", headers=om_hdr, timeout=15).status_code == 404

    assert not page_errors, f"Page errors: {page_errors}"
    assert not console_errors, f"Console errors: {console_errors}"
    assert not bad_http, f"Unexpected HTTP >=400 responses: {bad_http}"
    assert ws_has_inc_event, f"Expected operations.incident_* WS frame; received {len(ws_frames)} frames"

    print("PLAYWRIGHT_P49_E2E=PASS")
    print(f"WS_CONNECTIONS={len(ws_urls)} WS_FRAMES={len(ws_frames)} WS_INCIDENT_EVENT={ws_has_inc_event}")
    print(f"AUDIT_EVENTS={sorted(audit_events)}")


if __name__ == "__main__":
    main()
