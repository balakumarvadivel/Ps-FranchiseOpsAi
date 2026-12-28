"""
Module 8.3 — Multi-Agent Strategic Planning Engine
---------------------------------------------------
Coordinates existing registered specialized agents (`outlet_performance`,
`inventory`, `workforce`, `marketing`, `audit`, `intelligence_orchestrator`)
with Module 5 forecasts, Module 7 orchestration & approval engines, Module 8.1
benchmarking, and Module 8.2 optimization & isolated simulations.

STRICTLY ADVISORY & HUMAN-APPROVED:
- Never executes inventory, employee, payroll, sales, or campaign mutations.
- All strategic approval workflows reuse existing `approval_requests` via
  `app.services.approval_engine` (strict self-approval block + RBAC + audit).
- All scenario comparisons reuse existing `scenario_simulations`
  (`is_simulation_only=True`).
"""
import time
import uuid
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.agents.runtime import ensure_agents_seeded
from app.models.agents import AgentRecord
from app.models.approvals import ApprovalRequest
from app.models.benchmarking import BenchmarkOutletScore, BenchmarkRun
from app.models.inventory import Inventory, Product
from app.models.learning import AgentLearningOutcome
from app.models.marketing_audit import Audit
from app.models.optimization import BusinessOptimizationRun
from app.models.orchestration import OrchestrationConflict, OrchestrationResult, OrchestrationRun
from app.models.predictive import (
    ForecastDriftEvent,
    InventoryRiskAssessment,
    SalesForecastPoint,
    SalesForecastRun,
    ScenarioSimulation,
)
from app.models.sales import Sale
from app.models.strategic_planning import (
    StrategicAgentContribution,
    StrategicPlan,
    StrategicPlanningConflict,
    StrategicPlanningRun,
)
from app.models.user import Outlet, User
from app.services.approval_engine import (
    ApprovalError,
    ApprovalPermissionError,
    ApprovalTransitionError,
    create_approval_request,
    decide_approval_request,
)
from app.services.audit_trail import record_audit_event
from app.services.benchmarking.engine import BenchmarkingForbiddenError, resolve_authorized_outlets
from app.services.optimization.engine import run_isolated_simulation
from app.services.optimization.workforce_risk import (
    compute_operational_risk,
    forecast_workforce_for_outlet,
    predict_marketing_outlook,
)
from app.services.orchestration.coordinator import OrchestrationCoordinator
from app.services.strategic_planning.evaluation import (
    METHODOLOGY_VERSION,
    OBJECTIVE_LABELS,
    build_candidate_strategies,
    detect_strategic_conflicts,
    normalize_weights,
)

MAX_OUTLETS_PER_RUN = 25
PARTICIPATING_AGENT_KEYS: tuple[str, ...] = (
    "outlet_performance",
    "inventory",
    "workforce",
    "marketing",
    "audit",
    "intelligence_orchestrator",
)

PLAN_TRANSITIONS: dict[str, frozenset[str]] = {
    "DRAFT": frozenset({"UNDER_REVIEW", "EXPIRED", "SUPERSEDED"}),
    "UNDER_REVIEW": frozenset({"APPROVED", "REJECTED", "EXPIRED", "SUPERSEDED"}),
    "APPROVED": frozenset({"COMPLETED", "EXPIRED", "SUPERSEDED"}),
    "REJECTED": frozenset(),
    "EXPIRED": frozenset(),
    "SUPERSEDED": frozenset(),
    "COMPLETED": frozenset(),
}


class StrategicPlanningError(ValueError):
    """Domain validation error (HTTP 400)."""


class StrategicPlanningForbiddenError(PermissionError):
    """Authorization/isolation violation (HTTP 403)."""


class StrategicPlanningConflictError(RuntimeError):
    """Illegal state transition or idempotency conflict (HTTP 409)."""


def _uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _validate_plan_transition(current: str, target: str) -> None:
    if target not in PLAN_TRANSITIONS.get(current, frozenset()):
        raise StrategicPlanningConflictError(f"Illegal strategic plan transition: '{current}' -> '{target}'.")


def ensure_planning_run_accessible(run: StrategicPlanningRun, allowed: Optional[list[int]]) -> None:
    if allowed is None:
        return
    aset = set(allowed)
    routlets = set(run.outlet_ids_json or [])
    if not routlets or not routlets.issubset(aset):
        raise StrategicPlanningForbiddenError("You are not authorized to access this strategic planning run.")


def ensure_plan_accessible(plan: StrategicPlan, run: StrategicPlanningRun, allowed: Optional[list[int]]) -> None:
    ensure_planning_run_accessible(run, allowed)
    if allowed is not None and plan.outlet_id is not None and plan.outlet_id not in set(allowed):
        raise StrategicPlanningForbiddenError("You are not authorized to access this strategic plan.")


