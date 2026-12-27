"""
Versioned Learning Profile Governance Service.

Separates PROPOSED vs ACTIVE profiles, requires sufficient verified evidence,
enforces segregation of duties (self-approval blocked), uses PostgreSQL
row-level locking (`FOR UPDATE`), and supports clean rollback.
"""
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.agents.runtime import AGENT_REGISTRY, ensure_agents_seeded
from app.models.learning import AgentLearningEvaluation, AgentLearningProfile
from app.models.user import User
from app.services.learning.governance import (
    LearningConflictError,
    LearningError,
    LearningPermissionError,
    log_learning_audit,
    validate_profile_parameters,
)
from app.services.realtime import broker

APPROVER_ROLES = frozenset({"admin", "regional_manager"})


def _scope_key(outlet_id: Optional[int]) -> str:
    return str(outlet_id) if outlet_id is not None else "global"


def _lock_profile(db: Session, profile_uid: str) -> AgentLearningProfile:
    q = db.query(AgentLearningProfile).filter(AgentLearningProfile.profile_uid == profile_uid)
    if db.get_bind().dialect.name == "postgresql":
        q = q.with_for_update()
    prof = q.first()
    if not prof:
        raise LearningError("Learning profile not found.")
    return prof


def propose_learning_profile(
    db: Session,
    *,
    proposer: User,
    agent_key: str,
    outlet_id: Optional[int],
    evaluation_uid: str,
    parameters: dict[str, Any],
    rationale: str,
) -> AgentLearningProfile:
    ensure_agents_seeded(db)
    if agent_key not in AGENT_REGISTRY:
        raise LearningError(f"Unknown agent_key '{agent_key}'.")

    clean_params = validate_profile_parameters(parameters)
    clean_rationale = (rationale or "").strip()
    if len(clean_rationale) < 5:
        raise LearningError("A rationale (min 5 chars) is required for profile proposals.")

    ev = db.query(AgentLearningEvaluation).filter(
        AgentLearningEvaluation.evaluation_uid == evaluation_uid.strip(),
        AgentLearningEvaluation.agent_key == agent_key,
    ).first()
    if not ev:
        raise LearningError(f"Evaluation '{evaluation_uid}' not found for agent '{agent_key}'.")
    if ev.outlet_id != outlet_id:
        raise LearningError("Evaluation outlet scope does not match proposed profile outlet scope.")
    if ev.evidence_quality_status != "SUFFICIENT":
        raise LearningConflictError(
            f"Evaluation status is '{ev.evidence_quality_status}' — insufficient evidence or skewed sample. "
            "Profile adjustments are blocked in evaluation-only mode."
        )

    sk = _scope_key(outlet_id)
    max_ver = (
        db.query(func.coalesce(func.max(AgentLearningProfile.version), 0))
        .filter(
            AgentLearningProfile.agent_key == agent_key,
            AgentLearningProfile.outlet_scope_key == sk,
        )
        .scalar() or 0
    )

    profile = AgentLearningProfile(
        profile_uid=uuid.uuid4().hex,
        agent_key=agent_key,
        outlet_id=outlet_id,
        outlet_scope_key=sk,
        version=int(max_ver) + 1,
        status="PROPOSED",
        parameters_json=clean_params,
        evidence_summary_json={
            "evaluation_uid": ev.evaluation_uid,
            "sample_size_total": ev.sample_size_total,
            "verified_feedback_count": ev.verified_feedback_count,
            "verified_outcome_count": ev.verified_outcome_count,
            "confidence_score": float(ev.confidence_score) if ev.confidence_score is not None else None,
            "performance_score": float(ev.performance_score) if ev.performance_score is not None else None,
            "rationale": clean_rationale,
        },
        evaluation_id=ev.id,
        proposed_by_user_id=proposer.id,
        proposed_by_email=proposer.email,
    )
    db.add(profile)
    db.flush()

    log_learning_audit(
        db,
        agent_key=agent_key,
        outlet_id=outlet_id,
        entity_type="profile",
        entity_uid=profile.profile_uid,
        event_type="learning.profile.proposed",
        actor=proposer,
        from_state=None,
        to_state="PROPOSED",
        reason=clean_rationale,
        metadata={"version": profile.version, "evaluation_uid": ev.evaluation_uid},
        mirror_entity_id=profile.id,
    )
    db.commit()
    db.refresh(profile)
    broker.publish(
        "learning.adjustment_proposed",
        {
            "profile_uid": profile.profile_uid,
            "agent_key": agent_key,
            "version": profile.version,
            "status": profile.status,
        },
        outlet_id=outlet_id,
        source="adaptive_learning",
    )
    return profile


