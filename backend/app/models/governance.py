"""
Phase 4 Governance, Traceability & Audit Trail Models
-------------------------------------------------------
- `RecommendationSource`: attributes one recommendation to 1+ agent runs/messages.
- `DecisionAuditLog`: append-only ledger recording every significant decision
  and state transition across recommendations, workflows, approvals, and actions.
"""
from sqlalchemy import (
    Column, Integer, String, ForeignKey, DateTime, Text, JSON, UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.database import Base


class RecommendationSource(Base):
    __tablename__ = "recommendation_sources"
    __table_args__ = (
        UniqueConstraint("recommendation_id", "agent_key", "execution_id", name="uq_rec_source_agent_exec"),
    )

    id = Column(Integer, primary_key=True)
    recommendation_id = Column(Integer, ForeignKey("recommendations.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_key = Column(String(60), nullable=False, index=True)
    execution_id = Column(Integer, ForeignKey("agent_executions.id", ondelete="SET NULL"), nullable=True)
    message_id = Column(Integer, ForeignKey("agent_messages.id", ondelete="SET NULL"), nullable=True)
    evidence_json = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    recommendation = relationship("Recommendation", back_populates="sources")


class DecisionAuditLog(Base):
    """Append-only application audit ledger (no UPDATE/DELETE APIs permitted)."""

    __tablename__ = "decision_audit_log"

    id = Column(Integer, primary_key=True)
    correlation_id = Column(String(64), nullable=True, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    actor_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    actor_type = Column(String(20), nullable=False, default="system")  # user | agent | system
    actor_label = Column(String(150), nullable=False)
    entity_type = Column(String(50), nullable=False, index=True)  # recommendation | workflow | approval | action
    entity_id = Column(Integer, nullable=False, index=True)
    event_name = Column(String(80), nullable=False, index=True)
    from_state = Column(String(40), nullable=True)
    to_state = Column(String(40), nullable=True)
    reason = Column(Text, nullable=True)
    metadata_json = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