def _collect_agent_signals_for_outlet(
    db: Session,
    outlet: Outlet,
    *,
    lookback_days: int,
    horizon_days: int,
    as_of: date,
    enabled_agents: dict[str, bool],
    bm_score: Optional[BenchmarkOutletScore],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], list[str]]:
    """
    Collects structured domain signals from each registered specialized agent.
    Respects `AgentRecord.is_enabled` (records `UNAVAILABLE` honestly) and
    captures isolated per-agent exceptions as `FAILED` without crashing the run.
    """
    now = datetime.now(timezone.utc)
    start_d = as_of - timedelta(days=lookback_days - 1)
    prev_start = start_d - timedelta(days=lookback_days)
    start_dt = datetime.combine(start_d, dtime.min, tzinfo=timezone.utc)
    end_dt = datetime.combine(as_of + timedelta(days=1), dtime.min, tzinfo=timezone.utc)
    prev_dt = datetime.combine(prev_start, dtime.min, tzinfo=timezone.utc)

    contribs: list[dict[str, Any]] = []
    signals: dict[str, dict[str, Any]] = {}
    missing_all: list[str] = []

    def add_unavailable(agent_key: str, domain: str, reason: str) -> None:
        contribs.append({
            "agent_key": agent_key,
            "domain": domain,
            "status": "UNAVAILABLE",
            "signal_direction": "unavailable",
            "confidence": None,
            "summary": reason,
            "recommendations": [],
            "evidence_refs": [],
            "assumptions": [],
            "missing_data": [f"agent_disabled:{agent_key}"],
            "data_timestamp": now,
            "duration_ms": 0.0,
            "error_message": None,
        })
        signals[agent_key] = {"status": "UNAVAILABLE"}
        missing_all.append(f"{agent_key}:{outlet.code}:unavailable")

    # 1. Outlet Performance Agent (sales trend + M5 sales forecast + M8.1 benchmark)
    if not enabled_agents.get("outlet_performance", False):
        add_unavailable("outlet_performance", "revenue", "Agent 'outlet_performance' is disabled in agent_registry.")
    else:
        t0 = time.perf_counter()
        try:
            cur_rev = float(
                db.query(func.coalesce(func.sum(Sale.total_amount), 0))
                .filter(Sale.outlet_id == outlet.id, Sale.sale_date >= start_dt, Sale.sale_date < end_dt)
                .scalar() or 0
            )
            prev_rev = float(
                db.query(func.coalesce(func.sum(Sale.total_amount), 0))
                .filter(Sale.outlet_id == outlet.id, Sale.sale_date >= prev_dt, Sale.sale_date < start_dt)
                .scalar() or 0
            )
            rev_trend_pct = round(((cur_rev - prev_rev) / prev_rev) * 100.0, 2) if prev_rev > 0 else None
            latest_sf = (
                db.query(SalesForecastRun)
                .filter(SalesForecastRun.outlet_id == outlet.id, SalesForecastRun.status == "completed")
                .order_by(SalesForecastRun.created_at.desc(), SalesForecastRun.id.desc())
                .first()
            )
            pred_change_pct = None
            ev_refs = [f"sales_window:{start_d.isoformat()}..{as_of.isoformat()}:total={cur_rev:.2f}"]
            miss = []
            if latest_sf:
                pts = db.query(SalesForecastPoint.predicted_sales).filter(SalesForecastPoint.forecast_run_id == latest_sf.id).all()
                if pts and cur_rev > 0:
                    obs_daily = cur_rev / max(1, lookback_days)
                    pred_daily = sum(float(p[0]) for p in pts) / len(pts)
                    pred_change_pct = round(((pred_daily - obs_daily) / obs_daily) * 100.0, 2)
                    ev_refs.append(f"sales_forecast_run:{latest_sf.id}")
            else:
                miss.append("completed_sales_forecast")
            if prev_rev <= 0:
                miss.append("prior_window_sales")
            if bm_score:
                ev_refs.append(f"benchmark_run:{bm_score.run_id}:tier={bm_score.tier}")
            else:
                miss.append("benchmark_score")

            direction = "declining" if (rev_trend_pct is not None and rev_trend_pct < -5) else (
                "growing" if (rev_trend_pct is not None and rev_trend_pct > 5) else "neutral"
            )
            recs = []
            if direction == "declining":
                recs.append({"action": "Initiate phased revenue recovery review", "priority": "high"})
            elif bm_score and bm_score.tier == "LAGGING":
                recs.append({"action": "Evaluate comparable LEADER practices from M8.1 benchmark", "priority": "medium"})

            status_val = "AVAILABLE" if cur_rev > 0 else "PARTIAL"
            contribs.append({
                "agent_key": "outlet_performance",
                "domain": "revenue",
                "status": status_val,
                "signal_direction": direction,
                "confidence": 80.0 if not miss else (55.0 if cur_rev > 0 else 25.0),
                "summary": f"Sales={cur_rev:.2f} (trend={rev_trend_pct}% vs prior; forecast_delta={pred_change_pct}%; M8.1 tier={bm_score.tier if bm_score else 'N/A'}).",
                "recommendations": recs,
                "evidence_refs": ev_refs,
                "assumptions": ["Observed revenue window reflects active operating days."],
                "missing_data": miss,
                "data_timestamp": now,
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "error_message": None,
            })
            signals["outlet_performance"] = {
                "status": status_val,
                "current_revenue": cur_rev,
                "previous_revenue": prev_rev,
                "revenue_trend_pct": rev_trend_pct,
                "forecast_change_pct": pred_change_pct,
                "benchmark_tier": bm_score.tier if bm_score else None,
                "benchmark_is_comparable": bool(bm_score.is_comparable) if bm_score else None,
            }
            missing_all.extend(f"outlet_performance:{m}" for m in miss)
        except Exception as exc:
            contribs.append({
                "agent_key": "outlet_performance",
                "domain": "revenue",
                "status": "FAILED",
                "signal_direction": "error",
                "confidence": None,
                "summary": "Failed to collect outlet performance signals.",
                "recommendations": [],
                "evidence_refs": [],
                "assumptions": [],
                "missing_data": ["collection_failed"],
                "data_timestamp": now,
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "error_message": f"{type(exc).__name__}: {exc}",
            })
            signals["outlet_performance"] = {"status": "FAILED"}

    # 2. Inventory Agent (stock levels + M5 InventoryRiskAssessment)
    if not enabled_agents.get("inventory", False):
        add_unavailable("inventory", "inventory", "Agent 'inventory' is disabled in agent_registry.")
    else:
        t0 = time.perf_counter()
        try:
            inv_rows = (
                db.query(Inventory, Product)
                .join(Product, Product.id == Inventory.product_id)
                .filter(Inventory.outlet_id == outlet.id)
                .all()
            )
            below_reorder = sum(1 for inv, prod in inv_rows if inv.quantity <= (prod.reorder_level or 0))
            risk_rows = db.query(InventoryRiskAssessment).filter(InventoryRiskAssessment.outlet_id == outlet.id).all()
            crit_high_m5 = sum(1 for r in risk_rows if r.stockout_risk_category in ("critical", "high"))
            crit_high = max(crit_high_m5, below_reorder)
            miss = []
            if not inv_rows:
                miss.append("inventory_records")
            if not risk_rows:
                miss.append("m5_inventory_risk_assessments")
            miss.append("supplier_lead_time")

            direction = "stockout_risk" if crit_high > 0 else "healthy"
            recs = [{"action": f"Replenish {crit_high} low/at-risk SKU(s) via approved PO draft", "priority": "high"}] if crit_high > 0 else []
            status_val = "AVAILABLE" if inv_rows or risk_rows else "PARTIAL"
            contribs.append({
                "agent_key": "inventory",
                "domain": "inventory",
                "status": status_val,
                "signal_direction": direction,
                "confidence": 75.0 if (inv_rows and risk_rows) else (50.0 if inv_rows else 25.0),
                "summary": f"{len(inv_rows)} SKU(s) tracked; {below_reorder} at/below reorder; {crit_high_m5} M5 critical/high stockout risk.",
                "recommendations": recs,
                "evidence_refs": [f"inventory:skus={len(inv_rows)}", f"inventory:below_reorder={below_reorder}", f"m5_risk:crit_high={crit_high_m5}"],
                "assumptions": ["Sales quantity approximates demand; supplier lead times are absent from schema."],
                "missing_data": miss,
                "data_timestamp": now,
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "error_message": None,
            })
            signals["inventory"] = {
                "status": status_val,
                "sku_count": len(inv_rows),
                "below_reorder_count": below_reorder,
                "m5_crit_high": crit_high_m5,
                "critical_or_high_skus": crit_high,
            }
        except Exception as exc:
            contribs.append({
                "agent_key": "inventory", "domain": "inventory", "status": "FAILED",
                "signal_direction": "error", "confidence": None, "summary": "Inventory collection failed.",
                "recommendations": [], "evidence_refs": [], "assumptions": [], "missing_data": ["collection_failed"],
                "data_timestamp": now, "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "error_message": f"{type(exc).__name__}: {exc}",
            })
            signals["inventory"] = {"status": "FAILED"}

    # 3. Workforce Agent (reuses M8.2 forecast_workforce_for_outlet!)
    wf_data: dict[str, Any] = {}
    if not enabled_agents.get("workforce", False):
        add_unavailable("workforce", "workforce", "Agent 'workforce' is disabled in agent_registry.")
    else:
        t0 = time.perf_counter()
        try:
            wf_data = forecast_workforce_for_outlet(db, outlet.id, lookback_days=lookback_days, horizon_days=horizon_days, as_of=as_of)
            wf_ok = wf_data["status"] in ("forecasted",)
            att_val = wf_data.get("predicted_avg_attendance_pct")
            if att_val is None:
                att_val = wf_data.get("observed_avg_attendance_pct")
            direction = "capacity_shortage" if (att_val is not None and att_val < 75.0) else ("healthy" if att_val is not None else "insufficient_data")
            miss = []
            if not wf_ok:
                miss.append(wf_data.get("reason") or "insufficient_attendance_history")
            recs = [{"action": "Close projected shift coverage gaps before demand initiatives", "priority": "high"}] if direction == "capacity_shortage" else []
            status_val = "AVAILABLE" if wf_ok else ("PARTIAL" if wf_data.get("active_headcount", 0) > 0 else "PARTIAL")
            contribs.append({
                "agent_key": "workforce",
                "domain": "workforce",
                "status": status_val,
                "signal_direction": direction,
                "confidence": 75.0 if wf_ok else 35.0,
                "summary": f"Headcount={wf_data.get('active_headcount', 0)}, status={wf_data['status']}, attendance={att_val}%.",
                "recommendations": recs,
                "evidence_refs": [f"workforce:model={wf_data.get('model_identifier')}", f"workforce:observed_days={wf_data.get('observed_days', 0)}"],
                "assumptions": ["Attendance SES backtest uses chronological split without future leakage."],
                "missing_data": miss,
                "data_timestamp": now,
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "error_message": None,
            })
            signals["workforce"] = {
                "status": status_val,
                "active_headcount": wf_data.get("active_headcount", 0),
                "predicted_avg_attendance_pct": wf_data.get("predicted_avg_attendance_pct"),
                "observed_avg_attendance_pct": wf_data.get("observed_avg_attendance_pct"),
                "forecast_status": wf_data["status"],
            }
        except Exception as exc:
            contribs.append({
                "agent_key": "workforce", "domain": "workforce", "status": "FAILED",
                "signal_direction": "error", "confidence": None, "summary": "Workforce collection failed.",
                "recommendations": [], "evidence_refs": [], "assumptions": [], "missing_data": ["collection_failed"],
                "data_timestamp": now, "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "error_message": f"{type(exc).__name__}: {exc}",
            })
            signals["workforce"] = {"status": "FAILED"}

    # 4. Marketing Agent (reuses M8.2 predict_marketing_outlook — strictly descriptive!)
    if not enabled_agents.get("marketing", False):
        add_unavailable("marketing", "marketing", "Agent 'marketing' is disabled in agent_registry.")
    else:
        t0 = time.perf_counter()
        try:
            mkt = predict_marketing_outlook(db, outlet.id, lookback_days=max(lookback_days, 90), as_of=as_of)
            avail = mkt["availability"] == "available"
            direction = "low_roi" if (avail and (mkt.get("blended_roi_pct") or 0) <= 20.0) else ("descriptive_available" if avail else "insufficient_data")
            miss = [] if avail else [mkt.get("reason") or "insufficient_campaigns"]
            miss.append("causal_sales_lift")
            recs = [{"action": "Run isolated M8.2 campaign budget simulation before adjusting spend", "priority": "medium"}] if avail else []
            contribs.append({
                "agent_key": "marketing",
                "domain": "marketing",
                "status": "AVAILABLE" if avail else "PARTIAL",
                "signal_direction": direction,
                "confidence": 40.0 if avail else 20.0,  # always conservative: non-causal descriptive data
                "summary": f"Descriptive outlook: {mkt['campaign_count']} outlet-specific campaign(s), ROI={mkt.get('blended_roi_pct')}%." if avail else mkt["reason"],
                "recommendations": recs,
                "evidence_refs": [f"marketing:campaigns={mkt['campaign_count']}"],
                "assumptions": ["Excludes network-wide campaigns; non-causal historical attribution only."],
                "missing_data": miss,
                "data_timestamp": now,
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "error_message": None,
            })
            signals["marketing"] = {"status": "AVAILABLE" if avail else "PARTIAL", **mkt}
        except Exception as exc:
            contribs.append({
                "agent_key": "marketing", "domain": "marketing", "status": "FAILED",
                "signal_direction": "error", "confidence": None, "summary": "Marketing collection failed.",
                "recommendations": [], "evidence_refs": [], "assumptions": [], "missing_data": ["collection_failed"],
                "data_timestamp": now, "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "error_message": f"{type(exc).__name__}: {exc}",
            })
            signals["marketing"] = {"status": "FAILED"}

    # 5. Audit & Operational Risk Agent (reuses M8.2 compute_operational_risk + Audit + ForecastDriftEvent)
    if not enabled_agents.get("audit", False):
        add_unavailable("audit", "risk_and_compliance", "Agent 'audit' is disabled in agent_registry.")
    else:
        t0 = time.perf_counter()
        try:
            risk = compute_operational_risk(db, outlet.id, workforce=wf_data or {}, lookback_days=lookback_days, as_of=as_of)
            open_audits = int(
                db.query(func.count(Audit.id))
                .filter(Audit.outlet_id == outlet.id, Audit.status.in_(["pending", "overdue"]))
                .scalar() or 0
            )
            active_drifts = int(
                db.query(func.count(ForecastDriftEvent.id))
                .filter(ForecastDriftEvent.outlet_id == outlet.id, ForecastDriftEvent.status == "active")
                .scalar() or 0
            )
            direction = "elevated_risk" if risk["risk_level"] in ("HIGH", "CRITICAL") else "normal"
            recs = [{"action": "Prioritize risk mitigation & open compliance resolution", "priority": "high"}] if direction == "elevated_risk" or open_audits > 0 else []
            contribs.append({
                "agent_key": "audit",
                "domain": "risk_and_compliance",
                "status": "AVAILABLE",
                "signal_direction": direction,
                "confidence": risk["data_completeness"],
                "summary": f"Composite risk={risk['composite_risk_score']} ({risk['risk_level']}, {risk['data_completeness']}% complete); open_audits={open_audits}; active_drifts={active_drifts}.",
                "recommendations": recs,
                "evidence_refs": [f"composite_risk:{risk['risk_level']}", f"audits:open={open_audits}", f"forecast_drift:active={active_drifts}"],
                "assumptions": ["Missing risk signals excluded via proportional renormalization."],
                "missing_data": [s["signal"] for s in risk["signals"] if s["availability"] != "available"],
                "data_timestamp": now,
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "error_message": None,
            })
            signals["audit"] = {
                "status": "AVAILABLE",
                "composite_risk_score": risk["composite_risk_score"],
                "risk_level": risk["risk_level"],
                "data_completeness": risk["data_completeness"],
                "open_audits": open_audits,
                "active_drift_count": active_drifts,
            }
        except Exception as exc:
            contribs.append({
                "agent_key": "audit", "domain": "risk_and_compliance", "status": "FAILED",
                "signal_direction": "error", "confidence": None, "summary": "Risk/audit collection failed.",
                "recommendations": [], "evidence_refs": [], "assumptions": [], "missing_data": ["collection_failed"],
                "data_timestamp": now, "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "error_message": f"{type(exc).__name__}: {exc}",
            })
            signals["audit"] = {"status": "FAILED"}

    return contribs, signals, missing_all


