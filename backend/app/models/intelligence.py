"""
Phase 4.8 Intelligence, Collaboration, Decision & Controlled Autonomy Models
------------------------------------------------------------------------------
Additive SQLAlchemy 2.0 models (compatible with PostgreSQL 18 and SQLite):
- AgentInvestigation      (4.8.1)
- InvestigationTask       (4.8.4)
- AgentFinding            (4.8.1)
- InvestigationEvidence   (4.8.1)
- InvestigationConflict   (4.8.4)
- DecisionReport          (4.8.5)
- RecommendationOutcome   (4.8.5)
- AutonomyPolicy          (4.8.6)
- AutonomyEmergencySwitch (4.8.6)
- LLMCallLedger           (4.8.1)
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
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.database import Base


class AgentInvestigation(Base):
    __tablename__ = "agent_investigations"

    id = Column(Integer, primary_key=True)
    investigation_id = Column(String(64), unique=True, nullable=False, index=True)
    correlation_id = Column(String(64), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    initiator_agent = Column(String(60), nullable=False, index=True)
    objective = Column(Text, nullable=False)
    trigger_type = Column(String(30), nullable=False, default="manual")
    trigger_event_id = Column(String(64), nullable=True)
    status = Column(String(30), nullable=False, default="pending", index=True)
    # pending | investigating | synthesizing | completed | failed | cancelled
    reasoning_mode = Column(String(30), nullable=False, default="deterministic")
    time_window_start = Column(DateTime(timezone=True), nullable=True)
    time_window_end = Column(DateTime(timezone=True), nullable=True)
    allowed_outlet_ids_json = Column(JSON, nullable=True)
    data_completeness = Column(Numeric(5, 2), nullable=True)
    execution_budget_json = Column(JSON, nullable=False, default=dict)
    summary = Column(Text, nullable=True)
    error_message = Column(Text, nullable=True)
    max_depth = Column(Integer, nullable=False, default=2)
    max_tasks = Column(Integer, nullable=False, default=12)
    version = Column(Integer, nullable=False, default=1)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    tasks = relationship("InvestigationTask", back_populates="investigation", cascade="all, delete-orphan")
    findings = relationship("AgentFinding", back_populates="investigation", cascade="all, delete-orphan")
    evidence = relationship("InvestigationEvidence", back_populates="investigation", cascade="all, delete-orphan")
    conflicts = relationship("InvestigationConflict", back_populates="investigation", cascade="all, delete-orphan")
    decision_reports = relationship("DecisionReport", back_populates="investigation", cascade="all, delete-orphan")


class InvestigationTask(Base):
    __tablename__ = "investigation_tasks"
    __table_args__ = (
        UniqueConstraint("investigation_id", "dedup_key", name="uq_inv_task_dedup"),
    )

    id = Column(Integer, primary_key=True)
    task_id = Column(String(64), unique=True, nullable=False, index=True)
    investigation_id = Column(Integer, ForeignKey("agent_investigations.id", ondelete="CASCADE"), nullable=False, index=True)
    parent_task_id = Column(Integer, ForeignKey("investigation_tasks.id", ondelete="SET NULL"), nullable=True)
    assigned_agent = Column(String(60), nullable=False, index=True)
    objective = Column(Text, nullable=False)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    depth = Column(Integer, nullable=False, default=0)
    dedup_key = Column(String(160), nullable=False, index=True)
    status = Column(String(30), nullable=False, default="pending", index=True)
    # pending | running | completed | failed | cancelled | timed_out
    time_window_start = Column(DateTime(timezone=True), nullable=True)
    time_window_end = Column(DateTime(timezone=True), nullable=True)
    deadline_at = Column(DateTime(timezone=True), nullable=True)
    execution_budget_json = Column(JSON, nullable=False, default=dict)
    evidence_refs_json = Column(JSON, nullable=False, default=list)
    result_summary = Column(Text, nullable=True)
    error_message = Column(Text, nullable=True)
    execution_id = Column(Integer, ForeignKey("agent_executions.id", ondelete="SET NULL"), nullable=True)
    duration_ms = Column(Numeric(12, 2), nullable=False, default=0)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    investigation = relationship("AgentInvestigation", back_populates="tasks")


class AgentFinding(Base):
    __tablename__ = "agent_findings"
    __table_args__ = (
        Index("idx_finding_inv_agent", "investigation_id", "agent_key"),
    )

    id = Column(Integer, primary_key=True)
    finding_id = Column(String(64), unique=True, nullable=False, index=True)
    investigation_id = Column(Integer, ForeignKey("agent_investigations.id", ondelete="CASCADE"), nullable=False, index=True)
    task_id = Column(Integer, ForeignKey("investigation_tasks.id", ondelete="SET NULL"), nullable=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    agent_key = Column(String(60), nullable=False, index=True)
    domain = Column(String(40), nullable=False, index=True)
    finding_type = Column(String(80), nullable=False, index=True)
    severity = Column(String(20), nullable=False, default="info", index=True)
    # critical | high | medium | low | info
    summary = Column(Text, nullable=False)
    metrics_json = Column(JSON, nullable=False, default=dict)
    evidence_refs_json = Column(JSON, nullable=False, default=list)
    hypotheses_json = Column(JSON, nullable=False, default=list)
    confidence = Column(Numeric(5, 2), nullable=True)  # NULL unless statistically/quantitatively derived
    confidence_kind = Column(String(30), nullable=True)  # statistical | heuristic | none
    data_completeness = Column(Numeric(5, 2), nullable=True)
    analysis_method = Column(String(60), nullable=False)
    execution_id = Column(Integer, ForeignKey("agent_executions.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)

    investigation = relationship("AgentInvestigation", back_populates="findings")
    evidence_items = relationship("InvestigationEvidence", back_populates="finding", cascade="all, delete-orphan")


class InvestigationEvidence(Base):
    __tablename__ = "investigation_evidence"

    id = Column(Integer, primary_key=True)
    evidence_id = Column(String(64), unique=True, nullable=False, index=True)
    investigation_id = Column(Integer, ForeignKey("agent_investigations.id", ondelete="CASCADE"), nullable=False, index=True)
    finding_id = Column(Integer, ForeignKey("agent_findings.id", ondelete="CASCADE"), nullable=True, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    source_table = Column(String(80), nullable=False)
    source_record_ids_json = Column(JSON, nullable=False, default=list)
    observation_start = Column(DateTime(timezone=True), nullable=True)
    observation_end = Column(DateTime(timezone=True), nullable=True)
    measured_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    metric_name = Column(String(100), nullable=False, index=True)
    metric_value_json = Column(JSON, nullable=True)
    calculation_method = Column(String(120), nullable=False)
    producing_agent = Column(String(60), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    investigation = relationship("AgentInvestigation", back_populates="evidence")
    finding = relationship("AgentFinding", back_populates="evidence_items")


class InvestigationConflict(Base):
    __tablename__ = "investigation_conflicts"

    id = Column(Integer, primary_key=True)
    conflict_id = Column(String(64), unique=True, nullable=False, index=True)
    investigation_id = Column(Integer, ForeignKey("agent_investigations.id", ondelete="CASCADE"), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    conflict_type = Column(String(80), nullable=False, index=True)
    severity = Column(String(20), nullable=False, default="high")
    finding_a_id = Column(Integer, ForeignKey("agent_findings.id", ondelete="CASCADE"), nullable=False)
    finding_b_id = Column(Integer, ForeignKey("agent_findings.id", ondelete="CASCADE"), nullable=False)
    agent_a = Column(String(60), nullable=False)
    agent_b = Column(String(60), nullable=False)
    description = Column(Text, nullable=False)
    resolution_status = Column(String(30), nullable=False, default="resolved")
    # detected | resolved | deferred
    resolution_rule = Column(String(120), nullable=False)
    resolution_rationale = Column(Text, nullable=False)
    blocked_action_type = Column(String(80), nullable=True)
    suggested_alternative = Column(Text, nullable=True)
    evidence_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    resolved_at = Column(DateTime(timezone=True), nullable=True)

    investigation = relationship("AgentInvestigation", back_populates="conflicts")


class DecisionReport(Base):
    __tablename__ = "decision_reports"

    id = Column(Integer, primary_key=True)
    report_id = Column(String(64), unique=True, nullable=False, index=True)
    investigation_id = Column(Integer, ForeignKey("agent_investigations.id", ondelete="CASCADE"), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    correlation_id = Column(String(64), nullable=False, index=True)
    business_problem = Column(Text, nullable=False)
    supporting_evidence_json = Column(JSON, nullable=False, default=list)
    findings_by_agent_json = Column(JSON, nullable=False, default=dict)
    conflicts_json = Column(JSON, nullable=False, default=list)
    proposed_decisions_json = Column(JSON, nullable=False, default=list)
    alternatives_json = Column(JSON, nullable=False, default=list)
    impact_scenarios_json = Column(JSON, nullable=False, default=dict)
    assumptions_json = Column(JSON, nullable=False, default=list)
    risks_json = Column(JSON, nullable=False, default=list)
    uncertainty_notes = Column(Text, nullable=True)
    evidence_quality_score = Column(Numeric(5, 2), nullable=True)
    required_approvals_json = Column(JSON, nullable=False, default=list)
    reasoning_mode = Column(String(30), nullable=False, default="deterministic")
    status = Column(String(30), nullable=False, default="generated", index=True)
    # generated | reviewed | approved | superseded
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)

    investigation = relationship("AgentInvestigation", back_populates="decision_reports")


class RecommendationOutcome(Base):
    __tablename__ = "recommendation_outcomes"

    id = Column(Integer, primary_key=True)
    recommendation_id = Column(Integer, ForeignKey("recommendations.id", ondelete="CASCADE"), nullable=False, index=True)
    investigation_id = Column(Integer, ForeignKey("agent_investigations.id", ondelete="SET NULL"), nullable=True, index=True)
    decision_report_id = Column(Integer, ForeignKey("decision_reports.id", ondelete="SET NULL"), nullable=True)
    action_record_id = Column(Integer, ForeignKey("action_records.id", ondelete="SET NULL"), nullable=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    metric_name = Column(String(80), nullable=False)
    evaluation_horizon_days = Column(Integer, nullable=False, default=14)
    outcome_status = Column(String(40), nullable=False, default="pending_implementation", index=True)
    # pending_implementation | observing | evaluated | insufficient_evidence | not_implemented
    implemented_at = Column(DateTime(timezone=True), nullable=True)
    evaluation_due_at = Column(DateTime(timezone=True), nullable=True)
    evaluated_at = Column(DateTime(timezone=True), nullable=True)
    baseline_value = Column(Numeric(16, 4), nullable=True)
    followup_value = Column(Numeric(16, 4), nullable=True)
    observed_delta = Column(Numeric(16, 4), nullable=True)
    observed_delta_pct = Column(Numeric(10, 2), nullable=True)
    attribution_label = Column(String(60), nullable=False, default="insufficient_evidence_for_attribution")
    confounders_json = Column(JSON, nullable=False, default=dict)
    notes = Column(Text, nullable=True)
    rule_version = Column(String(30), nullable=False, default="v1.0")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class AutonomyPolicy(Base):
    __tablename__ = "autonomy_policies"

    id = Column(Integer, primary_key=True)
    policy_key = Column(String(80), unique=True, nullable=False, index=True)
    name = Column(String(160), nullable=False)
    description = Column(Text, nullable=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    action_type = Column(String(80), nullable=False, index=True)
    risk_category = Column(String(30), nullable=False, default="high")
    autonomy_level = Column(String(30), nullable=False, default="approval_required")
    # advisory_only | approval_required | restricted_low_risk_auto
    requires_approval = Column(Boolean, nullable=False, default=True)
    is_enabled = Column(Boolean, nullable=False, default=True)
    conditions_json = Column(JSON, nullable=False, default=dict)
    limits_json = Column(JSON, nullable=False, default=dict)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class AutonomyEmergencySwitch(Base):
    __tablename__ = "autonomy_emergency_switches"

    id = Column(Integer, primary_key=True)
    switch_key = Column(String(60), unique=True, nullable=False, index=True)
    is_halted = Column(Boolean, nullable=False, default=False)
    reason = Column(Text, nullable=True)
    updated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class LLMCallLedger(Base):
    __tablename__ = "llm_call_ledger"

    id = Column(Integer, primary_key=True)
    call_id = Column(String(64), unique=True, nullable=False, index=True)
    investigation_id = Column(Integer, ForeignKey("agent_investigations.id", ondelete="SET NULL"), nullable=True, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    provider_name = Column(String(60), nullable=False)
    model_name = Column(String(80), nullable=False)
    mode = Column(String(30), nullable=False)  # disabled | deterministic | external
    purpose = Column(String(80), nullable=False)
    status = Column(String(30), nullable=False)
    # succeeded | fallback_deterministic | rejected | blocked_disabled | failed
    prompt_tokens = Column(Integer, nullable=False, default=0)
    completion_tokens = Column(Integer, nullable=False, default=0)
    estimated_cost_usd = Column(Numeric(10, 6), nullable=False, default=0)
    latency_ms = Column(Numeric(12, 2), nullable=False, default=0)
    error_code = Column(String(60), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
