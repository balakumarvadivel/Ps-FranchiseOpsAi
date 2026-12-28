"""
Module 8.6 — Enterprise Optimization Governance & Evaluation Models
-------------------------------------------------------------------
Minimal additive SQLAlchemy 2.0 models (4 tables: 136 -> 140):
- EnterpriseGovernancePolicy   (`enterprise_governance_policies`)
- EnterprisePolicyVersion      (`enterprise_policy_versions`)
- EnterpriseGovernanceRun      (`enterprise_governance_runs`)
- EnterpriseGovernanceIssue    (`enterprise_governance_issues`)
"""
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from app.database import Base


class EnterpriseGovernancePolicy(Base):
    __tablename__ = "enterprise_governance_policies"

    id = Column(Integer, primary_key=True)
    policy_key = Column(String(80), unique=True, nullable=False, index=True)
    name = Column(String(180), nullable=False)
    category = Column(String(40), nullable=False, index=True)
    # financial | operational | predictive | strategic | explainability | execution
    description = Column(Text, nullable=False)
    current_version = Column(Integer, nullable=False, default=1)
    thresholds_json = Column(JSON, nullable=False, default=dict)
    severity = Column(String(20), nullable=False, default="high")
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    is_blocking = Column(Boolean, nullable=False, default=False)
    source_reference = Column(String(120), nullable=True)
    created_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class EnterprisePolicyVersion(Base):
    __tablename__ = "enterprise_policy_versions"
    __table_args__ = (
        UniqueConstraint("policy_id", "version_number", name="uq_egpv_policy_ver"),
    )

    id = Column(Integer, primary_key=True)
    version_uid = Column(String(64), unique=True, nullable=False, index=True)
    policy_id = Column(Integer, ForeignKey("enterprise_governance_policies.id", ondelete="CASCADE"), nullable=False, index=True)
    version_number = Column(Integer, nullable=False)
    thresholds_json = Column(JSON, nullable=False, default=dict)
    change_reason = Column(Text, nullable=False)
    created_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class EnterpriseGovernanceRun(Base):
    __tablename__ = "enterprise_governance_runs"
    __table_args__ = (
        Index("idx_egr_scope_time", "scope_type", "created_at"),
        Index("idx_egr_region", "region"),
    )

    id = Column(Integer, primary_key=True)
    run_uid = Column(String(64), unique=True, nullable=False, index=True)
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)
    title = Column(String(200), nullable=False)
    scope_type = Column(String(30), nullable=False, index=True)  # network | region | custom | single_outlet
    region = Column(String(50), nullable=True)
    outlet_ids_json = Column(JSON, nullable=False, default=list)
    methodology_version = Column(String(20), nullable=False, default="v1.0")
    status = Column(String(30), nullable=False, default="COMPLETED", index=True)
    policy_results_json = Column(JSON, nullable=False, default=list)
    policy_summary_json = Column(JSON, nullable=False, default=dict)
    scorecard_json = Column(JSON, nullable=False, default=dict)
    monitoring_json = Column(JSON, nullable=False, default=dict)
    limitations_json = Column(JSON, nullable=False, default=list)
    created_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class EnterpriseGovernanceIssue(Base):
    __tablename__ = "enterprise_governance_issues"

    id = Column(Integer, primary_key=True)
    issue_uid = Column(String(64), unique=True, nullable=False, index=True)
    dedup_key = Column(String(180), unique=True, nullable=False, index=True)
    governance_run_id = Column(Integer, ForeignKey("enterprise_governance_runs.id", ondelete="SET NULL"), nullable=True, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    category = Column(String(50), nullable=False, index=True)
    severity = Column(String(20), nullable=False, default="high", index=True)
    source_module = Column(String(50), nullable=False)
    source_entity = Column(String(60), nullable=False)
    source_record_id = Column(Integer, nullable=True)
    title = Column(String(240), nullable=False)
    description = Column(Text, nullable=False)
    evidence_json = Column(JSON, nullable=False, default=dict)
    remediation = Column(Text, nullable=False)
    status = Column(String(30), nullable=False, default="OPEN", index=True)
    # OPEN | ACKNOWLEDGED | IN_PROGRESS | RESOLVED | ACCEPTED_RISK
    history_json = Column(JSON, nullable=False, default=list)
    resolved_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