def create_strategic_planning_run(
    db: Session,
    *,
    current_user: User,
    allowed_outlet_ids: Optional[list[int]],
    objective_type: str = "balanced",
    objective_text: str,
    title: Optional[str] = None,
    horizon_days: int = 30,
    lookback_days: int = 30,
    requested_outlet_ids: Optional[list[int]] = None,
    region: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    run_orchestration: bool = True,
    weights_override: Optional[dict[str, float]] = None,
) -> tuple[StrategicPlanningRun, bool]:
    """
    Executes a deterministic, idempotent, multi-agent strategic planning run.
    Returns `(run, created)` where `created=False` denotes an idempotent replay.
    """
    norm_idem = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    if norm_idem:
        existing = db.query(StrategicPlanningRun).filter(StrategicPlanningRun.idempotency_key == norm_idem).first()
        if existing:
            ensure_planning_run_accessible(existing, allowed_outlet_ids)
            return existing, False

    if current_user.role.name == "regional_manager" and region and region != current_user.region:
        raise StrategicPlanningForbiddenError("Regional managers cannot run strategic planning outside their region.")

    try:
        outlets = resolve_authorized_outlets(
            db, allowed_outlet_ids, requested_outlet_ids=requested_outlet_ids, region=region, include_inactive=False
        )
    except BenchmarkingForbiddenError as exc:
        raise StrategicPlanningForbiddenError(str(exc))

    if not outlets:
        raise StrategicPlanningError("No authorized active outlets found.")
    if len(outlets) > MAX_OUTLETS_PER_RUN:
        raise StrategicPlanningError(f"Scope exceeds max {MAX_OUTLETS_PER_RUN} outlets per strategic planning run.")

    weights, weights_ver = normalize_weights(weights_override)
    ensure_agents_seeded(db)
    agent_rows = db.query(AgentRecord).filter(AgentRecord.key.in_(PARTICIPATING_AGENT_KEYS)).all()
    enabled_agents = {a.key: bool(a.is_enabled) for a in agent_rows}

    if len(outlets) == 1:
        scope_type = "single_outlet"
    elif requested_outlet_ids:
        scope_type = "custom"
    elif region or current_user.role.name == "regional_manager":
        scope_type = "region"
    else:
        scope_type = "network"

    eff_region = region or (current_user.region if current_user.role.name == "regional_manager" else None)
    outlet_ids = [o.id for o in outlets]
    outlet_id_set = set(outlet_ids)

    # Link latest authorized M8.1 benchmark & M8.2 optimization runs (strictly within caller scope!)
    bm_run: Optional[BenchmarkRun] = None
    bm_scores: dict[int, BenchmarkOutletScore] = {}
    for br in db.query(BenchmarkRun).order_by(BenchmarkRun.created_at.desc(), BenchmarkRun.id.desc()).limit(10).all():
        br_set = set(br.outlet_ids_json or [])
        if allowed_outlet_ids is not None and not br_set.issubset(set(allowed_outlet_ids)):
            continue
        if br_set & outlet_id_set:
            bm_run = br
            for s in db.query(BenchmarkOutletScore).filter(BenchmarkOutletScore.run_id == br.id).all():
                if s.outlet_id in outlet_id_set:
                    bm_scores[s.outlet_id] = s
            break

    opt_run: Optional[BusinessOptimizationRun] = None
    for opr in db.query(BusinessOptimizationRun).order_by(BusinessOptimizationRun.created_at.desc(), BusinessOptimizationRun.id.desc()).limit(10).all():
        opr_set = set(opr.outlet_ids_json or [])
        if allowed_outlet_ids is not None and not opr_set.issubset(set(allowed_outlet_ids)):
            continue
        if opr_set & outlet_id_set:
            opt_run = opr
            break

    run = StrategicPlanningRun(
        run_uid=_uid("spr"),
        idempotency_key=norm_idem,
        title=title or f"{OBJECTIVE_LABELS.get(objective_type, 'Strategic Plan')} ({date.today().isoformat()})",
        objective_type=objective_type,
        objective_text=objective_text.strip(),
        scope_type=scope_type,
        region=eff_region,
        outlet_ids_json=outlet_ids,
        horizon_days=horizon_days,
        lookback_days=lookback_days,
        methodology_version=METHODOLOGY_VERSION,
        weights_version=weights_ver,
        weights_snapshot_json=weights,
        status="COORDINATING",
        participating_agents_json=list(PARTICIPATING_AGENT_KEYS),
        benchmark_run_id=bm_run.id if bm_run else None,
        optimization_run_id=opt_run.id if opt_run else None,
        created_by_user_id=current_user.id,
    )
    db.add(run)
    db.flush()

    as_of = date.today()
    any_failed_or_unavail = False
    all_missing: list[str] = []
    status_counts: dict[str, int] = {}
    orch_run_id: Optional[int] = None
    orch_conflicts_by_outlet: dict[int, list[OrchestrationConflict]] = {}

    # Optional real Module 7 OrchestrationCoordinator coordination on primary target outlet
    if run_orchestration and enabled_agents.get("intelligence_orchestrator", False):
        try:
            coordinator = OrchestrationCoordinator()
            target_oid = outlets[0].id if len(outlets) == 1 else None
            orch_run, created = coordinator.create_run(
                db,
                title=f"Strategic Planning Review: {run.run_uid}",
                objective=f"[Module 8.3 {objective_type}] {objective_text[:300]}",
                outlet_id=target_oid,
                network_region=eff_region,
                trigger_type="strategic_planning",
                priority="high" if objective_type in ("revenue_recovery", "risk_reduction") else "medium",
                idempotency_key=f"sp_orch_{run.run_uid}",
                requested_by_user_id=current_user.id,
            )
            if created or orch_run.status == "PLANNED":
                orch_run = coordinator.execute_run(
                    db,
                    orch_run,
                    allowed_outlet_ids=(outlet_ids if current_user.role.name != "admin" else None),
                    actor_user_id=current_user.id,
                    actor_label=current_user.email,
                )
            orch_run_id = orch_run.id
            run.orchestration_run_id = orch_run_id
            for oc in db.query(OrchestrationConflict).filter(OrchestrationConflict.run_id == orch_run.id).all():
                key = oc.outlet_id or 0
                orch_conflicts_by_outlet.setdefault(key, []).append(oc)
            db.add(StrategicAgentContribution(
                contribution_uid=_uid("spc"),
                planning_run_id=run.id,
                agent_key="intelligence_orchestrator",
                outlet_id=target_oid,
                domain="orchestration",
                status="AVAILABLE",
                signal_direction=orch_run.status.lower(),
                confidence=75.0,
                summary=f"Executed Module 7 orchestration {orch_run.run_uid} (status={orch_run.status}).",
                recommendations_json=[],
                evidence_refs_json=[f"orchestration_run:{orch_run.run_uid}"],
                assumptions_json=["Uses deterministic DAG wave execution via OrchestrationCoordinator."],
                missing_data_json=[],
                data_timestamp=datetime.now(timezone.utc),
                duration_ms=0.0,
            ))
            status_counts["AVAILABLE"] = status_counts.get("AVAILABLE", 0) + 1
        except Exception as exc:
            any_failed_or_unavail = True
            db.add(StrategicAgentContribution(
                contribution_uid=_uid("spc"),
                planning_run_id=run.id,
                agent_key="intelligence_orchestrator",
                outlet_id=outlets[0].id if len(outlets) == 1 else None,
                domain="orchestration",
                status="FAILED",
                signal_direction="error",
                confidence=None,
                summary="Module 7 OrchestrationCoordinator execution failed.",
                recommendations_json=[],
                evidence_refs_json=[],
                assumptions_json=[],
                missing_data_json=["orchestration_execution"],
                data_timestamp=datetime.now(timezone.utc),
                error_message=f"{type(exc).__name__}: {exc}",
            ))
            status_counts["FAILED"] = status_counts.get("FAILED", 0) + 1
    elif not enabled_agents.get("intelligence_orchestrator", False):
        any_failed_or_unavail = True
        db.add(StrategicAgentContribution(
            contribution_uid=_uid("spc"),
            planning_run_id=run.id,
            agent_key="intelligence_orchestrator",
            outlet_id=None,
            domain="orchestration",
            status="UNAVAILABLE",
            signal_direction="unavailable",
            confidence=None,
            summary="Agent 'intelligence_orchestrator' is disabled in agent_registry.",
            recommendations_json=[],
            evidence_refs_json=[],
            assumptions_json=[],
            missing_data_json=["agent_disabled:intelligence_orchestrator"],
            data_timestamp=datetime.now(timezone.utc),
        ))
        status_counts["UNAVAILABLE"] = status_counts.get("UNAVAILABLE", 0) + 1

    total_conflicts = 0
    total_plans = 0
    selected_count = 0

    for outlet in outlets:
        contribs, signals, miss = _collect_agent_signals_for_outlet(
            db, outlet,
            lookback_days=lookback_days,
            horizon_days=horizon_days,
            as_of=as_of,
            enabled_agents=enabled_agents,
            bm_score=bm_scores.get(outlet.id),
        )
        all_missing.extend(miss)

        avail_cnt = 0
        for c in contribs:
            st = c["status"]
            status_counts[st] = status_counts.get(st, 0) + 1
            if st in ("AVAILABLE", "PARTIAL"):
                avail_cnt += 1
            if st in ("FAILED", "UNAVAILABLE"):
                any_failed_or_unavail = True
            db.add(StrategicAgentContribution(
                contribution_uid=_uid("spc"),
                planning_run_id=run.id,
                agent_key=c["agent_key"],
                outlet_id=outlet.id,
                domain=c["domain"],
                status=st,
                signal_direction=c["signal_direction"],
                confidence=c["confidence"],
                summary=c["summary"],
                recommendations_json=c["recommendations"],
                evidence_refs_json=c["evidence_refs"],
                assumptions_json=c["assumptions"],
                missing_data_json=c["missing_data"],
                data_timestamp=c["data_timestamp"],
                duration_ms=c["duration_ms"],
                error_message=c["error_message"],
            ))

        detected_conflicts = detect_strategic_conflicts(
            outlet_id=outlet.id,
            outlet_label=outlet.name,
            signals=signals,
            horizon_days=horizon_days,
        )
        # Merge linked M7 orchestration conflicts without silent discarding
        for oc in orch_conflicts_by_outlet.get(outlet.id, []) + (orch_conflicts_by_outlet.get(0, []) if len(outlets) == 1 else []):
            detected_conflicts.append({
                "outlet_id": outlet.id,
                "conflict_category": "operational_conflict",
                "severity": oc.severity if oc.severity in ("low", "medium", "high", "critical") else "high",
                "status": "NEEDS_HUMAN_REVIEW" if oc.requires_human_review else "DETECTED",
                "involved_agents": list(oc.involved_agents_json or []),
                "conflicting_recommendations": [],
                "evidence_refs": [f"orchestration_conflict:{oc.conflict_uid}"],
                "title": f"[M7] {oc.title}",
                "description": oc.description,
                "requires_human_intervention": bool(oc.requires_human_review),
                "orchestration_conflict_id": oc.id,
            })

        for cf in detected_conflicts:
            cuid = _uid("spcf")
            cf["conflict_uid"] = cuid
            db.add(StrategicPlanningConflict(
                conflict_uid=cuid,
                planning_run_id=run.id,
                outlet_id=cf["outlet_id"],
                conflict_category=cf["conflict_category"],
                severity=cf["severity"],
                status=cf["status"],
                involved_agents_json=cf["involved_agents"],
                conflicting_recommendations_json=cf["conflicting_recommendations"],
                evidence_refs_json=cf["evidence_refs"],
                title=cf["title"][:240],
                description=cf["description"],
                requires_human_intervention=cf["requires_human_intervention"],
                orchestration_conflict_id=cf.get("orchestration_conflict_id"),
            ))
            total_conflicts += 1

        candidates = build_candidate_strategies(
            objective_type=objective_type,
            outlet_id=outlet.id,
            outlet_label=outlet.name,
            signals=signals,
            conflicts=detected_conflicts,
            weights=weights,
            horizon_days=horizon_days,
            available_agents=avail_cnt,
            total_agents=5,
        )
        expires_at = datetime.now(timezone.utc) + timedelta(days=min(30, horizon_days))
        for cand in candidates:
            db.add(StrategicPlan(
                plan_uid=_uid("sp"),
                planning_run_id=run.id,
                outlet_id=outlet.id,
                strategy_key=cand["strategy_key"],
                title=cand["title"][:240],
                objective_type=objective_type,
                summary=cand["summary"],
                is_candidate=True,
                is_selected=cand["is_selected"],
                rank=cand["rank"],
                status="DRAFT",
                initiatives_json=cand["initiatives"],
                expected_outcome_json=cand["expected_outcome"],
                evidence_refs_json=list({r for c in contribs for r in c["evidence_refs"]}),
                assumptions_json=list({a for c in contribs for a in c["assumptions"]}),
                uncertainty_note=(
                    "Estimates and scores are strictly advisory. Budget caps, supplier lead times, "
                    "and causal marketing lift are unavailable in the current schema."
                ),
                resource_requirements_json=cand["resource_requirements"],
                financial_implications_json=cand["financial_implications"],
                constraints_json=cand["constraints"],
                hard_constraints_passed=cand["hard_constraints_passed"],
                constraint_violations_json=cand["constraint_violations"],
                unknown_constraints_json=cand["unknown_constraints"],
                evaluation_scores_json=cand["evaluation_scores"],
                weighted_score=cand["weighted_score"],
                confidence_level=cand["confidence_level"],
                execution_complexity=cand["execution_complexity"],
                operational_risk_level=cand["operational_risk_level"],
                horizon_days=horizon_days,
                dependencies_json=cand["dependencies"],
                conflict_uids_json=cand["conflict_uids"],
                expires_at=expires_at,
            ))
            total_plans += 1
            if cand["is_selected"]:
                selected_count += 1

    run.status = "PARTIAL" if any_failed_or_unavail else "COMPLETED"
    run.agent_summary_json = {
        "contribution_status_counts": status_counts,
        "conflict_count": total_conflicts,
        "candidate_plan_count": total_plans,
        "selected_plan_count": selected_count,
        "outlet_count": len(outlets),
    }
    run.missing_inputs_json = sorted(set(all_missing))[:50]
    run.limitations_json = [
        "Budget limits, supplier lead times, and GL operating expenses are absent from schema; marked UNKNOWN rather than unlimited.",
        "Marketing ROI outlook is descriptive only; causal lift is never claimed.",
        "No strategic plan may execute operational mutations without human approval through Module 7 approval_requests.",
        "All strategy comparisons use isolated simulation_only records without mutating business tables.",
    ]

    record_audit_event(
        db,
        entity_type="strategic_planning_run",
        entity_id=run.id,
        event_name="strategic_planning.run_completed",
        actor_type="user",
        actor_label=current_user.email,
        actor_user_id=current_user.id,
        outlet_id=outlets[0].id if len(outlets) == 1 else None,
        reason=f"Coordinated strategic planning ({objective_type}) across {len(outlets)} outlet(s): {total_plans} candidates, {total_conflicts} conflicts, status={run.status}.",
        metadata={"run_uid": run.run_uid, "weights_version": weights_ver, "orchestration_run_id": orch_run_id},
    )
    db.commit()
    db.refresh(run)
    return run, True


