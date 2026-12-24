"""
Phase 4.2 Reusable Workflow Engine Models
-------------------------------------------
Persistent, versioned workflow definitions, steps, instances, and step
execution records. Designed to integrate with existing recommendations,
agents, DecisionAuditLog, and future Phase 4.3 human approval requests.
"""
from sqlalchemy import (
    Column, Integer, String, Boolean, ForeignKey, DateTime, Text, JSON,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.database import Base


class WorkflowDefinition(Base):
    __tablename__ = "workflow_definitions"
    __table_args__ = (
        UniqueConstraint("key", "version", name="uq_wf_def_key_version"),
    )

    id = Column(Integer, primary_key=True)
    key = Column(String(80), nullable=False, index=True)
    name = Column(String(160), nullable=False)
    description = Column(Text, nullable=True)
    version = Column(Integer, nullable=False, default=1)
    category = Column(String(60), nullable=False, default="operations", index=True)
    configuration_json = Column(JSON, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    steps = relationship(
        "WorkflowStep",
        back_populates="definition",
        order_by="WorkflowStep.sequence",
        cascade="all, delete-orphan",
    )


class WorkflowStep(Base):
    __tablename__ = "workflow_steps"
    __table_args__ = (
        UniqueConstraint("workflow_definition_id", "step_key", name="uq_wf_step_def_key"),
    )

    id = Column(Integer, primary_key=True)
    workflow_definition_id = Column(
        Integer, ForeignKey("workflow_definitions.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    step_key = Column(String(80), nullable=False)
    name = Column(String(160), nullable=False)
    step_type = Column(String(50), nullable=False)
    # agent_execution | recommendation_update | internal_notification | condition | data_validation | approval_required
    configuration_json = Column(JSON, nullable=True)
    sequence = Column(Integer, nullable=False, default=1)
    timeout_seconds = Column(Integer, nullable=False, default=30)
    retry_limit = Column(Integer, nullable=False, default=1)
    next_step_key = Column(String(80), nullable=True)

    definition = relationship("WorkflowDefinition", back_populates="steps")


class WorkflowInstance(Base):
    __tablename__ = "workflow_instances"

    id = Column(Integer, primary_key=True)
    workflow_definition_id = Column(
        Integer, ForeignKey("workflow_definitions.id", ondelete="RESTRICT"), nullable=False, index=True,
    )
    recommendation_id = Column(
        Integer, ForeignKey("recommendations.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    correlation_id = Column(String(64), nullable=False, index=True)
    idempotency_key = Column(String(160), unique=True, nullable=True, index=True)
    initiated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    status = Column(String(20), nullable=False, default="draft", index=True)
    # draft | pending | running | paused | completed | failed | cancelled | expired
    current_step = Column(String(80), nullable=True)
    input_data_json = Column(JSON, nullable=True)
    result_data_json = Column(JSON, nullable=True)
    error_details = Column(Text, nullable=True)
    version = Column(Integer, nullable=False, default=1)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    paused_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    definition = relationship("WorkflowDefinition")
    step_executions = relationship(
        "WorkflowStepExecution",
        back_populates="instance",
        order_by="WorkflowStepExecution.id",
        cascade="all, delete-orphan",
    )


class WorkflowStepExecution(Base):
    __tablename__ = "workflow_step_executions"

    id = Column(Integer, primary_key=True)
    workflow_instance_id = Column(
        Integer, ForeignKey("workflow_instances.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    workflow_step_id = Column(
        Integer, ForeignKey("workflow_steps.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    step_key = Column(String(80), nullable=False)
    status = Column(String(20), nullable=False, default="pending")
    # pending | running | completed | failed | skipped | retrying | cancelled
    attempt_number = Column(Integer, nullable=False, default=1)
    input_data_json = Column(JSON, nullable=True)
    output_data_json = Column(JSON, nullable=True)
    error_details = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    instance = relationship("WorkflowInstance", back_populates="step_executions")
    step = relationship("WorkflowStep")
