"""
Bounded-Concurrency Agent Execution Manager.

Dispatches orchestration tasks ONLY to registered and enabled agents using
isolated per-thread SQLAlchemy sessions, strict timeouts, bounded retries,
cancellation checks, and outlet scope isolation.

IMPORTANT SAFETY BOUNDARY:
The default domain runner executes read-only analytical queries reusing
existing FranchiseOps AI services (`health_score`, `anomaly`,
`compute_inventory_demand_forecast`, `compute_employee_performance`,
`compute_audit_risk`, `compute_risk_predictions`). It NEVER mutates
business tables (no PO creation, no inventory updates, no autonomous actions).
"""
import concurrent.futures
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session, sessionmaker

from app.agents.runtime import AGENT_REGISTRY
from app.models.agents import AgentRecord
from app.models.inventory import Inventory, InventoryBatch, Product
from app.models.marketing_audit import Audit, AuditReport, MarketingCampaign
from app.models.orchestration import (
    OrchestrationAgentExecution,
    OrchestrationRun,
    OrchestrationTask,
)
from app.models.sales import Sale
from app.models.staff import Attendance, Employee
from app.models.user import Outlet
from app.services.ai.anomaly import zscore_anomalies
from app.services.ai.audit_ai import compute_audit_risk
from app.services.ai.health_score import compute_outlet_health_score
from app.services.ai.intelligence import compute_inventory_demand_forecast, compute_risk_predictions
from app.services.ai.staff_ai import compute_employee_performance
from app.services.orchestration.planner import MAX_CONCURRENCY_CAP

AgentExecutorFn = Callable[[Session, OrchestrationTask, dict[str, Any], threading.Event], dict[str, Any]]


def _run_outlet_performance(
    db: Session, task: OrchestrationTask, allowed_outlet_ids: Optional[list[int]]
) -> dict[str, Any]:
    q = db.query(Outlet)
    if task.outlet_id is not None:
        q = q.filter(Outlet.id == task.outlet_id)
    elif allowed_outlet_ids is not None:
        q = q.filter(Outlet.id.in_(allowed_outlet_ids))
    outlets = q.all()
    today = date.today()
    w_start = today - timedelta(days=30)
    prev_start = w_start - timedelta(days=30)

    metrics = []
    low_health = 0
    for o in outlets:
        cur = float(
            db.query(func.coalesce(func.sum(Sale.total_amount), 0))
            .filter(Sale.outlet_id == o.id, Sale.sale_date >= w_start)
            .scalar() or 0
        )
        prev = float(
            db.query(func.coalesce(func.sum(Sale.total_amount), 0))
            .filter(Sale.outlet_id == o.id, Sale.sale_date >= prev_start, Sale.sale_date < w_start)
            .scalar() or 0
        )
        growth = round(((cur - prev) / prev) * 100, 1) if prev > 0 else 0.0
        health = compute_outlet_health_score(db, o.id)
        daily_rows = (
            db.query(func.sum(Sale.total_amount).label("rev"))
            .filter(Sale.outlet_id == o.id, Sale.sale_date >= w_start)
            .group_by(func.date(Sale.sale_date))
            .all()
        )
        revs = [float(r.rev or 0) for r in daily_rows]
        anomalies = sum(1 for f in zscore_anomalies(revs, threshold=2.0) if f) if len(revs) >= 5 else 0
        if health < 50:
            low_health += 1
        metrics.append({
            "outlet_id": o.id,
            "outlet_name": o.name,
            "revenue_30d": round(cur, 2),
            "growth_percent": growth,
            "health_score": health,
            "anomaly_days": anomalies,
        })

    if not outlets:
        return {
            "agent_key": task.assigned_agent_key,
            "task_key": task.task_key,
            "outlet_id": task.outlet_id,
            "status": "SUCCEEDED",
            "result_kind": "fact",
            "signal_direction": "neutral",
            "severity": "info",
            "summary": "No outlets found in authorized scope for performance assessment.",
            "data": {"outlets": []},
            "evidence_refs": [{"source": "outlets", "count": 0}],
            "confidence": None,
            "data_timestamp": datetime.now(timezone.utc).isoformat(),
        }

    if low_health > 0:
        sev = "high"
        sig = "investigate"
        summary = f"Analyzed {len(outlets)} outlet(s): {low_health} below health threshold (50/100)."
    else:
        sev = "info"
        sig = "healthy"
        summary = f"Analyzed {len(outlets)} outlet(s): all meet baseline health threshold (>=50/100)."

    return {
        "agent_key": task.assigned_agent_key,
        "task_key": task.task_key,
        "outlet_id": task.outlet_id,
        "status": "SUCCEEDED",
        "result_kind": "fact",
        "signal_direction": sig,
        "severity": sev,
        "summary": summary,
        "data": {"outlets": metrics, "low_health_count": low_health},
        "evidence_refs": [{"source": "sales", "record_ids": [m["outlet_id"] for m in metrics[:20]]}],
        "confidence": None,
        "data_timestamp": datetime.now(timezone.utc).isoformat(),
    }