def resolve_planning_conflict(
    db: Session,
    *,
    conflict_id: int,
    reviewer: User,
    allowed_outlet_ids: Optional[list[int]],
    resolution_method: str,
    final_resolution: str,
) -> StrategicPlanningConflict:
    q = db.query(StrategicPlanningConflict).filter(StrategicPlanningConflict.id == conflict_id)
    if db.get_bind().dialect.name == "postgresql":
        q = q.with_for_update()
    conflict = q.first()
    if not conflict:
        raise StrategicPlanningError("Conflict not found.")
    run = db.query(StrategicPlanningRun).filter(StrategicPlanningRun.id == conflict.planning_run_id).first()
    ensure_planning_run_accessible(run, allowed_outlet_ids)
    if conflict.status == "RESOLVED":
        raise StrategicPlanningConflictError("Conflict is already resolved.")

    conflict.status = "RESOLVED"
    conflict.resolution_method = resolution_method
    conflict.final_resolution = final_resolution.strip()
    conflict.requires_human_intervention = False
    conflict.resolved_by_user_id = reviewer.id
    conflict.resolved_at = datetime.now(timezone.utc)

    record_audit_event(
        db,
        entity_type="strategic_planning_conflict",
        entity_id=conflict.id,
        event_name="strategic_planning.conflict_resolved",
        actor_type="user",
        actor_label=reviewer.email,
        actor_user_id=reviewer.id,
        outlet_id=conflict.outlet_id,
        reason=f"Resolved '{conflict.conflict_category}' via '{resolution_method}': {conflict.final_resolution[:200]}",
        metadata={"conflict_uid": conflict.conflict_uid, "planning_run_id": run.id},
    )
    db.commit()
    db.refresh(conflict)
    return conflict


