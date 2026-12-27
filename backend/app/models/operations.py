"""
Phase 4.9 Operational Observability, Reliability & Incident Models
-------------------------------------------------------------------
Additive SQLAlchemy 2.0 models (compatible with PostgreSQL 18 and SQLite):
- OperationalTelemetryEvent  (4.9.1)
- OperationalIncident        (4.9.4)
- CircuitBreakerState        (4.9.3)
- RecoveryAttempt            (4.9.3)
"""
from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
)
from sqlalchemy.sql import func

from app.database import Base


class OperationalTelemetryEvent(Base):
    __tablename__ = "operational_telemetry_events"
    __table_args__ = (
        Index("idx_op_tel_corr_time", "correlation_id", "occurred_at"),
        Index("idx_op_tel_agent_time", "agent_key", "occurred_at"),
    )

    id = Column(Integer, primary_key=True)
    event_uid = Column(String(64), unique=True, nullable=False, index=True)
    correlation_id = Column(String(64), nullable=False, index=True)
    parent_event_uid = Column(String(64), nullable=True, index=True)
    source_component = Column(String(80), nullable=False, index=True)
    event_type = Column(String(80), nullable=False, index=True)
    category = Column(String(40), nullable=False, default="execution", index=True)
    # execution | request | investigation | workflow | action | recovery | provider | system
    severity = Column(String(20), nullable=False, default="info", index=True)
    # info | warning | error | critical
    status = Column(String(30), nullable=False, default="recorded", index=True)
    # started | succeeded | failed | timed_out | cancelled | retried | degraded | recorded
    agent_key = Column(String(60), nullable=True, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    entity_type = Column(String(50), nullable=True)
    entity_id = Column(Integer, nullable=True)
    attempt = Column(Integer, nullable=False, default=1)
    retry_count = Column(Integer, nullable=False, default=0)
    duration_ms = Column(Numeric(12, 2), nullable=True)  # NULL = unavailable (distinct from 0)
    failure_category = Column(String(60), nullable=True, index=True)
    # transient | timeout | rate_limit | validation | authorization | conflict | dependency | non_idempotent | unknown
    error_summary = Column(Text, nullable=True)
    provider_name = Column(String(60), nullable=True)
    model_name = Column(String(80), nullable=True)
    prompt_tokens = Column(Integer, nullable=True)       # NULL = disabled/unavailable (distinct from 0)
    completion_tokens = Column(Integer, nullable=True)   # NULL = disabled/unavailable (distinct from 0)
    estimated_cost_usd = Column(Numeric(10, 6), nullable=True)  # NULL = unavailable
    metadata_json = Column(JSON, nullable=False, default=dict)
    occurred_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class OperationalIncident(Base):
    __tablename__ = "operational_incidents"
    __table_args__ = (
        Index("idx_op_inc_status_sev", "status", "severity"),
    )

    id = Column(Integer, primary_key=True)
    incident_key = Column(String(64), unique=True, nullable=False, index=True)
    dedup_key = Column(String(180), unique=True, nullable=False, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    category = Column(String(60), nullable=False, index=True)
    # repeated_agent_failure | stalled_investigation | provider_outage |
    # websocket_degradation | database_connectivity | repeated_workflow_failure |
    # recovery_failure | circuit_breaker_open
    severity = Column(String(20), nullable=False, default="high", index=True)
    # low | medium | high | critical
    status = Column(String(30), nullable=False, default="open", index=True)
    # open | acknowledged | investigating | resolved | suppressed
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    agent_key = Column(String(60), nullable=True, index=True)
    related_entity_type = Column(String(50), nullable=True)
    related_entity_id = Column(Integer, nullable=True)
    correlation_id = Column(String(64), nullable=True, index=True)
    occurrence_count = Column(Integer, nullable=False, default=1)
    first_seen_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_seen_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    acknowledged_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    acknowledged_at = Column(DateTime(timezone=True), nullable=True)
    resolved_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    resolution_notes = Column(Text, nullable=True)
    evidence_json = Column(JSON, nullable=False, default=dict)
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class CircuitBreakerState(Base):
    __tablename__ = "circuit_breaker_states"

    id = Column(Integer, primary_key=True)
    breaker_key = Column(String(80), unique=True, nullable=False, index=True)
    dependency_name = Column(String(120), nullable=False)
    state = Column(String(20), nullable=False, default="closed", index=True)
    # closed | open | half_open
    failure_count = Column(Integer, nullable=False, default=0)
    success_count = Column(Integer, nullable=False, default=0)
    failure_threshold = Column(Integer, nullable=False, default=3)
    recovery_timeout_seconds = Column(Integer, nullable=False, default=60)
    last_failure_at = Column(DateTime(timezone=True), nullable=True)
    last_success_at = Column(DateTime(timezone=True), nullable=True)
    opened_at = Column(DateTime(timezone=True), nullable=True)
    last_error_category = Column(String(60), nullable=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class RecoveryAttempt(Base):
    __tablename__ = "recovery_attempts"

    id = Column(Integer, primary_key=True)
    attempt_uid = Column(String(64), unique=True, nullable=False, index=True)
    operation_type = Column(String(80), nullable=False, index=True)
    entity_type = Column(String(50), nullable=False)
    entity_id = Column(Integer, nullable=False)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    correlation_id = Column(String(64), nullable=False, index=True)
    idempotency_key = Column(String(160), unique=True, nullable=True, index=True)
    attempt_number = Column(Integer, nullable=False, default=1)
    max_attempts = Column(Integer, nullable=False, default=3)
    backoff_ms = Column(Integer, nullable=False, default=0)
    failure_category = Column(String(60), nullable=True)
    status = Column(String(40), nullable=False, default="scheduled", index=True)
    # scheduled | succeeded | retry_scheduled | dead_lettered | skipped_non_idempotent | aborted
    error_summary = Column(Text, nullable=True)
    metadata_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
