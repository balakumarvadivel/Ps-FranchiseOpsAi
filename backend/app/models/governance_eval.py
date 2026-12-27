"""
Module 7, Phase 7.6: Agent Performance Evaluation & Governance Models
----------------------------------------------------------------------
Additive SQLAlchemy 2.0 models (PostgreSQL 18 and SQLite compatible):
- AgentEvaluationRun         (`agent_evaluation_runs`)
- AgentEvaluationResult      (`agent_evaluation_results`)
- AgentGovernanceState       (`agent_governance_states`)
- AgentGovernanceRequest     (`agent_governance_requests`)
- AgentGovernanceAuditEvent  (`agent_governance_audit_events`)

Reuses existing `agent_registry`, `agent_executions`, `recommendations`,
`orchestration_runs`, `orchestration_tasks`, `agent_delegations`,
`agent_collaborative_findings`, `agent_learning_evaluations`,
`agent_learning_profiles`, `risk_assessments`, `execution_decisions`,
`execution_risk_audit_events`, and `decision_audit_log`.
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


class AgentEvaluationRun(Base):
    __tablename__ = "agent_evaluation_runs"
    __table_args__ = (
        Index("idx_aer_scope_time", "scope_type", "created_at"),
        Index("idx_aer_outlet", "outlet_id"),
    )

    id = Column(Integer, primary_key=True)
    eval_run_uid = Column(String(64), unique=True, nullable=False, index=True)
    scope_type = Column(String(30), nullable=False, index=True)  # system | agent | orchestration_run
    agent_key = Column(String(60), ForeignKey("agent_registry.key", ondelete="SET NULL"), nullable=True, index=True)
    orchestration_run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="SET NULL"), nullable=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True)
    window_days = Column(Integer, nullable=False, default=30)
    policy_version = Column(String(20), nullable=False, default="v1.0")
    status = Column(String(30), nullable=False, default="COMPLETED", index=True)  # COMPLETED | INSUFFICIENT_DATA
    degradation_count = Column(Integer, nullable=False, default=0)
    baseline_eval_run_id = Column(Integer, ForeignKey("agent_evaluation_runs.id", ondelete="SET NULL"), nullable=True)
    summary_json = Column(JSON, nullable=False, default=dict)
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)
    triggered_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AgentEvaluationResult(Base):
    __tablename__ = "agent_evaluation_results"
    __table_args__ = (
        UniqueConstraint("eval_run_id", "agent_key", name="uq_aeres_run_agent"),
        Index("idx_aeres_agent_time", "agent_key", "created_at"),
    )

    id = Column(Integer, primary_key=True)
    result_uid = Column(String(64), unique=True, nullable=False, index=True)
    eval_run_id = Column(Integer, ForeignKey("agent_evaluation_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_key = Column(String(60), ForeignKey("agent_registry.key", ondelete="RESTRICT"), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    sample_count_tasks = Column(Integer, nullable=False, default=0)
    sample_count_recommendations = Column(Integer, nullable=False, default=0)
    sample_count_delegations = Column(Integer, nullable=False, default=0)
    sample_count_decisions = Column(Integer, nullable=False, default=0)
    evidence_status = Column(String(30), nullable=False, default="INSUFFICIENT_DATA", index=True)  # SUFFICIENT | INSUFFICIENT_DATA
    confidence_level = Column(String(20), nullable=False, default="NONE")  # HIGH | MEDIUM | LOW | NONE
    overall_score = Column(Numeric(5, 2), nullable=True)  # NULL when INSUFFICIENT_DATA (never fabricated!)
    baseline_score = Column(Numeric(5, 2), nullable=True)
    degradation_detected = Column(Boolean, nullable=False, default=False)
    operational_metrics_json = Column(JSON, nullable=False, default=dict)
    decision_quality_metrics_json = Column(JSON, nullable=False, default=dict)
    collaboration_metrics_json = Column(JSON, nullable=False, default=dict)
    governance_metrics_json = Column(JSON, nullable=False, default=dict)
    learning_metrics_json = Column(JSON, nullable=False, default=dict)
    findings_json = Column(JSON, nullable=False, default=list)
    warnings_json = Column(JSON, nullable=False, default=list)
    recommendations_json = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AgentGovernanceState(Base):
    __tablename__ = "agent_governance_states"

    id = Column(Integer, primary_key=True)
    agent_key = Column(String(60), ForeignKey("agent_registry.key", ondelete="CASCADE"), unique=True, nullable=False, index=True)
    lifecycle_status = Column(String(20), nullable=False, default="ACTIVE", index=True)
    # ACTIVE | MONITORED | RESTRICTED | SUSPENDED | RETIRED
    restrictions_json = Column(JSON, nullable=False, default=dict)
    reason = Column(Text, nullable=True)
    policy_version = Column(String(20), nullable=False, default="v1.0")
    version = Column(Integer, nullable=False, default=1)
    updated_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by_email = Column(String(255), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class AgentGovernanceRequest(Base):
    __tablename__ = "agent_governance_requests"
    __table_args__ = (
        Index("idx_agr_agent_status", "agent_key", "status"),
        Index("idx_agr_outlet", "outlet_id"),
    )

    id = Column(Integer, primary_key=True)
    request_uid = Column(String(64), unique=True, nullable=False, index=True)
    agent_key = Column(String(60), ForeignKey("agent_registry.key", ondelete="RESTRICT"), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True)
    current_status = Column(String(20), nullable=False)
    requested_status = Column(String(20), nullable=False)
    restrictions_json = Column(JSON, nullable=False, default=dict)
    reason = Column(Text, nullable=False)
    evidence_refs_json = Column(JSON, nullable=False, default=list)
    status = Column(String(25), nullable=False, default="PENDING_APPROVAL", index=True)
    # PENDING_APPROVAL | APPROVED | REJECTED | CANCELLED
    requested_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    requested_by_email = Column(String(255), nullable=False)
    decided_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decided_by_email = Column(String(255), nullable=True)
    decision_reason = Column(Text, nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AgentGovernanceAuditEvent(Base):
    __tablename__ = "agent_governance_audit_events"
    __table_args__ = (
        Index("idx_agae_agent_time", "agent_key", "created_at"),
        Index("idx_agae_outlet", "outlet_id"),
    )

    id = Column(Integer, primary_key=True)
    event_uid = Column(String(64), unique=True, nullable=False, index=True)
    agent_key = Column(String(60), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True)
    event_type = Column(String(60), nullable=False, index=True)
    from_state = Column(String(30), nullable=True)
    to_state = Column(String(30), nullable=True)
    policy_version = Column(String(20), nullable=False, default="v1.0")
    actor_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    actor_email = Column(String(255), nullable=False)
    reason = Column(Text, nullable=True)
    metadata_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
