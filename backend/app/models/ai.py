from sqlalchemy import Column, Integer, String, ForeignKey, DateTime, Text, Numeric, Date, Boolean, UniqueConstraint, JSON
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.database import Base


class AIInsight(Base):
    __tablename__ = "ai_insights"

    id = Column(Integer, primary_key=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id"), nullable=True)  # NULL = network-wide
    category = Column(String(50), nullable=False)  # sales|inventory|staff|marketing|audit|intelligence
    title = Column(String(255), nullable=False)
    summary = Column(Text, nullable=False)
    confidence = Column(Numeric(5, 2), nullable=True)
    generated_at = Column(DateTime(timezone=True), server_default=func.now())

    outlet = relationship("Outlet")


class Recommendation(Base):
    __tablename__ = "recommendations"

    id = Column(Integer, primary_key=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id"), nullable=True)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    priority = Column(String(20), nullable=False)  # critical|high|medium|low
    category = Column(String(50), nullable=True)  # inventory|marketing|staff|audit|finance
    status = Column(String(20), default="open")  # open|proposed|accepted|in_progress|resolved|dismissed|expired|superseded
    source_agent = Column(String(60), nullable=True, index=True)
    source_execution_id = Column(Integer, ForeignKey("agent_executions.id", ondelete="SET NULL"), nullable=True)
    correlation_id = Column(String(64), nullable=True, index=True)
    analysis_method = Column(String(60), nullable=True)
    severity = Column(String(20), nullable=True, index=True)
    confidence = Column(Numeric(5, 2), nullable=True)  # NULL unless statistically derived
    expected_impact = Column(Text, nullable=True)
    estimated_cost = Column(Numeric(14, 2), nullable=True)
    risk_class = Column(String(30), nullable=False, default="approval_required")
    # low_risk_auto_eligible | approval_required | blocked_no_auto
    recommended_action_type = Column(String(60), nullable=True)
    evidence_json = Column(JSON, nullable=True)
    review_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    superseded_by_id = Column(Integer, ForeignKey("recommendations.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    outlet = relationship("Outlet")
    sources = relationship("RecommendationSource", back_populates="recommendation", cascade="all, delete-orphan")


class Alert(Base):
    __tablename__ = "alerts"

    id = Column(Integer, primary_key=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id"), nullable=True)
    type = Column(String(50), nullable=False)
    message = Column(Text, nullable=False)
    severity = Column(String(20), default="medium")  # critical|high|medium|low
    is_read = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    outlet = relationship("Outlet")


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("user_id", "dedup_key", name="uq_notifications_user_dedup_key"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True)
    severity = Column(String(20), default="medium", nullable=False)  # low|medium|high|critical
    status = Column(String(20), default="unread", nullable=False)  # unread|read|acknowledged|resolved
    dedup_key = Column(String(160), nullable=True, index=True)
    title = Column(String(255), nullable=False)
    message = Column(Text, nullable=True)
    is_read = Column(Boolean, default=False)
    acknowledged_at = Column(DateTime(timezone=True), nullable=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User")


class Report(Base):
    __tablename__ = "reports"

    id = Column(Integer, primary_key=True)
    generated_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    report_type = Column(String(50), nullable=False)  # sales|inventory|staff|marketing|audit|overall
    format = Column(String(10), nullable=False)  # pdf|excel|csv
    file_path = Column(Text, nullable=True)
    date_from = Column(Date, nullable=True)
    date_to = Column(Date, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class SettingsModel(Base):
    __tablename__ = "settings"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    theme = Column(String(10), default="light")  # light|dark
    notifications_enabled = Column(Boolean, default=True)
    email_alerts = Column(Boolean, default=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    user = relationship("User")