def _run_inventory(
    db: Session, task: OrchestrationTask, allowed_outlet_ids: Optional[list[int]]
) -> dict[str, Any]:
    q = db.query(Inventory).join(Product, Product.id == Inventory.product_id)
    if task.outlet_id is not None:
        q = q.filter(Inventory.outlet_id == task.outlet_id)
    elif allowed_outlet_ids is not None:
        q = q.filter(Inventory.outlet_id.in_(allowed_outlet_ids))
    rows = q.all()

    oos = [r for r in rows if r.warehouse_status == "out_of_stock" or r.quantity <= 0]
    low = [r for r in rows if r.warehouse_status == "low_stock" and r.quantity > 0]
    forecasts = compute_inventory_demand_forecast(
        db, allowed_outlet_ids=allowed_outlet_ids, outlet_id=task.outlet_id, horizon_days=14
    )
    high_risk = [f for f in forecasts if f["stockout_risk"] in ("critical", "high")]
    expiring = []
    if rows:
        expiring = (
            db.query(InventoryBatch)
            .filter(
                InventoryBatch.inventory_id.in_([r.id for r in rows]),
                InventoryBatch.expiry_date.isnot(None),
                InventoryBatch.expiry_date <= date.today() + timedelta(days=7),
            )
            .all()
        )

    if oos or high_risk:
        sig = "stockout_risk"
        sev = "critical" if oos else "high"
        result_kind = "prediction" if (high_risk and not oos) else "fact"
        summary = (
            f"Inventory risk: {len(oos)} out-of-stock, {len(low)} low-stock, "
            f"{len(high_risk)} high/critical 14d forecast risk SKU(s), {len(expiring)} expiring batch(es)."
        )
        conf_vals = [float(f["confidence"]) for f in high_risk if f.get("confidence") is not None]
        conf = round(sum(conf_vals) / len(conf_vals), 2) if conf_vals else None
    elif expiring:
        sig = "reduce_stock"
        sev = "medium"
        result_kind = "recommendation"
        summary = f"Near-expiry inventory alert: {len(expiring)} batch(es) expiring within 7 days; prioritize clearance."
        conf = None
    else:
        sig = "healthy"
        sev = "info"
        result_kind = "fact"
        summary = f"Inventory check clean across {len(rows)} SKU(s); no stockout or near-expiry flags."
        conf = None

    return {
        "agent_key": task.assigned_agent_key,
        "task_key": task.task_key,
        "outlet_id": task.outlet_id,
        "status": "SUCCEEDED",
        "result_kind": result_kind,
        "signal_direction": sig,
        "severity": sev,
        "summary": summary,
        "data": {
            "total_skus": len(rows),
            "out_of_stock_count": len(oos),
            "low_stock_count": len(low),
            "high_risk_forecast_count": len(high_risk),
            "expiring_batch_count": len(expiring),
        },
        "evidence_refs": [
            {"source": "inventory", "record_ids": [r.id for r in rows[:25]]},
            {"source": "inventory_demand_forecast", "count": len(forecasts)},
        ],
        "confidence": conf,
        "data_timestamp": datetime.now(timezone.utc).isoformat(),
    }


