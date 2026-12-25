"""
Phase 4.4 Safe Action Execution Engine Models
-----------------------------------------------
- `ActionRecord`: controlled action proposal & lifecycle record linked to
  recommendations, workflows, and Phase 4.3 approval requests.
- `ActionExecution`: immutable per-attempt execution history (including
  verification and compensation attempts).
- `ActionExecutionLog`: append-only traceable lifecycle event log.
- `PurchaseOrderDraft`: internal PO draft target (NEVER submitted externally,
  no money movement).
"""
from sqlalchemy import (
    Column, Integer, String, Boolean, ForeignKey, DateTime, Text, Numeric, JSON,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.database import Base


class ActionRecord(Base):
    __tablename__ = "action_records"

    id = Column(Integer, primary_key=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    action_type = Column(String(60), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    source_recommendation_id = Column(
        Integer, ForeignKey("recommendations.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    source_workflow_instance_id = Column(
        Integer, ForeignKey("workflow_instances.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    source_workflow_step_execution_id = Column(
        Integer, ForeignKey("workflow_step_executions.id", ondelete="SET NULL"), nullable=True,
    )
    approval_request_id = Column(
        Integer, ForeignKey("approval_requests.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    requester_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    correlation_id = Column(String(64), nullable=False, index=True)
    status = Column(String(30), nullable=False, default="draft", index=True)
    # draft | pending_approval | approved | ready | executing | completed | failed |
    # partially_completed | compensation_pending | compensated | cancelled | expired
    risk_class = Column(String(20), nullable=False, default="medium")  # low | medium | high | critical
    requires_approval = Column(Boolean, nullable=False, default=True)
    estimated_cost = Column(Numeric(14, 2), nullable=True)
    payload_json = Column(JSON, nullable=False)
    payload_hash = Column(String(64), nullable=False, index=True)
    policy_snapshot_json = Column(JSON, nullable=True)
    approval_snapshot_json = Column(JSON, nullable=True)
    compensation_data_json = Column(JSON, nullable=True)
    manual_intervention_required = Column(Boolean, nullable=False, default=False)
    manual_intervention_reason = Column(Text, nullable=True)
    idempotency_key = Column(String(160), unique=True, nullable=True, index=True)
    version = Column(Integer, nullable=False, default=1)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    executions = relationship(
        "ActionExecution",
        back_populates="action",
        order_by="ActionExecution.id",
        cascade="all, delete-orphan",
    )
    logs = relationship(
        "ActionExecutionLog",
        back_populates="action",
        order_by="ActionExecutionLog.id",
        cascade="all, delete-orphan",
    )


class ActionExecution(Base):
    """Append-only record of every execution or compensation attempt."""

    __tablename__ = "action_executions"
    __table_args__ = (
        UniqueConstraint("action_id", "attempt_number", "executor_type", name="uq_action_exec_attempt"),
    )

    id = Column(Integer, primary_key=True)
    action_id = Column(
        Integer, ForeignKey("action_records.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    attempt_number = Column(Integer, nullable=False, default=1)
    executor_type = Column(String(30), nullable=False, default="execute")  # execute | compensation
    execution_status = Column(String(30), nullable=False, default="running")
    # running | succeeded | failed | timed_out | compensated | verification_failed
    input_snapshot_json = Column(JSON, nullable=True)
    result_json = Column(JSON, nullable=True)
    verification_result_json = Column(JSON, nullable=True)
    error_code = Column(String(60), nullable=True)
    error_details = Column(Text, nullable=True)
    worker_id = Column(String(64), nullable=False)
    idempotency_ref = Column(String(160), nullable=True)
    duration_ms = Column(Numeric(12, 2), nullable=False, default=0)
    compensation_ref_id = Column(Integer, ForeignKey("action_executions.id", ondelete="SET NULL"), nullable=True)
    started_at = Column(DateTime(timezone=True), server_default=func.now())
    completed_at = Column(DateTime(timezone=True), nullable=True)

    action = relationship("ActionRecord", back_populates="executions")


class ActionExecutionLog(Base):
    """Append-only lifecycle log for action traceability."""

    __tablename__ = "action_execution_logs"

    id = Column(Integer, primary_key=True)
    action_id = Column(
        Integer, ForeignKey("action_records.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    execution_id = Column(Integer, ForeignKey("action_executions.id", ondelete="SET NULL"), nullable=True)
    event_name = Column(String(80), nullable=False, index=True)
    actor_type = Column(String(20), nullable=False, default="system")  # user | agent | system
    actor_label = Column(String(150), nullable=False)
    message = Column(Text, nullable=False)
    metadata_json = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    action = relationship("ActionRecord", back_populates="logs")


class PurchaseOrderDraft(Base):
    """
    Internal purchase order draft created by an approved `purchase_order_draft`
    action. NEVER submitted to an external supplier; no money movement.
    """

    __tablename__ = "purchase_order_drafts"

    id = Column(Integer, primary_key=True)
    po_number = Column(String(40), unique=True, nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="CASCADE"), nullable=False, index=True)
    supplier_id = Column(Integer, ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True)
    action_record_id = Column(Integer, ForeignKey("action_records.id", ondelete="SET NULL"), nullable=True, index=True)
    workflow_instance_id = Column(Integer, ForeignKey("workflow_instances.id", ondelete="SET NULL"), nullable=True)
    status = Column(String(40), nullable=False, default="draft_approved_internal")
    # draft_approved_internal | cancelled
    currency = Column(String(10), nullable=False, default="INR")
    total_cost = Column(Numeric(14, 2), nullable=False, default=0)
    items_json = Column(JSON, nullable=False)
    notes = Column(Text, nullable=True)
    external_submission_status = Column(String(40), nullable=False, default="not_connected")
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_by_request_id = Column(Integer, ForeignKey("approval_requests.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
