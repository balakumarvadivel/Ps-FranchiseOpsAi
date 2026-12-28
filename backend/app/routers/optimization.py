"""
Module 8.2 — Predictive Business Optimization REST API
------------------------------------------------------
Prefix: /api/v1/optimization

Reuses Module 5 forecasts/governance/scenarios/outcomes, Module 7 orchestration
& audit logs, and Module 8.1 benchmarking. All routes enforce JWT auth and
fail-closed outlet-level authorization (`scoped_outlet_ids`).
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, require_role, scoped_outlet_ids
from app.database import get_db
from app.models.optimization import BusinessOptimizationRun
from app.models.predictive import ScenarioSimulation
from app.models.user import Outlet, User
from app.schemas.optimization import (
    OptimizationRunCreate,
    OptimizationRunDetailOut,
    OptimizationRunSummaryOut,
    OptimizationScenarioCreate,
    OptimizationScenarioOut,
)
from app.services.optimization.engine import (
    OptimizationError,
    OptimizationForbiddenError,
    ensure_run_accessible,
    get_governance_summary,
    materialize_recommendations,
    run_isolated_simulation,
    run_optimization_assessment,
    trigger_optimization_orchestration,
)
from app.services.optimization.workforce_risk import (
    compute_operational_risk,
    forecast_workforce_for_outlet,
)

router = APIRouter(prefix="/api/v1/optimization", tags=["Predictive Optimization"])


def _get_authorized_run(db: Session, run_id: int, current_user: User) -> BusinessOptimizationRun:
    run = db.query(BusinessOptimizationRun).filter(BusinessOptimizationRun.id == run_id).first()
    if not run:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Optimization run not found")
    try:
        ensure_run_accessible(run, scoped_outlet_ids(current_user, db))
    except OptimizationForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    return run


def _ensure_outlet_access(db: Session, outlet_id: int, current_user: User) -> Outlet:
    allowed = scoped_outlet_ids(current_user, db)
    if allowed is not None and outlet_id not in set(allowed):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
    outlet = db.query(Outlet).filter(Outlet.id == outlet_id).first()
    if not outlet:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Outlet not found")
    return outlet


@router.get("/overview")
def get_optimization_overview(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    runs = db.query(BusinessOptimizationRun).order_by(BusinessOptimizationRun.created_at.desc(), BusinessOptimizationRun.id.desc()).all()
    if allowed is not None:
        aset = set(allowed)
        runs = [r for r in runs if (r.outlet_ids_json or []) and set(r.outlet_ids_json).issubset(aset)]
    latest = runs[0] if runs else None
    gov = get_governance_summary(db, allowed)
    return {
        "total_runs": len(runs),
        "latest_run": OptimizationRunSummaryOut.model_validate(latest).model_dump() if latest else None,
        "active_drift_count": len(gov["active_drift_events"]),
        "governance_decisions_count": len(gov["governance_decisions"]),
        "outcome_tracking": gov["outcome_tracking"],
        "models": [
            {"id": "module5_sales_forecast", "role": "Revenue & sales forecasting (reused from Module 5)"},
            {"id": "module5_inventory_demand", "role": "Demand & stockout risk (reused from Module 5)"},
            {"id": "workforce_ses_v1.0", "role": "Daily attendance forecast + naive baseline backtest"},
            {"id": "composite_risk_v1.0", "role": "Multi-domain operational risk (renormalized over available signals)"},
            {"id": "marketing_descriptive_v1.0", "role": "Outlet-specific campaign ROI outlook (non-causal)"},
        ],
    }


@router.post("/runs", response_model=OptimizationRunDetailOut, status_code=status.HTTP_201_CREATED)
def create_optimization_run(
    payload: OptimizationRunCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    try:
        return run_optimization_assessment(
            db,
            current_user=current_user,
            allowed_outlet_ids=allowed,
            horizon_days=payload.horizon_days,
            lookback_days=payload.lookback_days,
            requested_outlet_ids=payload.outlet_ids,
            region=payload.region,
            title=payload.title,
        )
    except OptimizationForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except OptimizationError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.get("/runs", response_model=list[OptimizationRunSummaryOut])
def list_optimization_runs(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    runs = db.query(BusinessOptimizationRun).order_by(BusinessOptimizationRun.created_at.desc(), BusinessOptimizationRun.id.desc()).all()
    if allowed is not None:
        aset = set(allowed)
        runs = [r for r in runs if (r.outlet_ids_json or []) and set(r.outlet_ids_json).issubset(aset)]
    return runs[offset: offset + limit]


@router.get("/runs/{run_id}", response_model=OptimizationRunDetailOut)
def get_optimization_run(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return _get_authorized_run(db, run_id, current_user)


@router.get("/outlets/{outlet_id}/workforce-forecast")
def get_outlet_workforce_forecast(
    outlet_id: int,
    lookback_days: int = Query(30, ge=7, le=365),
    horizon_days: int = Query(14, ge=1, le=90),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _ensure_outlet_access(db, outlet_id, current_user)
    return forecast_workforce_for_outlet(db, outlet_id, lookback_days=lookback_days, horizon_days=horizon_days)


@router.get("/outlets/{outlet_id}/risk")
def get_outlet_risk(
    outlet_id: int,
    lookback_days: int = Query(30, ge=7, le=365),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _ensure_outlet_access(db, outlet_id, current_user)
    wf = forecast_workforce_for_outlet(db, outlet_id, lookback_days=lookback_days, horizon_days=14)
    return compute_operational_risk(db, outlet_id, workforce=wf, lookback_days=lookback_days)


@router.post(
    "/runs/{run_id}/materialize-recommendations",
    dependencies=[Depends(require_role("admin", "regional_manager"))],
)
def materialize_run_recommendations(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = _get_authorized_run(db, run_id, current_user)
    return materialize_recommendations(db, run, current_user)


@router.post(
    "/runs/{run_id}/orchestrate",
    dependencies=[Depends(require_role("admin", "regional_manager"))],
)
def orchestrate_optimization_run(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = _get_authorized_run(db, run_id, current_user)
    return trigger_optimization_orchestration(db, run, current_user)


@router.post("/scenarios/simulate", response_model=OptimizationScenarioOut, status_code=status.HTTP_201_CREATED)
def simulate_scenario(
    payload: OptimizationScenarioCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    try:
        return run_isolated_simulation(
            db,
            current_user=current_user,
            allowed_outlet_ids=allowed,
            outlet_id=payload.outlet_id,
            scenario_type=payload.scenario_type,
            scenario_name=payload.scenario_name,
            inputs=payload.inputs,
        )
    except OptimizationForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except OptimizationError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.get("/scenarios", response_model=list[OptimizationScenarioOut])
def list_scenarios(
    outlet_id: Optional[int] = Query(None),
    limit: int = Query(25, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id is not None and allowed is not None and outlet_id not in set(allowed):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
    q = db.query(ScenarioSimulation).filter(
        ScenarioSimulation.scenario_type.in_(["workforce", "inventory_reorder", "campaign_budget"])
    )
    if allowed is not None:
        q = q.filter(ScenarioSimulation.outlet_id.in_(allowed))
    if outlet_id is not None:
        q = q.filter(ScenarioSimulation.outlet_id == outlet_id)
    return q.order_by(ScenarioSimulation.created_at.desc(), ScenarioSimulation.id.desc()).limit(limit).all()


@router.get("/governance")
def get_optimization_governance(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_governance_summary(db, scoped_outlet_ids(current_user, db))
