"""
Module 8.5 — Explainable Business Decision Intelligence REST API
-----------------------------------------------------------------
Prefix: /api/v1/decision-intelligence
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, scoped_outlet_ids
from app.database import get_db
from app.models.decision_intelligence import (
    DecisionExplanation,
    DecisionExplanationOutcome,
    DecisionExplanationVersion,
)
from app.models.user import User
from app.schemas.decision_intelligence import (
    DecisionExplanationOut,
    DecisionExplanationOutcomeOut,
    DecisionExplanationVersionOut,
    GenerateExplanationRequest,
    RecordDecisionOutcomeRequest,
)
from app.services.decision_intelligence.engine import (
    DecisionIntelError,
    DecisionIntelForbiddenError,
    DecisionIntelNotFoundError,
    _ensure_outlet_allowed,
    generate_or_update_explanation,
    get_source_coverage_matrix,
    record_explanation_outcome,
)
from app.services.decision_intelligence.evaluator import (
    CONFIDENCE_METHODOLOGY_VERSION,
    METHODOLOGY_VERSION,
)

router = APIRouter(prefix="/api/v1/decision-intelligence", tags=["Decision Intelligence"])


def _get_expl_or_err(db: Session, expl_id: int, current_user: User) -> DecisionExplanation:
    expl = db.query(DecisionExplanation).filter(DecisionExplanation.id == expl_id).first()
    if not expl:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Decision explanation not found")
    try:
        _ensure_outlet_allowed(expl.outlet_id, scoped_outlet_ids(current_user, db))
    except DecisionIntelForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    return expl


@router.get("/methodology")
def get_methodology(current_user: User = Depends(get_current_user)):
    return {
        "methodology_version": METHODOLOGY_VERSION,
        "confidence_methodology_version": CONFIDENCE_METHODOLOGY_VERSION,
        "core_principle": "Explain only what the system can substantiate from real records.",
        "confidence_weights": {"model_confidence": 0.40, "evidence_completeness": 0.35, "data_quality": 0.25},
        "statistically_calibrated": False,
        "quality_checks": 11,
        "reasoning_steps": 9,
    }


@router.get("/coverage")
def get_coverage(current_user: User = Depends(get_current_user)):
    return {"sources": get_source_coverage_matrix()}


@router.get("/overview")
def get_overview(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    allowed = scoped_outlet_ids(current_user, db)
    rows = db.query(DecisionExplanation).all()
    if allowed is not None:
        aset = set(allowed)
        rows = [r for r in rows if r.outlet_id in aset]
    return {
        "total_explanations": len(rows),
        "needs_review": sum(1 for r in rows if r.status == "NEEDS_REVIEW"),
        "insufficient_evidence": sum(1 for r in rows if r.coverage_status == "INSUFFICIENT_EVIDENCE"),
        "supported": sum(1 for r in rows if r.coverage_status == "SUPPORTED"),
        "avg_quality_score_pct": round(
            sum(float(r.quality_evaluation_json.get("score_pct", 0)) for r in rows) / len(rows), 2
        ) if rows else None,
        "coverage_matrix": get_source_coverage_matrix(),
    }


@router.post("/explanations/generate", response_model=DecisionExplanationOut, status_code=status.HTTP_201_CREATED)
def generate_explanation(
    payload: GenerateExplanationRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        expl, _ = generate_or_update_explanation(
            db,
            current_user=current_user,
            allowed_outlet_ids=scoped_outlet_ids(current_user, db),
            source_module=payload.source_module,
            source_record_id=payload.source_record_id,
            force_new_version=payload.force_new_version,
            change_reason=payload.change_reason,
        )
        return expl
    except DecisionIntelNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc))
    except DecisionIntelForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except DecisionIntelError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.get("/explanations", response_model=list[DecisionExplanationOut])
def list_explanations(
    outlet_id: Optional[int] = Query(None),
    domain: Optional[str] = Query(None),
    source_module: Optional[str] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id is not None and allowed is not None and outlet_id not in set(allowed):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
    q = db.query(DecisionExplanation)
    if allowed is not None:
        q = q.filter(DecisionExplanation.outlet_id.in_(allowed))
    if outlet_id is not None:
        q = q.filter(DecisionExplanation.outlet_id == outlet_id)
    if domain:
        q = q.filter(DecisionExplanation.domain == domain)
    if source_module:
        q = q.filter(DecisionExplanation.source_module == source_module)
    if status_filter:
        q = q.filter(DecisionExplanation.status == status_filter)
    return q.order_by(DecisionExplanation.updated_at.desc(), DecisionExplanation.id.desc()).offset(offset).limit(limit).all()


@router.get("/explanations/{expl_id}", response_model=DecisionExplanationOut)
def get_explanation(expl_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return _get_expl_or_err(db, expl_id, current_user)


@router.get("/explanations/{expl_id}/versions", response_model=list[DecisionExplanationVersionOut])
def get_explanation_versions(expl_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    expl = _get_expl_or_err(db, expl_id, current_user)
    return (
        db.query(DecisionExplanationVersion)
        .filter(DecisionExplanationVersion.explanation_id == expl.id)
        .order_by(DecisionExplanationVersion.version_number.desc())
        .all()
    )


@router.get("/explanations/{expl_id}/evidence")
def get_explanation_evidence(expl_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    expl = _get_expl_or_err(db, expl_id, current_user)
    return {"explanation_id": expl.id, "evidence": expl.evidence_json, "coverage_status": expl.coverage_status}


@router.get("/explanations/{expl_id}/alternatives")
def get_explanation_alternatives(expl_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    expl = _get_expl_or_err(db, expl_id, current_user)
    return {"explanation_id": expl.id, "alternatives": expl.alternatives_json}


@router.get("/explanations/{expl_id}/risks")
def get_explanation_risks(expl_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    expl = _get_expl_or_err(db, expl_id, current_user)
    return {"explanation_id": expl.id, "risk": expl.risk_json, "assumptions": expl.assumptions_json, "limitations": expl.limitations_json}


@router.get("/explanations/{expl_id}/confidence")
def get_explanation_confidence(expl_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    expl = _get_expl_or_err(db, expl_id, current_user)
    return {"explanation_id": expl.id, "confidence": expl.confidence_json}


@router.post("/explanations/{expl_id}/outcomes", response_model=DecisionExplanationOutcomeOut, status_code=status.HTTP_201_CREATED)
def record_outcome(
    expl_id: int,
    payload: RecordDecisionOutcomeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        out, _ = record_explanation_outcome(
            db,
            explanation_id=expl_id,
            actor=current_user,
            allowed_outlet_ids=scoped_outlet_ids(current_user, db),
            decision_status=payload.decision_status,
            reason=payload.reason,
            approval_request_id=payload.approval_request_id,
            execution_ref=payload.execution_ref,
            outcome_metrics=payload.outcome_metrics,
            idempotency_key=payload.idempotency_key,
        )
        return out
    except DecisionIntelNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc))
    except DecisionIntelForbiddenError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except DecisionIntelError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.get("/explanations/{expl_id}/outcomes", response_model=list[DecisionExplanationOutcomeOut])
def list_explanation_outcomes(expl_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    expl = _get_expl_or_err(db, expl_id, current_user)
    return (
        db.query(DecisionExplanationOutcome)
        .filter(DecisionExplanationOutcome.explanation_id == expl.id)
        .order_by(DecisionExplanationOutcome.created_at.desc(), DecisionExplanationOutcome.id.desc())
        .all()
    )
