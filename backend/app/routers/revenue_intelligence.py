"""
Module 8.4 — Revenue & Profitability Optimization REST API
----------------------------------------------------------
Prefix: /api/v1/revenue-intelligence

All endpoints enforce JWT auth, RBAC, and fail-closed `scoped_outlet_ids`.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, scoped_outlet_ids
from app.database import get_db
from app.models.revenue_intelligence import (
    RevenueAnalysisRun,
    RevenueOpportunity,
    RevenueScenarioEvaluation,
)
from app.models.user import User
from app.schemas.revenue_intelligence import (
    RevenueAnalysisRunCreate,
    RevenueAnalysisRunOut,
    RevenueOpportunityOut,
    RevenueScenarioCreate,
    RevenueScenarioOut,
)
from app.services.revenue_intelligence.calculations import (
    METHODOLOGY_VERSION,
    build_data_availability_matrix,
)
from app.services.revenue_intelligence.engine import (
    RevenueIntelError,
    RevenueIntelForbiddenError,
    ensure_analysis_run_accessible,
    run_revenue_analysis,
    run_revenue_scenario,
)

router = APIRouter(prefix="/api/v1/revenue-intelligence", tags=["Revenue Intelligence"])


def _get_run_or_err(db: Session, run_id: int, current_user: User) -> RevenueAnalysisRun:
    run = db.query(RevenueAnalysisRun).filter(RevenueAnalysisRun.id == run_id).first()
    if not run:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Revenue analysis run not found")
    try:
        ensure_analysis_run_accessible(run, scoped_outlet_ids(current_user, db))
    except RevenueIntelForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    return run


@router.get("/methodology")
def get_methodology(current_user: User = Depends(get_current_user)):
    return {
        "methodology_version": METHODOLOGY_VERSION,
        "monetary_precision": "Decimal ROUND_HALF_UP (2 decimal places)",
        "profitability_rules": [
            "Revenue is NEVER treated as profit.",
            "Gross profit/margin uses current static products.cost_price (catalog_cost_basis) only when > 0 for all sold items.",
            "Payroll and marketing ad_cost are reported strictly as partial expense components, never total operating expenses.",
            "operating_profit, net_profit, and contribution_margin are explicitly unavailable until GL expense, tax, and cost-type tables exist.",
        ],
        "classification_method": "Pareto / ABC revenue classification (A <= 80%, B <= 95%, C > 95%) + HHI concentration index.",
        "simulation_only": True,
    }


@router.get("/data-availability")
def get_data_availability(current_user: User = Depends(get_current_user)):
    return {"methodology_version": METHODOLOGY_VERSION, "metrics": build_data_availability_matrix()}


@router.get("/overview")
def get_overview(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    runs = db.query(RevenueAnalysisRun).order_by(RevenueAnalysisRun.created_at.desc(), RevenueAnalysisRun.id.desc()).all()
    if allowed is not None:
        aset = set(allowed)
        runs = [r for r in runs if (r.outlet_ids_json or []) and set(r.outlet_ids_json).issubset(aset)]
    latest = runs[0] if runs else None
    return {
        "total_runs": len(runs),
        "latest_run": RevenueAnalysisRunOut.model_validate(latest).model_dump() if latest else None,
        "data_availability": build_data_availability_matrix(),
    }


@router.post("/runs", response_model=RevenueAnalysisRunOut, status_code=status.HTTP_201_CREATED)
def create_analysis_run(
    payload: RevenueAnalysisRunCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        run, _ = run_revenue_analysis(
            db,
            current_user=current_user,
            allowed_outlet_ids=scoped_outlet_ids(current_user, db),
            comparison_days=payload.comparison_days,
            requested_outlet_ids=payload.outlet_ids,
            region=payload.region,
            title=payload.title,
            idempotency_key=payload.idempotency_key,
        )
        return run
    except RevenueIntelForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except RevenueIntelError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.get("/runs", response_model=list[RevenueAnalysisRunOut])
def list_analysis_runs(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    runs = db.query(RevenueAnalysisRun).order_by(RevenueAnalysisRun.created_at.desc(), RevenueAnalysisRun.id.desc()).all()
    if allowed is not None:
        aset = set(allowed)
        runs = [r for r in runs if (r.outlet_ids_json or []) and set(r.outlet_ids_json).issubset(aset)]
    return runs[offset: offset + limit]


@router.get("/runs/{run_id}", response_model=RevenueAnalysisRunOut)
def get_analysis_run(run_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return _get_run_or_err(db, run_id, current_user)


@router.get("/runs/{run_id}/outlets")
def get_run_outlets(run_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    run = _get_run_or_err(db, run_id, current_user)
    return {"run_id": run.id, "outlets": run.outlet_metrics_json, "benchmark_run_id": run.benchmark_run_id}


@router.get("/runs/{run_id}/products")
def get_run_products(run_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    run = _get_run_or_err(db, run_id, current_user)
    return {"run_id": run.id, "products": run.product_mix_json, "mix_summary": run.summary_json.get("product_mix_summary")}


@router.get("/runs/{run_id}/trends")
def get_run_trends(run_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    run = _get_run_or_err(db, run_id, current_user)
    return {"run_id": run.id, "trends": run.trends_json}


@router.get("/runs/{run_id}/profitability")
def get_run_profitability(run_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    run = _get_run_or_err(db, run_id, current_user)
    return {"run_id": run.id, "profitability": run.profitability_json, "limitations": run.limitations_json}


@router.get("/opportunities", response_model=list[RevenueOpportunityOut])
def list_opportunities(
    run_id: Optional[int] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = db.query(RevenueOpportunity)
    if run_id is not None:
        _get_run_or_err(db, run_id, current_user)
        q = q.filter(RevenueOpportunity.analysis_run_id == run_id)
    rows = q.order_by(RevenueOpportunity.priority_score.desc(), RevenueOpportunity.id.desc()).all()
    if allowed is not None:
        aset = set(allowed)
        rows = [r for r in rows if r.outlet_id in aset]
    return rows[:limit]


@router.get("/opportunities/{opportunity_id}", response_model=RevenueOpportunityOut)
def get_opportunity(opportunity_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    opp = db.query(RevenueOpportunity).filter(RevenueOpportunity.id == opportunity_id).first()
    if not opp:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Revenue opportunity not found")
    _get_run_or_err(db, opp.analysis_run_id, current_user)
    allowed = scoped_outlet_ids(current_user, db)
    if allowed is not None and opp.outlet_id is not None and opp.outlet_id not in set(allowed):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this opportunity")
    return opp


@router.post("/scenarios/simulate", response_model=RevenueScenarioOut, status_code=status.HTTP_201_CREATED)
def simulate_revenue_scenario(
    payload: RevenueScenarioCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        ev, _ = run_revenue_scenario(
            db,
            current_user=current_user,
            allowed_outlet_ids=scoped_outlet_ids(current_user, db),
            outlet_id=payload.outlet_id,
            product_id=payload.product_id,
            scenario_type=payload.scenario_type,
            scenario_name=payload.scenario_name,
            inputs=payload.inputs,
            idempotency_key=payload.idempotency_key,
        )
        return ev
    except RevenueIntelForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except RevenueIntelError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.get("/scenarios", response_model=list[RevenueScenarioOut])
def list_revenue_scenarios(
    outlet_id: Optional[int] = Query(None),
    limit: int = Query(25, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id is not None and allowed is not None and outlet_id not in set(allowed):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
    q = db.query(RevenueScenarioEvaluation)
    if allowed is not None:
        q = q.filter(RevenueScenarioEvaluation.outlet_id.in_(allowed))
    if outlet_id is not None:
        q = q.filter(RevenueScenarioEvaluation.outlet_id == outlet_id)
    return q.order_by(RevenueScenarioEvaluation.created_at.desc(), RevenueScenarioEvaluation.id.desc()).limit(limit).all()


@router.get("/runs/{run_id}/strategic-integration")
def get_strategic_integration(run_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    run = _get_run_or_err(db, run_id, current_user)
    return {
        "run_id": run.id,
        "benchmark_run_id": run.benchmark_run_id,
        "optimization_run_id": run.optimization_run_id,
        "strategic_planning_run_id": run.strategic_planning_run_id,
        "recommended_strategic_objective": "revenue_recovery" if (run.summary_json.get("revenue_change_pct") or 0) < 0 else "balanced",
        "strategic_route": "/app/strategic-planning",
        "advisory_only": True,
    }