def submit_plan_for_approval(
    db: Session,
    *,
    plan_id: int,
    current_user: User,
    allowed_outlet_ids: Optional[list[int]],
) -> tuple[StrategicPlan, ApprovalRequest, bool]:
    plan = db.query(StrategicPlan).filter(StrategicPlan.id == plan_id).first()
    if not plan:
        raise StrategicPlanningError("Strategic plan not found.")
    run = db.query(StrategicPlanningRun).filter(StrategicPlanningRun.id == plan.planning_run_id).first()
    ensure_plan_accessible(plan, run, allowed_outlet_ids)

    # Check expiry first
    now = datetime.now(timezone.utc)
    if plan.expires_at and now >= _as_utc(plan.expires_at) and plan.status in ("DRAFT", "UNDER_REVIEW"):
        plan.status = "EXPIRED"
        db.commit()
        raise StrategicPlanningConflictError("Strategic plan has expired and cannot be submitted.")

    # Idempotent replay if already submitted with an ApprovalRequest
    if plan.status == "UNDER_REVIEW" and plan.approval_request_id:
        existing_req = db.query(ApprovalRequest).filter(ApprovalRequest.id == plan.approval_request_id).first()
        if existing_req:
            return plan, existing_req, False

    _validate_plan_transition(plan.status, "UNDER_REVIEW")

    req, created = create_approval_request(
        db,
        title=f"Strategic Plan: {plan.title}"[:250],
        description=f"Objective={plan.objective_type}; score={plan.weighted_score}; hard_constraints_passed={plan.hard_constraints_passed}. {plan.summary}",
        request_type="strategic_plan_approval",
        requested_by=current_user.id,
        outlet_id=plan.outlet_id,
        risk_class="approval_required",
        severity="high" if (not plan.hard_constraints_passed or plan.operational_risk_level in ("HIGH", "CRITICAL")) else "medium",
        payload_snapshot={
            "plan_uid": plan.plan_uid,
            "strategy_key": plan.strategy_key,
            "hard_constraints_passed": plan.hard_constraints_passed,
            "constraint_violations": plan.constraint_violations_json,
            "weighted_score": float(plan.weighted_score) if plan.weighted_score is not None else None,
            "initiatives_count": len(plan.initiatives_json or []),
        },
        idempotency_key=f"sp_approval_{plan.plan_uid}",
        auto_submit=True,
    )
    plan.approval_request_id = req.id
    plan.status = "UNDER_REVIEW"
    plan.submitted_by_user_id = current_user.id
    plan.submitted_at = now

    record_audit_event(
        db,
        entity_type="strategic_plan",
        entity_id=plan.id,
        event_name="strategic_planning.plan_submitted_for_approval",
        actor_type="user",
        actor_label=current_user.email,
        actor_user_id=current_user.id,
        outlet_id=plan.outlet_id,
        reason=f"Submitted plan {plan.plan_uid} to approval_requests ({req.request_number}).",
        metadata={"approval_request_id": req.id},
    )
    db.commit()
    db.refresh(plan)
    return plan, req, created


