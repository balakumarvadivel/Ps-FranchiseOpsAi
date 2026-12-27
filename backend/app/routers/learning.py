"""
Module 7, Phase 7.4: Adaptive Learning & Feedback API
-----------------------------------------------------
Mounted under `/api/v1/orchestration/learning`.
Every endpoint enforces JWT auth + fail-closed `scoped_outlet_ids` + `extra="forbid"`.
"""
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, scoped_outlet_ids
from app.database import get_db
from app.models.learning import (
    AgentLearningAuditEvent,
    AgentLearningEvaluation,
    AgentLearningFeedback,
    AgentLearningOutcome,
    AgentLearningProfile,
)
from app.models.user import User
from app.schemas.learning import (
    ProfileDecisionRequest,
    ProposeProfileRequest,
    RecordOutcomeRequest,
    RunEvaluationRequest,
    SubmitFeedbackRequest,
    VerifyFeedbackRequest,
    VerifyOutcomeRequest,
)
from app.services.learning.evaluation import get_agent_learning_metrics, run_learning_evaluation
from app.services.learning.feedback import submit_feedback, verify_feedback
from app.services.learning.governance import (
    LearningConflictError,
    LearningError,
    LearningPermissionError,
)
from app.services.learning.outcomes import record_outcome, verify_outcome
from app.services.learning.profiles import (
    approve_learning_profile,
    propose_learning_profile,
    reject_learning_profile,
    rollback_learning_profile,
)

router = APIRouter(prefix="/api/v1/orchestration/learning", tags=["Adaptive Learning & Feedback"])


def _assert_outlet_access(outlet_id: Optional[int], allowed: Optional[list[int]]) -> None:
    if allowed is not None:
        if outlet_id is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Global learning scope requires admin role.",
            )
        if outlet_id not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized for this outlet.",
            )


def _ser_fb(f: AgentLearningFeedback) -> dict[str, Any]:
    return {
        "feedback_uid": f.feedback_uid,
        "agent_key": f.agent_key,
        "outlet_id": f.outlet_id,
        "run_id": f.run_id,
        "delegation_id": f.delegation_id,
        "recommendation_id": f.recommendation_id,
        "feedback_type": f.feedback_type,
        "feedback_source": f.feedback_source,
        "notes": f.notes,
        "confidence": float(f.confidence) if f.confidence is not None else None,
        "verification_status": f.verification_status,
        "evidence_refs": list(f.evidence_refs_json or []),
        "evidence_fingerprint": f.evidence_fingerprint,
        "is_duplicate_evidence": bool(f.is_duplicate_evidence),
        "submitted_by_email": f.submitted_by_email,
        "verified_at": f.verified_at.isoformat() if f.verified_at else None,
        "created_at": f.created_at.isoformat() if f.created_at else None,
    }


def _ser_out(o: AgentLearningOutcome) -> dict[str, Any]:
    return {
        "outcome_uid": o.outcome_uid,
        "agent_key": o.agent_key,
        "outlet_id": o.outlet_id,
        "run_id": o.run_id,
        "delegation_id": o.delegation_id,
        "recommendation_id": o.recommendation_id,
        "linked_outcome_table": o.linked_outcome_table,
        "linked_outcome_id": o.linked_outcome_id,
        "expected_summary": o.expected_summary,
        "expected_metric_value": float(o.expected_metric_value) if o.expected_metric_value is not None else None,
        "observed_summary": o.observed_summary,
        "observed_metric_value": float(o.observed_metric_value) if o.observed_metric_value is not None else None,
        "outcome_alignment": o.outcome_alignment,
        "verification_status": o.verification_status,
        "evidence_refs": list(o.evidence_refs_json or []),
        "is_duplicate_evidence": bool(o.is_duplicate_evidence),
        "observed_at": o.observed_at.isoformat() if o.observed_at else None,
        "verified_at": o.verified_at.isoformat() if o.verified_at else None,
        "created_at": o.created_at.isoformat() if o.created_at else None,
    }


