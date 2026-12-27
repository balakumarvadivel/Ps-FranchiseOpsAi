"""
Delayed Outcome Recording & Verification Service.
Links cleanly to existing Phase 4.8 / Module 5 outcome records without duplicating them.
"""
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.runtime import AGENT_REGISTRY, ensure_agents_seeded
from app.models.learning import AgentLearningOutcome
from app.models.user import User
from app.services.collaboration.aggregator import compute_evidence_fingerprint
from app.services.intelligence.context import redact_intelligence_data
from app.services.learning.governance import (
    LearningConflictError,
    LearningError,
    log_learning_audit,
)
from app.services.realtime import broker

VALID_ALIGNMENTS = frozenset({"accurate", "partially_accurate", "inaccurate", "pending"})
VALID_LINKED_TABLES = frozenset({
    "recommendation_outcomes",
    "prescriptive_outcomes",
    "forecast_actual_evaluations",
})


def record_outcome(
    db: Session,
    *,
    recorder: User,
    agent_key: str,
    outlet_id: Optional[int],
    expected_summary: str,
    expected_metric_value: Optional[float] = None,
    observed_summary: Optional[str] = None,
    observed_metric_value: Optional[float] = None,
    outcome_alignment: str = "pending",
    run_id: Optional[int] = None,
    delegation_id: Optional[int] = None,
    recommendation_id: Optional[int] = None,
    linked_outcome_table: Optional[str] = None,
    linked_outcome_id: Optional[int] = None,
    evidence_refs: Optional[list[dict[str, Any]]] = None,
    idempotency_key: Optional[str] = None,
) -> tuple[AgentLearningOutcome, bool]:
    ensure_agents_seeded(db)
    if agent_key not in AGENT_REGISTRY:
        raise LearningError(f"Unknown agent_key '{agent_key}'.")
    align = (outcome_alignment or "pending").strip().lower()
    if align not in VALID_ALIGNMENTS:
        raise LearningError(f"Invalid outcome_alignment '{outcome_alignment}'.")
    if linked_outcome_table and linked_outcome_table not in VALID_LINKED_TABLES:
        raise LearningError(f"Unsupported linked_outcome_table '{linked_outcome_table}'.")

    norm_idem = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    if norm_idem:
        existing = db.query(AgentLearningOutcome).filter(
            AgentLearningOutcome.idempotency_key == norm_idem
        ).first()
        if existing:
            return existing, False

    safe_refs = redact_intelligence_data(evidence_refs or [])
    fp = compute_evidence_fingerprint(safe_refs)
    is_dup = (
        len(safe_refs) > 0
        and db.query(AgentLearningOutcome)
        .filter(
            AgentLearningOutcome.agent_key == agent_key,
            AgentLearningOutcome.evidence_fingerprint == fp,
            AgentLearningOutcome.verification_status != "REJECTED",
        )
        .first()
        is not None
    )

    has_observed = bool(observed_summary and observed_summary.strip()) or (observed_metric_value is not None)
    init_status = "OBSERVED" if has_observed else "PENDING_OBSERVATION"

    out = AgentLearningOutcome(
        outcome_uid=uuid.uuid4().hex,
        agent_key=agent_key,
        outlet_id=outlet_id,
        run_id=run_id,
        delegation_id=delegation_id,
        recommendation_id=recommendation_id,
        linked_outcome_table=linked_outcome_table,
        linked_outcome_id=linked_outcome_id,
        expected_summary=expected_summary.strip()[:2000],
        expected_metric_value=expected_metric_value,
        observed_summary=observed_summary.strip()[:2000] if observed_summary else None,
        observed_metric_value=observed_metric_value,
        outcome_alignment=align if has_observed else "pending",
        verification_status=init_status,
        evidence_refs_json=safe_refs,
        evidence_fingerprint=fp,
        is_duplicate_evidence=is_dup,
        recorded_by_user_id=recorder.id,
        observed_at=datetime.now(timezone.utc) if has_observed else None,
        idempotency_key=norm_idem,
    )
    try:
        db.add(out)
        db.flush()
    except IntegrityError:
        db.rollback()
        if norm_idem:
            existing = db.query(AgentLearningOutcome).filter(
                AgentLearningOutcome.idempotency_key == norm_idem
            ).first()
            if existing:
                return existing, False
        raise

    log_learning_audit(
        db,
        agent_key=agent_key,
        outlet_id=outlet_id,
        entity_type="outcome",
        entity_uid=out.outcome_uid,
        event_type="learning.outcome.recorded",
        actor=recorder,
        from_state=None,
        to_state=init_status,
        reason=expected_summary[:300],
        metadata={"alignment": out.outcome_alignment, "is_duplicate_evidence": is_dup},
        mirror_entity_id=out.id,
    )
    db.commit()
    db.refresh(out)
    return out, True


def verify_outcome(
    db: Session,
    *,
    outcome: AgentLearningOutcome,
    verifier: User,
    verification_status: str,
    observed_summary: Optional[str] = None,
    observed_metric_value: Optional[float] = None,
    outcome_alignment: Optional[str] = None,
    reason: Optional[str] = None,
) -> AgentLearningOutcome:
    target = (verification_status or "").strip().upper()
    if target not in ("VERIFIED", "INSUFFICIENT_DATA", "REJECTED"):
        raise LearningError("verification_status must be VERIFIED, INSUFFICIENT_DATA, or REJECTED.")
    if outcome.verification_status in ("VERIFIED", "REJECTED"):
        raise LearningConflictError(
            f"Outcome is already finalized in status '{outcome.verification_status}'."
        )

    if observed_summary is not None:
        outcome.observed_summary = observed_summary.strip()[:2000]
    if observed_metric_value is not None:
        outcome.observed_metric_value = observed_metric_value
    if outcome_alignment is not None:
        al = outcome_alignment.strip().lower()
        if al not in VALID_ALIGNMENTS:
            raise LearningError(f"Invalid outcome_alignment '{outcome_alignment}'.")
        outcome.outcome_alignment = al
    if target == "VERIFIED" and outcome.outcome_alignment == "pending":
        raise LearningError("Cannot mark outcome VERIFIED while outcome_alignment is still 'pending'.")

    prev = outcome.verification_status
    outcome.verification_status = target
    outcome.verified_by_user_id = verifier.id
    outcome.verified_at = datetime.now(timezone.utc)
    if outcome.observed_at is None and (outcome.observed_summary or outcome.observed_metric_value is not None):
        outcome.observed_at = datetime.now(timezone.utc)

    log_learning_audit(
        db,
        agent_key=outcome.agent_key,
        outlet_id=outcome.outlet_id,
        entity_type="outcome",
        entity_uid=outcome.outcome_uid,
        event_type=f"learning.outcome.{target.lower()}",
        actor=verifier,
        from_state=prev,
        to_state=target,
        reason=reason,
        metadata={"outcome_alignment": outcome.outcome_alignment},
        mirror_entity_id=outcome.id,
    )
    db.commit()
    db.refresh(outcome)
    broker.publish(
        "learning.outcome_verified",
        {
            "outcome_uid": outcome.outcome_uid,
            "agent_key": outcome.agent_key,
            "verification_status": target,
            "outcome_alignment": outcome.outcome_alignment,
        },
        outlet_id=outcome.outlet_id,
        source="adaptive_learning",
    )
    return outcome