def approve_learning_profile(
    db: Session,
    *,
    profile_uid: str,
    approver: User,
    reason: str,
) -> AgentLearningProfile:
    role_name = approver.role.name if approver.role else ""
    if role_name not in APPROVER_ROLES:
        raise LearningPermissionError("Only admin or regional_manager may approve learning profiles.")

    profile = _lock_profile(db, profile_uid)
    if profile.status != "PROPOSED":
        raise LearningConflictError(
            f"Only PROPOSED profiles may be approved (current: '{profile.status}')."
        )
    if profile.proposed_by_user_id is not None and profile.proposed_by_user_id == approver.id:
        raise LearningPermissionError("Self-approval is blocked: proposer cannot approve their own learning profile.")

    # Supersede currently ACTIVE profile for same (agent_key, outlet_scope_key)
    active_q = db.query(AgentLearningProfile).filter(
        AgentLearningProfile.agent_key == profile.agent_key,
        AgentLearningProfile.outlet_scope_key == profile.outlet_scope_key,
        AgentLearningProfile.status == "ACTIVE",
    )
    if db.get_bind().dialect.name == "postgresql":
        active_q = active_q.with_for_update()
    prev_active = active_q.first()

    now = datetime.now(timezone.utc)
    if prev_active:
        prev_active.status = "SUPERSEDED"
        profile.previous_active_profile_id = prev_active.id

    profile.status = "ACTIVE"
    profile.approved_by_user_id = approver.id
    profile.approved_by_email = approver.email
    profile.approved_at = now
    profile.decision_reason = (reason or "").strip()[:1000]

    log_learning_audit(
        db,
        agent_key=profile.agent_key,
        outlet_id=profile.outlet_id,
        entity_type="profile",
        entity_uid=profile.profile_uid,
        event_type="learning.profile.approved",
        actor=approver,
        from_state="PROPOSED",
        to_state="ACTIVE",
        reason=profile.decision_reason,
        metadata={"version": profile.version, "superseded_uid": prev_active.profile_uid if prev_active else None},
        mirror_entity_id=profile.id,
    )
    db.commit()
    db.refresh(profile)
    broker.publish(
        "learning.profile_activated",
        {
            "profile_uid": profile.profile_uid,
            "agent_key": profile.agent_key,
            "version": profile.version,
            "status": "ACTIVE",
        },
        outlet_id=profile.outlet_id,
        source="adaptive_learning",
    )
    return profile


def reject_learning_profile(
    db: Session,
    *,
    profile_uid: str,
    reviewer: User,
    reason: str,
) -> AgentLearningProfile:
    role_name = reviewer.role.name if reviewer.role else ""
    if role_name not in APPROVER_ROLES:
        raise LearningPermissionError("Only admin or regional_manager may reject learning profiles.")
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 5:
        raise LearningError("Rejection reason must be at least 5 characters.")

    profile = _lock_profile(db, profile_uid)
    if profile.status != "PROPOSED":
        raise LearningConflictError(f"Only PROPOSED profiles may be rejected (current: '{profile.status}').")

    profile.status = "REJECTED"
    profile.rejected_by_user_id = reviewer.id
    profile.rejected_at = datetime.now(timezone.utc)
    profile.decision_reason = clean_reason[:1000]

    log_learning_audit(
        db,
        agent_key=profile.agent_key,
        outlet_id=profile.outlet_id,
        entity_type="profile",
        entity_uid=profile.profile_uid,
        event_type="learning.profile.rejected",
        actor=reviewer,
        from_state="PROPOSED",
        to_state="REJECTED",
        reason=clean_reason,
        metadata={"version": profile.version},
        mirror_entity_id=profile.id,
    )
    db.commit()
    db.refresh(profile)
    broker.publish(
        "learning.adjustment_rejected",
        {"profile_uid": profile.profile_uid, "agent_key": profile.agent_key, "version": profile.version},
        outlet_id=profile.outlet_id,
        source="adaptive_learning",
    )
    return profile


def rollback_learning_profile(
    db: Session,
    *,
    profile_uid: str,
    actor: User,
    reason: str,
) -> tuple[AgentLearningProfile, Optional[AgentLearningProfile]]:
    role_name = actor.role.name if actor.role else ""
    if role_name not in APPROVER_ROLES:
        raise LearningPermissionError("Only admin or regional_manager may roll back learning profiles.")
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 5:
        raise LearningError("Rollback reason must be at least 5 characters.")

    profile = _lock_profile(db, profile_uid)
    if profile.status != "ACTIVE":
        raise LearningConflictError(f"Only ACTIVE profiles may be rolled back (current: '{profile.status}').")

    now = datetime.now(timezone.utc)
    profile.status = "ROLLED_BACK"
    profile.rolled_back_at = now
    profile.decision_reason = clean_reason[:1000]

    restored: Optional[AgentLearningProfile] = None
    if profile.previous_active_profile_id:
        prev_q = db.query(AgentLearningProfile).filter(
            AgentLearningProfile.id == profile.previous_active_profile_id
        )
        if db.get_bind().dialect.name == "postgresql":
            prev_q = prev_q.with_for_update()
        prev = prev_q.first()
        if prev and prev.status == "SUPERSEDED":
            prev.status = "ACTIVE"
            restored = prev

    log_learning_audit(
        db,
        agent_key=profile.agent_key,
        outlet_id=profile.outlet_id,
        entity_type="profile",
        entity_uid=profile.profile_uid,
        event_type="learning.profile.rolled_back",
        actor=actor,
        from_state="ACTIVE",
        to_state="ROLLED_BACK",
        reason=clean_reason,
        metadata={
            "version": profile.version,
            "restored_profile_uid": restored.profile_uid if restored else None,
            "restored_version": restored.version if restored else None,
        },
        mirror_entity_id=profile.id,
    )
    db.commit()
    db.refresh(profile)
    if restored:
        db.refresh(restored)
    broker.publish(
        "learning.profile_rolled_back",
        {
            "profile_uid": profile.profile_uid,
            "agent_key": profile.agent_key,
            "restored_profile_uid": restored.profile_uid if restored else None,
        },
        outlet_id=profile.outlet_id,
        source="adaptive_learning",
    )
    return profile, restored
