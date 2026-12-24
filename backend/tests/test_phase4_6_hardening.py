"""
Phase 4.6 Production Readiness & Reliability Hardening Tests
--------------------------------------------------------------
Verifies:
- `/health` & `/ready` probes (real DB check, scheduler telemetry, realtime status)
- HTTP security headers & X-Request-ID propagation/generation
- Sensitive parameter redaction helper
- Scheduler lock coordination (prevents concurrent duplicate job execution —
  uses real PostgreSQL `pg_try_advisory_lock` when run on PostgreSQL!)
- Static source scan confirming zero `eval`/`exec`/`os.system`/`shell=True`
  inside `backend/app/`.
"""
import ast
import os
import threading
import time
from pathlib import Path

from app.middleware.logging import redact_sensitive
from app.services import scheduler as sched
import tests.conftest as cf


def test_health_and_ready_endpoints(client):
    h = client.get("/health")
    assert h.status_code == 200
    assert h.json() == {"status": "healthy"}

    r = client.get("/ready", headers={"X-Request-ID": "p46-probe-123"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ready"
    assert body["database"]["connected"] is True
    assert "scheduler" in body and body["scheduler"]["timezone"] == "UTC"
    assert "realtime" in body
    assert r.headers.get("x-request-id") == "p46-probe-123"


def test_security_headers_and_redaction(client):
    r = client.get("/health")
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert r.headers.get("x-frame-options") == "DENY"
    assert r.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
    assert "geolocation=()" in (r.headers.get("permissions-policy") or "")
    assert r.headers.get("x-request-id")

    redacted = redact_sensitive("/api/v1/ws/live?token=supersecret&password=pw123&ok=1")
    assert "supersecret" not in redacted
    assert "pw123" not in redacted
    assert "token=[REDACTED]" in redacted
    assert "password=[REDACTED]" in redacted
    assert "ok=1" in redacted


def test_scheduler_concurrent_lock_prevents_duplicate_execution():
    is_pg = cf.engine.dialect.name == "postgresql"
    started = threading.Event()
    release = threading.Event()
    outcomes: list[str] = []
    lock = threading.Lock()

    def _job_fn(_db):
        started.set()
        release.wait(timeout=5)

    def _worker():
        res = sched.run_job_with_lock("approval_sla_scan", cf.TestingSessionLocal, _job_fn)
        with lock:
            outcomes.append(res)

    if is_pg:
        # Prove REAL PostgreSQL advisory lock across two separate DB sessions
        # even when bypassing the in-process threading lock.
        from sqlalchemy import text
        s1 = cf.TestingSessionLocal()
        s2 = cf.TestingSessionLocal()
        try:
            lock_id = sched.JOB_LOCK_IDS["approval_sla_scan"]
            got1 = bool(s1.execute(text("SELECT pg_try_advisory_lock(:id)"), {"id": lock_id}).scalar())
            got2 = bool(s2.execute(text("SELECT pg_try_advisory_lock(:id)"), {"id": lock_id}).scalar())
            assert got1 is True and got2 is False, f"PG advisory lock failed: got1={got1}, got2={got2}"
            s1.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": lock_id})
            s1.commit()
            got2_after = bool(s2.execute(text("SELECT pg_try_advisory_lock(:id)"), {"id": lock_id}).scalar())
            assert got2_after is True
            s2.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": lock_id})
            s2.commit()
        finally:
            s1.close()
            s2.close()

    t1 = threading.Thread(target=_worker)
    t1.start()
    assert started.wait(timeout=3)
    t2 = threading.Thread(target=_worker)
    t2.start()
    t2.join(timeout=3)
    release.set()
    t1.join(timeout=5)

    assert sorted(outcomes) == ["executed", "skipped_locked"], f"Unexpected outcomes: {outcomes}"


def test_scheduler_failure_telemetry_recorded():
    def _boom(_db):
        raise RuntimeError("simulated scheduler failure")

    res = sched.run_job_with_lock("alert_scan", cf.TestingSessionLocal, _boom)
    assert res == "failed"
    status = sched.get_scheduler_status()
    assert status["jobs"]["alert_scan"]["failures"] >= 1
    assert "simulated scheduler failure" in (status["jobs"]["alert_scan"]["last_error"] or "")


def test_static_security_no_unsafe_exec_calls():
    app_dir = Path(__file__).resolve().parent.parent / "app"
    forbidden = {"eval", "exec"}
    violations: list[str] = []

    for py_file in app_dir.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id in forbidden:
                    violations.append(f"{py_file.name}:{node.lineno} calls {node.func.id}()")
                if isinstance(node.func, ast.Attribute) and node.func.attr == "system":
                    if isinstance(node.func.value, ast.Name) and node.func.value.id == "os":
                        violations.append(f"{py_file.name}:{node.lineno} calls os.system()")
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        violations.append(f"{py_file.name}:{node.lineno} uses shell=True")

    assert not violations, "Unsafe execution calls found:\n" + "\n".join(violations)
