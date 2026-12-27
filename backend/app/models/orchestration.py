"""
Module 7, Phase 7.1: Multi-Agent Orchestration & Coordination Models
---------------------------------------------------------------------
Additive SQLAlchemy 2.0 models (PostgreSQL 18 and SQLite compatible):
- OrchestrationRun              (`orchestration_runs`)
- OrchestrationTask             (`orchestration_tasks`)
- OrchestrationTaskDependency   (`orchestration_task_dependencies`)
- OrchestrationAgentExecution   (`orchestration_agent_executions`)
- OrchestrationResult           (`orchestration_results`)
- OrchestrationConflict         (`orchestration_conflicts`)
- OrchestrationStateTransition  (`orchestration_state_transitions`)

Reuses existing `agent_registry` (AgentRecord), `agent_executions`
(AgentExecution), and `decision_audit_log` (append-only audit trail).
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


class OrchestrationRun(Base):
    __tablename__ = "orchestration_runs"
    __table_args__ = (
        Index("idx_orch_runs_status_created", "status", "created_at"),
        Index("idx_orch_runs_outlet_status", "outlet_id", "status"),
    )

    id = Column(Integer, primary_key=True)
    run_uid = Column(String(64), unique=True, nullable=False, index=True)
    correlation_id = Column(String(64), nullable=False, index=True)
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)
    title = Column(String(200), nullable=False)
    objective = Column(Text, nullable=False)
    trigger_type = Column(String(30), nullable=False, default="manual")
    # manual | scheduled | event | api
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    network_region = Column(String(50), nullable=True, index=True)
    status = Column(String(30), nullable=False, default="CREATED", index=True)
    # CREATED | PLANNING | PLANNED | RUNNING | PARTIALLY_COMPLETED | VALIDATING |
    # CONFLICT_DETECTED | NEEDS_HUMAN_REVIEW | COMPLETED | FAILED | CANCELLED
    priority = Column(String(20), nullable=False, default="medium")
    # critical | high | medium | low
    max_concurrency = Column(Integer, nullable=False, default=3)
    max_retries = Column(Integer, nullable=False, default=2)
    default_timeout_seconds = Column(Integer, nullable=False, default=30)
    requires_human_review = Column(Boolean, nullable=False, default=False)
    approval_required = Column(Boolean, nullable=False, default=False)
    execution_plan_json = Column(JSON, nullable=False, default=dict)
    aggregated_result_json = Column(JSON, nullable=True)
    error_summary = Column(Text, nullable=True)
    requested_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    cancelled_at = Column(DateTime(timezone=True), nullable=True)
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class OrchestrationTask(Base):
    __tablename__ = "orchestration_tasks"
    __table_args__ = (
        UniqueConstraint("run_id", "task_key", name="uq_orch_task_run_key"),
        Index("idx_orch_tasks_run_order", "run_id", "execution_order"),
        Index("idx_orch_tasks_agent_status", "assigned_agent_key", "status"),
    )

    id = Column(Integer, primary_key=True)
    task_uid = Column(String(64), unique=True, nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    task_key = Column(String(80), nullable=False)
    title = Column(String(200), nullable=False)
    task_type = Column(String(60), nullable=False, index=True)
    assigned_agent_key = Column(String(60), ForeignKey("agent_registry.key", ondelete="RESTRICT"), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    priority = Column(Integer, nullable=False, default=50)
    execution_order = Column(Integer, nullable=False, default=0)  # DAG wave index (0 = no deps)
    status = Column(String(30), nullable=False, default="PENDING", index=True)
    # PENDING | READY | RUNNING | SUCCEEDED | FAILED | SKIPPED | CANCELLED | TIMED_OUT
    inputs_json = Column(JSON, nullable=False, default=dict)
    required_capabilities_json = Column(JSON, nullable=False, default=list)
    timeout_seconds = Column(Integer, nullable=False, default=30)
    max_retries = Column(Integer, nullable=False, default=2)
    attempt_count = Column(Integer, nullable=False, default=0)
    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class OrchestrationTaskDependency(Base):
    __tablename__ = "orchestration_task_dependencies"
    __table_args__ = (
        UniqueConstraint("task_id", "depends_on_task_id", name="uq_orch_task_dep_edge"),
        CheckConstraint("task_id <> depends_on_task_id", name="chk_orch_task_dep_no_self"),
        Index("idx_orch_task_deps_run", "run_id"),
    )

    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="CASCADE"), nullable=False)
    task_id = Column(Integer, ForeignKey("orchestration_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    depends_on_task_id = Column(Integer, ForeignKey("orchestration_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    dependency_type = Column(String(20), nullable=False, default="required")
    # required | sequential | optional
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class OrchestrationAgentExecution(Base):
    __tablename__ = "orchestration_agent_executions"
    __table_args__ = (
        UniqueConstraint("task_id", "attempt", name="uq_orch_agent_exec_task_attempt"),
        Index("idx_orch_agent_exec_run_status", "run_id", "status"),
    )

    id = Column(Integer, primary_key=True)
    execution_uid = Column(String(64), unique=True, nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    task_id = Column(Integer, ForeignKey("orchestration_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_key = Column(String(60), ForeignKey("agent_registry.key", ondelete="RESTRICT"), nullable=False, index=True)
    agent_execution_id = Column(Integer, ForeignKey("agent_executions.id", ondelete="SET NULL"), nullable=True, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    attempt = Column(Integer, nullable=False, default=1)
    status = Column(String(20), nullable=False, default="RUNNING", index=True)
    # RUNNING | SUCCEEDED | FAILED | TIMED_OUT | CANCELLED
    duration_ms = Column(Numeric(12, 2), nullable=True)
    raw_output_json = Column(JSON, nullable=True)
    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=True)


class OrchestrationResult(Base):
    __tablename__ = "orchestration_results"
    __table_args__ = (
        UniqueConstraint("task_id", name="uq_orch_result_task"),
        Index("idx_orch_results_run_valid", "run_id", "validation_status"),
    )

    id = Column(Integer, primary_key=True)
    result_uid = Column(String(64), unique=True, nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    task_id = Column(Integer, ForeignKey("orchestration_tasks.id", ondelete="CASCADE"), nullable=False)
    agent_key = Column(String(60), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    validation_status = Column(String(20), nullable=False, default="VALID", index=True)
    # VALID | REJECTED
    validation_errors_json = Column(JSON, nullable=False, default=list)
    result_kind = Column(String(30), nullable=False, default="fact", index=True)
    # fact | prediction | recommendation | simulation
    signal_direction = Column(String(40), nullable=False, default="neutral", index=True)
    severity = Column(String(20), nullable=False, default="info")
    summary = Column(Text, nullable=False)
    structured_data_json = Column(JSON, nullable=False, default=dict)
    evidence_refs_json = Column(JSON, nullable=False, default=list)
    confidence = Column(Numeric(5, 2), nullable=True)  # NULL when unsupported/uncalibrated
    data_timestamp = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class OrchestrationConflict(Base):
    __tablename__ = "orchestration_conflicts"
    __table_args__ = (
        Index("idx_orch_conflicts_run_status", "run_id", "status"),
    )

    id = Column(Integer, primary_key=True)
    conflict_uid = Column(String(64), unique=True, nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    conflict_type = Column(String(60), nullable=False, index=True)
    severity = Column(String(20), nullable=False, default="high")
    status = Column(String(30), nullable=False, default="DETECTED", index=True)
    # DETECTED | RESOLVED | NEEDS_HUMAN_REVIEW
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    involved_agents_json = Column(JSON, nullable=False, default=list)
    involved_result_uids_json = Column(JSON, nullable=False, default=list)
    resolution_strategy = Column(String(60), nullable=True)
    resolution_explanation = Column(Text, nullable=True)
    winning_result_uid = Column(String(64), nullable=True)
    requires_human_review = Column(Boolean, nullable=False, default=False)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class OrchestrationStateTransition(Base):
    __tablename__ = "orchestration_state_transitions"
    __table_args__ = (
        Index("idx_orch_trans_run_time", "run_id", "transitioned_at"),
    )

    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    from_state = Column(String(30), nullable=True)
    to_state = Column(String(30), nullable=False, index=True)
    actor_type = Column(String(30), nullable=False, default="system")
    actor_label = Column(String(150), nullable=False, default="orchestration_coordinator")
    actor_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reason = Column(Text, nullable=True)
    metadata_json = Column(JSON, nullable=False, default=dict)
    transitioned_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


# ---------------------------------------------------------------------------
# Phase 7.2: Human Conflict Resolution, Reanalysis & Action Proposals
# ---------------------------------------------------------------------------

class OrchestrationConflictResolution(Base):
    __tablename__ = "orchestration_conflict_resolutions"
    __table_args__ = (
        Index("idx_orch_cres_conflict_time", "conflict_id", "created_at"),
        Index("idx_orch_cres_run", "run_id"),
        Index("idx_orch_cres_outlet", "outlet_id"),
    )

    id = Column(Integer, primary_key=True)
    resolution_uid = Column(String(64), unique=True, nullable=False, index=True)
    conflict_id = Column(Integer, ForeignKey("orchestration_conflicts.id", ondelete="CASCADE"), nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="CASCADE"), nullable=False)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True)
    reviewer_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    reviewer_email = Column(String(255), nullable=False)
    decision_type = Column(String(40), nullable=False, index=True)
    # ACCEPT_AGENT_RESULT | REJECT_AGENT_RESULT | SELECT_PREFERRED_RESULT |
    # REQUEST_REANALYSIS | MARK_UNRESOLVED
    selected_result_uid = Column(String(64), nullable=True)
    selected_agent_key = Column(String(60), nullable=True)
    reason = Column(Text, nullable=False)
    supporting_evidence_json = Column(JSON, nullable=False, default=list)
    previous_conflict_status = Column(String(30), nullable=False)
    resulting_conflict_status = Column(String(30), nullable=False)
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class OrchestrationReanalysisRequest(Base):
    __tablename__ = "orchestration_reanalysis_requests"
    __table_args__ = (
        UniqueConstraint("conflict_id", "attempt_number", name="uq_orch_reanalysis_conflict_attempt"),
        Index("idx_orch_reanalysis_orig_run", "original_run_id"),
        Index("idx_orch_reanalysis_outlet", "outlet_id"),
    )

    id = Column(Integer, primary_key=True)
    request_uid = Column(String(64), unique=True, nullable=False, index=True)
    original_run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="CASCADE"), nullable=False)
    conflict_id = Column(Integer, ForeignKey("orchestration_conflicts.id", ondelete="CASCADE"), nullable=False, index=True)
    new_run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="SET NULL"), nullable=True, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True)
    requested_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    requested_by_email = Column(String(255), nullable=False)
    reason = Column(Text, nullable=False)
    reconsideration_notes = Column(Text, nullable=True)
    evidence_focus_json = Column(JSON, nullable=False, default=list)
    reanalysis_depth = Column(Integer, nullable=False, default=1)
    attempt_number = Column(Integer, nullable=False, default=1)
    status = Column(String(30), nullable=False, default="REQUESTED", index=True)
    # REQUESTED | LINKED_RUN_CREATED | COMPLETED | FAILED
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class OrchestrationActionProposal(Base):
    __tablename__ = "orchestration_action_proposals"
    __table_args__ = (
        Index("idx_orch_prop_run_status", "run_id", "status"),
        Index("idx_orch_prop_outlet", "outlet_id"),
    )

    id = Column(Integer, primary_key=True)
    proposal_uid = Column(String(64), unique=True, nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    conflict_id = Column(Integer, ForeignKey("orchestration_conflicts.id", ondelete="SET NULL"), nullable=True, index=True)
    resolution_id = Column(Integer, ForeignKey("orchestration_conflict_resolutions.id", ondelete="SET NULL"), nullable=True, index=True)
    source_task_id = Column(Integer, ForeignKey("orchestration_tasks.id", ondelete="SET NULL"), nullable=True, index=True)
    source_result_uid = Column(String(64), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True)
    action_type = Column(String(60), nullable=False, index=True)
    validated_payload_json = Column(JSON, nullable=False, default=dict)
    payload_hash = Column(String(64), nullable=False, index=True)
    business_justification = Column(Text, nullable=False)
    evidence_refs_json = Column(JSON, nullable=False, default=list)
    estimated_cost = Column(Numeric(14, 2), nullable=True)
    risk_class = Column(String(20), nullable=False)
    approval_required = Column(Boolean, nullable=False, default=True)
    status = Column(String(30), nullable=False, default="PROPOSED", index=True)
    # PROPOSED | PENDING_APPROVAL | READY_IN_ACTION_ENGINE | REQUIRES_REVIEW
    action_record_id = Column(Integer, ForeignKey("action_records.id", ondelete="SET NULL"), nullable=True, index=True)
    approval_request_id = Column(Integer, ForeignKey("approval_requests.id", ondelete="SET NULL"), nullable=True, index=True)
    workflow_instance_id = Column(Integer, ForeignKey("workflow_instances.id", ondelete="SET NULL"), nullable=True, index=True)
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)
    created_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    created_by_email = Column(String(255), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
