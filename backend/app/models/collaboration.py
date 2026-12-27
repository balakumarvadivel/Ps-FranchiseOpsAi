"""
Module 7, Phase 7.3: Agent Collaboration & Delegation Models
-------------------------------------------------------------
Additive SQLAlchemy 2.0 models (PostgreSQL 18 and SQLite compatible):
- AgentCollaboration         (`agent_collaborations`)
- AgentDelegationPolicy      (`agent_delegation_policies`)
- AgentSharedContext         (`agent_shared_contexts`)
- AgentDelegation            (`agent_delegations`)
- AgentCollaborationMessage  (`agent_collaboration_messages`)
- AgentCollaborativeFinding  (`agent_collaborative_findings`)

Reuses existing `agent_registry`, `orchestration_runs`, `orchestration_tasks`,
`orchestration_conflicts`, and `decision_audit_log`.
"""
from sqlalchemy import (
    Boolean,
    CheckConstraint,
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


class AgentCollaboration(Base):
    __tablename__ = "agent_collaborations"
    __table_args__ = (
        UniqueConstraint("run_id", name="uq_agent_collab_run"),
        Index("idx_agent_collab_outlet_status", "outlet_id", "status"),
    )

    id = Column(Integer, primary_key=True)
    collaboration_uid = Column(String(64), unique=True, nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    objective = Column(Text, nullable=False)
    status = Column(String(30), nullable=False, default="CREATED", index=True)
    # CREATED | ACTIVE | VALIDATING | NEEDS_HUMAN_REVIEW | COMPLETED | PARTIALLY_COMPLETED | FAILED | CANCELLED
    participating_agents_json = Column(JSON, nullable=False, default=list)
    missing_information_json = Column(JSON, nullable=False, default=list)
    duplicate_evidence_count = Column(Integer, nullable=False, default=0)
    requires_human_review = Column(Boolean, nullable=False, default=False)
    summary_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class AgentDelegationPolicy(Base):
    __tablename__ = "agent_delegation_policies"
    __table_args__ = (
        UniqueConstraint("source_agent_key", "target_agent_key", name="uq_deleg_policy_pair"),
        Index("idx_deleg_policy_enabled", "is_enabled"),
    )

    id = Column(Integer, primary_key=True)
    policy_key = Column(String(120), unique=True, nullable=False, index=True)
    source_agent_key = Column(String(60), ForeignKey("agent_registry.key", ondelete="CASCADE"), nullable=False, index=True)
    target_agent_key = Column(String(60), ForeignKey("agent_registry.key", ondelete="CASCADE"), nullable=False, index=True)
    allowed_capabilities_json = Column(JSON, nullable=False, default=list)
    max_depth = Column(Integer, nullable=False, default=2)
    max_subtasks_per_parent = Column(Integer, nullable=False, default=4)
    max_concurrent = Column(Integer, nullable=False, default=3)
    timeout_seconds = Column(Integer, nullable=False, default=30)
    max_retries = Column(Integer, nullable=False, default=2)
    is_enabled = Column(Boolean, nullable=False, default=True)
    description = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class AgentSharedContext(Base):
    __tablename__ = "agent_shared_contexts"
    __table_args__ = (
        Index("idx_shared_ctx_collab_ver", "collaboration_id", "version"),
        Index("idx_shared_ctx_outlet", "outlet_id"),
    )

    id = Column(Integer, primary_key=True)
    context_uid = Column(String(64), unique=True, nullable=False, index=True)
    collaboration_id = Column(Integer, ForeignKey("agent_collaborations.id", ondelete="CASCADE"), nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True)
    version = Column(Integer, nullable=False, default=1)
    schema_version = Column(String(20), nullable=False, default="1.0")
    owner_agent_key = Column(String(60), nullable=False)
    approved_facts_json = Column(JSON, nullable=False, default=dict)
    evidence_refs_json = Column(JSON, nullable=False, default=list)
    source_task_ids_json = Column(JSON, nullable=False, default=list)
    recommendation_refs_json = Column(JSON, nullable=False, default=list)
    size_bytes = Column(Integer, nullable=False, default=0)
    is_sanitized = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AgentDelegation(Base):
    __tablename__ = "agent_delegations"
    __table_args__ = (
        CheckConstraint("requesting_agent_key <> target_agent_key", name="chk_deleg_no_self_agent"),
        Index("idx_deleg_collab_status", "collaboration_id", "status"),
        Index("idx_deleg_run_depth", "run_id", "depth"),
        Index("idx_deleg_parent_deleg", "parent_delegation_id"),
        Index("idx_deleg_outlet", "outlet_id"),
    )

    id = Column(Integer, primary_key=True)
    delegation_uid = Column(String(64), unique=True, nullable=False, index=True)
    collaboration_id = Column(Integer, ForeignKey("agent_collaborations.id", ondelete="CASCADE"), nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    parent_task_id = Column(Integer, ForeignKey("orchestration_tasks.id", ondelete="SET NULL"), nullable=True, index=True)
    parent_delegation_id = Column(Integer, ForeignKey("agent_delegations.id", ondelete="SET NULL"), nullable=True)
    requesting_agent_key = Column(String(60), ForeignKey("agent_registry.key", ondelete="RESTRICT"), nullable=False, index=True)
    target_agent_key = Column(String(60), ForeignKey("agent_registry.key", ondelete="RESTRICT"), nullable=False, index=True)
    purpose = Column(Text, nullable=False)
    requested_capability = Column(String(80), nullable=False, index=True)
    context_id = Column(Integer, ForeignKey("agent_shared_contexts.id", ondelete="SET NULL"), nullable=True, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True)
    priority = Column(Integer, nullable=False, default=50)
    depth = Column(Integer, nullable=False, default=1)
    max_depth = Column(Integer, nullable=False, default=2)
    timeout_seconds = Column(Integer, nullable=False, default=30)
    max_retries = Column(Integer, nullable=False, default=2)
    attempt_count = Column(Integer, nullable=False, default=0)
    status = Column(String(30), nullable=False, default="CREATED", index=True)
    # CREATED | REQUESTED | ACCEPTED | RUNNING | FINDINGS_SUBMITTED | VALIDATING |
    # COMPLETED | REJECTED | FAILED | TIMED_OUT | CANCELLED
    rejection_reason = Column(Text, nullable=True)
    error_message = Column(Text, nullable=True)
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)
    inputs_json = Column(JSON, nullable=False, default=dict)
    result_summary_json = Column(JSON, nullable=True)
    requested_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    cancelled_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class AgentCollaborationMessage(Base):
    __tablename__ = "agent_collaboration_messages"
    __table_args__ = (
        Index("idx_collab_msg_deleg_time", "delegation_id", "created_at"),
        Index("idx_collab_msg_corr", "correlation_id"),
        Index("idx_collab_msg_outlet", "outlet_id"),
    )

    id = Column(Integer, primary_key=True)
    message_uid = Column(String(64), unique=True, nullable=False, index=True)
    collaboration_id = Column(Integer, ForeignKey("agent_collaborations.id", ondelete="CASCADE"), nullable=False, index=True)
    delegation_id = Column(Integer, ForeignKey("agent_delegations.id", ondelete="CASCADE"), nullable=False, index=True)
    correlation_id = Column(String(64), nullable=False)
    sender_agent_key = Column(String(60), nullable=False, index=True)
    receiver_agent_key = Column(String(60), nullable=False, index=True)
    message_type = Column(String(40), nullable=False, index=True)
    # DELEGATION_REQUEST | DELEGATION_ACCEPTED | DELEGATION_REJECTED | TASK_PROGRESS |
    # FINDING_SUBMITTED | EVIDENCE_ATTACHED | RESULT_VALIDATED | DELEGATION_COMPLETED | DELEGATION_FAILED
    schema_version = Column(String(20), nullable=False, default="1.0")
    payload_json = Column(JSON, nullable=False, default=dict)
    size_bytes = Column(Integer, nullable=False, default=0)
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AgentCollaborativeFinding(Base):
    __tablename__ = "agent_collaborative_findings"
    __table_args__ = (
        Index("idx_collab_find_collab_valid", "collaboration_id", "validation_status"),
        Index("idx_collab_find_deleg", "delegation_id"),
        Index("idx_collab_find_fp", "evidence_fingerprint"),
        Index("idx_collab_find_outlet", "outlet_id"),
    )

    id = Column(Integer, primary_key=True)
    finding_uid = Column(String(64), unique=True, nullable=False, index=True)
    collaboration_id = Column(Integer, ForeignKey("agent_collaborations.id", ondelete="CASCADE"), nullable=False, index=True)
    delegation_id = Column(Integer, ForeignKey("agent_delegations.id", ondelete="CASCADE"), nullable=False)
    run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    source_task_id = Column(Integer, ForeignKey("orchestration_tasks.id", ondelete="SET NULL"), nullable=True)
    originating_agent_key = Column(String(60), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True)
    finding_type = Column(String(30), nullable=False, default="fact", index=True)
    # fact | prediction | recommendation | observation
    signal_direction = Column(String(40), nullable=False, default="neutral", index=True)
    severity = Column(String(20), nullable=False, default="info")
    summary = Column(Text, nullable=False)
    evidence_refs_json = Column(JSON, nullable=False, default=list)
    evidence_fingerprint = Column(String(64), nullable=False)
    is_duplicate_evidence = Column(Boolean, nullable=False, default=False)
    corroboration_independent = Column(Boolean, nullable=False, default=True)
    data_timestamp = Column(DateTime(timezone=True), nullable=False)
    confidence = Column(Numeric(5, 2), nullable=True)
    validation_status = Column(String(20), nullable=False, default="VALID", index=True)
    # VALID | REJECTED
    validation_errors_json = Column(JSON, nullable=False, default=list)
    structured_data_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
