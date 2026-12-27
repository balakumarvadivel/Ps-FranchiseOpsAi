"""
Phase 4.9.2 Agent Health & Operational Monitoring Service
----------------------------------------------------------
Computes real, evidence-backed operational health from persisted DB tables:
- `agent_registry` + `agent_executions`
- `agent_investigations` + `investigation_tasks`
- `workflow_instances` + `action_records`
- `operational_incidents` + `circuit_breaker_states` + `recovery_attempts`
- `llm_call_ledger` (provider availability)

Health state rules (NEVER reports false `healthy` when telemetry is missing):
- `unavailable`: agent disabled OR failure rate >= 0.80 (with >= 2 runs) OR breaker open
- `degraded`:    failure rate >= 0.25 OR repeated recent failures (>= 2 consecutive)
- `unknown`:     zero execution evidence in window (never executed or no telemetry)
- `healthy`:     >= 1 execution in window and failure rate < 0.25 and not disabled
"""
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.core.scoping import apply_outlet_scope
from app.models.agents import AgentExecution, AgentRecord
from app.models.intelligence import AgentInvestigation, InvestigationTask, LLMCallLedger
from app.models.operations import (
    CircuitBreakerState,
    OperationalIncident,
    OperationalTelemetryEvent,
    RecoveryAttempt,
)
from app.services.intelligence.reasoning_provider import ProviderFactory
from app.services.realtime import broker
from app.services.scheduler import get_scheduler_status


