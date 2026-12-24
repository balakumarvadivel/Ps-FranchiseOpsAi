from sqlalchemy import (
    Column, Integer, String, Boolean, ForeignKey, DateTime, Text, Numeric, Date, JSON,
)
from sqlalchemy.sql import func

from app.database import Base


class AgentRecord(Base):
    __tablename__ = "agent_registry"

    id = Column(Integer, primary_key=True)
    key = Column(String(60), unique=True, nullable=False, index=True)
    name = Column(String(120), nullable=False)
    responsibility = Column(Text, nullable=False)
    analysis_method = Column(String(60), nullable=False)  # statistical_analysis | deterministic_rules | composite_scoring
    capabilities_json = Column(JSON, nullable=True)
    schedule_minutes = Column(Integer, default=15)
    timeout_seconds = Column(Integer, default=30, nullable=False)
    max_retries = Column(Integer, default=2, nullable=False)
    config_json = Column(JSON, nullable=True)
    is_enabled = Column(Boolean, default=True, nullable=False)
    status = Column(String(30), default="idle", nullable=False)  # idle | running | failed | disabled
    current_task = Column(String(255), nullable=True)
    last_run_at = Column(DateTime(timezone=True), nullable=True)
    next_run_at = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(Text, nullable=True)
    total_runs = Column(Integer, default=0, nullable=False)
    successful_runs = Column(Integer, default=0, nullable=False)
    failed_runs = Column(Integer, default=0, nullable=False)
    alerts_generated = Column(Integer, default=0, nullable=False)
    recommendations_generated = Column(Integer, default=0, nullable=False)
    total_duration_ms = Column(Numeric(14, 2), default=0, nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    @property
    def avg_duration_ms(self) -> float:
        runs = int(self.total_runs or 0)
        return round(float(self.total_duration_ms or 0) / runs, 1) if runs else 0.0

    @property
    def health(self) -> str:
        if not self.is_enabled:
            return "disabled"
        runs = int(self.total_runs or 0)
        if runs == 0:
            return "not_run"
        if self.status == "failed":
            return "unhealthy"
        fail_rate = int(self.failed_runs or 0) / runs
        if fail_rate > 0.25:
            return "degraded"
        return "healthy"


class AgentEvent(Base):
    __tablename__ = "agent_events"

    id = Column(Integer, primary_key=True)
    event_id = Column(String(64), unique=True, nullable=False, index=True)
    dedup_key = Column(String(160), nullable=True, index=True)
    event_type = Column(String(80), nullable=False, index=True)
    source = Column(String(80), nullable=False)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    correlation_id = Column(String(64), nullable=False, index=True)
    depth = Column(Integer, default=0, nullable=False)
    severity = Column(String(20), default="low", nullable=False)
    payload_json = Column(JSON, nullable=True)
    status = Column(String(20), default="pending", nullable=False)  # pending | processed | deduplicated | failed
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AgentExecution(Base):
    __tablename__ = "agent_executions"

    id = Column(Integer, primary_key=True)
    agent_key = Column(String(60), ForeignKey("agent_registry.key", ondelete="CASCADE"), nullable=False, index=True)
    trigger_type = Column(String(30), nullable=False)  # scheduled | event | manual | retry
    correlation_id = Column(String(64), nullable=False, index=True)
    event_id = Column(Integer, ForeignKey("agent_events.id", ondelete="SET NULL"), nullable=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    status = Column(String(20), nullable=False, default="running")  # running | succeeded | failed
    attempt = Column(Integer, default=1, nullable=False)
    started_at = Column(DateTime(timezone=True), server_default=func.now())
    finished_at = Column(DateTime(timezone=True), nullable=True)
    duration_ms = Column(Numeric(12, 2), default=0, nullable=False)
    summary = Column(Text, nullable=True)
    analysis_method = Column(String(60), nullable=True)
    alerts_created = Column(Integer, default=0, nullable=False)
    recommendations_created = Column(Integer, default=0, nullable=False)
    messages_sent = Column(Integer, default=0, nullable=False)
    error_message = Column(Text, nullable=True)
    logs_json = Column(JSON, nullable=True)


class AgentMessage(Base):
    __tablename__ = "agent_messages"

    id = Column(Integer, primary_key=True)
    event_id = Column(String(64), nullable=False, index=True)
    correlation_id = Column(String(64), nullable=False, index=True)
    source_agent = Column(String(60), nullable=False, index=True)
    target_agent = Column(String(60), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    event_type = Column(String(80), nullable=False)
    severity = Column(String(20), default="medium", nullable=False)
    analysis_method = Column(String(60), nullable=False)
    evidence_json = Column(JSON, nullable=True)
    recommended_next_step = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AgentCorrelation(Base):
    __tablename__ = "agent_correlations"

    id = Column(Integer, primary_key=True)
    correlation_id = Column(String(64), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    title = Column(String(255), nullable=False)
    severity = Column(String(20), default="high", nullable=False)
    signals_json = Column(JSON, nullable=True)
    explanation = Column(Text, nullable=False)
    recommended_action = Column(Text, nullable=False)
    analysis_method = Column(String(60), default="deterministic_rules", nullable=False)
    status = Column(String(20), default="open", nullable=False)  # open | resolved | dismissed
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    resolved_at = Column(DateTime(timezone=True), nullable=True)


class ActionWorkflow(Base):
    __tablename__ = "action_workflows"

    id = Column(Integer, primary_key=True)
    correlation_id = Column(String(64), nullable=False, index=True)
    source_agent = Column(String(60), nullable=False)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    action_type = Column(String(60), nullable=False)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    evidence_json = Column(JSON, nullable=True)
    priority = Column(String(20), default="medium", nullable=False)  # critical | high | medium | low
    requires_approval = Column(Boolean, default=True, nullable=False)
    status = Column(String(30), default="pending_approval", nullable=False)
    # pending_approval | approved | rejected | in_progress | resolved | escalated
    assigned_role = Column(String(50), default="regional_manager", nullable=False)
    due_date = Column(Date, nullable=True)
    decided_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    decision_notes = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class IntegrationSource(Base):
    __tablename__ = "integration_sources"

    id = Column(Integer, primary_key=True)
    key = Column(String(60), unique=True, nullable=False, index=True)
    name = Column(String(120), nullable=False)
    category = Column(String(50), nullable=False)
    status = Column(String(30), default="not_connected", nullable=False)  # not_connected | connected | error
    last_sync_at = Column(DateTime(timezone=True), nullable=True)
    config_hint = Column(Text, nullable=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
