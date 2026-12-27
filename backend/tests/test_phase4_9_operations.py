"""
Phase 4.9 Comprehensive Test Suite (4.9.1 -> 4.9.7)
----------------------------------------------------
Covers:
- Telemetry persistence, parent-child correlation, nullable token/cost vs 0
- Secret, JWT, DSN, and PII redaction in telemetry & incidents
- Agent health monitoring (`unknown` when no runs, `degraded`, `unavailable`, `healthy`) & percentiles
- Retry policy eligibility, bounded exponential backoff with jitter
- Circuit breaker state transitions (`closed` -> `open` -> `half_open` -> `closed`)
- Idempotent recovery attempts, non-idempotent blocking, dead-letter tracking
- Safe interrupted investigation recovery
- Technical incident deduplication, lifecycle FSM, audit trail
- Operations API RBAC, outlet isolation, safe `/health` (no secrets/DSNs)
"""
import random
from datetime import datetime, timedelta, timezone

import pytest

from app.agents.runtime import ensure_agents_seeded
from app.core.security import hash_password
from app.models.agents import AgentExecution
from app.models.governance import DecisionAuditLog
from app.models.intelligence import AgentInvestigation
from app.models.operations import (
    CircuitBreakerState,
    OperationalIncident,
    OperationalTelemetryEvent,
    RecoveryAttempt,
)
from app.models.user import Outlet, Role, User
from app.services.operations.incidents import (
    IncidentTransitionError,
    create_or_deduplicate_incident,
    evaluate_platform_incidents,
    transition_incident,
)
from app.services.operations.monitoring import (
    compute_agent_health_state,
    get_agent_monitoring_report,
)
from app.services.operations.resilience import (
    check_breaker_allow,
    compute_backoff_ms,
    is_retry_eligible,
    record_breaker_failure,
    record_breaker_success,
    record_recovery_attempt,
    run_safe_recovery_cycle,
)
from app.services.operations.telemetry import classify_failure, record_telemetry_event
from tests.conftest import TestingSessionLocal


def _make_outlet_manager(client, email, outlet_id):
    db = TestingSessionLocal()
    try:
        r_obj = db.query(Role).filter(Role.name == "outlet_manager").first()
        db.add(User(
            full_name="Ops Scoped OM", email=email,
            hashed_password=hash_password("OmPass123!"),
            role_id=r_obj.id, outlet_id=outlet_id, is_active=True,
        ))
        db.commit()
    finally:
        db.close()
    resp = client.post("/api/v1/auth/login-json", json={"email": email, "password": "OmPass123!"})
    return resp.json()["access_token"]


def test_telemetry_persistence_correlation_nullable_metrics_and_redaction():
    db = TestingSessionLocal()
    try:
        parent = record_telemetry_event(
            db,
            source_component="api",
            event_type="investigation.requested",
            correlation_id="corr-49-test",
            category="request",
            status="started",
            error_summary="Failed connecting postgresql://user:secret@host/db with eyJhbGciOiJIUzI1NiJ9.abcdefghijkl.mnopqrstuvwx",
            metadata={"api_key": "should-strip", "dsn": "postgres://admin:pw@db:5432/prod"},
        )
        child = record_telemetry_event(
            db,
            source_component="agent_runtime",
            event_type="agent.executed",
            correlation_id="corr-49-test",
            parent_event_uid=parent.event_uid,
            agent_key="outlet_performance",
            duration_ms=0.0,  # explicitly measured zero
            # prompt_tokens / completion_tokens / cost intentionally omitted -> NULL (disabled/unavailable)
        )
        db.commit()

        assert parent.error_summary is not None
        assert "secret" not in parent.error_summary
        assert "eyJ" not in parent.error_summary
        assert "[REDACTED_CREDENTIAL]" in parent.error_summary
        assert "api_key" not in parent.metadata_json
        assert "pw@" not in str(parent.metadata_json.get("dsn", ""))

        assert child.parent_event_uid == parent.event_uid
        assert float(child.duration_ms) == 0.0
        assert child.prompt_tokens is None  # distinguished from 0!
        assert child.completion_tokens is None
        assert child.estimated_cost_usd is None
    finally:
        db.close()


