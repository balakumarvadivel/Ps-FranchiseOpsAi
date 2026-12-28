"""
Module 8.3 — Multi-Agent Strategic Planning REST API
-----------------------------------------------------
Prefix: /api/v1/strategic-planning

All endpoints enforce JWT authentication, RBAC (`require_role`), and fail-closed
outlet/region isolation (`scoped_outlet_ids`). Never executes business mutations.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, require_role, scoped_outlet_ids
from app.database import get_db
from app.models.strategic_planning import (
    StrategicAgentContribution,
    StrategicPlan,
    StrategicPlanningConflict,
    StrategicPlanningRun,
)
from app.models.user import User
from app.schemas.strategic_planning import (
    ConflictResolveRequest,
    StrategicPlanApprovalDecision,
    StrategicPlanOut,
    StrategicPlanOutcomeRecord,
    StrategicPlanningConflictOut,
    StrategicPlanningRunCreate,
    StrategicPlanningRunSummaryOut,
    StrategicAgentContributionOut,
    StrategicScenarioCompareRequest,
)
from app.services.strategic_planning.engine import (
    MAX_OUTLETS_PER_RUN,
    PARTICIPATING_AGENT_KEYS,
    StrategicPlanningConflictError,
    StrategicPlanningError,
    StrategicPlanningForbiddenError,
    create_strategic_planning_run,
    decide_strategic_plan,
    ensure_plan_accessible,
    ensure_planning_run_accessible,
    record_plan_outcome,
    resolve_planning_conflict,
    run_strategic_scenario_comparison,
    submit_plan_for_approval,
)
from app.services.strategic_planning.evaluation import (
    DEFAULT_WEIGHTS,
    DEFAULT_WEIGHTS_VERSION,
    METHODOLOGY_VERSION,
    OBJECTIVE_LABELS,
)

router = APIRouter(prefix="/api/v1/strategic-planning", tags=["Strategic Planning"])


def _get_run_or_err(db: Session, run_id: int, current_user: User) -> StrategicPlanningRun:
    run = db.query(StrategicPlanningRun).filter(StrategicPlanningRun.id == run_id).first()
    if not run:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Strategic planning run not found")
    try:
        ensure_planning_run_accessible(run, scoped_outlet_ids(current_user, db))
    except StrategicPlanningForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    return run


@router.get("/methodology")
def get_methodology(current_user: User = Depends(get_current_user)):
    return {
        "methodology_version": METHODOLOGY_VERSION,
        "weights_version": DEFAULT_WEIGHTS_VERSION,
        "default_weights": DEFAULT_WEIGHTS,
        "objectives": OBJECTIVE_LABELS,
        "hard_constraints": [
            "inventory_readiness",
            "workforce_capacity",
            "operational_risk_ceiling",
            "marketing_evidence",
            "comparability_check",
            "budget_availability (UNKNOWN unless GL budget exists)",
        ],
        "conflict_categories": [
            "resource_conflict",
            "financial_constraint",
            "operational_conflict",
            "forecast_disagreement",
            "timeline_conflict",
            "evidence_conflict",
        ],
        "plan_lifecycle": [
            "DRAFT", "UNDER_REVIEW", "APPROVED", "REJECTED", "EXPIRED", "SUPERSEDED", "COMPLETED",
        ],
        "notes": [
            "Missing dimensions are renormalized over available signals and never converted to zero.",
            "Hard constraints are enforced before strategy ranking and selection.",
            "All plans are strictly advisory; execution requires Module 7 approval_requests.",
        ],
    }


@router.get("/capabilities")
def get_capabilities(current_user: User = Depends(get_current_user)):
    return {
        "participating_agents": list(PARTICIPATING_AGENT_KEYS),
        "max_outlets_per_run": MAX_OUTLETS_PER_RUN,
        "reused_modules": [
            "Module 5 (Sales/Inventory forecasts, drift, scenarios, outcomes)",
            "Module 7 (AgentRegistry, OrchestrationCoordinator, ApprovalEngine, AuditTrail, Learning)",
            "Module 8.1 (Cross-Outlet Benchmarking & comparability)",
            "Module 8.2 (Workforce SES backtest, composite risk, descriptive marketing, isolated simulations)",
        ],
        "simulation_only": True,
        "autonomous_execution_enabled": False,
    }


@router.post("/runs", response_model=StrategicPlanningRunSummaryOut, status_code=status.HTTP_201_CREATED)
def create_run(
    payload: StrategicPlanningRunCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    try:
        run, _ = create_strategic_planning_run(
            db,
            current_user=current_user,
            allowed_outlet_ids=allowed,
            objective_type=payload.objective_type,
            objective_text=payload.objective_text,
            title=payload.title,
            horizon_days=payload.horizon_days,
            lookback_days=payload.lookback_days,
            requested_outlet_ids=payload.outlet_ids,
            region=payload.region,
            idempotency_key=payload.idempotency_key,
            run_orchestration=payload.run_orchestration,
            weights_override=(payload.weights.model_dump() if payload.weights else None),
        )
        return run
    except StrategicPlanningForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except StrategicPlanningError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.get("/runs", response_model=list[StrategicPlanningRunSummaryOut])
def list_runs(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    runs = db.query(StrategicPlanningRun).order_by(StrategicPlanningRun.created_at.desc(), StrategicPlanningRun.id.desc()).all()
    if allowed is not None:
        aset = set(allowed)
        runs = [r for r in runs if (r.outlet_ids_json or []) and set(r.outlet_ids_json).issubset(aset)]
    return runs[offset: offset + limit]


@router.get("/runs/{run_id}", response_model=StrategicPlanningRunSummaryOut)
def get_run(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return _get_run_or_err(db, run_id, current_user)


@router.get("/runs/{run_id}/contributions", response_model=list[StrategicAgentContributionOut])
def get_run_contributions(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = _get_run_or_err(db, run_id, current_user)
    return (
        db.query(StrategicAgentContribution)
        .filter(StrategicAgentContribution.planning_run_id == run.id)
        .order_by(StrategicAgentContribution.id.asc())
        .all()
    )


@router.get("/runs/{run_id}/conflicts", response_model=list[StrategicPlanningConflictOut])
def get_run_conflicts(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = _get_run_or_err(db, run_id, current_user)
    return (
        db.query(StrategicPlanningConflict)
        .filter(StrategicPlanningConflict.planning_run_id == run.id)
        .order_by(StrategicPlanningConflict.id.asc())
        .all()
    )


@router.post(
    "/conflicts/{conflict_id}/resolve",
    response_model=StrategicPlanningConflictOut,
    dependencies=[Depends(require_role("admin", "regional_manager"))],
)
def resolve_conflict_endpoint(
    conflict_id: int,
    payload: ConflictResolveRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return resolve_planning_conflict(
            db,
            conflict_id=conflict_id,
            reviewer=current_user,
            allowed_outlet_ids=scoped_outlet_ids(current_user, db),
            resolution_method=payload.resolution_method,
            final_resolution=payload.final_resolution,
        )
    except StrategicPlanningForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except StrategicPlanningConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except StrategicPlanningError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.get("/runs/{run_id}/strategies", response_model=list[StrategicPlanOut])
def get_run_strategies(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = _get_run_or_err(db, run_id, current_user)
    return (
        db.query(StrategicPlan)
        .filter(StrategicPlan.planning_run_id == run.id)
        .order_by(StrategicPlan.outlet_id.asc(), StrategicPlan.rank.asc())
        .all()
    )


@router.get("/runs/{run_id}/constraints")
def get_run_constraints(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = _get_run_or_err(db, run_id, current_user)
    plans = db.query(StrategicPlan).filter(StrategicPlan.planning_run_id == run.id).all()
    return {
        "planning_run_id": run.id,
        "plans": [
            {
                "plan_id": p.id,
                "plan_uid": p.plan_uid,
                "strategy_key": p.strategy_key,
                "outlet_id": p.outlet_id,
                "hard_constraints_passed": p.hard_constraints_passed,
                "violations": p.constraint_violations_json,
                "unknown_constraints": p.unknown_constraints_json,
                "constraints": p.constraints_json,
            }
            for p in plans
        ],
    }


@router.get("/plans", response_model=list[StrategicPlanOut])
def list_plans(
    status_filter: Optional[str] = Query(None, alias="status"),
    selected_only: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = db.query(StrategicPlan)
    if status_filter:
        q = q.filter(StrategicPlan.status == status_filter.upper())
    if selected_only:
        q = q.filter(StrategicPlan.is_selected.is_(True))
    plans = q.order_by(StrategicPlan.created_at.desc(), StrategicPlan.id.desc()).all()
    if allowed is not None:
        aset = set(allowed)
        plans = [p for p in plans if p.outlet_id in aset]
    return plans[offset: offset + limit]


@router.get("/plans/{plan_id}", response_model=StrategicPlanOut)
def get_plan(
    plan_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    plan = db.query(StrategicPlan).filter(StrategicPlan.id == plan_id).first()
    if not plan:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Strategic plan not found")
    run = db.query(StrategicPlanningRun).filter(StrategicPlanningRun.id == plan.planning_run_id).first()
    try:
        ensure_plan_accessible(plan, run, scoped_outlet_ids(current_user, db))
    except StrategicPlanningForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    return plan


@router.post("/plans/{plan_id}/submit", response_model=StrategicPlanOut)
def submit_plan(
    plan_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        plan, _, _ = submit_plan_for_approval(
            db, plan_id=plan_id, current_user=current_user, allowed_outlet_ids=scoped_outlet_ids(current_user, db)
        )
        return plan
    except StrategicPlanningForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except StrategicPlanningConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except StrategicPlanningError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.post(
    "/plans/{plan_id}/decision",
    response_model=StrategicPlanOut,
    dependencies=[Depends(require_role("admin", "regional_manager"))],
)
def decide_plan(
    plan_id: int,
    payload: StrategicPlanApprovalDecision,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        plan, _ = decide_strategic_plan(
            db,
            plan_id=plan_id,
            reviewer=current_user,
            allowed_outlet_ids=scoped_outlet_ids(current_user, db),
            decision=payload.decision,
            comments=payload.comments,
        )
        return plan
    except StrategicPlanningForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except StrategicPlanningConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except StrategicPlanningError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.post(
    "/plans/{plan_id}/outcomes",
    response_model=StrategicPlanOut,
    dependencies=[Depends(require_role("admin", "regional_manager"))],
)
def record_outcome(
    plan_id: int,
    payload: StrategicPlanOutcomeRecord,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return record_plan_outcome(
            db,
            plan_id=plan_id,
            actor=current_user,
            allowed_outlet_ids=scoped_outlet_ids(current_user, db),
            execution_confirmed=payload.execution_confirmed,
            observed_summary=payload.observed_summary,
            actual_metrics=payload.actual_metrics,
            lessons_learned=payload.lessons_learned,
        )
    except StrategicPlanningForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except StrategicPlanningConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except StrategicPlanningError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.post("/scenarios/compare")
def compare_scenarios(
    payload: StrategicScenarioCompareRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return run_strategic_scenario_comparison(
            db,
            current_user=current_user,
            allowed_outlet_ids=scoped_outlet_ids(current_user, db),
            outlet_id=payload.outlet_id,
            workforce_headcount_delta=payload.workforce_headcount_delta,
            workforce_attendance_target_pct=payload.workforce_attendance_target_pct,
            inventory_stock_adj_qty=payload.inventory_stock_adj_qty,
            inventory_reorder_delta_pct=payload.inventory_reorder_delta_pct,
            campaign_budget_multiplier=payload.campaign_budget_multiplier,
        )
    except StrategicPlanningForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except StrategicPlanningError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.get("/outcomes")
def list_outcomes(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    plans = db.query(StrategicPlan).filter(StrategicPlan.status.in_(["APPROVED", "COMPLETED"])).order_by(StrategicPlan.updated_at.desc()).limit(50).all()
    if allowed is not None:
        aset = set(allowed)
        plans = [p for p in plans if p.outlet_id in aset]
    return {
        "total": len(plans),
        "outcomes": [
            {
                "plan_id": p.id,
                "plan_uid": p.plan_uid,
                "title": p.title,
                "status": p.status,
                "outlet_id": p.outlet_id,
                "outcome_evaluation": p.outcome_evaluation_json,
            }
            for p in plans
        ],
    }
