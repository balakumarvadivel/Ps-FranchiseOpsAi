"""
Background Jobs (Phase 4.6 Hardened)
-------------------------------------
Runs multi-agent monitoring, approval SLA enforcement, and alert scanning
with:
- Explicit UTC timezone scheduling (`coalesce=True`, `max_instances=1`,
  `misfire_grace_time=300`)
- Cross-process PostgreSQL advisory-lock leader coordination (prevents two
  workers from executing the same job simultaneously)
- In-process threading.Lock fallback for SQLite/single-process dev
- Per-job execution & failure telemetry exposed via `get_scheduler_status()`
- Optional `SCHEDULER_ENABLED=false` for dedicated scheduler topologies
"""
import logging
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import text

from app.agents.runtime import ensure_agents_seeded, run_agent
from app.config import settings
from app.database import SessionLocal
from app.services.action_engine import recover_interrupted_actions
from app.services.alert_generator import scan_and_generate_alerts
from app.services.approval_engine import ensure_default_policies, process_approval_slas
from app.services.connector_engine import recover_interrupted_syncs
from app.services.workflow_engine import recover_interrupted_workflows

logger = logging.getLogger("franchiseops.scheduler")

# Stable 64-bit PostgreSQL advisory lock keys per job (never collide with app IDs)
JOB_LOCK_IDS: dict[str, int] = {
    "multi_agent_cycle": 460000101,
    "approval_sla_scan": 460000102,
    "alert_scan": 460000103,
}

_local_locks: dict[str, threading.Lock] = {k: threading.Lock() for k in JOB_LOCK_IDS}
_state_lock = threading.Lock()
_job_telemetry: dict[str, dict[str, Any]] = {
    k: {
        "last_started_at": None,
        "last_completed_at": None,
        "last_status": "never_run",
        "last_error": None,
        "runs": 0,
        "skipped_locked": 0,
        "failures": 0,
    }
    for k in JOB_LOCK_IDS
}

scheduler = BackgroundScheduler(timezone="UTC")


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _record_state(job_name: str, **updates: Any) -> None:
    with _state_lock:
        entry = _job_telemetry.setdefault(job_name, {
            "last_started_at": None,
            "last_completed_at": None,
            "last_status": "never_run",
            "last_error": None,
            "runs": 0,
            "skipped_locked": 0,
            "failures": 0,
        })
        entry.update(updates)


def run_job_with_lock(job_name: str, db_factory: Callable[[], Any], fn: Callable[[Any], Any]) -> str:
    """
    Executes `fn(db)` under a distributed PostgreSQL session advisory lock
    (or local `threading.Lock` on SQLite). Returns one of:
      'executed' | 'skipped_locked' | 'failed'
    """
    lock_id = JOB_LOCK_IDS[job_name]
    local_lock = _local_locks[job_name]
    if not local_lock.acquire(blocking=False):
        with _state_lock:
            _job_telemetry[job_name]["skipped_locked"] += 1
        return "skipped_locked"

    db = db_factory()
    pg_locked = False
    is_pg = False
    try:
        is_pg = db.get_bind().dialect.name == "postgresql"
        if is_pg:
            pg_locked = bool(db.execute(text("SELECT pg_try_advisory_lock(:id)"), {"id": lock_id}).scalar())
            if not pg_locked:
                with _state_lock:
                    _job_telemetry[job_name]["skipped_locked"] += 1
                logger.info("[scheduled] Skipping '%s' — another worker holds advisory lock %d.", job_name, lock_id)
                return "skipped_locked"

        _record_state(job_name, last_started_at=_utc_iso(), last_status="running")
        fn(db)
        with _state_lock:
            _job_telemetry[job_name]["runs"] += 1
            _job_telemetry[job_name]["last_completed_at"] = _utc_iso()
            _job_telemetry[job_name]["last_status"] = "succeeded"
            _job_telemetry[job_name]["last_error"] = None
        return "executed"
    except Exception as exc:
        logger.exception("[scheduled] Job '%s' failed", job_name)
        with _state_lock:
            _job_telemetry[job_name]["failures"] += 1
            _job_telemetry[job_name]["last_completed_at"] = _utc_iso()
            _job_telemetry[job_name]["last_status"] = "failed"
            _job_telemetry[job_name]["last_error"] = str(exc)[:300]
        return "failed"
    finally:
        try:
            if is_pg and pg_locked:
                db.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": lock_id})
                db.commit()
        except Exception:
            logger.warning("[scheduled] Failed to explicitly release advisory lock %d (session close releases it).", lock_id)
        finally:
            db.close()
            local_lock.release()


def _run_multi_agent_cycle():
    def _work(db):
        ensure_agents_seeded(db)
        corr_id = uuid.uuid4().hex
        for key in (
            "outlet_performance", "inventory", "workforce", "marketing", "audit",
            "intelligence_orchestrator", "notification_action",
        ):
            run_agent(db, key, trigger_type="scheduled", correlation_id=corr_id)
        logger.info("[scheduled] Multi-agent cycle complete (correlation_id=%s).", corr_id)

    run_job_with_lock("multi_agent_cycle", SessionLocal, _work)


def _run_alert_scan_job():
    def _work(db):
        created = scan_and_generate_alerts(db)
        logger.info("[scheduled] Alert scan complete — %d new alert(s).", created)

    run_job_with_lock("alert_scan", SessionLocal, _work)


def _run_approval_sla_job():
    def _work(db):
        res = process_approval_slas(db)
        logger.info("[scheduled] Approval SLA scan complete: %s", res)

    run_job_with_lock("approval_sla_scan", SessionLocal, _work)


def get_scheduler_status() -> dict[str, Any]:
    with _state_lock:
        jobs_copy = {k: dict(v) for k, v in _job_telemetry.items()}
    return {
        "enabled": bool(settings.SCHEDULER_ENABLED),
        "running": bool(scheduler.running),
        "timezone": "UTC",
        "jobs": jobs_copy,
    }


def start_scheduler():
    db = SessionLocal()
    try:
        ensure_agents_seeded(db)
        ensure_default_policies(db)
        recovered_wf = recover_interrupted_workflows(db)
        if recovered_wf:
            logger.warning("Recovered %d interrupted workflow(s) on startup.", recovered_wf)
        recovered_act = recover_interrupted_actions(db)
        if recovered_act:
            logger.warning("Recovered %d interrupted action(s) on startup.", recovered_act)
        recovered_sync = recover_interrupted_syncs(db)
        if recovered_sync:
            logger.warning("Recovered %d interrupted connector sync run(s) on startup.", recovered_sync)
    except Exception:
        logger.exception("Could not seed agent registry, policies, or recover interrupted records on startup")
    finally:
        db.close()

    if not settings.SCHEDULER_ENABLED:
        logger.info("Background scheduler disabled (SCHEDULER_ENABLED=false).")
        return

    common_opts = {
        "replace_existing": True,
        "coalesce": True,
        "max_instances": 1,
        "misfire_grace_time": 300,
    }
    scheduler.add_job(_run_multi_agent_cycle, "interval", minutes=15, id="multi_agent_cycle", **common_opts)
    scheduler.add_job(_run_approval_sla_job, "interval", minutes=15, id="approval_sla_scan", **common_opts)
    scheduler.add_job(_run_alert_scan_job, "interval", minutes=30, id="alert_scan", **common_opts)
    if not scheduler.running:
        scheduler.start()
    logger.info("Background scheduler started (UTC, advisory-lock coordinated).")


def stop_scheduler():
    if scheduler.running:
        scheduler.shutdown(wait=True)
        logger.info("Background scheduler stopped cleanly.")
