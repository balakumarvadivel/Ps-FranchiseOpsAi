"""
Module 7, Phase 7.5: Risk-Aware Autonomous Execution Models
------------------------------------------------------------
Additive SQLAlchemy 2.0 models (PostgreSQL 18 and SQLite compatible):
- RiskAssessment          (`risk_assessments`)
- ExecutionDecision       (`execution_decisions`)
- AutonomyPolicyVersion   (`autonomy_policy_versions`)
- ExecutionRiskAuditEvent (`execution_risk_audit_events`)

Reuses existing infrastructure (ZERO duplication):
- `autonomy_policies`           (Phase 4.8.6)
- `autonomy_emergency_switches` (Phase 4.8.6: 'global' kill switch + 'approval_only' switch)
- `action_records`              (Phase 4.4 Safe Action Engine)
- `approval_requests`           (Phase 4.3 Approval Engine)
- `agent_registry`              (Phase 2/7.1)
- `agent_learning_evaluations`  (Phase 7.4)
- `decision_audit_log`          (Phase 4.1)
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


class RiskAssessment(Base):
    __tablename__ = "risk_assessments"
    __table_args__ = (
        Index("idx_ra_action_time", "action_type", "created_at"),
        Index("idx_ra_level_outlet", "risk_level", "outlet_id"),
    )

    id = Column(Integer, primary_key=True)
    assessment_uid = Column(String(64), unique=True, nullable=False, index=True)
    action_record_id = Column(Integer, ForeignKey("action_records.id", ondelete="SET NULL"), nullable=True, index=True)
    action_type = Column(String(60), nullable=False, index=True)
    agent_key = Column(String(60), nullable=True, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    policy_id = Column(Integer, ForeignKey("autonomy_policies.id", ondelete="SET NULL"), nullable=True)
    policy_version = Column(Integer, nullable=True)
    risk_score = Column(Numeric(5, 2), nullable=False)
    risk_level = Column(String(20), nullable=False, index=True)  # LOW | MEDIUM | HIGH | CRITICAL
    estimated_cost = Column(Numeric(14, 2), nullable=True)
    evidence_confidence = Column(Numeric(5, 2), nullable=True)
    evidence_freshness_hours = Column(Numeric(10, 2), nullable=True)
    has_conflict = Column(Boolean, nullable=False, default=False)
    missing_metrics_json = Column(JSON, nullable=False, default=list)
    learning_status = Column(String(30), nullable=True)
    factor_scores_json = Column(JSON, nullable=False, default=dict)
    reasons_json = Column(JSON, nullable=False, default=list)
    evidence_refs_json = Column(JSON, nullable=False, default=list)
    is_reassessment = Column(Boolean, nullable=False, default=False)
    assessed_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ExecutionDecision(Base):
    __tablename__ = "execution_decisions"
    __table_args__ = (
        Index("idx_ed_decision_outlet", "decision", "outlet_id"),
        Index("idx_ed_status_time", "execution_status", "created_at"),
    )

    id = Column(Integer, primary_key=True)
    decision_uid = Column(String(64), unique=True, nullable=False, index=True)
    risk_assessment_id = Column(Integer, ForeignKey("risk_assessments.id", ondelete="CASCADE"), nullable=False, index=True)
    action_record_id = Column(Integer, ForeignKey("action_records.id", ondelete="SET NULL"), nullable=True, index=True)
    action_type = Column(String(60), nullable=False, index=True)
    agent_key = Column(String(60), nullable=True, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    policy_id = Column(Integer, ForeignKey("autonomy_policies.id", ondelete="SET NULL"), nullable=True)
    policy_version = Column(Integer, nullable=True)
    decision = Column(String(30), nullable=False, index=True)  # AUTO_EXECUTE | REQUIRE_HUMAN_APPROVAL | REJECT
    decision_reasons_json = Column(JSON, nullable=False, default=list)
    blocking_gates_json = Column(JSON, nullable=False, default=list)
    checks_json = Column(JSON, nullable=False, default=dict)
    execution_status = Column(String(30), nullable=False, default="PREVIEW", index=True)
    # PREVIEW | PENDING_APPROVAL | APPROVED | EXECUTED | FAILED | REJECTED | BLOCKED | DRIFT_DETECTED
    executed_action_id = Column(Integer, ForeignKey("action_records.id", ondelete="SET NULL"), nullable=True)
    executed_at = Column(DateTime(timezone=True), nullable=True)
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)
    requested_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class AutonomyPolicyVersion(Base):
    __tablename__ = "autonomy_policy_versions"
    __table_args__ = (
        UniqueConstraint("policy_id", "version_number", name="uq_apv_policy_version"),
    )

    id = Column(Integer, primary_key=True)
    version_uid = Column(String(64), unique=True, nullable=False, index=True)
    policy_id = Column(Integer, ForeignKey("autonomy_policies.id", ondelete="CASCADE"), nullable=False, index=True)
    version_number = Column(Integer, nullable=False)
    snapshot_json = Column(JSON, nullable=False, default=dict)
    change_reason = Column(Text, nullable=False)
    changed_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    changed_by_email = Column(String(255), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ExecutionRiskAuditEvent(Base):
    __tablename__ = "execution_risk_audit_events"
    __table_args__ = (
        Index("idx_erae_type_time", "event_type", "created_at"),
        Index("idx_erae_outlet", "outlet_id"),
    )

    id = Column(Integer, primary_key=True)
    event_uid = Column(String(64), unique=True, nullable=False, index=True)
    event_type = Column(String(60), nullable=False, index=True)
    entity_type = Column(String(40), nullable=False)  # assessment | decision | policy | control | execution
    entity_uid = Column(String(64), nullable=False, index=True)
    action_type = Column(String(60), nullable=True)
    agent_key = Column(String(60), nullable=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True)
    from_state = Column(String(30), nullable=True)
    to_state = Column(String(30), nullable=True)
    actor_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    actor_email = Column(String(255), nullable=False)
    reason = Column(Text, nullable=True)
    metadata_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
