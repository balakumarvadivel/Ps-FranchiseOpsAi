"""
Module 8.3 — Multi-Agent Strategic Planning Models
---------------------------------------------------
Minimal additive SQLAlchemy 2.0 models (PostgreSQL 18 and SQLite compatible;
4 tables: 126 -> 130):
- StrategicPlanningRun         (`strategic_planning_runs`)
- StrategicAgentContribution   (`strategic_agent_contributions`)
- StrategicPlanningConflict    (`strategic_planning_conflicts`)
- StrategicPlan                (`strategic_plans`)

Reuses existing `agent_registry`, `orchestration_runs`, `orchestration_conflicts`,
`business_optimization_runs`, `benchmark_runs`, `scenario_simulations`,
`prescriptive_recommendations`, `approval_requests`, `agent_learning_outcomes`,
and `decision_audit_log` without duplication.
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


class StrategicPlanningRun(Base):
    __tablename__ = "strategic_planning_runs"
    __table_args__ = (
        Index("idx_sp_run_scope_time", "scope_type", "created_at"),
        Index("idx_sp_run_region", "region"),
    )

    id = Column(Integer, primary_key=True)
    run_uid = Column(String(64), unique=True, nullable=False, index=True)
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)
    title = Column(String(200), nullable=False)
    objective_type = Column(String(50), nullable=False, index=True)
    # revenue_recovery | operational_efficiency | inventory_workforce_alignment |
    # marketing_strategy | cross_outlet_improvement | risk_reduction | balanced
    objective_text = Column(Text, nullable=False)
    scope_type = Column(String(30), nullable=False, index=True)  # network | region | custom | single_outlet
    region = Column(String(50), nullable=True)
    outlet_ids_json = Column(JSON, nullable=False, default=list)
    horizon_days = Column(Integer, nullable=False, default=30)
    lookback_days = Column(Integer, nullable=False, default=30)
    methodology_version = Column(String(20), nullable=False, default="v1.0")
    weights_version = Column(String(20), nullable=False, default="weights_v1.0")
    weights_snapshot_json = Column(JSON, nullable=False, default=dict)
    status = Column(String(30), nullable=False, default="CREATED", index=True)
    # CREATED | COORDINATING | PARTIAL | COMPLETED | FAILED
    participating_agents_json = Column(JSON, nullable=False, default=list)
    agent_summary_json = Column(JSON, nullable=False, default=dict)
    missing_inputs_json = Column(JSON, nullable=False, default=list)
    limitations_json = Column(JSON, nullable=False, default=list)
    orchestration_run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="SET NULL"), nullable=True)
    optimization_run_id = Column(Integer, ForeignKey("business_optimization_runs.id", ondelete="SET NULL"), nullable=True)
    benchmark_run_id = Column(Integer, ForeignKey("benchmark_runs.id", ondelete="SET NULL"), nullable=True)
    created_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class StrategicAgentContribution(Base):
    __tablename__ = "strategic_agent_contributions"
    __table_args__ = (
        Index("idx_sp_contrib_run_agent", "planning_run_id", "agent_key"),
    )

    id = Column(Integer, primary_key=True)
    contribution_uid = Column(String(64), unique=True, nullable=False, index=True)
    planning_run_id = Column(Integer, ForeignKey("strategic_planning_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_key = Column(String(60), ForeignKey("agent_registry.key", ondelete="RESTRICT"), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    orchestration_result_uid = Column(String(64), nullable=True)
    domain = Column(String(40), nullable=False)
    status = Column(String(20), nullable=False, default="AVAILABLE", index=True)
    # AVAILABLE | PARTIAL | UNAVAILABLE | FAILED
    signal_direction = Column(String(40), nullable=False, default="neutral")
    confidence = Column(Numeric(5, 2), nullable=True)
    summary = Column(Text, nullable=False)
    recommendations_json = Column(JSON, nullable=False, default=list)
    evidence_refs_json = Column(JSON, nullable=False, default=list)
    assumptions_json = Column(JSON, nullable=False, default=list)
    missing_data_json = Column(JSON, nullable=False, default=list)
    data_timestamp = Column(DateTime(timezone=True), nullable=True)
    duration_ms = Column(Numeric(12, 2), nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class StrategicPlanningConflict(Base):
    __tablename__ = "strategic_planning_conflicts"
    __table_args__ = (
        Index("idx_sp_conflict_run_status", "planning_run_id", "status"),
    )

    id = Column(Integer, primary_key=True)
    conflict_uid = Column(String(64), unique=True, nullable=False, index=True)
    planning_run_id = Column(Integer, ForeignKey("strategic_planning_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    conflict_category = Column(String(40), nullable=False, index=True)
    # resource_conflict | financial_constraint | operational_conflict |
    # forecast_disagreement | timeline_conflict | evidence_conflict
    severity = Column(String(20), nullable=False, default="high")  # low | medium | high | critical
    status = Column(String(30), nullable=False, default="DETECTED", index=True)
    # DETECTED | AUTO_RESOLVED | NEEDS_HUMAN_REVIEW | RESOLVED
    involved_agents_json = Column(JSON, nullable=False, default=list)
    conflicting_recommendations_json = Column(JSON, nullable=False, default=list)
    evidence_refs_json = Column(JSON, nullable=False, default=list)
    title = Column(String(240), nullable=False)
    description = Column(Text, nullable=False)
    resolution_method = Column(String(40), nullable=True)
    final_resolution = Column(Text, nullable=True)
    requires_human_intervention = Column(Boolean, nullable=False, default=True)
    resolved_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    orchestration_conflict_id = Column(Integer, ForeignKey("orchestration_conflicts.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class StrategicPlan(Base):
    __tablename__ = "strategic_plans"
    __table_args__ = (
        UniqueConstraint("planning_run_id", "strategy_key", "outlet_id", name="uq_sp_plan_run_key_outlet"),
        Index("idx_sp_plan_run_rank", "planning_run_id", "rank"),
    )

    id = Column(Integer, primary_key=True)
    plan_uid = Column(String(64), unique=True, nullable=False, index=True)
    planning_run_id = Column(Integer, ForeignKey("strategic_planning_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    strategy_key = Column(String(60), nullable=False)
    title = Column(String(240), nullable=False)
    objective_type = Column(String(50), nullable=False)
    summary = Column(Text, nullable=False)
    is_candidate = Column(Boolean, nullable=False, default=True)
    is_selected = Column(Boolean, nullable=False, default=False, index=True)
    rank = Column(Integer, nullable=True)
    status = Column(String(30), nullable=False, default="DRAFT", index=True)
    # DRAFT | UNDER_REVIEW | APPROVED | REJECTED | EXPIRED | SUPERSEDED | COMPLETED
    initiatives_json = Column(JSON, nullable=False, default=list)
    expected_outcome_json = Column(JSON, nullable=False, default=dict)
    evidence_refs_json = Column(JSON, nullable=False, default=list)
    assumptions_json = Column(JSON, nullable=False, default=list)
    uncertainty_note = Column(Text, nullable=False)
    resource_requirements_json = Column(JSON, nullable=False, default=dict)
    financial_implications_json = Column(JSON, nullable=False, default=dict)
    constraints_json = Column(JSON, nullable=False, default=list)
    hard_constraints_passed = Column(Boolean, nullable=False, default=True)
    constraint_violations_json = Column(JSON, nullable=False, default=list)
    unknown_constraints_json = Column(JSON, nullable=False, default=list)
    evaluation_scores_json = Column(JSON, nullable=False, default=dict)
    weighted_score = Column(Numeric(6, 2), nullable=True)
    confidence_level = Column(String(20), nullable=False, default="LOW")  # HIGH | MEDIUM | LOW | INSUFFICIENT
    execution_complexity = Column(String(20), nullable=False, default="MEDIUM")  # LOW | MEDIUM | HIGH
    operational_risk_level = Column(String(20), nullable=False, default="MEDIUM")  # LOW | MEDIUM | HIGH | CRITICAL
    horizon_days = Column(Integer, nullable=False, default=30)
    dependencies_json = Column(JSON, nullable=False, default=list)
    conflict_uids_json = Column(JSON, nullable=False, default=list)
    scenario_simulation_ids_json = Column(JSON, nullable=False, default=list)
    approval_request_id = Column(Integer, ForeignKey("approval_requests.id", ondelete="SET NULL"), nullable=True, index=True)
    submitted_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decided_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decision_reason = Column(Text, nullable=True)
    submitted_at = Column(DateTime(timezone=True), nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    outcome_evaluation_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