def decide_strategic_plan(
    db: Session,
    *,
    plan_id: int,
    reviewer: User,
    allowed_outlet_ids: Optional[list[int]],
    decision: str,
    comments: Optional[str] = None,
) -> tuple[StrategicPlan, ApprovalRequest]:
    plan = db.query(StrategicPlan).filter(StrategicPlan.id == plan_id).first()
    if not plan:
        raise StrategicPlanningError("Strategic plan not found.")
    run = db.query(StrategicPlanningRun).filter(StrategicPlanningRun.id == plan.planning_run_id).first()
    ensure_plan_accessible(plan, run, allowed_outlet_ids)

    if plan.status != "UNDER_REVIEW" or not plan.approval_request_id:
        raise StrategicPlanningConflictError(f"Plan in status '{plan.status}' is not awaiting approval.")

    now = datetime.now(timezone.utc)
    if plan.expires_at and now >= _as_utc(plan.expires_at):
        plan.status = "EXPIRED"
        db.commit()
        raise StrategicPlanningConflictError("Strategic plan has expired and cannot be approved or rejected.")

    try:
        req = decide_approval_request(
            db, plan.approval_request_id, user=reviewer, decision=decision, comments=comments
        )
    except ApprovalPermissionError as exc:
        raise StrategicPlanningForbiddenError(str(exc))
    except ApprovalTransitionError as exc:
        raise StrategicPlanningConflictError(str(exc))
    except ApprovalError as exc:
        raise StrategicPlanningError(str(exc))

    if req.status == "approved":
        plan.status = "APPROVED"
        plan.decided_by_user_id = reviewer.id
        plan.decided_at = now
        plan.decision_reason = comments
    elif req.status == "rejected":
        plan.status = "REJECTED"
        plan.decided_by_user_id = reviewer.id
        plan.decided_at = now
        plan.decision_reason = comments

    record_audit_event(
        db,
        entity_type="strategic_plan",
        entity_id=plan.id,
        event_name=f"strategic_planning.plan_{plan.status.lower()}",
        actor_type="user",
        actor_label=reviewer.email,
        actor_user_id=reviewer.id,
        outlet_id=plan.outlet_id,
        reason=comments or f"Decision={decision} via approval_requests ({req.request_number}).",
        metadata={"approval_request_id": req.id, "approval_status": req.status},
    )
    db.commit()
    db.refresh(plan)
    return plan, req