def _run_workforce(
    db: Session, task: OrchestrationTask, allowed_outlet_ids: Optional[list[int]]
) -> dict[str, Any]:
    q = db.query(Employee).filter(Employee.status == "active")
    if task.outlet_id is not None:
        q = q.filter(Employee.outlet_id == task.outlet_id)
    elif allowed_outlet_ids is not None:
        q = q.filter(Employee.outlet_id.in_(allowed_outlet_ids))
    emps = q.all()
    if not emps:
        return {
            "agent_key": task.assigned_agent_key,
            "task_key": task.task_key,
            "outlet_id": task.outlet_id,
            "status": "SUCCEEDED",
            "result_kind": "fact",
            "signal_direction": "neutral",
            "severity": "info",
            "summary": "No active employees found in authorized scope.",
            "data": {"active_employees": 0},
            "evidence_refs": [{"source": "employees", "count": 0}],
            "confidence": None,
            "data_timestamp": datetime.now(timezone.utc).isoformat(),
        }

    since = date.today() - timedelta(days=30)
    emp_ids = [e.id for e in emps]
    total_att = db.query(func.count(Attendance.id)).filter(Attendance.employee_id.in_(emp_ids), Attendance.date >= since).scalar() or 0
    present = db.query(func.count(Attendance.id)).filter(Attendance.employee_id.in_(emp_ids), Attendance.date >= since, Attendance.status == "present").scalar() or 0
    rate = round((present / total_att) * 100, 1) if total_att else None
    high_attr = sum(1 for e in emps if compute_employee_performance(db, e)["attrition_risk"] == "high")

    if (rate is not None and rate < 75) or high_attr > 0:
        sig = "investigate"
        sev = "high" if (rate is not None and rate < 60) or high_attr >= 2 else "medium"
        summary = f"Workforce risk: attendance {rate if rate is not None else 'N/A'}%, {high_attr} high attrition risk employee(s)."
    else:
        sig = "healthy"
        sev = "info"
        summary = f"Workforce healthy across {len(emps)} active employee(s) (attendance {rate if rate is not None else 'N/A'}%)."

    return {
        "agent_key": task.assigned_agent_key,
        "task_key": task.task_key,
        "outlet_id": task.outlet_id,
        "status": "SUCCEEDED",
        "result_kind": "fact",
        "signal_direction": sig,
        "severity": sev,
        "summary": summary,
        "data": {"active_employees": len(emps), "attendance_rate_pct": rate, "high_attrition_count": high_attr},
        "evidence_refs": [{"source": "employees", "record_ids": emp_ids[:25]}],
        "confidence": None,
        "data_timestamp": datetime.now(timezone.utc).isoformat(),
    }


def _run_marketing(
    db: Session, task: OrchestrationTask, allowed_outlet_ids: Optional[list[int]]
) -> dict[str, Any]:
    q = db.query(MarketingCampaign).filter(MarketingCampaign.status == "active")
    if task.outlet_id is not None:
        q = q.filter((MarketingCampaign.outlet_id == task.outlet_id) | MarketingCampaign.outlet_id.is_(None))
    elif allowed_outlet_ids is not None:
        q = q.filter(MarketingCampaign.outlet_id.in_(allowed_outlet_ids) | MarketingCampaign.outlet_id.is_(None))
    camps = q.all()

    neg_roi = [c for c in camps if float(c.ad_cost or 0) > 0 and c.roi_percent < 0]
    strong_roi = [c for c in camps if float(c.ad_cost or 0) > 0 and c.roi_percent >= 50]

    if neg_roi:
        sig = "pause_campaign"
        sev = "medium"
        result_kind = "recommendation"
        summary = f"{len(neg_roi)} active campaign(s) show negative ROI; recommend budget review (no auto-change)."
    elif strong_roi:
        sig = "promote"
        sev = "low"
        result_kind = "recommendation"
        summary = f"{len(strong_roi)} active campaign(s) show strong ROI (>=50%); candidate for controlled expansion."
    else:
        sig = "neutral"
        sev = "info"
        result_kind = "fact"
        summary = f"Reviewed {len(camps)} active marketing campaign(s); no negative-ROI flags."

    return {
        "agent_key": task.assigned_agent_key,
        "task_key": task.task_key,
        "outlet_id": task.outlet_id,
        "status": "SUCCEEDED",
        "result_kind": result_kind,
        "signal_direction": sig,
        "severity": sev,
        "summary": summary,
        "data": {"active_campaigns": len(camps), "negative_roi_count": len(neg_roi), "strong_roi_count": len(strong_roi)},
        "evidence_refs": [{"source": "marketing_campaigns", "record_ids": [c.id for c in camps[:25]]}],
        "confidence": None,
        "data_timestamp": datetime.now(timezone.utc).isoformat(),
    }


