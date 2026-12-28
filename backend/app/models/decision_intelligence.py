"""
Module 8.5 — Explainable Business Decision Intelligence Models
--------------------------------------------------------------
Minimal additive SQLAlchemy 2.0 models (3 tables: 133 -> 136):
- DecisionExplanation         (`decision_explanations`)
- DecisionExplanationVersion  (`decision_explanation_versions`, immutable history)
- DecisionExplanationOutcome  (`decision_explanation_outcomes`, append-only lifecycle)
"""
from sqlalchemy import (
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


class DecisionExplanation(Base):
    __tablename__ = "decision_explanations"
    __table_args__ = (
        UniqueConstraint("source_module", "source_entity", "source_record_id", name="uq_dec_expl_source"),
        Index("idx_dec_expl_source", "source_module", "source_entity", "source_record_id"),
    )

    id = Column(Integer, primary_key=True)
    explanation_uid = Column(String(64), unique=True, nullable=False, index=True)
    source_module = Column(String(50), nullable=False)
    # module7_recommendation | module8_1_benchmark_finding | module8_2_optimization_run |
    # module8_3_strategic_plan | module8_4_revenue_opportunity
    source_entity = Column(String(60), nullable=False)
    source_record_id = Column(Integer, nullable=False)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    domain = Column(String(40), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    category = Column(String(60), nullable=False)
    priority = Column(String(20), nullable=False, default="medium")
    status = Column(String(30), nullable=False, default="ACTIVE", index=True)
    # ACTIVE | NEEDS_REVIEW | INSUFFICIENT_EVIDENCE | STALE
    coverage_status = Column(String(30), nullable=False, default="SUPPORTED", index=True)
    # SUPPORTED | PARTIALLY_SUPPORTED | UNAVAILABLE | INSUFFICIENT_EVIDENCE
    current_version = Column(Integer, nullable=False, default=1)
    methodology_version = Column(String(20), nullable=False, default="v1.0")
    confidence_methodology_version = Column(String(20), nullable=False, default="conf_v1.0")
    decision_summary_json = Column(JSON, nullable=False, default=dict)
    evidence_json = Column(JSON, nullable=False, default=list)
    reasoning_chain_json = Column(JSON, nullable=False, default=list)
    assumptions_json = Column(JSON, nullable=False, default=list)
    limitations_json = Column(JSON, nullable=False, default=list)
    confidence_json = Column(JSON, nullable=False, default=dict)
    alternatives_json = Column(JSON, nullable=False, default=list)
    risk_json = Column(JSON, nullable=False, default=dict)
    quality_evaluation_json = Column(JSON, nullable=False, default=dict)
    approval_requirements_json = Column(JSON, nullable=False, default=dict)
    strategic_planning_run_id = Column(Integer, ForeignKey("strategic_planning_runs.id", ondelete="SET NULL"), nullable=True)
    created_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class DecisionExplanationVersion(Base):
    """Immutable historical snapshot of an explanation version."""

    __tablename__ = "decision_explanation_versions"
    __table_args__ = (
        UniqueConstraint("explanation_id", "version_number", name="uq_dec_expl_ver_num"),
    )

    id = Column(Integer, primary_key=True)
    version_uid = Column(String(64), unique=True, nullable=False, index=True)
    explanation_id = Column(Integer, ForeignKey("decision_explanations.id", ondelete="CASCADE"), nullable=False, index=True)
    version_number = Column(Integer, nullable=False)
    methodology_version = Column(String(20), nullable=False, default="v1.0")
    snapshot_json = Column(JSON, nullable=False, default=dict)
    change_reason = Column(Text, nullable=False)
    created_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class DecisionExplanationOutcome(Base):
    """Append-only record of decision acceptance/rejection/modification/outcome."""

    __tablename__ = "decision_explanation_outcomes"

    id = Column(Integer, primary_key=True)
    outcome_uid = Column(String(64), unique=True, nullable=False, index=True)
    explanation_id = Column(Integer, ForeignKey("decision_explanations.id", ondelete="CASCADE"), nullable=False, index=True)
    explanation_version = Column(Integer, nullable=False)
    decision_status = Column(String(30), nullable=False, index=True)
    # accepted | rejected | modified | deferred | escalated | outcome_recorded
    previous_status = Column(String(30), nullable=True)
    actor_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    actor_role = Column(String(40), nullable=False)
    actor_email = Column(String(255), nullable=False)
    reason = Column(Text, nullable=True)
    approval_request_id = Column(Integer, ForeignKey("approval_requests.id", ondelete="SET NULL"), nullable=True)
    execution_ref = Column(String(120), nullable=True)
    outcome_metrics_json = Column(JSON, nullable=False, default=dict)
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
