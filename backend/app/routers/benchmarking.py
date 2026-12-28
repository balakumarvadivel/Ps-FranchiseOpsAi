"""
Module 8.1 — Cross-Outlet Intelligence & Benchmarking REST API
--------------------------------------------------------------
Prefix: /api/v1/benchmarking

All routes enforce JWT auth (`get_current_user`) and strict fail-closed
outlet-level authorization (`scoped_outlet_ids`).
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, require_role, scoped_outlet_ids
from app.database import get_db
from app.models.benchmarking import (
    BenchmarkFinding,
    BenchmarkOutletScore,
    BenchmarkProfile,
    BenchmarkRun,
)
from app.models.user import User
from app.schemas.benchmarking import (
    BenchmarkFindingOut,
    BenchmarkOutletScoreOut,
    BenchmarkProfileCreate,
    BenchmarkProfileOut,
    BenchmarkRunCreate,
    BenchmarkRunDetailOut,
    BenchmarkRunSummaryOut,
)
from app.services.benchmarking.engine import (
    BenchmarkingError,
    BenchmarkingForbiddenError,
    compute_trends,
    ensure_run_accessible,
    execute_benchmark_run,
    route_finding_to_recommendation,
    trigger_orchestration_for_run,
)
from app.services.benchmarking.scoring import (
    DEFAULT_DOMAIN_WEIGHTS,
    DEFAULT_METRIC_WEIGHTS,
    METRIC_SPECS,
    METHODOLOGY_VERSION,
    UNAVAILABLE_METRICS_DISCLOSURE,
    validate_weights,
)

router = APIRouter(prefix="/api/v1/benchmarking", tags=["Cross-Outlet Benchmarking"])


def _get_authorized_run(db: Session, run_id: int, current_user: User) -> BenchmarkRun:
    run = db.query(BenchmarkRun).filter(BenchmarkRun.id == run_id).first()
    if not run:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Benchmark run not found")
    allowed = scoped_outlet_ids(current_user, db)
    try:
        ensure_run_accessible(db, run, allowed)
    except BenchmarkingForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    return run


@router.get("/methodology")
def get_methodology(current_user: User = Depends(get_current_user)):
    return {
        "methodology_version": METHODOLOGY_VERSION,
        "default_domain_weights": DEFAULT_DOMAIN_WEIGHTS,
        "default_metric_weights": DEFAULT_METRIC_WEIGHTS,
        "metrics": METRIC_SPECS,
        "normalization": {
            "method": "min_max_0_100",
            "outlier_protection": "Tukey IQR winsorization (default multiplier 1.5, applied when >= 4 comparable outlets report metric; raw values preserved)",
            "zero_variance_rule": "Tied comparable values receive neutral 50.0 and are flagged zero_variance=true",
            "missing_data_rule": "Weights are renormalized over available metrics only; no artificial neutral defaults",
        },
        "confidence_thresholds": {
            "HIGH": ">= 80% weighted completeness",
            "MEDIUM": "50% to < 80% weighted completeness",
            "LOW": "min_completeness_pct (default 35%) to < 50%",
            "INSUFFICIENT": "< min_completeness_pct (excluded from rankings)",
        },
        "tiering_rules": {
            "LEADER": "Top quartile and >= median + 5.0 pts (when spread >= 5.0 pts)",
            "LAGGING": "Bottom quartile and <= median - 5.0 pts (when spread >= 5.0 pts)",
            "AVERAGE": "Middle band or narrow spread (< 5.0 pts)",
            "SINGLE_OUTLET_SCOPE": "Only 1 authorized comparable outlet in scope (no peer ranking)",
            "INSUFFICIENT_DATA": "Below minimum completeness or < 2 comparable outlets",
        },
        "unavailable_metrics": UNAVAILABLE_METRICS_DISCLOSURE,
    }


@router.get("/profiles", response_model=list[BenchmarkProfileOut])
def list_profiles(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return (
        db.query(BenchmarkProfile)
        .filter(BenchmarkProfile.is_active.is_(True))
        .order_by(BenchmarkProfile.is_default.desc(), BenchmarkProfile.id.asc())
        .all()
    )


@router.post(
    "/profiles",
    response_model=BenchmarkProfileOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_role("admin"))],
)
def create_profile(
    payload: BenchmarkProfileCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if db.query(BenchmarkProfile).filter(BenchmarkProfile.profile_key == payload.profile_key).first():
        raise HTTPException(status.HTTP_409_CONFLICT, "Profile key already exists")
    try:
        dw, mw = validate_weights(payload.domain_weights, payload.metric_weights)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))

    if payload.is_default:
        db.query(BenchmarkProfile).update({"is_default": False})

    prof = BenchmarkProfile(
        profile_key=payload.profile_key,
        name=payload.name,
        description=payload.description,
        methodology_version=METHODOLOGY_VERSION,
        domain_weights_json=dw,
        metric_weights_json=mw,
        outlier_iqr_multiplier=payload.outlier_iqr_multiplier,
        min_comparable_outlets=payload.min_comparable_outlets,
        min_completeness_pct=payload.min_completeness_pct,
        include_inactive=payload.include_inactive,
        is_default=payload.is_default,
        is_active=True,
        created_by_user_id=current_user.id,
    )
    db.add(prof)
    db.commit()
    db.refresh(prof)
    return prof


@router.post("/runs", response_model=BenchmarkRunDetailOut, status_code=status.HTTP_201_CREATED)
def create_benchmark_run(
    payload: BenchmarkRunCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    try:
        run = execute_benchmark_run(
            db,
            current_user=current_user,
            allowed_outlet_ids=allowed,
            days=payload.days,
            period_start=payload.period_start,
            period_end=payload.period_end,
            requested_outlet_ids=payload.outlet_ids,
            region=payload.region,
            profile_id=payload.profile_id,
            title=payload.title,
            include_inactive=payload.include_inactive,
        )
    except BenchmarkingForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except BenchmarkingError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))

    scores = (
        db.query(BenchmarkOutletScore)
        .filter(BenchmarkOutletScore.run_id == run.id)
        .order_by(BenchmarkOutletScore.rank.is_(None), BenchmarkOutletScore.rank.asc(), BenchmarkOutletScore.outlet_id.asc())
        .all()
    )
    f_cnt = db.query(BenchmarkFinding).filter(BenchmarkFinding.run_id == run.id).count()
    out = BenchmarkRunDetailOut.model_validate(run)
    out.scores = [BenchmarkOutletScoreOut.model_validate(s) for s in scores]
    out.findings_count = f_cnt
    return out


@router.get("/runs", response_model=list[BenchmarkRunSummaryOut])
def list_benchmark_runs(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    runs = db.query(BenchmarkRun).order_by(BenchmarkRun.created_at.desc(), BenchmarkRun.id.desc()).all()
    if allowed is not None:
        allowed_set = set(allowed)
        runs = [
            r for r in runs
            if (r.outlet_ids_json or []) and set(r.outlet_ids_json).issubset(allowed_set)
        ]
    return runs[offset: offset + limit]


@router.get("/runs/{run_id}", response_model=BenchmarkRunDetailOut)
def get_benchmark_run(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = _get_authorized_run(db, run_id, current_user)
    scores = (
        db.query(BenchmarkOutletScore)
        .filter(BenchmarkOutletScore.run_id == run.id)
        .order_by(BenchmarkOutletScore.rank.is_(None), BenchmarkOutletScore.rank.asc(), BenchmarkOutletScore.outlet_id.asc())
        .all()
    )
    f_cnt = db.query(BenchmarkFinding).filter(BenchmarkFinding.run_id == run.id).count()
    out = BenchmarkRunDetailOut.model_validate(run)
    out.scores = [BenchmarkOutletScoreOut.model_validate(s) for s in scores]
    out.findings_count = f_cnt
    return out


@router.get("/runs/{run_id}/compare")
def compare_outlets(
    run_id: int,
    outlet_ids: Optional[str] = Query(None, description="Comma-separated outlet IDs to compare"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = _get_authorized_run(db, run_id, current_user)
    allowed = scoped_outlet_ids(current_user, db)
    selected_ids: Optional[list[int]] = None
    if outlet_ids:
        try:
            selected_ids = [int(x.strip()) for x in outlet_ids.split(",") if x.strip()]
        except ValueError:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "outlet_ids must be comma-separated integers")
        if allowed is not None and not set(selected_ids).issubset(set(allowed)):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Requested outlet(s) outside authorized scope")

    q = db.query(BenchmarkOutletScore).filter(BenchmarkOutletScore.run_id == run.id)
    if selected_ids:
        q = q.filter(BenchmarkOutletScore.outlet_id.in_(selected_ids))
    scores = q.order_by(BenchmarkOutletScore.rank.is_(None), BenchmarkOutletScore.rank.asc(), BenchmarkOutletScore.outlet_id.asc()).all()

    metric_rows = []
    for mk, spec in METRIC_SPECS.items():
        m_stat = (run.summary_json or {}).get("metric_stats", {}).get(mk, {})
        entries = []
        for s in scores:
            m = (s.metrics_json or {}).get(mk, {})
            entries.append({
                "outlet_id": s.outlet_id,
                "outlet_name": s.outlet_name,
                "raw_value": m.get("value"),
                "availability": m.get("availability", "unavailable"),
                "reason": m.get("reason"),
                "normalized_score": (s.normalized_scores_json or {}).get(mk),
                "outlier_flag": (s.outlier_flags_json or {}).get(mk),
            })
        metric_rows.append({
            "metric_key": mk,
            "domain": spec["domain"],
            "label": spec["label"],
            "unit": spec["unit"],
            "direction": spec["direction"],
            "observation_kind": spec["observation_kind"],
            "formula": spec["formula"],
            "stats": m_stat,
            "outlets": entries,
        })

    return {
        "run_uid": run.run_uid,
        "period_start": run.period_start.isoformat(),
        "period_end": run.period_end.isoformat(),
        "methodology_version": run.methodology_version,
        "outlets": [BenchmarkOutletScoreOut.model_validate(s).model_dump() for s in scores],
        "metrics": metric_rows,
        "unavailable_metrics": UNAVAILABLE_METRICS_DISCLOSURE,
    }


@router.get("/runs/{run_id}/metrics/{metric_key}")
def get_metric_breakdown(
    run_id: int,
    metric_key: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if metric_key not in METRIC_SPECS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown metric_key: {metric_key}")
    run = _get_authorized_run(db, run_id, current_user)
    scores = db.query(BenchmarkOutletScore).filter(BenchmarkOutletScore.run_id == run.id).order_by(BenchmarkOutletScore.outlet_id.asc()).all()
    spec = METRIC_SPECS[metric_key]
    return {
        "run_uid": run.run_uid,
        "metric_key": metric_key,
        **spec,
        "stats": (run.summary_json or {}).get("metric_stats", {}).get(metric_key, {}),
        "outlets": [
            {
                "outlet_id": s.outlet_id,
                "outlet_name": s.outlet_name,
                "raw_value": (s.metrics_json or {}).get(metric_key, {}).get("value"),
                "availability": (s.metrics_json or {}).get(metric_key, {}).get("availability", "unavailable"),
                "reason": (s.metrics_json or {}).get(metric_key, {}).get("reason"),
                "normalized_score": (s.normalized_scores_json or {}).get(metric_key),
                "outlier_flag": (s.outlier_flags_json or {}).get(metric_key),
            }
            for s in scores
        ],
    }


@router.get("/runs/{run_id}/findings", response_model=list[BenchmarkFindingOut])
def list_run_findings(
    run_id: int,
    finding_type: Optional[str] = Query(None),
    domain: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = _get_authorized_run(db, run_id, current_user)
    q = db.query(BenchmarkFinding).filter(BenchmarkFinding.run_id == run.id)
    if finding_type:
        q = q.filter(BenchmarkFinding.finding_type == finding_type)
    if domain:
        q = q.filter(BenchmarkFinding.domain == domain)
    return q.order_by(BenchmarkFinding.id.asc()).offset(offset).limit(limit).all()


@router.post(
    "/findings/{finding_id}/recommend",
    dependencies=[Depends(require_role("admin", "regional_manager"))],
)
def recommend_from_finding(
    finding_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    finding = db.query(BenchmarkFinding).filter(BenchmarkFinding.id == finding_id).first()
    if not finding:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Benchmark finding not found")
    run = _get_authorized_run(db, finding.run_id, current_user)
    rec = route_finding_to_recommendation(db, finding, run, current_user)
    return {
        "finding_uid": finding.finding_uid,
        "finding_status": finding.status,
        "recommendation_id": rec.id,
        "recommendation_status": rec.status,
    }


@router.post(
    "/runs/{run_id}/orchestrate",
    dependencies=[Depends(require_role("admin", "regional_manager"))],
)
def orchestrate_run_review(
    run_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    run = _get_authorized_run(db, run_id, current_user)
    return trigger_orchestration_for_run(db, run, current_user)


@router.get("/trends")
def get_benchmark_trends(
    periods: int = Query(4, ge=2, le=12),
    bucket_days: int = Query(30, ge=7, le=90),
    outlet_ids: Optional[str] = Query(None, description="Comma-separated outlet IDs"),
    region: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    if current_user.role.name == "regional_manager" and region and region != current_user.region:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Regional managers cannot view trends outside their region")
    selected: Optional[list[int]] = None
    if outlet_ids:
        try:
            selected = [int(x.strip()) for x in outlet_ids.split(",") if x.strip()]
        except ValueError:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "outlet_ids must be comma-separated integers")
    try:
        return compute_trends(
            db,
            allowed_outlet_ids=allowed,
            requested_outlet_ids=selected,
            region=region,
            periods=periods,
            bucket_days=bucket_days,
        )
    except BenchmarkingForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
