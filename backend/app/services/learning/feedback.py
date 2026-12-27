"""
Structured Feedback Ingestion & Verification Service.
Reuses Phase 7.3 `compute_evidence_fingerprint` to prevent double-counting.
"""
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.runtime import AGENT_REGISTRY, ensure_agents_seeded
from app.models.learning import AgentLearningFeedback
from app.models.user import User
from app.services.collaboration.aggregator import compute_evidence_fingerprint
from app.services.intelligence.context import redact_intelligence_data
from app.services.learning.governance import (
    LearningConflictError,
    LearningError,
    log_learning_audit,
)
from app.services.realtime import broker

VALID_FEEDBACK_TYPES = frozenset({"positive", "negative", "neutral", "correction"})
VALID_FEEDBACK_SOURCES = frozenset({"human_reviewer", "outlet_operator", "system_outcome"})


def submit_feedback(
    db: Session,
    *,
    submitter: User,
    agent_key: str,
    outlet_id: Optional[int],
    feedback_type: str,
    notes: str,
    feedback_source: str = "human_reviewer",
    run_id: Optional[int] = None,
    delegation_id: Optional[int] = None,
    recommendation_id: Optional[int] = None,
    conflict_resolution_id: Optional[int] = None,
    correction: Optional[dict[str, Any]] = None,
    confidence: Optional[float] = None,
    evidence_refs: Optional[list[dict[str, Any]]] = None,
    idempotency_key: Optional[str] = None,
) -> tuple[AgentLearningFeedback, bool]:
    ensure_agents_seeded(db)
    if agent_key not in AGENT_REGISTRY:
        raise LearningError(f"Unknown agent_key '{agent_key}'.")
    f_type = (feedback_type or "").strip().lower()
    if f_type not in VALID_FEEDBACK_TYPES:
        raise LearningError(f"Invalid feedback_type '{feedback_type}'.")
    f_src = (feedback_source or "human_reviewer").strip().lower()
    if f_src not in VALID_FEEDBACK_SOURCES:
        raise LearningError(f"Invalid feedback_source '{feedback_source}'.")
    clean_notes = (notes or "").strip()
    if len(clean_notes) < 5:
        raise LearningError("Feedback notes must be at least 5 characters.")

    norm_idem = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    if norm_idem:
        existing = db.query(AgentLearningFeedback).filter(
            AgentLearningFeedback.idempotency_key == norm_idem
        ).first()
        if existing:
            return existing, False

    safe_refs = redact_intelligence_data(evidence_refs or [])
    if not isinstance(safe_refs, list):
        raise LearningError("evidence_refs must be a list.")
    fp = compute_evidence_fingerprint(safe_refs)
    dup_exists = (
        len(safe_refs) > 0
        and db.query(AgentLearningFeedback)
        .filter(
            AgentLearningFeedback.agent_key == agent_key,
            AgentLearningFeedback.evidence_fingerprint == fp,
            AgentLearningFeedback.verification_status != "REJECTED",
        )
        .first()
        is not None
    )

    fb = AgentLearningFeedback(
        feedback_uid=uuid.uuid4().hex,
        agent_key=agent_key,
        outlet_id=outlet_id,
        run_id=run_id,
        delegation_id=delegation_id,
        recommendation_id=recommendation_id,
        conflict_resolution_id=conflict_resolution_id,
        feedback_type=f_type,
        feedback_source=f_src,
        notes=clean_notes[:2000],
        correction_json=redact_intelligence_data(correction or {}),
        confidence=round(float(confidence), 2) if confidence is not None else None,
        verification_status="UNVERIFIED",  # ALWAYS starts unverified (never auto ground-truth)
        evidence_refs_json=safe_refs,
        evidence_fingerprint=fp,
        is_duplicate_evidence=dup_exists,
        submitted_by_user_id=submitter.id,
        submitted_by_email=submitter.email,
        idempotency_key=norm_idem,
    )
    try:
        db.add(fb)
        db.flush()
    except IntegrityError:
        db.rollback()
        if norm_idem:
            existing = db.query(AgentLearningFeedback).filter(
                AgentLearningFeedback.idempotency_key == norm_idem
            ).first()
            if existing:
                return existing, False
        raise

    log_learning_audit(
        db,
        agent_key=agent_key,
        outlet_id=outlet_id,
        entity_type="feedback",
        entity_uid=fb.feedback_uid,
        event_type="learning.feedback.received",
        actor=submitter,
        from_state=None,
        to_state="UNVERIFIED",
        reason=clean_notes[:300],
        metadata={"feedback_type": f_type, "is_duplicate_evidence": dup_exists},
        mirror_entity_id=fb.id,
    )
    db.commit()
    db.refresh(fb)
    broker.publish(
        "learning.feedback_received",
        {
            "feedback_uid": fb.feedback_uid,
            "agent_key": agent_key,
            "feedback_type": f_type,
            "verification_status": fb.verification_status,
            "is_duplicate_evidence": bool(fb.is_duplicate_evidence),
        },
        outlet_id=outlet_id,
        source="adaptive_learning",
    )
    return fb, True


def verify_feedback(
    db: Session,
    *,
    feedback: AgentLearningFeedback,
    verifier: User,
    decision: str,
    reason: Optional[str] = None,
) -> AgentLearningFeedback:
    target = (decision or "").strip().upper()
    if target not in ("VERIFIED", "REJECTED"):
        raise LearningError("Verification decision must be 'VERIFIED' or 'REJECTED'.")
    if feedback.verification_status != "UNVERIFIED":
        raise LearningConflictError(
            f"Feedback already processed in status '{feedback.verification_status}'."
        )
    prev = feedback.verification_status
    feedback.verification_status = target
    feedback.verified_by_user_id = verifier.id
    feedback.verified_at = datetime.now(timezone.utc)
    log_learning_audit(
        db,
        agent_key=feedback.agent_key,
        outlet_id=feedback.outlet_id,
        entity_type="feedback",
        entity_uid=feedback.feedback_uid,
        event_type=f"learning.feedback.{target.lower()}",
        actor=verifier,
        from_state=prev,
        to_state=target,
        reason=reason,
        mirror_entity_id=feedback.id,
    )
    db.commit()
    db.refresh(feedback)
    return feedback
