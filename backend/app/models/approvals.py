"""
Phase 4.3 Human Approval Engine Models
----------------------------------------
Reusable, policy-driven, multi-level approval workflow entities:
- `ApprovalPolicy`: configurable rules by request_type, outlet, amount range, risk.
- `ApprovalRequest`: persistent approval request linked to recommendations/workflows,
  carrying an immutable `policy_snapshot_json` captured at submission.
- `ApprovalDecision`: append-only record of every level decision.
- `ApprovalAssignment`: active approver role/user assignment and reassignment history.
"""
from sqlalchemy import (
    Column, Integer, String, Boolean, ForeignKey, DateTime, Text, Numeric, JSON,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.database import Base


class ApprovalPolicy(Base):
    __tablename__ = "approval_policies"

    id = Column(Integer, primary_key=True)
    name = Column(String(160), nullable=False)
    description = Column(Text, nullable=True)
    request_type = Column(String(60), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    minimum_amount = Column(Numeric(14, 2), nullable=True)
    maximum_amount = Column(Numeric(14, 2), nullable=True)
    risk_class = Column(String(30), nullable=False, default="approval_required")
    required_approval_levels = Column(Integer, nullable=False, default=1)
    approver_roles_json = Column(JSON, nullable=False)  # ordered list: e.g. ["regional_manager", "admin"]
    sla_hours = Column(Integer, nullable=False, default=48)
    escalation_after_hours = Column(Integer, nullable=False, default=168)
    is_active = Column(Boolean, nullable=False, default=True)
    version = Column(Integer, nullable=False, default=1)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ApprovalRequest(Base):
    __tablename__ = "approval_requests"

    id = Column(Integer, primary_key=True)
    request_number = Column(String(40), unique=True, nullable=False, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    request_type = Column(String(60), nullable=False, index=True)
    recommendation_id = Column(
        Integer, ForeignKey("recommendations.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    workflow_instance_id = Column(
        Integer, ForeignKey("workflow_instances.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    workflow_step_execution_id = Column(
        Integer, ForeignKey("workflow_step_executions.id", ondelete="SET NULL"), nullable=True,
    )
    requested_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    correlation_id = Column(String(64), nullable=True, index=True)
    risk_class = Column(String(30), nullable=False, default="approval_required")
    severity = Column(String(20), nullable=False, default="medium")
    estimated_cost = Column(Numeric(14, 2), nullable=True)
    currency = Column(String(10), nullable=False, default="INR")
    approval_policy_id = Column(
        Integer, ForeignKey("approval_policies.id", ondelete="SET NULL"), nullable=True,
    )
    policy_snapshot_json = Column(JSON, nullable=True)
    payload_snapshot_json = Column(JSON, nullable=True)
    status = Column(String(30), nullable=False, default="draft", index=True)
    # draft | pending | partially_approved | approved | rejected | escalated | expired | cancelled
    current_approval_level = Column(Integer, nullable=False, default=1)
    required_approval_levels = Column(Integer, nullable=False, default=1)
    idempotency_key = Column(String(160), unique=True, nullable=True, index=True)
    version = Column(Integer, nullable=False, default=1)
    due_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    submitted_at = Column(DateTime(timezone=True), nullable=True)
    escalated_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    decisions = relationship(
        "ApprovalDecision",
        back_populates="request",
        order_by="ApprovalDecision.id",
        cascade="all, delete-orphan",
    )
    assignments = relationship(
        "ApprovalAssignment",
        back_populates="request",
        order_by="ApprovalAssignment.id",
        cascade="all, delete-orphan",
    )


class ApprovalDecision(Base):
    """Append-only record of approval decisions (never mutated/deleted via API)."""

    __tablename__ = "approval_decisions"
    __table_args__ = (
        UniqueConstraint(
            "approval_request_id", "approval_level", "decided_by", "decision",
            name="uq_approval_decision_replay",
        ),
    )

    id = Column(Integer, primary_key=True)
    approval_request_id = Column(
        Integer, ForeignKey("approval_requests.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    approval_level = Column(Integer, nullable=False)
    decision = Column(String(30), nullable=False)  # approved | rejected | escalated | cancelled | expired
    decided_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    comments = Column(Text, nullable=True)
    previous_status = Column(String(30), nullable=False)
    new_status = Column(String(30), nullable=False)
    decided_at = Column(DateTime(timezone=True), server_default=func.now())

    request = relationship("ApprovalRequest", back_populates="decisions")


class ApprovalAssignment(Base):
    __tablename__ = "approval_assignments"

    id = Column(Integer, primary_key=True)
    approval_request_id = Column(
        Integer, ForeignKey("approval_requests.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    approval_level = Column(Integer, nullable=False)
    assigned_role = Column(String(50), nullable=False)
    assigned_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    status = Column(String(20), nullable=False, default="active")  # active | reassigned | completed | cancelled
    assigned_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    assigned_at = Column(DateTime(timezone=True), server_default=func.now())
    completed_at = Column(DateTime(timezone=True), nullable=True)

    request = relationship("ApprovalRequest", back_populates="assignments")