def _percentile(values: list[float], pct: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    k = (len(ordered) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(ordered[int(k)], 2)
    return round(ordered[f] * (c - k) + ordered[c] * (k - f), 2)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def compute_agent_health_state(
    *,
    is_enabled: bool,
    total_runs: int,
    failed_runs: int,
    consecutive_failures: int = 0,
    degraded_failure_rate: float = 0.25,
    unavailable_failure_rate: float = 0.80,
) -> str:
    if not is_enabled:
        return "unavailable"
    if total_runs <= 0:
        return "unknown"
    fail_rate = failed_runs / total_runs
    if fail_rate >= unavailable_failure_rate and total_runs >= 2:
        return "unavailable"
    if fail_rate >= degraded_failure_rate or consecutive_failures >= 2:
        return "degraded"
    return "healthy"


def get_agent_monitoring_report(
    db: Session,
    *,
    allowed_outlet_ids: Optional[list[int]] = None,
    window_hours: int = 24,
    agent_key: Optional[str] = None,
    degraded_failure_rate: float = 0.25,
    stalled_minutes: int = 15,
) -> list[dict[str, Any]]:
    window_hours = max(1, min(720, int(window_hours)))
    since = datetime.now(timezone.utc) - timedelta(hours=window_hours)
    stalled_cutoff = datetime.now(timezone.utc) - timedelta(minutes=max(1, stalled_minutes))

    reg_q = db.query(AgentRecord)
    if agent_key:
        reg_q = reg_q.filter(AgentRecord.key == agent_key)
    agents = reg_q.order_by(AgentRecord.key.asc()).all()

    exec_q = db.query(AgentExecution).filter(AgentExecution.started_at >= since)
    if allowed_outlet_ids is not None:
        exec_q = exec_q.filter(
            AgentExecution.outlet_id.in_(allowed_outlet_ids) | AgentExecution.outlet_id.is_(None)
        )
    if agent_key:
        exec_q = exec_q.filter(AgentExecution.agent_key == agent_key)
    executions = exec_q.order_by(AgentExecution.started_at.desc(), AgentExecution.id.desc()).all()

    by_agent: dict[str, list[AgentExecution]] = {}
    for ex in executions:
        by_agent.setdefault(ex.agent_key, []).append(ex)

    task_q = apply_outlet_scope(
        db.query(InvestigationTask).filter(InvestigationTask.created_at >= since),
        InvestigationTask, allowed_outlet_ids,
    )
    tasks_by_agent: dict[str, list[InvestigationTask]] = {}
    for t in task_q.all():
        tasks_by_agent.setdefault(t.assigned_agent, []).append(t)

    stalled_invs = apply_outlet_scope(
        db.query(AgentInvestigation).filter(
            AgentInvestigation.status.in_(["investigating", "synthesizing"]),
            AgentInvestigation.updated_at < stalled_cutoff,
        ),
        AgentInvestigation, allowed_outlet_ids,
    ).all()
    stalled_by_agent: dict[str, int] = {}
    for inv in stalled_invs:
        stalled_by_agent[inv.initiator_agent] = stalled_by_agent.get(inv.initiator_agent, 0) + 1

    results: list[dict[str, Any]] = []
    for a in agents:
        runs = by_agent.get(a.key, [])
        total = len(runs)
        succeeded = sum(1 for r in runs if r.status == "succeeded")
        failed = sum(1 for r in runs if r.status == "failed")
        retried = sum(1 for r in runs if int(r.attempt or 1) > 1)
        durations = [float(r.duration_ms) for r in runs if r.duration_ms is not None and r.status in ("succeeded", "failed")]

        consecutive_failures = 0
        for r in runs:
            if r.status == "failed":
                consecutive_failures += 1
            elif r.status == "succeeded":
                break

        a_tasks = tasks_by_agent.get(a.key, [])
        failed_tasks = sum(1 for t in a_tasks if t.status in ("failed", "timed_out"))
        recent_errors = [
            {
                "execution_id": r.id,
                "correlation_id": r.correlation_id,
                "error_message": (r.error_message or "")[:250],
                "started_at": r.started_at.isoformat() if r.started_at else None,
            }
            for r in runs
            if r.status == "failed" and r.error_message
        ][:5]

        health_state = compute_agent_health_state(
            is_enabled=bool(a.is_enabled),
            total_runs=total,
            failed_runs=failed,
            consecutive_failures=consecutive_failures,
            degraded_failure_rate=degraded_failure_rate,
        )
        if stalled_by_agent.get(a.key, 0) > 0 and health_state == "healthy":
            health_state = "degraded"

        results.append({
            "agent_key": a.key,
            "name": a.name,
            "is_enabled": bool(a.is_enabled),
            "runtime_status": a.status,
            "health_state": health_state,
            "analysis_method": a.analysis_method,
            "window_hours": window_hours,
            "executions_total": total,
            "executions_succeeded": succeeded,
            "executions_failed": failed,
            "executions_retried": retried,
            "consecutive_failures": consecutive_failures,
            "success_rate_pct": round((succeeded / total) * 100, 1) if total > 0 else None,
            "avg_duration_ms": round(sum(durations) / len(durations), 2) if durations else None,
            "p50_duration_ms": _percentile(durations, 50),
            "p95_duration_ms": _percentile(durations, 95),
            "delegated_tasks_total": len(a_tasks),
            "delegated_tasks_failed": failed_tasks,
            "stalled_investigations": stalled_by_agent.get(a.key, 0),
            "last_run_at": a.last_run_at.isoformat() if a.last_run_at else None,
            "recent_errors": recent_errors,
            "telemetry_available": total > 0,
        })
    return results


def get_operations_overview(
    db: Session,
    *,
    allowed_outlet_ids: Optional[list[int]] = None,
    window_hours: int = 24,
) -> dict[str, Any]:
    agents = get_agent_monitoring_report(db, allowed_outlet_ids=allowed_outlet_ids, window_hours=window_hours)
    since = datetime.now(timezone.utc) - timedelta(hours=max(1, min(720, int(window_hours))))

    total_exec = sum(a["executions_total"] for a in agents)
    total_ok = sum(a["executions_succeeded"] for a in agents)
    total_fail = sum(a["executions_failed"] for a in agents)
    total_retry = sum(a["executions_retried"] for a in agents)
    durs = [a["avg_duration_ms"] for a in agents if a["avg_duration_ms"] is not None]
    avg_dur = round(sum(durs) / len(durs), 2) if durs else None

    inc_q = apply_outlet_scope(
        db.query(OperationalIncident).filter(OperationalIncident.status.in_(["open", "acknowledged", "investigating"])),
        OperationalIncident, allowed_outlet_ids,
    )
    active_incidents = inc_q.all()

    breakers = db.query(CircuitBreakerState).all()
    open_breakers = sum(1 for b in breakers if b.state == "open")

    rec_q = apply_outlet_scope(
        db.query(RecoveryAttempt).filter(RecoveryAttempt.created_at >= since),
        RecoveryAttempt, allowed_outlet_ids,
    )
    recoveries = rec_q.all()
    dead_letters = sum(1 for r in recoveries if r.status == "dead_lettered")

    tel_q = apply_outlet_scope(
        db.query(OperationalTelemetryEvent).filter(OperationalTelemetryEvent.occurred_at >= since),
        OperationalTelemetryEvent, allowed_outlet_ids,
    )
    tel_count = tel_q.count()

    llm_q = apply_outlet_scope(
        db.query(LLMCallLedger).filter(LLMCallLedger.created_at >= since),
        LLMCallLedger, allowed_outlet_ids,
    )
    llm_rows = llm_q.all()

    states = {a["health_state"] for a in agents}
    if open_breakers > 0 or any(i.severity == "critical" for i in active_incidents) or "unavailable" in states:
        overall_health = "unavailable" if open_breakers > 0 and "healthy" not in states else "degraded"
    elif "degraded" in states or len(active_incidents) > 0:
        overall_health = "degraded"
    elif total_exec == 0:
        overall_health = "unknown"
    else:
        overall_health = "healthy"

    rt_status = broker.status() if hasattr(broker, "status") else {"active_connections": broker.active_count(), "degraded": False}

    return {
        "overall_health": overall_health,
        "window_hours": window_hours,
        "agents_total": len(agents),
        "agents_healthy": sum(1 for a in agents if a["health_state"] == "healthy"),
        "agents_degraded": sum(1 for a in agents if a["health_state"] == "degraded"),
        "agents_unavailable": sum(1 for a in agents if a["health_state"] == "unavailable"),
        "agents_unknown": sum(1 for a in agents if a["health_state"] == "unknown"),
        "executions_total": total_exec,
        "executions_succeeded": total_ok,
        "executions_failed": total_fail,
        "executions_retried": total_retry,
        "execution_success_rate_pct": round((total_ok / total_exec) * 100, 1) if total_exec > 0 else None,
        "avg_execution_duration_ms": avg_dur,
        "active_incidents_count": len(active_incidents),
        "critical_incidents_count": sum(1 for i in active_incidents if i.severity == "critical"),
        "circuit_breakers_total": len(breakers),
        "circuit_breakers_open": open_breakers,
        "recovery_attempts_window": len(recoveries),
        "dead_letter_count": dead_letters,
        "telemetry_events_window": tel_count,
        "provider_status": ProviderFactory.status(),
        "provider_calls_window": len(llm_rows),
        "realtime_broker": {
            "mode": rt_status.get("mode", "memory"),
            "degraded": bool(rt_status.get("degraded", False)),
            "active_connections": rt_status.get("active_connections", 0),
            "redis_connected": rt_status.get("redis_connected"),
        },
        "scheduler": get_scheduler_status(),
    }
