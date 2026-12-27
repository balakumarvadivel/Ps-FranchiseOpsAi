"""
Module 7, Phase 7.4: Adaptive Learning & Feedback Models
--------------------------------------------------------
Additive SQLAlchemy 2.0 models (PostgreSQL 18 and SQLite compatible):
- AgentLearningFeedback    (`agent_learning_feedback`)
- AgentLearningOutcome     (`agent_learning_outcomes`)
- AgentLearningEvaluation  (`agent_learning_evaluations`)
- AgentLearningProfile     (`agent_learning_profiles`)
- AgentLearningAuditEvent  (`agent_learning_audit_events`)

Reuses existing `agent_registry`, `orchestration_runs`, `agent_delegations`,
`recommendations`, `recommendation_outcomes` (P4.8), `prescriptive_outcomes`
(M5), `forecast_actual_evaluations` (M5), and `decision_audit_log`.
"""
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from app.database import Base


class AgentLearningFeedback(Base):
    __tablename__ = "agent_learning_feedback"
    __table_args__ = (
        Index("idx_alf_agent_outlet", "agent_key", "outlet_id"),
        Index("idx_alf_verif_created", "verification_status", "created_at"),
        Index("idx_alf_fp", "evidence_fingerprint"),
    )

    id = Column(Integer, primary_key=True)
    feedback_uid = Column(String(64), unique=True, nullable=False, index=True)
    agent_key = Column(String(60), ForeignKey("agent_registry.key", ondelete="RESTRICT"), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="SET NULL"), nullable=True, index=True)
    delegation_id = Column(Integer, ForeignKey("agent_delegations.id", ondelete="SET NULL"), nullable=True, index=True)
    recommendation_id = Column(Integer, ForeignKey("recommendations.id", ondelete="SET NULL"), nullable=True, index=True)
    conflict_resolution_id = Column(Integer, ForeignKey("orchestration_conflict_resolutions.id", ondelete="SET NULL"), nullable=True)
    feedback_type = Column(String(20), nullable=False, index=True)  # positive | negative | neutral | correction
    feedback_source = Column(String(30), nullable=False, default="human_reviewer")  # human_reviewer | outlet_operator | system_outcome
    notes = Column(Text, nullable=False)
    correction_json = Column(JSON, nullable=False, default=dict)
    confidence = Column(Numeric(5, 2), nullable=True)
    verification_status = Column(String(20), nullable=False, default="UNVERIFIED", index=True)  # UNVERIFIED | VERIFIED | REJECTED
    evidence_refs_json = Column(JSON, nullable=False, default=list)
    evidence_fingerprint = Column(String(64), nullable=False)
    is_duplicate_evidence = Column(Boolean, nullable=False, default=False)
    submitted_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    submitted_by_email = Column(String(255), nullable=False)
    verified_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    verified_at = Column(DateTime(timezone=True), nullable=True)
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AgentLearningOutcome(Base):
    __tablename__ = "agent_learning_outcomes"
    __table_args__ = (
        Index("idx_alo_agent_outlet", "agent_key", "outlet_id"),
        Index("idx_alo_verif_status", "verification_status"),
        Index("idx_alo_fp", "evidence_fingerprint"),
    )

    id = Column(Integer, primary_key=True)
    outcome_uid = Column(String(64), unique=True, nullable=False, index=True)
    agent_key = Column(String(60), ForeignKey("agent_registry.key", ondelete="RESTRICT"), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="SET NULL"), nullable=True, index=True)
    delegation_id = Column(Integer, ForeignKey("agent_delegations.id", ondelete="SET NULL"), nullable=True)
    recommendation_id = Column(Integer, ForeignKey("recommendations.id", ondelete="SET NULL"), nullable=True)
    linked_outcome_table = Column(String(60), nullable=True)  # recommendation_outcomes | prescriptive_outcomes | forecast_actual_evaluations
    linked_outcome_id = Column(Integer, nullable=True)
    expected_summary = Column(Text, nullable=False)
    expected_metric_value = Column(Numeric(14, 4), nullable=True)
    observed_summary = Column(Text, nullable=True)
    observed_metric_value = Column(Numeric(14, 4), nullable=True)
    outcome_alignment = Column(String(30), nullable=False, default="pending", index=True)
    # accurate | partially_accurate | inaccurate | pending
    verification_status = Column(String(30), nullable=False, default="PENDING_OBSERVATION", index=True)
    # PENDING_OBSERVATION | OBSERVED | VERIFIED | INSUFFICIENT_DATA | REJECTED
    evidence_refs_json = Column(JSON, nullable=False, default=list)
    evidence_fingerprint = Column(String(64), nullable=False)
    is_duplicate_evidence = Column(Boolean, nullable=False, default=False)
    recorded_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    verified_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    observed_at = Column(DateTime(timezone=True), nullable=True)
    verified_at = Column(DateTime(timezone=True), nullable=True)
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class AgentLearningEvaluation(Base):
    __tablename__ = "agent_learning_evaluations"
    __table_args__ = (
        Index("idx_ale_agent_time", "agent_key", "created_at"),
        Index("idx_ale_outlet", "outlet_id"),
    )

    id = Column(Integer, primary_key=True)
    evaluation_uid = Column(String(64), unique=True, nullable=False, index=True)
    agent_key = Column(String(60), ForeignKey("agent_registry.key", ondelete="RESTRICT"), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True)
    window_days = Column(Integer, nullable=False, default=30)
    sample_size_total = Column(Integer, nullable=False, default=0)
    verified_feedback_count = Column(Integer, nullable=False, default=0)
    verified_outcome_count = Column(Integer, nullable=False, default=0)
    unverified_or_missing_count = Column(Integer, nullable=False, default=0)
    duplicate_evidence_count = Column(Integer, nullable=False, default=0)
    evidence_quality_status = Column(String(30), nullable=False, default="EVALUATION_ONLY", index=True)
    # SUFFICIENT | INSUFFICIENT_EVIDENCE | EVALUATION_ONLY
    confidence_score = Column(Numeric(5, 2), nullable=True)
    performance_score = Column(Numeric(5, 2), nullable=True)
    baseline_score = Column(Numeric(5, 2), nullable=True)
    degradation_detected = Column(Boolean, nullable=False, default=False)
    dominant_user_ratio = Column(Numeric(5, 2), nullable=True)
    metrics_json = Column(JSON, nullable=False, default=dict)
    explanation = Column(Text, nullable=False)
    evaluated_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AgentLearningProfile(Base):
    __tablename__ = "agent_learning_profiles"
    __table_args__ = (
        UniqueConstraint("agent_key", "outlet_scope_key", "version", name="uq_alp_agent_scope_ver"),
        Index("idx_alp_agent_status", "agent_key", "status"),
        Index("idx_alp_outlet", "outlet_id"),
    )

    id = Column(Integer, primary_key=True)
    profile_uid = Column(String(64), unique=True, nullable=False, index=True)
    agent_key = Column(String(60), ForeignKey("agent_registry.key", ondelete="RESTRICT"), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True)
    outlet_scope_key = Column(String(40), nullable=False, default="global")
    version = Column(Integer, nullable=False, default=1)
    status = Column(String(20), nullable=False, default="PROPOSED", index=True)
    # PROPOSED | ACTIVE | SUPERSEDED | REJECTED | ROLLED_BACK
    parameters_json = Column(JSON, nullable=False, default=dict)
    evidence_summary_json = Column(JSON, nullable=False, default=dict)
    evaluation_id = Column(Integer, ForeignKey("agent_learning_evaluations.id", ondelete="SET NULL"), nullable=True)
    previous_active_profile_id = Column(Integer, ForeignKey("agent_learning_profiles.id", ondelete="SET NULL"), nullable=True)
    proposed_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    proposed_by_email = Column(String(255), nullable=False)
    approved_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_by_email = Column(String(255), nullable=True)
    rejected_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decision_reason = Column(Text, nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    rejected_at = Column(DateTime(timezone=True), nullable=True)
    rolled_back_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class AgentLearningAuditEvent(Base):
    __tablename__ = "agent_learning_audit_events"
    __table_args__ = (
        Index("idx_alae_agent_time", "agent_key", "created_at"),
        Index("idx_alae_outlet", "outlet_id"),
    )

    id = Column(Integer, primary_key=True)
    event_uid = Column(String(64), unique=True, nullable=False, index=True)
    agent_key = Column(String(60), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True)
    entity_type = Column(String(40), nullable=False)  # feedback | outcome | evaluation | profile
    entity_uid = Column(String(64), nullable=False, index=True)
    event_type = Column(String(60), nullable=False, index=True)
    from_state = Column(String(30), nullable=True)
    to_state = Column(String(30), nullable=True)
    actor_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    actor_email = Column(String(255), nullable=False)
    reason = Column(Text, nullable=True)
    metadata_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