def test_agent_health_states_and_percentiles():
    # Missing telemetry MUST be `unknown`, never false `healthy`
    assert compute_agent_health_state(is_enabled=True, total_runs=0, failed_runs=0) == "unknown"
    assert compute_agent_health_state(is_enabled=False, total_runs=10, failed_runs=0) == "unavailable"
    assert compute_agent_health_state(is_enabled=True, total_runs=4, failed_runs=0) == "healthy"
    assert compute_agent_health_state(is_enabled=True, total_runs=4, failed_runs=1) == "degraded"
    assert compute_agent_health_state(is_enabled=True, total_runs=5, failed_runs=4) == "unavailable"
    assert compute_agent_health_state(is_enabled=True, total_runs=10, failed_runs=2, consecutive_failures=2) == "degraded"

    db = TestingSessionLocal()
    try:
        ensure_agents_seeded(db)
        now = datetime.now(timezone.utc)
        for ms in (100, 200, 300, 400, 1000):
            db.add(AgentExecution(
                agent_key="outlet_performance", trigger_type="manual",
                correlation_id=f"c-{ms}", status="succeeded", attempt=1,
                duration_ms=ms, started_at=now,
            ))
        db.commit()

        report = {r["agent_key"]: r for r in get_agent_monitoring_report(db, window_hours=24)}
        op = report["outlet_performance"]
        assert op["health_state"] == "healthy"
        assert op["executions_total"] == 5
        assert op["p50_duration_ms"] == 300.0
        assert op["p95_duration_ms"] == 880.0
        assert report["inventory"]["health_state"] == "unknown"
        assert report["inventory"]["telemetry_available"] is False
    finally:
        db.close()


def test_retry_policy_backoff_circuit_breaker_and_idempotency():
    # Failure classification & eligibility
    assert classify_failure(TimeoutError("request timed out")) == "timeout"
    assert classify_failure(ValueError("invalid payload")) == "validation"
    assert classify_failure("HTTP 403 forbidden") == "authorization"
    assert is_retry_eligible(failure_category="transient", attempt_number=1, max_attempts=3, is_idempotent=True)[0] is True
    assert is_retry_eligible(failure_category="transient", attempt_number=1, max_attempts=3, is_idempotent=False)[0] is False
    assert is_retry_eligible(failure_category="validation", attempt_number=1, max_attempts=3, is_idempotent=True)[0] is False
    assert is_retry_eligible(failure_category="transient", attempt_number=3, max_attempts=3, is_idempotent=True)[0] is False

    # Exponential backoff with jitter stays bounded
    rng = random.Random(42)
    b1 = compute_backoff_ms(1, base_ms=200, cap_ms=5000, rng=rng)
    b2 = compute_backoff_ms(3, base_ms=200, cap_ms=5000, rng=rng)
    b_cap = compute_backoff_ms(20, base_ms=200, cap_ms=5000, rng=rng)
    assert 150 <= b1 <= 250
    assert 600 <= b2 <= 1000
    assert b_cap <= 5000

    db = TestingSessionLocal()
    try:
        # Circuit breaker: closed -> open -> half_open -> closed
        allowed, cb = check_breaker_allow(db, "ext_llm_test")
        assert allowed is True and cb.state == "closed"
        record_breaker_failure(db, "ext_llm_test", error="connection refused")
        record_breaker_failure(db, "ext_llm_test", error="timeout")
        cb = record_breaker_failure(db, "ext_llm_test", error="timeout")
        assert cb.state == "open"
        allowed2, _ = check_breaker_allow(db, "ext_llm_test")
        assert allowed2 is False

        # Backdate opened_at past recovery timeout -> half_open
        cb.opened_at = datetime.now(timezone.utc) - timedelta(seconds=120)
        db.flush()
        allowed3, cb_half = check_breaker_allow(db, "ext_llm_test")
        assert allowed3 is True and cb_half.state == "half_open"
        cb_closed = record_breaker_success(db, "ext_llm_test")
        assert cb_closed.state == "closed" and cb_closed.failure_count == 0

        # Idempotent recovery attempt & non-idempotent skip & dead-letter
        r1, created1 = record_recovery_attempt(
            db, operation_type="inv_sync", entity_type="connector", entity_id=1,
            idempotency_key="rec-idem-1", is_idempotent=True, failure_category="transient",
            attempt_number=1, max_attempts=3,
        )
        r2, created2 = record_recovery_attempt(
            db, operation_type="inv_sync", entity_type="connector", entity_id=1,
            idempotency_key="rec-idem-1", is_idempotent=True, failure_category="transient",
        )
        assert created1 is True and created2 is False and r1.id == r2.id
        assert r1.status == "retry_scheduled" and r1.backoff_ms > 0

        r_non, _ = record_recovery_attempt(
            db, operation_type="po_submit", entity_type="action", entity_id=9,
            is_idempotent=False, failure_category="transient",
        )
        assert r_non.status == "skipped_non_idempotent"

        r_dead, _ = record_recovery_attempt(
            db, operation_type="inv_sync", entity_type="connector", entity_id=2,
            is_idempotent=True, failure_category="transient", attempt_number=3, max_attempts=3,
        )
        assert r_dead.status == "dead_lettered"
        db.commit()
    finally:
        db.close()