def _ser_eval(e: AgentLearningEvaluation) -> dict[str, Any]:
    return {
        "evaluation_uid": e.evaluation_uid,
        "agent_key": e.agent_key,
        "outlet_id": e.outlet_id,
        "window_days": e.window_days,
        "sample_size_total": e.sample_size_total,
        "verified_feedback_count": e.verified_feedback_count,
        "verified_outcome_count": e.verified_outcome_count,
        "unverified_or_missing_count": e.unverified_or_missing_count,
        "duplicate_evidence_count": e.duplicate_evidence_count,
        "evidence_quality_status": e.evidence_quality_status,
        "confidence_score": float(e.confidence_score) if e.confidence_score is not None else None,
        "performance_score": float(e.performance_score) if e.performance_score is not None else None,
        "baseline_score": float(e.baseline_score) if e.baseline_score is not None else None,
        "degradation_detected": bool(e.degradation_detected),
        "dominant_user_ratio": float(e.dominant_user_ratio) if e.dominant_user_ratio is not None else None,
        "metrics": e.metrics_json or {},
        "explanation": e.explanation,
        "created_at": e.created_at.isoformat() if e.created_at else None,
    }


def _ser_profile(p: AgentLearningProfile) -> dict[str, Any]:
    return {
        "profile_uid": p.profile_uid,
        "agent_key": p.agent_key,
        "outlet_id": p.outlet_id,
        "outlet_scope_key": p.outlet_scope_key,
        "version": p.version,
        "status": p.status,
        "parameters": p.parameters_json or {},
        "evidence_summary": p.evidence_summary_json or {},
        "previous_active_profile_id": p.previous_active_profile_id,
        "proposed_by_email": p.proposed_by_email,
        "approved_by_email": p.approved_by_email,
        "decision_reason": p.decision_reason,
        "approved_at": p.approved_at.isoformat() if p.approved_at else None,
        "rejected_at": p.rejected_at.isoformat() if p.rejected_at else None,
        "rolled_back_at": p.rolled_back_at.isoformat() if p.rolled_back_at else None,
        "created_at": p.created_at.isoformat() if p.created_at else None,
    }