def record_plan_outcome(
    db: Session,
    *,
    plan_id: int,
    actor: User,
    allowed_outlet_ids: Optional[list[int]],
    execution_confirmed: bool,
    observed_summary: str,
    actual_metrics: dict[str, Any],
    lessons_learned: Optional[str] = None,
) -> StrategicPlan:
    plan = db.query(StrategicPlan).filter(StrategicPlan.id == plan_id).first()
    if not plan:
        raise StrategicPlanningError("Strategic plan not found.")
    run = db.query(StrategicPlanningRun).filter(StrategicPlanningRun.id == plan.planning_run_id).first()
    ensure_plan_accessible(plan, run, allowed_outlet_ids)
    if plan.status not in ("APPROVED", "COMPLETED"):
        raise StrategicPlanningConflictError("Outcomes can only be recorded for APPROVED or COMPLETED plans.")

    # Never treat approval as execution, and never claim causal improvement!
    plan.outcome_evaluation_json = {
        "approval_state": plan.status,
        "execution_confirmed": bool(execution_confirmed),
        "observed_summary": observed_summary.strip(),
        "expected_outcome": plan.expected_outcome_json,
        "actual_metrics": actual_metrics,
        "causal_attribution": "unverified_observational_only",
        "attribution_limitation": "Multiple operational and external factors may explain observed changes; causality is not claimed.",
        "lessons_learned": (lessons_learned or "").strip() or None,
        "recorded_by_user_id": actor.id,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
    }
    if execution_confirmed and plan.status == "APPROVED":
        plan.status = "COMPLETED"
        plan.completed_at = datetime.now(timezone.utc)

    record_audit_event(
        db,
        entity_type="strategic_plan",
        entity_id=plan.id,
        event_name="strategic_planning.outcome_recorded",
        actor_type="user",
        actor_label=actor.email,
        actor_user_id=actor.id,
        outlet_id=plan.outlet_id,
        reason=f"Recorded outcome (execution_confirmed={execution_confirmed}) without causal claim.",
        metadata={"plan_uid": plan.plan_uid},
    )
    db.commit()
    db.refresh(plan)
    return plan