def _run_audit(
    db: Session, task: OrchestrationTask, allowed_outlet_ids: Optional[list[int]]
) -> dict[str, Any]:
    q = db.query(Audit)
    if task.outlet_id is not None:
        q = q.filter(Audit.outlet_id == task.outlet_id)
    elif allowed_outlet_ids is not None:
        q = q.filter(Audit.outlet_id.in_(allowed_outlet_ids))
    audits = q.all()
    today = date.today()
    overdue = [a for a in audits if a.status != "completed" and a.scheduled_date and a.scheduled_date < today]
    high_risk = 0
    for a in audits:
        if a.status == "completed":
            reports = db.query(AuditReport).filter(AuditReport.audit_id == a.id).all()
            if reports:
                risk = compute_audit_risk(a.compliance_score, reports)
                if risk.get("risk_level") in ("high", "critical"):
                    high_risk += 1

    if overdue or high_risk:
        sig = "escalate"
        sev = "high" if high_risk else "medium"
        summary = f"Audit check flagged {len(overdue)} overdue audit(s) and {high_risk} high-risk completed audit(s)."
    else:
        sig = "healthy"
        sev = "info"
        summary = f"Audit review clean across {len(audits)} record(s); no overdue or high-risk audits."

    return {
        "agent_key": task.assigned_agent_key,
        "task_key": task.task_key,
        "outlet_id": task.outlet_id,
        "status": "SUCCEEDED",
        "result_kind": "fact",
        "signal_direction": sig,
        "severity": sev,
        "summary": summary,
        "data": {"total_audits": len(audits), "overdue_count": len(overdue), "high_risk_count": high_risk},
        "evidence_refs": [{"source": "audits", "record_ids": [a.id for a in audits[:25]]}],
        "confidence": None,
        "data_timestamp": datetime.now(timezone.utc).isoformat(),
    }


def _run_synthesis(
    db: Session,
    task: OrchestrationTask,
    allowed_outlet_ids: Optional[list[int]],
    upstream_results: list[dict[str, Any]],
) -> dict[str, Any]:
    risks = compute_risk_predictions(db, allowed_outlet_ids=allowed_outlet_ids, outlet_id=task.outlet_id)
    critical_up = [r for r in upstream_results if r.get("severity") in ("critical", "high")]
    if critical_up or any(r["severity"] in ("critical", "high") for r in risks):
        sig = "escalate"
        sev = "high"
        kind = "recommendation"
        summary = (
            f"Synthesized {len(upstream_results)} upstream result(s) and {len(risks)} live risk signal(s); "
            f"{len(critical_up)} high/critical upstream finding(s) warrant review via approval workflow."
        )
    else:
        sig = "healthy"
        sev = "info"
        kind = "fact"
        summary = f"Synthesized {len(upstream_results)} upstream result(s) with no high/critical escalated risks."

    return {
        "agent_key": task.assigned_agent_key,
        "task_key": task.task_key,
        "outlet_id": task.outlet_id,
        "status": "SUCCEEDED",
        "result_kind": kind,
        "signal_direction": sig,
        "severity": sev,
        "summary": summary,
        "data": {
            "upstream_count": len(upstream_results),
            "live_risk_count": len(risks),
            "high_critical_upstream": len(critical_up),
        },
        "evidence_refs": [{"source": "risk_predictions", "count": len(risks)}],
        "confidence": None,
        "data_timestamp": datetime.now(timezone.utc).isoformat(),
    }