def test_safe_recovery_incidents_rbac_and_outlet_isolation(client, admin_token):
    db = TestingSessionLocal()
    try:
        ensure_agents_seeded(db)
        o1 = Outlet(name="Ops North", code="ON-01", city="Delhi", state="DL", region="North", address="1 Rd")
        o2 = Outlet(name="Ops South", code="OS-02", city="Chennai", state="TN", region="South", address="2 Rd")
        db.add_all([o1, o2])
        db.flush()
        o1_id, o2_id = o1.id, o2.id

        # Repeated agent failures -> technical incident (deduplicated)
        now = datetime.now(timezone.utc)
        for i in range(2):
            db.add(AgentExecution(
                agent_key="inventory", trigger_type="scheduled",
                correlation_id=f"fail-{i}", status="failed", attempt=1,
                error_message="connection reset", started_at=now, duration_ms=50,
            ))
        # Stalled investigation on o1
        db.add(AgentInvestigation(
            investigation_id="stalled-inv-49",
            correlation_id="corr-stalled",
            outlet_id=o1_id,
            initiator_agent="intelligence_orchestrator",
            objective="Stalled test",
            status="investigating",
            updated_at=now - timedelta(minutes=30),
        ))
        db.commit()

        # First evaluate creates incidents; second deduplicates (no storm!)
        first = evaluate_platform_incidents(db, window_hours=24)
        assert any(x["created"] and x["category"] == "repeated_agent_failure" for x in first)
        assert any(x["created"] and x["category"] == "stalled_investigation" for x in first)
        second = evaluate_platform_incidents(db, window_hours=24)
        assert all(not x["created"] for x in second)

        inc_o1 = db.query(OperationalIncident).filter(OperationalIncident.outlet_id == o1_id).first()
        assert inc_o1 is not None and inc_o1.occurrence_count >= 2
        inc_o1_id = inc_o1.id

        # Safe recovery marks stalled investigation failed without replaying actions
        rec_res = run_safe_recovery_cycle(db)
        assert rec_res["investigations_recovered"] >= 1
        assert rec_res["non_idempotent_actions_replayed"] == 0
    finally:
        db.close()

    admin_hdr = {"Authorization": f"Bearer {admin_token}"}
    south_tok = _make_outlet_manager(client, "ops_south@test.com", o2_id)
    south_hdr = {"Authorization": f"Bearer {south_tok}"}

    # Safe /health must NOT expose secrets/DSNs
    health = client.get("/api/v1/operations/health")
    assert health.status_code == 200
    h_text = health.text.lower()
    assert "password" not in h_text and "postgres://" not in h_text and "secret_key" not in h_text
    assert health.json()["llm_provider_mode"] == "disabled"
    assert health.json()["autonomy_mode"] == "advisory"

    # Admin overview, agents, incidents, recovery, events
    assert client.get("/api/v1/operations/overview", headers=admin_hdr).status_code == 200
    assert client.get("/api/v1/operations/agents", headers=admin_hdr).status_code == 200
    assert client.get("/api/v1/operations/executions", headers=admin_hdr).status_code == 200
    assert client.get("/api/v1/operations/recovery", headers=admin_hdr).status_code == 200
    assert client.get("/api/v1/operations/events", headers=admin_hdr).status_code == 200

    # Admin ack -> resolve lifecycle + audit trail
    ack = client.post(f"/api/v1/operations/incidents/{inc_o1_id}/acknowledge", headers=admin_hdr, json={"notes": "Investigating"})
    assert ack.status_code == 200 and ack.json()["status"] == "acknowledged"
    # Invalid repeat ack -> 409
    assert client.post(f"/api/v1/operations/incidents/{inc_o1_id}/acknowledge", headers=admin_hdr).status_code == 409
    res = client.post(f"/api/v1/operations/incidents/{inc_o1_id}/resolve", headers=admin_hdr, json={"notes": "Recovered"})
    assert res.status_code == 200 and res.json()["status"] == "resolved"

    # RBAC & Outlet isolation: South OM blocked from admin actions AND cannot see North incident
    assert client.get(f"/api/v1/operations/incidents/{inc_o1_id}", headers=south_hdr).status_code == 404
    assert client.post("/api/v1/operations/incidents/evaluate", headers=south_hdr).status_code == 403
    assert client.post("/api/v1/operations/recovery/run", headers=south_hdr).status_code == 403
    assert client.post(f"/api/v1/operations/incidents/{inc_o1_id}/resolve", headers=south_hdr).status_code == 403
    assert client.post("/api/v1/operations/recovery/breakers/ext/reset", headers=south_hdr).status_code == 403

    # Verify audit trail persisted
    db = TestingSessionLocal()
    try:
        ev_names = {a.event_name for a in db.query(DecisionAuditLog).filter(
            DecisionAuditLog.entity_type == "operational_incident",
            DecisionAuditLog.entity_id == inc_o1_id,
        ).all()}
        assert {"incident.created", "incident.acknowledged", "incident.resolved"}.issubset(ev_names)
    finally:
        db.close()