def run_strategic_scenario_comparison(
    db: Session,
    *,
    current_user: User,
    allowed_outlet_ids: Optional[list[int]],
    outlet_id: int,
    workforce_headcount_delta: int = 0,
    workforce_attendance_target_pct: float = 90.0,
    inventory_stock_adj_qty: int = 0,
    inventory_reorder_delta_pct: float = 0.0,
    campaign_budget_multiplier: Optional[float] = None,
) -> dict[str, Any]:
    """
    Reuses Module 8.2 `run_isolated_simulation` (`scenario_simulations`,
    `is_simulation_only=True`). Zero mutation to business tables.
    """
    results: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []

    for stype, sname, inputs in [
        ("workforce", "SP Workforce Scenario", {"headcount_delta": workforce_headcount_delta, "attendance_target_pct": workforce_attendance_target_pct}),
        ("inventory_reorder", "SP Inventory Scenario", {"stock_adjustment_qty": inventory_stock_adj_qty, "reorder_threshold_delta_pct": inventory_reorder_delta_pct}),
    ]:
        try:
            sim = run_isolated_simulation(
                db, current_user=current_user, allowed_outlet_ids=allowed_outlet_ids,
                outlet_id=outlet_id, scenario_type=stype, scenario_name=sname, inputs=inputs,
            )
            results.append({
                "id": sim.id,
                "simulation_uid": sim.simulation_uid,
                "scenario_type": sim.scenario_type,
                "baseline_metrics": sim.baseline_metrics_json,
                "scenario_metrics": sim.scenario_metrics_json,
                "assumptions": sim.assumptions_json,
                "uncertainty_note": sim.uncertainty_note,
                "is_simulation_only": sim.is_simulation_only,
            })
        except PermissionError as exc:
            raise StrategicPlanningForbiddenError(str(exc))
        except ValueError as exc:
            skipped.append({"scenario_type": stype, "reason": str(exc)})

    if campaign_budget_multiplier is not None:
        try:
            sim = run_isolated_simulation(
                db, current_user=current_user, allowed_outlet_ids=allowed_outlet_ids,
                outlet_id=outlet_id, scenario_type="campaign_budget", scenario_name="SP Marketing Scenario",
                inputs={"budget_multiplier": campaign_budget_multiplier},
            )
            results.append({
                "id": sim.id,
                "simulation_uid": sim.simulation_uid,
                "scenario_type": sim.scenario_type,
                "baseline_metrics": sim.baseline_metrics_json,
                "scenario_metrics": sim.scenario_metrics_json,
                "assumptions": sim.assumptions_json,
                "uncertainty_note": sim.uncertainty_note,
                "is_simulation_only": sim.is_simulation_only,
            })
        except PermissionError as exc:
            raise StrategicPlanningForbiddenError(str(exc))
        except ValueError as exc:
            skipped.append({"scenario_type": "campaign_budget", "reason": str(exc)})

    return {
        "outlet_id": outlet_id,
        "simulation_only": True,
        "production_records_modified": False,
        "scenarios": results,
        "skipped": skipped,
    }