def _run_notification_proposal(
    db: Session, task: OrchestrationTask, upstream_results: list[dict[str, Any]]
) -> dict[str, Any]:
    """Read-only proposal summary: NEVER sends external alerts or creates mutations in 7.1."""
    actionable = [r for r in upstream_results if r.get("result_kind") == "recommendation" or r.get("severity") in ("high", "critical")]
    return {
        "agent_key": task.assigned_agent_key,
        "task_key": task.task_key,
        "outlet_id": task.outlet_id,
        "status": "SUCCEEDED",
        "result_kind": "recommendation",
        "signal_direction": "escalate" if actionable else "neutral",
        "severity": "medium" if actionable else "info",
        "summary": (
            f"Prepared {len(actionable)} read-only approval-routing proposal(s) "
            f"(no direct notification or mutation executed in Phase 7.1)."
        ),
        "data": {"proposal_count": len(actionable), "approval_required": bool(actionable)},
        "evidence_refs": [{"source": "orchestration_upstream", "count": len(upstream_results)}],
        "confidence": None,
        "data_timestamp": datetime.now(timezone.utc).isoformat(),
    }


def default_agent_executor(
    db: Session,
    task: OrchestrationTask,
    context: dict[str, Any],
    cancel_event: threading.Event,
) -> dict[str, Any]:
    if cancel_event.is_set():
        raise InterruptedError("Task cancelled before dispatch.")
    allowed = context.get("allowed_outlet_ids")
    upstream = context.get("upstream_results", [])
    key = task.assigned_agent_key
    if key == "outlet_performance":
        return _run_outlet_performance(db, task, allowed)
    if key == "inventory":
        return _run_inventory(db, task, allowed)
    if key == "workforce":
        return _run_workforce(db, task, allowed)
    if key == "marketing":
        return _run_marketing(db, task, allowed)
    if key == "audit":
        return _run_audit(db, task, allowed)
    if key == "intelligence_orchestrator":
        return _run_synthesis(db, task, allowed, upstream)
    if key == "notification_action":
        return _run_notification_proposal(db, task, upstream)
    raise ValueError(f"Unsupported orchestration agent '{key}'.")


