"""
Module 5, Phase 5.1 — Predictive Data Foundation Router
--------------------------------------------------------
Mounted at `/api/v1/predictive`. Enforces JWT, RBAC, strict Pydantic input
validation (`extra="forbid"`), and outlet isolation via `scoped_outlet_ids()`
and `apply_outlet_scope()`.
"""
from datetime import date, timedelta
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, scoped_outlet_ids
from app.core.scoping import apply_outlet_scope
from app.database import get_db
from app.models.predictive import (
    ForecastActualEvaluation,
    ForecastDriftEvent,
    ForecastGovernanceDecision,
    InventoryDemandForecastPoint,
    InventoryDemandForecastRun,
    InventoryRiskAssessment,
    PredictiveDataset,
    PredictiveDatasetVersion,
    PredictiveDataQualityReport,
    PredictiveModelEvaluation,
    PrescriptiveRecommendation,
    RecommendationFeedback,
    PrescriptiveOutcome,
    PrescriptiveOutcomeObservation,
    PrescriptiveImpactAssessment,
    SalesForecastModelResult,
    SalesForecastPoint,
    SalesForecastRun,
    ScenarioSimulation,
)
from app.models.user import User
from app.services.predictive.data_extraction import (
    extract_sales_history,
    get_historical_data_coverage,
)
from app.services.predictive.data_quality import (
    persist_quality_report,
    validate_predictive_data,
)
from app.services.predictive.dataset_manager import create_dataset_version
from app.services.predictive.demand_engine import generate_inventory_demand_forecast
from app.services.predictive.evaluation import record_model_evaluation
from app.services.predictive.governance import (
    run_forecast_actualization_cycle,
    summarize_forecast_performance,
)
from app.services.predictive.prescriptive import (
    RecommendationTransitionError,
    generate_prescriptive_recommendations,
    run_scenario_simulation,
    transition_recommendation,
)
from app.services.predictive.outcomes import (
    assess_sustained_impact,
    compute_effectiveness_analytics,
    evaluate_outcome,
    record_manual_observation,
    start_outcome_measurement,
)
from app.services.predictive.feature_catalog import ensure_feature_definitions_seeded
from app.services.predictive.feature_engineering import build_feature_matrix
from app.services.predictive.forecasting.engine import (
    evaluate_candidate_models,
    generate_sales_forecast,
)

router = APIRouter(prefix="/api/v1/predictive", tags=["Predictive Data Foundation (Phase 5.1)"])


class DatasetCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset_key: str = Field(..., min_length=3, max_length=120, pattern=r"^[a-zA-Z0-9._-]+$")
    name: str = Field(..., min_length=2, max_length=160)
    description: Optional[str] = Field(None, max_length=1000)
    scope_type: str = Field("outlet", pattern=r"^(outlet|product|outlet_product|network)$")
    granularity: str = Field("daily", pattern=r"^(daily|weekly)$")
    outlet_id: Optional[int] = Field(None, ge=1)
    product_id: Optional[int] = Field(None, ge=1)
    date_start: date
    date_end: date
    requested_features: Optional[list[str]] = None
    train_ratio: float = Field(0.70, gt=0.0, lt=1.0)
    validation_ratio: float = Field(0.15, ge=0.0, lt=1.0)
    test_ratio: float = Field(0.15, ge=0.0, lt=1.0)


class QualityValidateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outlet_id: Optional[int] = Field(None, ge=1)
    product_id: Optional[int] = Field(None, ge=1)
    granularity: str = Field("daily", pattern=r"^(daily|weekly)$")
    date_start: date
    date_end: date
    requested_features: Optional[list[str]] = None


class EvaluationCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", protected_namespaces=())
    dataset_version_id: int = Field(..., ge=1)
    model_identifier: str = Field(..., min_length=2, max_length=80)
    model_version: str = Field("v1", min_length=1, max_length=40)
    training_period: dict[str, Any] = Field(default_factory=dict)
    evaluation_period: dict[str, Any] = Field(default_factory=dict)
    actuals: list[float] = Field(..., min_length=1, max_length=5000)
    predictions: list[float] = Field(..., min_length=1, max_length=5000)
    notes: Optional[str] = Field(None, max_length=1000)


class ForecastCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outlet_id: Optional[int] = Field(None, ge=1)
    frequency: str = Field("daily", pattern=r"^(daily|weekly)$")
    horizon: int = Field(7, ge=1, le=90)
    date_start: Optional[date] = None
    date_end: Optional[date] = None
    idempotency_key: Optional[str] = Field(None, min_length=3, max_length=160)


class ForecastEvaluateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outlet_id: Optional[int] = Field(None, ge=1)
    frequency: str = Field("daily", pattern=r"^(daily|weekly)$")
    horizon: int = Field(7, ge=1, le=90)
    date_start: Optional[date] = None
    date_end: Optional[date] = None


class DemandForecastCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outlet_id: int = Field(..., ge=1)
    product_id: int = Field(..., ge=1)
    frequency: str = Field("daily", pattern=r"^(daily|weekly)$")
    horizon: int = Field(14, ge=1, le=90)
    date_start: Optional[date] = None
    date_end: Optional[date] = None
    idempotency_key: Optional[str] = Field(None, min_length=3, max_length=160)


class ForecastEvalRunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outlet_id: Optional[int] = Field(None, ge=1)
    as_of_date: Optional[date] = None
    limit_per_type: int = Field(100, ge=1, le=200)


class PrescriptiveGenerateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outlet_id: Optional[int] = Field(None, ge=1)


class PrescriptiveTransitionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_status: str = Field(..., pattern=r"^(pending_review|accepted|rejected|in_progress|completed|expired)$")
    reason: Optional[str] = Field(None, max_length=1000)
    completion_notes: Optional[str] = Field(None, max_length=1000)


class PrescriptiveFeedbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rating: Optional[int] = Field(None, ge=1, le=5)
    comment: str = Field(..., min_length=1, max_length=1000)


class ScenarioRunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario_type: str = Field(..., pattern=r"^(sales|demand|inventory)$")
    scenario_name: str = Field(..., min_length=2, max_length=60)
    baseline_ref_id: int = Field(..., ge=1)
    adjustment_pct: Optional[float] = Field(None, ge=-90.0, le=200.0)
    hypothetical_replenishment_qty: Optional[int] = Field(None, ge=0, le=1_000_000)


def _assert_requested_outlet_allowed(outlet_id: Optional[int], allowed: Optional[list[int]], *, require_for_scoped: bool = False):
    if allowed is None:
        return
    if outlet_id is None:
        if require_for_scoped:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Non-admin users must specify an authorized outlet_id.",
            )
        return
    if outlet_id not in allowed:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Requested outlet_id is outside your authorized scope.",
        )


def _ser_dataset(d: PredictiveDataset) -> dict[str, Any]:
    return {
        "id": d.id,
        "dataset_key": d.dataset_key,
        "name": d.name,
        "description": d.description,
        "scope_type": d.scope_type,
        "granularity": d.granularity,
        "outlet_id": d.outlet_id,
        "product_id": d.product_id,
        "created_at": d.created_at.isoformat() if d.created_at else None,
        "updated_at": d.updated_at.isoformat() if d.updated_at else None,
    }


def _ser_version(v: PredictiveDatasetVersion, *, include_rows: bool = False, row_limit: int = 100) -> dict[str, Any]:
    data = {
        "id": v.id,
        "version_uid": v.version_uid,
        "dataset_id": v.dataset_id,
        "version_number": v.version_number,
        "outlet_id": v.outlet_id,
        "product_id": v.product_id,
        "granularity": v.granularity,
        "date_start": v.date_start.isoformat() if v.date_start else None,
        "date_end": v.date_end.isoformat() if v.date_end else None,
        "feature_keys": v.feature_keys_json or [],
        "row_count": v.row_count,
        "source_row_count": v.source_row_count,
        "duplicate_rows_detected": v.duplicate_rows_detected,
        "missing_date_count": v.missing_date_count,
        "coverage_ratio": float(v.coverage_ratio or 0),
        "content_hash": v.content_hash,
        "split_policy": v.split_policy_json or {},
        "train_count": v.train_count,
        "validation_count": v.validation_count,
        "test_count": v.test_count,
        "train_range": v.train_range_json,
        "validation_range": v.validation_range_json,
        "test_range": v.test_range_json,
        "status": v.status,
        "created_at": v.created_at.isoformat() if v.created_at else None,
    }
    if include_rows:
        data["rows"] = (v.rows_json or [])[:row_limit]
    return data