@router.post("/feedback", status_code=status.HTTP_201_CREATED)
def post_feedback(
    payload: SubmitFeedbackRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_outlet_access(payload.outlet_id, allowed)
    try:
        fb, created = submit_feedback(
            db,
            submitter=current_user,
            agent_key=payload.agent_key,
            outlet_id=payload.outlet_id,
            feedback_type=payload.feedback_type,
            notes=payload.notes,
            feedback_source=payload.feedback_source,
            run_id=payload.run_id,
            delegation_id=payload.delegation_id,
            recommendation_id=payload.recommendation_id,
            conflict_resolution_id=payload.conflict_resolution_id,
            correction=payload.correction,
            confidence=payload.confidence,
            evidence_refs=payload.evidence_refs,
            idempotency_key=payload.idempotency_key,
        )
    except LearningConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except LearningError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    out = _ser_fb(fb)
    out["idempotent_replay"] = not created
    return out


@router.get("/feedback")
def list_feedback(
    agent_key: Optional[str] = None,
    outlet_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id is not None:
        _assert_outlet_access(outlet_id, allowed)
    q = db.query(AgentLearningFeedback)
    if allowed is not None:
        q = q.filter(AgentLearningFeedback.outlet_id.in_(allowed))
    if outlet_id is not None:
        q = q.filter(AgentLearningFeedback.outlet_id == outlet_id)
    if agent_key:
        q = q.filter(AgentLearningFeedback.agent_key == agent_key)
    rows = q.order_by(AgentLearningFeedback.created_at.desc(), AgentLearningFeedback.id.desc()).limit(100).all()
    return {"items": [_ser_fb(f) for f in rows], "total": len(rows)}


@router.post("/feedback/{feedback_uid}/verify")
def verify_feedback_endpoint(
    feedback_uid: str,
    payload: VerifyFeedbackRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    fb = db.query(AgentLearningFeedback).filter(AgentLearningFeedback.feedback_uid == feedback_uid).first()
    if not fb:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Feedback not found.")
    _assert_outlet_access(fb.outlet_id, allowed)
    try:
        updated = verify_feedback(db, feedback=fb, verifier=current_user, decision=payload.decision, reason=payload.reason)
    except LearningConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except LearningError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return _ser_fb(updated)


@router.post("/outcomes", status_code=status.HTTP_201_CREATED)
def post_outcome(
    payload: RecordOutcomeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_outlet_access(payload.outlet_id, allowed)
    try:
        out, created = record_outcome(
            db,
            recorder=current_user,
            agent_key=payload.agent_key,
            outlet_id=payload.outlet_id,
            expected_summary=payload.expected_summary,
            expected_metric_value=payload.expected_metric_value,
            observed_summary=payload.observed_summary,
            observed_metric_value=payload.observed_metric_value,
            outcome_alignment=payload.outcome_alignment,
            run_id=payload.run_id,
            delegation_id=payload.delegation_id,
            recommendation_id=payload.recommendation_id,
            linked_outcome_table=payload.linked_outcome_table,
            linked_outcome_id=payload.linked_outcome_id,
            evidence_refs=payload.evidence_refs,
            idempotency_key=payload.idempotency_key,
        )
    except LearningConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except LearningError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    data = _ser_out(out)
    data["idempotent_replay"] = not created
    return data


@router.get("/outcomes")
def list_outcomes(
    agent_key: Optional[str] = None,
    outlet_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id is not None:
        _assert_outlet_access(outlet_id, allowed)
    q = db.query(AgentLearningOutcome)
    if allowed is not None:
        q = q.filter(AgentLearningOutcome.outlet_id.in_(allowed))
    if outlet_id is not None:
        q = q.filter(AgentLearningOutcome.outlet_id == outlet_id)
    if agent_key:
        q = q.filter(AgentLearningOutcome.agent_key == agent_key)
    rows = q.order_by(AgentLearningOutcome.created_at.desc(), AgentLearningOutcome.id.desc()).limit(100).all()
    return {"items": [_ser_out(o) for o in rows], "total": len(rows)}


@router.post("/outcomes/{outcome_uid}/verify")
def verify_outcome_endpoint(
    outcome_uid: str,
    payload: VerifyOutcomeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    out = db.query(AgentLearningOutcome).filter(AgentLearningOutcome.outcome_uid == outcome_uid).first()
    if not out:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Outcome not found.")
    _assert_outlet_access(out.outlet_id, allowed)
    try:
        updated = verify_outcome(
            db, outcome=out, verifier=current_user,
            verification_status=payload.verification_status,
            observed_summary=payload.observed_summary,
            observed_metric_value=payload.observed_metric_value,
            outcome_alignment=payload.outcome_alignment,
            reason=payload.reason,
        )
    except LearningConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except LearningError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return _ser_out(updated)


@router.get("/metrics/{agent_key}")
def get_metrics_endpoint(
    agent_key: str,
    outlet_id: Optional[int] = Query(None, ge=1),
    window_days: int = Query(30, ge=1, le=365),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_outlet_access(outlet_id, allowed)
    try:
        return get_agent_learning_metrics(db, agent_key=agent_key, outlet_id=outlet_id, window_days=window_days)
    except LearningError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("/evaluations", status_code=status.HTTP_201_CREATED)
def run_evaluation_endpoint(
    payload: RunEvaluationRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_outlet_access(payload.outlet_id, allowed)
    try:
        ev = run_learning_evaluation(
            db, evaluator=current_user, agent_key=payload.agent_key,
            outlet_id=payload.outlet_id, window_days=payload.window_days,
        )
    except LearningError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return _ser_eval(ev)


@router.get("/evaluations")
def list_evaluations_endpoint(
    agent_key: Optional[str] = None,
    outlet_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id is not None:
        _assert_outlet_access(outlet_id, allowed)
    q = db.query(AgentLearningEvaluation)
    if allowed is not None:
        q = q.filter(AgentLearningEvaluation.outlet_id.in_(allowed))
    if outlet_id is not None:
        q = q.filter(AgentLearningEvaluation.outlet_id == outlet_id)
    if agent_key:
        q = q.filter(AgentLearningEvaluation.agent_key == agent_key)
    rows = q.order_by(AgentLearningEvaluation.created_at.desc(), AgentLearningEvaluation.id.desc()).limit(100).all()
    return {"items": [_ser_eval(e) for e in rows], "total": len(rows)}


@router.post("/profiles/propose", status_code=status.HTTP_201_CREATED)
def propose_profile_endpoint(
    payload: ProposeProfileRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_outlet_access(payload.outlet_id, allowed)
    try:
        prof = propose_learning_profile(
            db, proposer=current_user, agent_key=payload.agent_key,
            outlet_id=payload.outlet_id, evaluation_uid=payload.evaluation_uid,
            parameters=payload.parameters, rationale=payload.rationale,
        )
    except LearningConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except LearningError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return _ser_profile(prof)


@router.get("/profiles")
def list_profiles_endpoint(
    agent_key: Optional[str] = None,
    outlet_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id is not None:
        _assert_outlet_access(outlet_id, allowed)
    q = db.query(AgentLearningProfile)
    if allowed is not None:
        q = q.filter(AgentLearningProfile.outlet_id.in_(allowed))
    if outlet_id is not None:
        q = q.filter(AgentLearningProfile.outlet_id == outlet_id)
    if agent_key:
        q = q.filter(AgentLearningProfile.agent_key == agent_key)
    rows = q.order_by(AgentLearningProfile.created_at.desc(), AgentLearningProfile.id.desc()).limit(100).all()
    return {"items": [_ser_profile(p) for p in rows], "total": len(rows)}


@router.post("/profiles/{profile_uid}/approve")
def approve_profile_endpoint(
    profile_uid: str,
    payload: ProfileDecisionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    prof = db.query(AgentLearningProfile).filter(AgentLearningProfile.profile_uid == profile_uid).first()
    if not prof:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Learning profile not found.")
    _assert_outlet_access(prof.outlet_id, allowed)
    try:
        updated = approve_learning_profile(db, profile_uid=profile_uid, approver=current_user, reason=payload.reason)
    except LearningPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except LearningConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except LearningError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return _ser_profile(updated)


@router.post("/profiles/{profile_uid}/reject")
def reject_profile_endpoint(
    profile_uid: str,
    payload: ProfileDecisionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    prof = db.query(AgentLearningProfile).filter(AgentLearningProfile.profile_uid == profile_uid).first()
    if not prof:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Learning profile not found.")
    _assert_outlet_access(prof.outlet_id, allowed)
    try:
        updated = reject_learning_profile(db, profile_uid=profile_uid, reviewer=current_user, reason=payload.reason)
    except LearningPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except LearningConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except LearningError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return _ser_profile(updated)


@router.post("/profiles/{profile_uid}/rollback")
def rollback_profile_endpoint(
    profile_uid: str,
    payload: ProfileDecisionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    prof = db.query(AgentLearningProfile).filter(AgentLearningProfile.profile_uid == profile_uid).first()
    if not prof:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Learning profile not found.")
    _assert_outlet_access(prof.outlet_id, allowed)
    try:
        rolled, restored = rollback_learning_profile(db, profile_uid=profile_uid, actor=current_user, reason=payload.reason)
    except LearningPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except LearningConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except LearningError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return {
        "rolled_back": _ser_profile(rolled),
        "restored_profile": _ser_profile(restored) if restored else None,
    }


@router.get("/audit")
def list_learning_audit(
    agent_key: Optional[str] = None,
    outlet_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id is not None:
        _assert_outlet_access(outlet_id, allowed)
    q = db.query(AgentLearningAuditEvent)
    if allowed is not None:
        q = q.filter(AgentLearningAuditEvent.outlet_id.in_(allowed))
    if outlet_id is not None:
        q = q.filter(AgentLearningAuditEvent.outlet_id == outlet_id)
    if agent_key:
        q = q.filter(AgentLearningAuditEvent.agent_key == agent_key)
    rows = q.order_by(AgentLearningAuditEvent.created_at.desc(), AgentLearningAuditEvent.id.desc()).limit(100).all()
    return {
        "items": [
            {
                "event_uid": a.event_uid,
                "agent_key": a.agent_key,
                "outlet_id": a.outlet_id,
                "entity_type": a.entity_type,
                "entity_uid": a.entity_uid,
                "event_type": a.event_type,
                "from_state": a.from_state,
                "to_state": a.to_state,
                "actor_email": a.actor_email,
                "reason": a.reason,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in rows
        ],
        "total": len(rows),
    }