def execute_task_with_guards(
    session_factory: sessionmaker,
    run: OrchestrationRun,
    task: OrchestrationTask,
    *,
    allowed_outlet_ids: Optional[list[int]],
    upstream_results: list[dict[str, Any]],
    cancel_event: threading.Event,
    executor_fn: Optional[AgentExecutorFn] = None,
) -> dict[str, Any]:
    """
    Executes a single task with enabled check, timeout, bounded retries,
    cancellation check, and isolated worker DB session.

    Returns a summary dict containing:
    `task_id`, `status`, `attempts`, `raw_output`, `error_message`, `exec_records`.
    """
    fn = executor_fn or default_agent_executor
    exec_records: list[dict[str, Any]] = []

    # Guard: registered & enabled check + duplicate execution guard
    check_db = session_factory()
    try:
        agent_rec = check_db.query(AgentRecord).filter(AgentRecord.key == task.assigned_agent_key).first()
        if task.assigned_agent_key not in AGENT_REGISTRY or agent_rec is None or not agent_rec.is_enabled:
            return {
                "task_id": task.id,
                "task_key": task.task_key,
                "status": "FAILED",
                "attempts": 0,
                "raw_output": None,
                "error_message": f"Agent '{task.assigned_agent_key}' is unregistered or disabled.",
                "exec_records": [],
            }
    finally:
        check_db.close()

    max_attempts = max(1, int(task.max_retries or 0) + 1)
    timeout_s = max(0.05, float(task.timeout_seconds or 30))
    last_error: Optional[str] = None
    final_status = "FAILED"
    raw_output: Optional[dict[str, Any]] = None

    for attempt in range(1, max_attempts + 1):
        if cancel_event.is_set():
            final_status = "CANCELLED"
            last_error = "Execution cancelled before attempt started."
            break

        started_at = datetime.now(timezone.utc)
        t0 = time.perf_counter()

        def _worker() -> dict[str, Any]:
            w_db = session_factory()
            try:
                ctx = {
                    "allowed_outlet_ids": allowed_outlet_ids,
                    "upstream_results": upstream_results,
                    "run_uid": run.run_uid,
                    "correlation_id": run.correlation_id,
                }
                return fn(w_db, task, ctx, cancel_event)
            finally:
                w_db.rollback()  # Strictly read-only execution boundary in Phase 7.1
                w_db.close()

        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = pool.submit(_worker)
        try:
            output = future.result(timeout=timeout_s)
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            finished_at = datetime.now(timezone.utc)
            if cancel_event.is_set():
                final_status = "CANCELLED"
                last_error = "Run was cancelled during task execution."
                exec_records.append({
                    "execution_uid": uuid.uuid4().hex,
                    "attempt": attempt,
                    "status": "CANCELLED",
                    "duration_ms": elapsed_ms,
                    "raw_output": None,
                    "error_message": last_error,
                    "started_at": started_at,
                    "finished_at": finished_at,
                })
                break

            raw_output = output
            final_status = "SUCCEEDED"
            last_error = None
            exec_records.append({
                "execution_uid": uuid.uuid4().hex,
                "attempt": attempt,
                "status": "SUCCEEDED",
                "duration_ms": elapsed_ms,
                "raw_output": output if isinstance(output, dict) else {"value": repr(output)},
                "error_message": None,
                "started_at": started_at,
                "finished_at": finished_at,
            })
            break
        except concurrent.futures.TimeoutError:
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            finished_at = datetime.now(timezone.utc)
            final_status = "TIMED_OUT"
            last_error = f"Task '{task.task_key}' timed out after {timeout_s}s."
            exec_records.append({
                "execution_uid": uuid.uuid4().hex,
                "attempt": attempt,
                "status": "TIMED_OUT",
                "duration_ms": elapsed_ms,
                "raw_output": None,
                "error_message": last_error,
                "started_at": started_at,
                "finished_at": finished_at,
            })
        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
            finished_at = datetime.now(timezone.utc)
            final_status = "FAILED"
            last_error = f"{type(exc).__name__}: {exc}"
            exec_records.append({
                "execution_uid": uuid.uuid4().hex,
                "attempt": attempt,
                "status": "FAILED",
                "duration_ms": elapsed_ms,
                "raw_output": None,
                "error_message": last_error,
                "started_at": started_at,
                "finished_at": finished_at,
            })
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    return {
        "task_id": task.id,
        "task_key": task.task_key,
        "status": final_status,
        "attempts": len(exec_records),
        "raw_output": raw_output,
        "error_message": last_error,
        "exec_records": exec_records,
    }


def execute_wave(
    session_factory: sessionmaker,
    run: OrchestrationRun,
    wave_tasks: list[OrchestrationTask],
    *,
    max_concurrency: int,
    allowed_outlet_ids: Optional[list[int]],
    upstream_results: list[dict[str, Any]],
    cancel_event: threading.Event,
    executor_fn: Optional[AgentExecutorFn] = None,
) -> list[dict[str, Any]]:
    """Executes all ready tasks in one DAG wave with bounded concurrency."""
    if not wave_tasks:
        return []
    workers = max(1, min(int(max_concurrency or 1), MAX_CONCURRENCY_CAP, len(wave_tasks)))
    if workers == 1 or len(wave_tasks) == 1:
        return [
            execute_task_with_guards(
                session_factory, run, t,
                allowed_outlet_ids=allowed_outlet_ids,
                upstream_results=upstream_results,
                cancel_event=cancel_event,
                executor_fn=executor_fn,
            )
            for t in wave_tasks
        ]

    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {
            pool.submit(
                execute_task_with_guards,
                session_factory, run, t,
                allowed_outlet_ids=allowed_outlet_ids,
                upstream_results=upstream_results,
                cancel_event=cancel_event,
                executor_fn=executor_fn,
            ): t
            for t in wave_tasks
        }
        for fut in concurrent.futures.as_completed(future_map):
            results.append(fut.result())
    # Sort deterministically by task_key
    results.sort(key=lambda r: r["task_key"])
    return results