def _ser_dq(r: PredictiveDataQualityReport) -> dict[str, Any]:
    return {
        "id": r.id,
        "report_uid": r.report_uid,
        "dataset_version_id": r.dataset_version_id,
        "outlet_id": r.outlet_id,
        "product_id": r.product_id,
        "granularity": r.granularity,
        "date_start": r.date_start.isoformat() if r.date_start else None,
        "date_end": r.date_end.isoformat() if r.date_end else None,
        "overall_status": r.overall_status,
        "quality_score": float(r.quality_score or 0),
        "total_records_checked": r.total_records_checked,
        "checks": r.checks_json or [],
        "issues": r.issues_json or [],
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def _ser_eval(e: PredictiveModelEvaluation) -> dict[str, Any]:
    return {
        "id": e.id,
        "evaluation_uid": e.evaluation_uid,
        "dataset_version_id": e.dataset_version_id,
        "outlet_id": e.outlet_id,
        "model_identifier": e.model_identifier,
        "model_version": e.model_version,
        "training_period": e.training_period_json or {},
        "evaluation_period": e.evaluation_period_json or {},
        "sample_count": e.sample_count,
        "mae": float(e.mae),
        "rmse": float(e.rmse),
        "mape_pct": float(e.mape_pct) if e.mape_pct is not None else None,
        "mape_zero_actuals_skipped": e.mape_zero_actuals_skipped,
        "smape_pct": float(e.smape_pct) if e.smape_pct is not None else None,
        "smape_zero_pairs_skipped": e.smape_zero_pairs_skipped,
        "forecast_bias": float(e.forecast_bias),
        "notes": e.notes,
        "evaluated_at": e.evaluated_at.isoformat() if e.evaluated_at else None,
    }


@router.get("/data/coverage")
def predictive_data_coverage(
    outlet_id: Optional[int] = Query(None, ge=1),
    product_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    return get_historical_data_coverage(
        db, allowed_outlet_ids=allowed, outlet_id=outlet_id, product_id=product_id,
    )


@router.get("/features")
def list_predictive_features(
    feature_group: Optional[str] = None,
    availability_status: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = ensure_feature_definitions_seeded(db)
    if feature_group:
        rows = [r for r in rows if r.feature_group == feature_group]
    if availability_status:
        rows = [r for r in rows if r.availability_status == availability_status]
    return {
        "total": len(rows),
        "available_count": sum(1 for r in rows if r.availability_status == "available"),
        "partial_count": sum(1 for r in rows if r.availability_status == "partial"),
        "unavailable_count": sum(1 for r in rows if r.availability_status == "unavailable"),
        "items": [
            {
                "id": r.id,
                "feature_key": r.feature_key,
                "name": r.name,
                "feature_group": r.feature_group,
                "source_tables": r.source_tables_json or [],
                "aggregation_level": r.aggregation_level,
                "value_type": r.value_type,
                "availability_status": r.availability_status,
                "is_leakage_safe": bool(r.is_leakage_safe),
                "requires_future_source": r.requires_future_source,
                "formula_summary": r.formula_summary,
                "description": r.description,
            }
            for r in rows
        ],
    }


@router.get("/datasets")
def list_datasets(
    outlet_id: Optional[int] = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    q = apply_outlet_scope(db.query(PredictiveDataset), PredictiveDataset, allowed)
    if outlet_id is not None:
        q = q.filter(PredictiveDataset.outlet_id == outlet_id)
    total = q.count()
    items = q.order_by(PredictiveDataset.updated_at.desc(), PredictiveDataset.id.desc()).offset(offset).limit(limit).all()
    return {"total": total, "items": [_ser_dataset(d) for d in items]}


@router.post("/datasets", status_code=status.HTTP_201_CREATED)
def create_dataset(
    body: DatasetCreateIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(body.outlet_id, allowed, require_for_scoped=True)
    # Prevent non-admin from overwriting an existing dataset key owned by another outlet
    existing = db.query(PredictiveDataset).filter(PredictiveDataset.dataset_key == body.dataset_key).first()
    if existing and allowed is not None and existing.outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Dataset key belongs to another outlet scope.")

    try:
        ds, ver, dq = create_dataset_version(
            db,
            dataset_key=body.dataset_key,
            name=body.name,
            description=body.description,
            scope_type=body.scope_type,
            granularity=body.granularity,
            outlet_id=body.outlet_id,
            product_id=body.product_id,
            date_start=body.date_start,
            date_end=body.date_end,
            requested_features=body.requested_features,
            train_ratio=body.train_ratio,
            validation_ratio=body.validation_ratio,
            test_ratio=body.test_ratio,
            allowed_outlet_ids=allowed,
            created_by=current_user.id,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    return {
        "dataset": _ser_dataset(ds),
        "version": _ser_version(ver, include_rows=False),
        "quality_report": _ser_dq(dq),
    }


@router.get("/datasets/{dataset_id}")
def get_dataset_detail(
    dataset_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(PredictiveDataset), PredictiveDataset, allowed)
    ds = q.filter(PredictiveDataset.id == dataset_id).first()
    if not ds:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")
    vq = apply_outlet_scope(db.query(PredictiveDatasetVersion), PredictiveDatasetVersion, allowed)
    versions = (
        vq.filter(PredictiveDatasetVersion.dataset_id == ds.id)
        .order_by(PredictiveDatasetVersion.version_number.desc())
        .all()
    )
    return {
        "dataset": _ser_dataset(ds),
        "versions": [_ser_version(v, include_rows=False) for v in versions],
    }


@router.get("/datasets/{dataset_id}/versions/{version_id}")
def get_dataset_version_detail(
    dataset_id: int,
    version_id: int,
    row_limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    vq = apply_outlet_scope(db.query(PredictiveDatasetVersion), PredictiveDatasetVersion, allowed)
    ver = vq.filter(
        PredictiveDatasetVersion.id == version_id,
        PredictiveDatasetVersion.dataset_id == dataset_id,
    ).first()
    if not ver:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset version not found")
    dq_q = apply_outlet_scope(db.query(PredictiveDataQualityReport), PredictiveDataQualityReport, allowed)
    dq = dq_q.filter(PredictiveDataQualityReport.dataset_version_id == ver.id).first()
    return {
        "version": _ser_version(ver, include_rows=True, row_limit=row_limit),
        "quality_report": _ser_dq(dq) if dq else None,
    }


@router.post("/quality/validate")
def run_quality_validation(
    body: QualityValidateIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(body.outlet_id, allowed, require_for_scoped=True)
    try:
        bundle = extract_sales_history(
            db,
            date_start=body.date_start,
            date_end=body.date_end,
            granularity=body.granularity,
            allowed_outlet_ids=allowed,
            outlet_id=body.outlet_id,
            product_id=body.product_id,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    matrix = build_feature_matrix(bundle, requested_features=body.requested_features)
    validation = validate_predictive_data(
        db, bundle, matrix, requested_features=body.requested_features,
    )
    report = persist_quality_report(
        db, bundle=bundle, validation=validation, created_by=current_user.id,
    )
    db.commit()
    db.refresh(report)
    return _ser_dq(report)


@router.get("/quality/reports")
def list_quality_reports(
    outlet_id: Optional[int] = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    q = apply_outlet_scope(db.query(PredictiveDataQualityReport), PredictiveDataQualityReport, allowed)
    if outlet_id is not None:
        q = q.filter(PredictiveDataQualityReport.outlet_id == outlet_id)
    rows = q.order_by(PredictiveDataQualityReport.created_at.desc(), PredictiveDataQualityReport.id.desc()).limit(limit).all()
    return {"total": len(rows), "items": [_ser_dq(r) for r in rows]}


@router.get("/evaluation")
def list_evaluations(
    dataset_version_id: Optional[int] = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(PredictiveModelEvaluation), PredictiveModelEvaluation, allowed)
    if dataset_version_id is not None:
        q = q.filter(PredictiveModelEvaluation.dataset_version_id == dataset_version_id)
    rows = q.order_by(PredictiveModelEvaluation.evaluated_at.desc(), PredictiveModelEvaluation.id.desc()).limit(limit).all()
    return {"total": len(rows), "items": [_ser_eval(e) for e in rows]}


@router.post("/evaluation", status_code=status.HTTP_201_CREATED)
def create_evaluation(
    body: EvaluationCreateIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    vq = apply_outlet_scope(db.query(PredictiveDatasetVersion), PredictiveDatasetVersion, allowed)
    ver = vq.filter(PredictiveDatasetVersion.id == body.dataset_version_id).first()
    if not ver:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset version not found or outside authorized scope.")
    try:
        ev = record_model_evaluation(
            db,
            dataset_version=ver,
            model_identifier=body.model_identifier,
            model_version=body.model_version,
            training_period=body.training_period,
            evaluation_period=body.evaluation_period,
            actuals=body.actuals,
            predictions=body.predictions,
            notes=body.notes,
            evaluated_by=current_user.id,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    return _ser_eval(ev)


def _f(v) -> Optional[float]:
    return float(v) if v is not None else None


def _ser_forecast_run(r: SalesForecastRun) -> dict[str, Any]:
    return {
        "id": r.id,
        "forecast_uid": r.forecast_uid,
        "idempotency_key": r.idempotency_key,
        "outlet_id": r.outlet_id,
        "dataset_version_id": r.dataset_version_id,
        "frequency": r.frequency,
        "horizon": r.horizon,
        "status": r.status,
        "status_reason": r.status_reason,
        "selected_model": r.selected_model,
        "selected_model_version": r.selected_model_version,
        "selection_method": r.selection_method,
        "is_baseline_fallback": bool(r.is_baseline_fallback),
        "training_start": r.training_start.isoformat() if r.training_start else None,
        "training_end": r.training_end.isoformat() if r.training_end else None,
        "training_periods": r.training_periods,
        "observed_active_periods": r.observed_active_periods,
        "zero_sales_periods": r.zero_sales_periods,
        "invalid_rows_excluded": r.invalid_rows_excluded,
        "duplicate_rows_excluded": r.duplicate_rows_excluded,
        "monetary_definition": r.monetary_definition,
        "interval_coverage_pct": _f(r.interval_coverage_pct),
        "interval_method": r.interval_method,
        "interval_assumptions": r.interval_assumptions,
        "clipping_applied": bool(r.clipping_applied),
        "mae": _f(r.mae),
        "rmse": _f(r.rmse),
        "mape_pct": _f(r.mape_pct),
        "smape_pct": _f(r.smape_pct),
        "forecast_bias": _f(r.forecast_bias),
        "historical_tail": r.historical_tail_json or [],
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def _get_scoped_forecast(db: Session, ref: str, current_user: User) -> SalesForecastRun:
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(SalesForecastRun), SalesForecastRun, allowed)
    run = (
        q.filter(SalesForecastRun.id == int(ref)).first()
        if ref.isdigit()
        else q.filter(SalesForecastRun.forecast_uid == ref).first()
    )
    if not run:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Forecast run not found")
    return run


@router.post("/forecasts/evaluate")
def evaluate_sales_forecast_models(
    body: ForecastEvaluateIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(body.outlet_id, allowed, require_for_scoped=True)
    try:
        return evaluate_candidate_models(
            db,
            frequency=body.frequency,
            horizon=body.horizon,
            outlet_id=body.outlet_id,
            date_start=body.date_start,
            date_end=body.date_end,
            allowed_outlet_ids=allowed,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


@router.post("/forecasts", status_code=status.HTTP_201_CREATED)
def create_sales_forecast(
    body: ForecastCreateIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(body.outlet_id, allowed, require_for_scoped=True)
    try:
        run, created = generate_sales_forecast(
            db,
            frequency=body.frequency,
            horizon=body.horizon,
            outlet_id=body.outlet_id,
            date_start=body.date_start,
            date_end=body.date_end,
            idempotency_key=body.idempotency_key,
            allowed_outlet_ids=allowed,
            created_by=current_user.id,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    pts = (
        apply_outlet_scope(db.query(SalesForecastPoint), SalesForecastPoint, allowed)
        .filter(SalesForecastPoint.forecast_run_id == run.id)
        .order_by(SalesForecastPoint.step_index.asc())
        .all()
    )
    return {
        "created": created,
        "forecast": _ser_forecast_run(run),
        "points": [
            {
                "step_index": p.step_index,
                "target_period_date": p.target_period_date.isoformat(),
                "predicted_sales": float(p.predicted_sales),
                "raw_predicted_sales": float(p.raw_predicted_sales),
                "was_clipped": bool(p.was_clipped),
                "lower_bound": _f(p.lower_bound),
                "upper_bound": _f(p.upper_bound),
                "interval_coverage_pct": _f(p.interval_coverage_pct),
            }
            for p in pts
        ],
    }


@router.get("/forecasts")
def list_sales_forecasts(
    outlet_id: Optional[int] = Query(None, ge=1),
    frequency: Optional[str] = Query(None, pattern=r"^(daily|weekly)$"),
    status_filter: Optional[str] = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    q = apply_outlet_scope(db.query(SalesForecastRun), SalesForecastRun, allowed)
    if outlet_id is not None:
        q = q.filter(SalesForecastRun.outlet_id == outlet_id)
    if frequency:
        q = q.filter(SalesForecastRun.frequency == frequency)
    if status_filter:
        q = q.filter(SalesForecastRun.status == status_filter)
    total = q.count()
    rows = q.order_by(SalesForecastRun.created_at.desc(), SalesForecastRun.id.desc()).offset(offset).limit(limit).all()
    return {"total": total, "items": [_ser_forecast_run(r) for r in rows]}


@router.get("/forecasts/{forecast_id}")
def get_sales_forecast_detail(
    forecast_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = _get_scoped_forecast(db, forecast_id, current_user)
    return _ser_forecast_run(run)


@router.get("/forecasts/{forecast_id}/points")
def get_sales_forecast_points(
    forecast_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = _get_scoped_forecast(db, forecast_id, current_user)
    allowed = scoped_outlet_ids(current_user, db)
    pts = (
        apply_outlet_scope(db.query(SalesForecastPoint), SalesForecastPoint, allowed)
        .filter(SalesForecastPoint.forecast_run_id == run.id)
        .order_by(SalesForecastPoint.step_index.asc())
        .all()
    )
    return {
        "forecast_id": run.id,
        "forecast_uid": run.forecast_uid,
        "status": run.status,
        "frequency": run.frequency,
        "horizon": run.horizon,
        "monetary_definition": run.monetary_definition,
        "historical_tail": run.historical_tail_json or [],
        "points": [
            {
                "step_index": p.step_index,
                "target_period_date": p.target_period_date.isoformat(),
                "predicted_sales": float(p.predicted_sales),
                "raw_predicted_sales": float(p.raw_predicted_sales),
                "was_clipped": bool(p.was_clipped),
                "lower_bound": _f(p.lower_bound),
                "upper_bound": _f(p.upper_bound),
                "interval_coverage_pct": _f(p.interval_coverage_pct),
            }
            for p in pts
        ],
    }


@router.get("/forecasts/{forecast_id}/comparison")
def get_sales_forecast_comparison(
    forecast_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = _get_scoped_forecast(db, forecast_id, current_user)
    allowed = scoped_outlet_ids(current_user, db)
    mrs = (
        apply_outlet_scope(db.query(SalesForecastModelResult), SalesForecastModelResult, allowed)
        .filter(SalesForecastModelResult.forecast_run_id == run.id)
        .order_by(SalesForecastModelResult.is_selected.desc(), SalesForecastModelResult.id.asc())
        .all()
    )
    return {
        "forecast_id": run.id,
        "forecast_uid": run.forecast_uid,
        "selected_model": run.selected_model,
        "is_baseline_fallback": bool(run.is_baseline_fallback),
        "selection_reason": run.status_reason,
        "models": [
            {
                "model_name": m.model_name,
                "model_version": m.model_version,
                "model_family": m.model_family,
                "status": m.status,
                "skip_reason": m.skip_reason,
                "is_selected": bool(m.is_selected),
                "is_baseline": bool(m.is_baseline),
                "params": m.params_json or {},
                "backtest_folds": m.backtest_folds,
                "backtest_samples": m.backtest_samples,
                "training_window": m.training_window_json,
                "validation_window": m.validation_window_json,
                "mae": _f(m.mae),
                "rmse": _f(m.rmse),
                "mape_pct": _f(m.mape_pct),
                "mape_zero_actuals_skipped": m.mape_zero_actuals_skipped,
                "smape_pct": _f(m.smape_pct),
                "smape_zero_pairs_skipped": m.smape_zero_pairs_skipped,
                "forecast_bias": _f(m.forecast_bias),
            }
            for m in mrs
        ],
    }


def _ser_demand_run(r: InventoryDemandForecastRun) -> dict[str, Any]:
    return {
        "id": r.id,
        "demand_uid": r.demand_uid,
        "outlet_id": r.outlet_id,
        "product_id": r.product_id,
        "frequency": r.frequency,
        "horizon": r.horizon,
        "status": r.status,
        "status_reason": r.status_reason,
        "selected_model": r.selected_model,
        "selected_model_version": r.selected_model_version,
        "selection_method": r.selection_method,
        "is_baseline_fallback": bool(r.is_baseline_fallback),
        "is_intermittent": bool(r.is_intermittent),
        "zero_demand_ratio": _f(r.zero_demand_ratio),
        "possible_censored_demand": bool(r.possible_censored_demand),
        "censored_demand_note": r.censored_demand_note,
        "training_start": r.training_start.isoformat() if r.training_start else None,
        "training_end": r.training_end.isoformat() if r.training_end else None,
        "training_periods": r.training_periods,
        "observed_active_periods": r.observed_active_periods,
        "zero_demand_periods": r.zero_demand_periods,
        "missing_calendar_periods": r.missing_calendar_periods,
        "invalid_rows_excluded": r.invalid_rows_excluded,
        "duplicate_rows_excluded": r.duplicate_rows_excluded,
        "total_forecast_demand": _f(r.total_forecast_demand),
        "mae": _f(r.mae),
        "rmse": _f(r.rmse),
        "mape_pct": _f(r.mape_pct),
        "smape_pct": _f(r.smape_pct),
        "forecast_bias": _f(r.forecast_bias),
        "model_comparison": r.model_comparison_json or [],
        "historical_tail": r.historical_tail_json or [],
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def _ser_risk(rk: InventoryRiskAssessment) -> dict[str, Any]:
    return {
        "id": rk.id,
        "assessment_uid": rk.assessment_uid,
        "demand_run_id": rk.demand_run_id,
        "outlet_id": rk.outlet_id,
        "product_id": rk.product_id,
        "current_stock": rk.current_stock,
        "reorder_level": rk.reorder_level,
        "forecast_horizon_demand": _f(rk.forecast_horizon_demand),
        "avg_daily_demand": _f(rk.avg_daily_demand),
        "estimated_days_of_cover": _f(rk.estimated_days_of_cover),
        "expected_depletion_date": rk.expected_depletion_date.isoformat() if rk.expected_depletion_date else None,
        "stockout_risk_category": rk.stockout_risk_category,
        "suggested_replenishment_qty": rk.suggested_replenishment_qty,
        "replenishment_basis": rk.replenishment_basis,
        "lead_time_days_used": rk.lead_time_days_used,
        "safety_stock_used": rk.safety_stock_used,
        "is_advisory_only": bool(rk.is_advisory_only),
        "assumptions": rk.assumptions_json or {},
        "created_at": rk.created_at.isoformat() if rk.created_at else None,
    }


@router.post("/demand", status_code=status.HTTP_201_CREATED)
def create_inventory_demand_forecast(
    body: DemandForecastCreateIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(body.outlet_id, allowed, require_for_scoped=True)
    try:
        run, pts, risk, created = generate_inventory_demand_forecast(
            db,
            outlet_id=body.outlet_id,
            product_id=body.product_id,
            frequency=body.frequency,
            horizon=body.horizon,
            date_start=body.date_start,
            date_end=body.date_end,
            idempotency_key=body.idempotency_key,
            allowed_outlet_ids=allowed,
            created_by=current_user.id,
        )
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    return {
        "created": created,
        "demand_forecast": _ser_demand_run(run),
        "points": [
            {
                "step_index": p.step_index,
                "target_period_date": p.target_period_date.isoformat(),
                "predicted_demand": float(p.predicted_demand),
                "raw_predicted_demand": float(p.raw_predicted_demand),
                "was_clipped": bool(p.was_clipped),
            }
            for p in pts
        ],
        "risk_assessment": _ser_risk(risk),
    }


@router.get("/demand")
def list_inventory_demand_forecasts(
    outlet_id: Optional[int] = Query(None, ge=1),
    product_id: Optional[int] = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    q = apply_outlet_scope(db.query(InventoryDemandForecastRun), InventoryDemandForecastRun, allowed)
    if outlet_id is not None:
        q = q.filter(InventoryDemandForecastRun.outlet_id == outlet_id)
    if product_id is not None:
        q = q.filter(InventoryDemandForecastRun.product_id == product_id)
    total = q.count()
    rows = (
        q.order_by(InventoryDemandForecastRun.created_at.desc(), InventoryDemandForecastRun.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return {"total": total, "items": [_ser_demand_run(r) for r in rows]}


@router.get("/demand/{demand_id}")
def get_inventory_demand_detail(
    demand_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    run = (
        apply_outlet_scope(db.query(InventoryDemandForecastRun), InventoryDemandForecastRun, allowed)
        .filter(InventoryDemandForecastRun.id == demand_id)
        .first()
    )
    if not run:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Demand forecast run not found")
    pts = (
        apply_outlet_scope(db.query(InventoryDemandForecastPoint), InventoryDemandForecastPoint, allowed)
        .filter(InventoryDemandForecastPoint.demand_run_id == run.id)
        .order_by(InventoryDemandForecastPoint.step_index.asc())
        .all()
    )
    risk = (
        apply_outlet_scope(db.query(InventoryRiskAssessment), InventoryRiskAssessment, allowed)
        .filter(InventoryRiskAssessment.demand_run_id == run.id)
        .first()
    )
    return {
        "demand_forecast": _ser_demand_run(run),
        "points": [
            {
                "step_index": p.step_index,
                "target_period_date": p.target_period_date.isoformat(),
                "predicted_demand": float(p.predicted_demand),
                "raw_predicted_demand": float(p.raw_predicted_demand),
                "was_clipped": bool(p.was_clipped),
            }
            for p in pts
        ],
        "risk_assessment": _ser_risk(risk) if risk else None,
    }


@router.get("/inventory-risk")
def list_inventory_risk_assessments(
    outlet_id: Optional[int] = Query(None, ge=1),
    product_id: Optional[int] = Query(None, ge=1),
    risk_category: Optional[str] = Query(None, pattern=r"^(critical|high|medium|low|unknown)$"),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    q = apply_outlet_scope(db.query(InventoryRiskAssessment), InventoryRiskAssessment, allowed)
    if outlet_id is not None:
        q = q.filter(InventoryRiskAssessment.outlet_id == outlet_id)
    if product_id is not None:
        q = q.filter(InventoryRiskAssessment.product_id == product_id)
    if risk_category:
        q = q.filter(InventoryRiskAssessment.stockout_risk_category == risk_category)
    rows = q.order_by(InventoryRiskAssessment.created_at.desc(), InventoryRiskAssessment.id.desc()).limit(limit).all()
    return {"total": len(rows), "items": [_ser_risk(r) for r in rows]}


def _ser_fae(e: ForecastActualEvaluation) -> dict[str, Any]:
    return {
        "id": e.id,
        "evaluation_uid": e.evaluation_uid,
        "forecast_type": e.forecast_type,
        "forecast_run_id": e.forecast_run_id,
        "outlet_id": e.outlet_id,
        "product_id": e.product_id,
        "frequency": e.frequency,
        "model_name": e.model_name,
        "model_version": e.model_version,
        "evaluation_state": e.evaluation_state,
        "total_forecast_points": e.total_forecast_points,
        "evaluated_points_count": e.evaluated_points_count,
        "pending_points_count": e.pending_points_count,
        "missing_actual_points_count": e.missing_actual_points_count,
        "possible_censored_demand": bool(e.possible_censored_demand),
        "mae": _f(e.mae),
        "rmse": _f(e.rmse),
        "wape_pct": _f(e.wape_pct),
        "wape_unavailable_reason": e.wape_unavailable_reason,
        "accuracy_pct": _f(e.accuracy_pct),
        "mape_pct": _f(e.mape_pct),
        "mape_zero_actuals_skipped": e.mape_zero_actuals_skipped,
        "smape_pct": _f(e.smape_pct),
        "smape_zero_pairs_skipped": e.smape_zero_pairs_skipped,
        "forecast_bias": _f(e.forecast_bias),
        "evaluation_window_start": e.evaluation_window_start.isoformat() if e.evaluation_window_start else None,
        "evaluation_window_end": e.evaluation_window_end.isoformat() if e.evaluation_window_end else None,
        "points_detail": e.points_detail_json or [],
        "evaluated_at": e.evaluated_at.isoformat() if e.evaluated_at else None,
    }


@router.post("/forecast-evaluations/run")
def run_forecast_evaluations(
    body: ForecastEvalRunIn = ForecastEvalRunIn(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(body.outlet_id, allowed, require_for_scoped=True)
    return run_forecast_actualization_cycle(
        db,
        as_of_date=body.as_of_date,
        allowed_outlet_ids=allowed,
        outlet_id=body.outlet_id,
        evaluated_by=current_user.id,
        limit_per_type=body.limit_per_type,
    )


@router.get("/forecast-evaluations")
def list_forecast_evaluations(
    forecast_type: Optional[str] = Query(None, pattern=r"^(sales|inventory_demand)$"),
    outlet_id: Optional[int] = Query(None, ge=1),
    evaluation_state: Optional[str] = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    q = apply_outlet_scope(db.query(ForecastActualEvaluation), ForecastActualEvaluation, allowed)
    if forecast_type:
        q = q.filter(ForecastActualEvaluation.forecast_type == forecast_type)
    if outlet_id is not None:
        q = q.filter(ForecastActualEvaluation.outlet_id == outlet_id)
    if evaluation_state:
        q = q.filter(ForecastActualEvaluation.evaluation_state == evaluation_state)
    total = q.count()
    rows = q.order_by(ForecastActualEvaluation.evaluated_at.desc(), ForecastActualEvaluation.id.desc()).offset(offset).limit(limit).all()
    return {"total": total, "items": [_ser_fae(e) for e in rows]}


@router.get("/forecast-evaluations/{evaluation_id}")
def get_forecast_evaluation_detail(
    evaluation_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    row = (
        apply_outlet_scope(db.query(ForecastActualEvaluation), ForecastActualEvaluation, allowed)
        .filter(ForecastActualEvaluation.id == evaluation_id)
        .first()
    )
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Forecast evaluation not found")
    return _ser_fae(row)


@router.get("/forecast-performance")
def get_forecast_performance(
    outlet_id: Optional[int] = Query(None, ge=1),
    forecast_type: Optional[str] = Query(None, pattern=r"^(sales|inventory_demand)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    return summarize_forecast_performance(
        db, allowed_outlet_ids=allowed, outlet_id=outlet_id, forecast_type=forecast_type,
    )


@router.get("/forecast-performance/compare")
def compare_forecast_models(
    outlet_id: Optional[int] = Query(None, ge=1),
    forecast_type: Optional[str] = Query(None, pattern=r"^(sales|inventory_demand)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    summary = summarize_forecast_performance(
        db, allowed_outlet_ids=allowed, outlet_id=outlet_id, forecast_type=forecast_type,
    )
    ranked = sorted(
        summary["models"],
        key=lambda m: (m["wape_pct"] is None, m["wape_pct"] if m["wape_pct"] is not None else 9e9, m["rmse"] or 9e9),
    )
    return {
        "models": ranked,
        "sample_size_mismatch_warning": summary["sample_size_mismatch_warning"],
        "note": "Comparisons rank real-world actualized errors only (distinct from historical backtesting).",
    }


@router.get("/forecast-performance/outlets/{outlet_id}")
def get_outlet_forecast_performance(
    outlet_id: int,
    forecast_type: Optional[str] = Query(None, pattern=r"^(sales|inventory_demand)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    return {
        "outlet_id": outlet_id,
        **summarize_forecast_performance(
            db, allowed_outlet_ids=allowed, outlet_id=outlet_id, forecast_type=forecast_type,
        ),
    }


@router.get("/forecast-performance/products/{product_id}")
def get_product_forecast_performance(
    product_id: int,
    outlet_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    return {
        "product_id": product_id,
        "outlet_id": outlet_id,
        **summarize_forecast_performance(
            db, allowed_outlet_ids=allowed, outlet_id=outlet_id, product_id=product_id, forecast_type="inventory_demand",
        ),
    }


@router.get("/forecast-governance")
def list_forecast_governance_decisions(
    outlet_id: Optional[int] = Query(None, ge=1),
    forecast_type: Optional[str] = Query(None, pattern=r"^(sales|inventory_demand)$"),
    status_filter: Optional[str] = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    q = apply_outlet_scope(db.query(ForecastGovernanceDecision), ForecastGovernanceDecision, allowed)
    if outlet_id is not None:
        q = q.filter(ForecastGovernanceDecision.outlet_id == outlet_id)
    if forecast_type:
        q = q.filter(ForecastGovernanceDecision.forecast_type == forecast_type)
    if status_filter:
        q = q.filter(ForecastGovernanceDecision.status_after == status_filter)
    rows = q.order_by(ForecastGovernanceDecision.decided_at.desc(), ForecastGovernanceDecision.id.desc()).limit(limit).all()
    return {
        "total": len(rows),
        "items": [
            {
                "id": g.id,
                "decision_uid": g.decision_uid,
                "forecast_type": g.forecast_type,
                "model_name": g.model_name,
                "outlet_id": g.outlet_id,
                "product_id": g.product_id,
                "status_before": g.status_before,
                "status_after": g.status_after,
                "evaluated_observations": g.evaluated_observations,
                "evaluation_runs_count": g.evaluation_runs_count,
                "mae": _f(g.mae),
                "rmse": _f(g.rmse),
                "wape_pct": _f(g.wape_pct),
                "forecast_bias": _f(g.forecast_bias),
                "thresholds": g.thresholds_json or {},
                "evaluation_window": g.evaluation_window_json or {},
                "reason": g.reason,
                "is_advisory_only": bool(g.is_advisory_only),
                "decided_at": g.decided_at.isoformat() if g.decided_at else None,
            }
            for g in rows
        ],
    }


@router.get("/forecast-drift")
def list_forecast_drift_events(
    outlet_id: Optional[int] = Query(None, ge=1),
    status_filter: Optional[str] = Query(None, alias="status", pattern=r"^(active|recovered)$"),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    q = apply_outlet_scope(db.query(ForecastDriftEvent), ForecastDriftEvent, allowed)
    if outlet_id is not None:
        q = q.filter(ForecastDriftEvent.outlet_id == outlet_id)
    if status_filter:
        q = q.filter(ForecastDriftEvent.status == status_filter)
    rows = q.order_by(ForecastDriftEvent.detected_at.desc(), ForecastDriftEvent.id.desc()).limit(limit).all()
    return {
        "total": len(rows),
        "items": [
            {
                "id": d.id,
                "drift_uid": d.drift_uid,
                "forecast_type": d.forecast_type,
                "model_name": d.model_name,
                "outlet_id": d.outlet_id,
                "product_id": d.product_id,
                "drift_type": d.drift_type,
                "severity": d.severity,
                "status": d.status,
                "detection_method": d.detection_method,
                "recent_window": d.recent_window_json or {},
                "reference_window": d.reference_window_json or {},
                "recent_wape_pct": _f(d.recent_wape_pct),
                "reference_wape_pct": _f(d.reference_wape_pct),
                "recent_bias": _f(d.recent_bias),
                "recent_samples": d.recent_samples,
                "reference_samples": d.reference_samples,
                "explanation": d.explanation,
                "detected_at": d.detected_at.isoformat() if d.detected_at else None,
                "recovered_at": d.recovered_at.isoformat() if d.recovered_at else None,
            }
            for d in rows
        ],
    }


def _ser_pr(r: PrescriptiveRecommendation) -> dict[str, Any]:
    return {
        "id": r.id,
        "recommendation_uid": r.recommendation_uid,
        "category": r.category,
        "outlet_id": r.outlet_id,
        "product_id": r.product_id,
        "title": r.title,
        "description": r.description,
        "recommended_action": r.recommended_action,
        "status": r.status,
        "priority": r.priority,
        "priority_score": float(r.priority_score or 0),
        "priority_explanation": r.priority_explanation,
        "confidence_level": r.confidence_level,
        "governance_status": r.governance_status,
        "drift_detected": bool(r.drift_detected),
        "expected_impact": r.expected_impact_json,
        "impact_basis": r.impact_basis,
        "evidence": r.evidence_json or {},
        "assumptions": r.assumptions_json or [],
        "uncertainty_note": r.uncertainty_note,
        "missing_inputs": r.missing_inputs_json or [],
        "supporting_forecast_type": r.supporting_forecast_type,
        "supporting_forecast_id": r.supporting_forecast_id,
        "supporting_evaluation_id": r.supporting_evaluation_id,
        "supporting_governance_id": r.supporting_governance_id,
        "supporting_risk_id": r.supporting_risk_id,
        "rejection_reason": r.rejection_reason,
        "completion_notes": r.completion_notes,
        "is_advisory_only": bool(r.is_advisory_only),
        "review_at": r.review_at.isoformat() if r.review_at else None,
        "expires_at": r.expires_at.isoformat() if r.expires_at else None,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def _ser_sim(s: ScenarioSimulation) -> dict[str, Any]:
    return {
        "id": s.id,
        "simulation_uid": s.simulation_uid,
        "scenario_type": s.scenario_type,
        "scenario_name": s.scenario_name,
        "outlet_id": s.outlet_id,
        "product_id": s.product_id,
        "baseline_ref_type": s.baseline_ref_type,
        "baseline_ref_id": s.baseline_ref_id,
        "assumptions": s.assumptions_json or {},
        "changed_inputs": s.changed_inputs_json or {},
        "baseline_metrics": s.baseline_metrics_json or {},
        "scenario_metrics": s.scenario_metrics_json or {},
        "points_comparison": s.points_comparison_json or [],
        "uncertainty_note": s.uncertainty_note,
        "is_simulation_only": bool(s.is_simulation_only),
        "created_at": s.created_at.isoformat() if s.created_at else None,
    }


@router.post("/prescriptive/recommendations/generate")
def generate_recommendations_route(
    body: PrescriptiveGenerateIn = PrescriptiveGenerateIn(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(body.outlet_id, allowed, require_for_scoped=True)
    res = generate_prescriptive_recommendations(
        db, allowed_outlet_ids=allowed, outlet_id=body.outlet_id, created_by=current_user.id,
    )
    return {
        "generated_count": res["generated_count"],
        "skipped_duplicates": res["skipped_duplicates"],
        "suppressed_for_degraded_model": res["suppressed_for_degraded_model"],
        "items": [_ser_pr(r) for r in res["recommendations"]],
    }


@router.get("/prescriptive/recommendations/summary")
def prescriptive_summary(
    outlet_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    q = apply_outlet_scope(db.query(PrescriptiveRecommendation), PrescriptiveRecommendation, allowed)
    if outlet_id is not None:
        q = q.filter(PrescriptiveRecommendation.outlet_id == outlet_id)
    rows = q.all()
    return {
        "total": len(rows),
        "critical_or_high": sum(1 for r in rows if r.priority in ("critical", "high")),
        "awaiting_review": sum(1 for r in rows if r.status in ("generated", "pending_review")),
        "completed": sum(1 for r in rows if r.status == "completed"),
        "insufficient_evidence": sum(1 for r in rows if r.governance_status in ("insufficient_evidence", "degraded", "unavailable")),
        "drift_flagged": sum(1 for r in rows if r.drift_detected),
    }


@router.get("/prescriptive/recommendations")
def list_prescriptive_recommendations(
    outlet_id: Optional[int] = Query(None, ge=1),
    category: Optional[str] = None,
    priority: Optional[str] = None,
    status_filter: Optional[str] = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    q = apply_outlet_scope(db.query(PrescriptiveRecommendation), PrescriptiveRecommendation, allowed)
    if outlet_id is not None:
        q = q.filter(PrescriptiveRecommendation.outlet_id == outlet_id)
    if category:
        q = q.filter(PrescriptiveRecommendation.category == category)
    if priority:
        q = q.filter(PrescriptiveRecommendation.priority == priority)
    if status_filter:
        q = q.filter(PrescriptiveRecommendation.status == status_filter)
    total = q.count()
    rows = (
        q.order_by(PrescriptiveRecommendation.priority_score.desc(), PrescriptiveRecommendation.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return {"total": total, "items": [_ser_pr(r) for r in rows]}


@router.get("/prescriptive/recommendations/{rec_id}")
def get_prescriptive_recommendation(
    rec_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    rec = (
        apply_outlet_scope(db.query(PrescriptiveRecommendation), PrescriptiveRecommendation, allowed)
        .filter(PrescriptiveRecommendation.id == rec_id)
        .first()
    )
    if not rec:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recommendation not found")
    fbs = (
        apply_outlet_scope(db.query(RecommendationFeedback), RecommendationFeedback, allowed)
        .filter(RecommendationFeedback.recommendation_id == rec.id)
        .order_by(RecommendationFeedback.created_at.desc())
        .all()
    )
    return {
        "recommendation": _ser_pr(rec),
        "feedback": [
            {"id": f.id, "rating": f.rating, "comment": f.comment, "created_at": f.created_at.isoformat() if f.created_at else None}
            for f in fbs
        ],
    }


@router.post("/prescriptive/recommendations/{rec_id}/transition")
def transition_prescriptive_recommendation(
    rec_id: int,
    body: PrescriptiveTransitionIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    rec = (
        apply_outlet_scope(db.query(PrescriptiveRecommendation), PrescriptiveRecommendation, allowed)
        .filter(PrescriptiveRecommendation.id == rec_id)
        .first()
    )
    if not rec:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recommendation not found")
    try:
        updated = transition_recommendation(
            db, rec, body.target_status, user=current_user, reason=body.reason, completion_notes=body.completion_notes,
        )
    except RecommendationTransitionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    return _ser_pr(updated)


@router.post("/prescriptive/recommendations/{rec_id}/feedback", status_code=status.HTTP_201_CREATED)
def add_recommendation_feedback(
    rec_id: int,
    body: PrescriptiveFeedbackIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    rec = (
        apply_outlet_scope(db.query(PrescriptiveRecommendation), PrescriptiveRecommendation, allowed)
        .filter(PrescriptiveRecommendation.id == rec_id)
        .first()
    )
    if not rec:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recommendation not found")
    fb = RecommendationFeedback(
        recommendation_id=rec.id,
        outlet_id=rec.outlet_id,
        rating=body.rating,
        comment=body.comment.strip(),
        created_by=current_user.id,
    )
    db.add(fb)
    db.commit()
    db.refresh(fb)
    return {"id": fb.id, "recommendation_id": fb.recommendation_id, "rating": fb.rating, "comment": fb.comment}


@router.post("/prescriptive/scenarios/run", status_code=status.HTTP_201_CREATED)
def run_scenario_route(
    body: ScenarioRunIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    try:
        sim = run_scenario_simulation(
            db,
            scenario_type=body.scenario_type,
            scenario_name=body.scenario_name,
            baseline_ref_id=body.baseline_ref_id,
            adjustment_pct=body.adjustment_pct,
            hypothetical_replenishment_qty=body.hypothetical_replenishment_qty,
            allowed_outlet_ids=allowed,
            created_by=current_user.id,
        )
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    return _ser_sim(sim)


@router.get("/prescriptive/scenarios")
def list_scenarios(
    outlet_id: Optional[int] = Query(None, ge=1),
    scenario_type: Optional[str] = None,
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    q = apply_outlet_scope(db.query(ScenarioSimulation), ScenarioSimulation, allowed)
    if outlet_id is not None:
        q = q.filter(ScenarioSimulation.outlet_id == outlet_id)
    if scenario_type:
        q = q.filter(ScenarioSimulation.scenario_type == scenario_type)
    rows = q.order_by(ScenarioSimulation.created_at.desc(), ScenarioSimulation.id.desc()).limit(limit).all()
    return {"total": len(rows), "items": [_ser_sim(s) for s in rows]}


@router.get("/prescriptive/opportunities/outlets")
def list_outlet_opportunities(
    outlet_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    q = apply_outlet_scope(db.query(PrescriptiveRecommendation), PrescriptiveRecommendation, allowed)
    q = q.filter(PrescriptiveRecommendation.category.in_(["sales", "operational"]))
    if outlet_id is not None:
        q = q.filter(PrescriptiveRecommendation.outlet_id == outlet_id)
    rows = q.order_by(PrescriptiveRecommendation.priority_score.desc(), PrescriptiveRecommendation.id.desc()).limit(50).all()
    return {"total": len(rows), "items": [_ser_pr(r) for r in rows]}


@router.get("/prescriptive/opportunities/inventory")
def list_inventory_opportunities(
    outlet_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    q = apply_outlet_scope(db.query(PrescriptiveRecommendation), PrescriptiveRecommendation, allowed)
    q = q.filter(PrescriptiveRecommendation.category == "inventory")
    if outlet_id is not None:
        q = q.filter(PrescriptiveRecommendation.outlet_id == outlet_id)
    rows = q.order_by(PrescriptiveRecommendation.priority_score.desc(), PrescriptiveRecommendation.id.desc()).limit(50).all()
    return {"total": len(rows), "items": [_ser_pr(r) for r in rows]}


# ---------------------------------------------------------------------------
# Phase 5.6 — Recommendation Outcome Tracking & Business Impact Measurement
# ---------------------------------------------------------------------------

MANUAL_OBS_ROLES = frozenset({"admin", "regional_manager", "outlet_manager"})


class OutcomeStartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recommendation_id: int = Field(..., ge=1)
    outcome_type: Optional[str] = Field(
        None,
        pattern=r"^(sales_revenue|inventory_demand_and_stock|forecast_error_reduction|outlet_performance|manual_observation)$",
    )
    window_label: str = Field("initial", pattern=r"^(initial|intermediate|long_term|custom)$")
    frequency: str = Field("daily", pattern=r"^(daily|weekly)$")
    baseline_start: Optional[date] = None
    baseline_end: Optional[date] = None
    followup_start: Optional[date] = None
    followup_end: Optional[date] = None
    metric_name: Optional[str] = Field(None, min_length=2, max_length=60)
    metric_unit: Optional[str] = Field(None, min_length=1, max_length=30)


class ManualObservationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    period_start: date
    period_end: date
    metric_name: str = Field(..., min_length=2, max_length=60)
    metric_value: float
    metric_unit: str = Field(..., min_length=1, max_length=30)
    note: Optional[str] = Field(None, max_length=500)


class OutcomeRefreshIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    outlet_id: Optional[int] = Field(None, ge=1)
    outcome_id: Optional[int] = Field(None, ge=1)
    limit: int = Field(50, ge=1, le=200)


def _ser_outcome(o: PrescriptiveOutcome) -> dict[str, Any]:
    return {
        "id": o.id,
        "outcome_uid": o.outcome_uid,
        "recommendation_id": o.recommendation_id,
        "network_region": o.network_region,
        "outlet_id": o.outlet_id,
        "product_id": o.product_id,
        "outcome_type": o.outcome_type,
        "window_label": o.window_label,
        "frequency": o.frequency,
        "baseline_start": o.baseline_start.isoformat() if o.baseline_start else None,
        "baseline_end": o.baseline_end.isoformat() if o.baseline_end else None,
        "followup_start": o.followup_start.isoformat() if o.followup_start else None,
        "followup_end": o.followup_end.isoformat() if o.followup_end else None,
        "metric_name": o.metric_name,
        "metric_unit": o.metric_unit,
        "baseline_metric": _f(o.baseline_metric),
        "followup_metric": _f(o.followup_metric),
        "absolute_change": _f(o.absolute_change),
        "pct_change": _f(o.pct_change),
        "baseline_obs_count": o.baseline_obs_count,
        "followup_obs_count": o.followup_obs_count,
        "expected_impact": o.expected_impact_json,
        "observed_impact": o.observed_impact_json,
        "impact_comparison": o.impact_comparison_json or {},
        "outcome_status": o.outcome_status,
        "confidence_level": o.confidence_level,
        "data_completeness_pct": _f(o.data_completeness_pct),
        "missing_data_note": o.missing_data_note,
        "attribution_limitation": o.attribution_limitation,
        "calculation_basis": o.calculation_basis,
        "is_causal_claim": bool(o.is_causal_claim),
        "source_record_refs": o.source_record_refs_json or {},
        "last_evaluated_at": o.last_evaluated_at.isoformat() if o.last_evaluated_at else None,
        "created_at": o.created_at.isoformat() if o.created_at else None,
    }


def _ser_obs(ob: PrescriptiveOutcomeObservation) -> dict[str, Any]:
    return {
        "id": ob.id,
        "outcome_id": ob.outcome_id,
        "outlet_id": ob.outlet_id,
        "observation_source": ob.observation_source,
        "period_start": ob.period_start.isoformat(),
        "period_end": ob.period_end.isoformat(),
        "metric_name": ob.metric_name,
        "metric_value": _f(ob.metric_value),
        "metric_unit": ob.metric_unit,
        "is_complete_period": bool(ob.is_complete_period),
        "possible_censored_demand": bool(ob.possible_censored_demand),
        "source_ref_type": ob.source_ref_type,
        "source_ref_id": ob.source_ref_id,
        "note": ob.note,
        "recorded_at": ob.recorded_at.isoformat() if ob.recorded_at else None,
    }


def _ser_impact(a: PrescriptiveImpactAssessment) -> dict[str, Any]:
    return {
        "id": a.id,
        "assessment_uid": a.assessment_uid,
        "recommendation_id": a.recommendation_id,
        "outlet_id": a.outlet_id,
        "windows_evaluated": a.windows_evaluated,
        "windows": a.windows_json or [],
        "sustained_status": a.sustained_status,
        "reversal_detected": bool(a.reversal_detected),
        "repeated_weak_pattern": bool(a.repeated_weak_pattern),
        "advisory_feedback_note": a.advisory_feedback_note,
        "missing_history_note": a.missing_history_note,
        "evaluated_at": a.evaluated_at.isoformat() if a.evaluated_at else None,
    }


@router.post("/outcomes/start", status_code=status.HTTP_201_CREATED)
def start_outcome_route(
    body: OutcomeStartIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    rec = (
        apply_outlet_scope(db.query(PrescriptiveRecommendation), PrescriptiveRecommendation, allowed)
        .filter(PrescriptiveRecommendation.id == body.recommendation_id)
        .first()
    )
    if not rec:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recommendation not found")
    try:
        outcome, created = start_outcome_measurement(
            db,
            rec=rec,
            outcome_type=body.outcome_type,
            window_label=body.window_label,
            frequency=body.frequency,
            baseline_start=body.baseline_start,
            baseline_end=body.baseline_end,
            followup_start=body.followup_start,
            followup_end=body.followup_end,
            metric_name=body.metric_name,
            metric_unit=body.metric_unit,
            allowed_outlet_ids=allowed,
            created_by=current_user.id,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    return {"created": created, "outcome": _ser_outcome(outcome)}


@router.post("/outcomes/refresh")
def refresh_outcomes_route(
    body: OutcomeRefreshIn = OutcomeRefreshIn(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(body.outlet_id, allowed)
    q = apply_outlet_scope(db.query(PrescriptiveOutcome), PrescriptiveOutcome, allowed)
    if body.outlet_id is not None:
        q = q.filter(PrescriptiveOutcome.outlet_id == body.outlet_id)
    if body.outcome_id is not None:
        q = q.filter(PrescriptiveOutcome.id == body.outcome_id)
    rows = q.order_by(PrescriptiveOutcome.created_at.desc(), PrescriptiveOutcome.id.desc()).limit(body.limit).all()
    refreshed = [
        evaluate_outcome(db, o, allowed_outlet_ids=allowed, evaluated_by=current_user.id)
        for o in rows
    ]
    return {"refreshed_count": len(refreshed), "items": [_ser_outcome(o) for o in refreshed]}


@router.get("/outcomes/effectiveness")
def outcomes_effectiveness_route(
    outlet_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    return compute_effectiveness_analytics(db, allowed_outlet_ids=allowed, outlet_id=outlet_id)


@router.get("/outcomes")
def list_outcomes_route(
    outlet_id: Optional[int] = Query(None, ge=1),
    product_id: Optional[int] = Query(None, ge=1),
    category: Optional[str] = None,
    outcome_status: Optional[str] = Query(None, alias="status"),
    window_label: Optional[str] = None,
    recommendation_id: Optional[int] = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    q = apply_outlet_scope(db.query(PrescriptiveOutcome), PrescriptiveOutcome, allowed)
    if outlet_id is not None:
        q = q.filter(PrescriptiveOutcome.outlet_id == outlet_id)
    if product_id is not None:
        q = q.filter(PrescriptiveOutcome.product_id == product_id)
    if outcome_status:
        q = q.filter(PrescriptiveOutcome.outcome_status == outcome_status)
    if window_label:
        q = q.filter(PrescriptiveOutcome.window_label == window_label)
    if recommendation_id is not None:
        q = q.filter(PrescriptiveOutcome.recommendation_id == recommendation_id)
    if category:
        rec_ids = [
            r.id
            for r in apply_outlet_scope(db.query(PrescriptiveRecommendation), PrescriptiveRecommendation, allowed)
            .filter(PrescriptiveRecommendation.category == category)
            .all()
        ]
        if not rec_ids:
            return {"total": 0, "items": []}
        q = q.filter(PrescriptiveOutcome.recommendation_id.in_(rec_ids))
    total = q.count()
    rows = (
        q.order_by(PrescriptiveOutcome.created_at.desc(), PrescriptiveOutcome.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return {"total": total, "items": [_ser_outcome(o) for o in rows]}


@router.get("/outcomes/{outcome_id}")
def get_outcome_detail_route(
    outcome_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    outcome = (
        apply_outlet_scope(db.query(PrescriptiveOutcome), PrescriptiveOutcome, allowed)
        .filter(PrescriptiveOutcome.id == outcome_id)
        .first()
    )
    if not outcome:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Outcome not found")
    rec = (
        apply_outlet_scope(db.query(PrescriptiveRecommendation), PrescriptiveRecommendation, allowed)
        .filter(PrescriptiveRecommendation.id == outcome.recommendation_id)
        .first()
    )
    obs = (
        apply_outlet_scope(db.query(PrescriptiveOutcomeObservation), PrescriptiveOutcomeObservation, allowed)
        .filter(PrescriptiveOutcomeObservation.outcome_id == outcome.id)
        .order_by(PrescriptiveOutcomeObservation.period_start.asc(), PrescriptiveOutcomeObservation.id.asc())
        .all()
    )
    return {
        "outcome": _ser_outcome(outcome),
        "recommendation": _ser_pr(rec) if rec else None,
        "observations": [_ser_obs(ob) for ob in obs],
    }


@router.post("/outcomes/{outcome_id}/observations", status_code=status.HTTP_201_CREATED)
def record_manual_observation_route(
    outcome_id: int,
    body: ManualObservationIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    role_name = current_user.role.name if current_user.role else ""
    if role_name not in MANUAL_OBS_ROLES:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized to record manual outcome observations.")
    allowed = scoped_outlet_ids(current_user, db)
    outcome = (
        apply_outlet_scope(db.query(PrescriptiveOutcome), PrescriptiveOutcome, allowed)
        .filter(PrescriptiveOutcome.id == outcome_id)
        .first()
    )
    if not outcome:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Outcome not found")
    try:
        obs, created = record_manual_observation(
            db,
            outcome=outcome,
            period_start=body.period_start,
            period_end=body.period_end,
            metric_name=body.metric_name,
            metric_value=body.metric_value,
            metric_unit=body.metric_unit,
            note=body.note,
            user=current_user,
            allowed_outlet_ids=allowed,
        )
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    return {"created": created, "observation": _ser_obs(obs), "outcome_status": outcome.outcome_status}


@router.get("/outcomes/{outcome_id}/comparison")
def get_outcome_comparison_route(
    outcome_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    outcome = (
        apply_outlet_scope(db.query(PrescriptiveOutcome), PrescriptiveOutcome, allowed)
        .filter(PrescriptiveOutcome.id == outcome_id)
        .first()
    )
    if not outcome:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Outcome not found")
    return {
        "outcome_id": outcome.id,
        "recommendation_id": outcome.recommendation_id,
        "window_label": outcome.window_label,
        "baseline_period": {"start": outcome.baseline_start.isoformat(), "end": outcome.baseline_end.isoformat()},
        "followup_period": {"start": outcome.followup_start.isoformat(), "end": outcome.followup_end.isoformat()},
        "data_completeness_pct": _f(outcome.data_completeness_pct),
        "outcome_status": outcome.outcome_status,
        "comparison": outcome.impact_comparison_json or {},
        "attribution_limitation": outcome.attribution_limitation,
        "is_causal_claim": False,
    }


@router.post("/recommendations/{rec_id}/sustained-impact/evaluate")
def evaluate_sustained_impact_route(
    rec_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    rec = (
        apply_outlet_scope(db.query(PrescriptiveRecommendation), PrescriptiveRecommendation, allowed)
        .filter(PrescriptiveRecommendation.id == rec_id)
        .first()
    )
    if not rec:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recommendation not found")
    assessment = assess_sustained_impact(db, rec=rec, evaluated_by=current_user.id)
    return _ser_impact(assessment)


@router.get("/recommendations/{rec_id}/sustained-impact")
def get_sustained_impact_route(
    rec_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    rec = (
        apply_outlet_scope(db.query(PrescriptiveRecommendation), PrescriptiveRecommendation, allowed)
        .filter(PrescriptiveRecommendation.id == rec_id)
        .first()
    )
    if not rec:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recommendation not found")
    assessment = (
        apply_outlet_scope(db.query(PrescriptiveImpactAssessment), PrescriptiveImpactAssessment, allowed)
        .filter(PrescriptiveImpactAssessment.recommendation_id == rec.id)
        .first()
    )
    outcomes = (
        apply_outlet_scope(db.query(PrescriptiveOutcome), PrescriptiveOutcome, allowed)
        .filter(PrescriptiveOutcome.recommendation_id == rec.id)
        .order_by(PrescriptiveOutcome.followup_start.asc(), PrescriptiveOutcome.id.asc())
        .all()
    )
    return {
        "recommendation_id": rec.id,
        "assessment": _ser_impact(assessment) if assessment else None,
        "windows": [_ser_outcome(o) for o in outcomes],
    }


@router.get("/outcomes/sustained/history")
def list_sustained_history_route(
    outlet_id: Optional[int] = Query(None, ge=1),
    sustained_status: Optional[str] = None,
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_requested_outlet_allowed(outlet_id, allowed)
    q = apply_outlet_scope(db.query(PrescriptiveImpactAssessment), PrescriptiveImpactAssessment, allowed)
    if outlet_id is not None:
        q = q.filter(PrescriptiveImpactAssessment.outlet_id == outlet_id)
    if sustained_status:
        q = q.filter(PrescriptiveImpactAssessment.sustained_status == sustained_status)
    rows = q.order_by(PrescriptiveImpactAssessment.evaluated_at.desc(), PrescriptiveImpactAssessment.id.desc()).limit(limit).all()
    return {"total": len(rows), "items": [_ser_impact(a) for a in rows]}
