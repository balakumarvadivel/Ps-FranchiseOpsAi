"""
Phase 4.7 External Integration & Connector Foundation Models
--------------------------------------------------------------
- `IntegrationConnector`: persistent connector registry record & lifecycle FSM.
- `ConnectorCredentialReference`: stores ONLY secret references (env var names),
  NEVER plaintext passwords, tokens, or API keys.
- `ConnectorConfigurationVersion`: immutable config history for auditability.
- `ConnectorHealthCheck`: persisted connection-test / health-check results.
- `ConnectorSyncRun`: per-run sync metrics & status history.
- `ConnectorSyncCheckpoint`: incremental sync cursor per (connector, entity_type).
- `ConnectorEvent`: inbound webhook / external event ledger with HMAC status
  and replay/idempotency uniqueness.
- `ConnectorDeliveryAttempt`: append-only event delivery & retry log.
"""
from sqlalchemy import (
    Column, Integer, String, Boolean, ForeignKey, DateTime, Text, Numeric, JSON,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func

from app.database import Base


class IntegrationConnector(Base):
    __tablename__ = "integration_connectors"

    id = Column(Integer, primary_key=True)
    connector_key = Column(String(80), unique=True, nullable=False, index=True)
    name = Column(String(160), nullable=False)
    category = Column(String(40), nullable=False, index=True)
    # rest_api | webhook | email | pos_inventory | hr_workforce
    provider_type = Column(String(60), nullable=False, index=True)
    # generic_rest | generic_webhook | smtp_email | pos_inventory_base | hr_workforce_base
    description = Column(Text, nullable=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    status = Column(String(30), nullable=False, default="draft", index=True)
    # draft | configured | connected | degraded | disconnected | disabled
    health_status = Column(String(20), nullable=False, default="unknown")
    # unknown | healthy | degraded | unhealthy | not_configured
    is_enabled = Column(Boolean, nullable=False, default=True)
    auth_method = Column(String(40), nullable=False, default="none")
    # none | bearer_env | api_key_header_env | basic_env | hmac_sha256_env | smtp_env
    config_json = Column(JSON, nullable=False, default=dict)
    config_version = Column(Integer, nullable=False, default=1)
    capabilities_json = Column(JSON, nullable=False, default=list)
    metadata_json = Column(JSON, nullable=False, default=dict)
    failure_count = Column(Integer, nullable=False, default=0)
    last_connected_at = Column(DateTime(timezone=True), nullable=True)
    last_failed_at = Column(DateTime(timezone=True), nullable=True)
    last_health_check_at = Column(DateTime(timezone=True), nullable=True)
    last_sync_at = Column(DateTime(timezone=True), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    credentials = relationship("ConnectorCredentialReference", back_populates="connector", cascade="all, delete-orphan")
    config_versions = relationship("ConnectorConfigurationVersion", back_populates="connector", order_by="ConnectorConfigurationVersion.version.desc()", cascade="all, delete-orphan")
    health_checks = relationship("ConnectorHealthCheck", back_populates="connector", order_by="ConnectorHealthCheck.id.desc()", cascade="all, delete-orphan")
    sync_runs = relationship("ConnectorSyncRun", back_populates="connector", order_by="ConnectorSyncRun.id.desc()", cascade="all, delete-orphan")
    checkpoints = relationship("ConnectorSyncCheckpoint", back_populates="connector", cascade="all, delete-orphan")
    events = relationship("ConnectorEvent", back_populates="connector", order_by="ConnectorEvent.id.desc()", cascade="all, delete-orphan")


class ConnectorCredentialReference(Base):
    """Stores ONLY indirect secret references (e.g. env var names), never raw secrets."""

    __tablename__ = "connector_credential_references"
    __table_args__ = (
        UniqueConstraint("connector_id", "slot_name", name="uq_connector_cred_slot"),
    )

    id = Column(Integer, primary_key=True)
    connector_id = Column(Integer, ForeignKey("integration_connectors.id", ondelete="CASCADE"), nullable=False, index=True)
    slot_name = Column(String(60), nullable=False)  # api_token | api_key | webhook_secret | username | password
    provider_kind = Column(String(30), nullable=False, default="env")  # env (future: vault/kms)
    reference_key = Column(String(120), nullable=False)  # e.g. POS_OUTLET1_TOKEN
    rotation_version = Column(Integer, nullable=False, default=1)
    rotated_at = Column(DateTime(timezone=True), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    connector = relationship("IntegrationConnector", back_populates="credentials")


class ConnectorConfigurationVersion(Base):
    """Immutable audit snapshot of safe (secret-free) connector configuration."""

    __tablename__ = "connector_configuration_versions"
    __table_args__ = (
        UniqueConstraint("connector_id", "version", name="uq_connector_cfg_ver"),
    )

    id = Column(Integer, primary_key=True)
    connector_id = Column(Integer, ForeignKey("integration_connectors.id", ondelete="CASCADE"), nullable=False, index=True)
    version = Column(Integer, nullable=False)
    config_json = Column(JSON, nullable=False)
    changed_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reason = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    connector = relationship("IntegrationConnector", back_populates="config_versions")


class ConnectorHealthCheck(Base):
    __tablename__ = "connector_health_checks"

    id = Column(Integer, primary_key=True)
    connector_id = Column(Integer, ForeignKey("integration_connectors.id", ondelete="CASCADE"), nullable=False, index=True)
    check_type = Column(String(30), nullable=False, default="connection_test")  # connection_test | health_check
    success = Column(Boolean, nullable=False, default=False)
    status_code = Column(Integer, nullable=True)
    duration_ms = Column(Numeric(12, 2), nullable=False, default=0)
    error_category = Column(String(60), nullable=True)
    diagnostic_summary = Column(Text, nullable=True)
    correlation_id = Column(String(64), nullable=False, index=True)
    checked_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    checked_at = Column(DateTime(timezone=True), server_default=func.now())

    connector = relationship("IntegrationConnector", back_populates="health_checks")


class ConnectorSyncRun(Base):
    __tablename__ = "connector_sync_runs"

    id = Column(Integer, primary_key=True)
    connector_id = Column(Integer, ForeignKey("integration_connectors.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_type = Column(String(50), nullable=False, default="inventory")
    sync_mode = Column(String(20), nullable=False, default="incremental")  # incremental | full
    status = Column(String(30), nullable=False, default="running", index=True)
    # running | completed | partially_completed | failed | skipped_locked | cancelled
    records_discovered = Column(Integer, nullable=False, default=0)
    records_created = Column(Integer, nullable=False, default=0)
    records_updated = Column(Integer, nullable=False, default=0)
    records_skipped = Column(Integer, nullable=False, default=0)
    records_rejected = Column(Integer, nullable=False, default=0)
    error_count = Column(Integer, nullable=False, default=0)
    error_summary = Column(Text, nullable=True)
    conflict_policy = Column(String(30), nullable=False, default="internal_wins_newer")
    # internal_wins_newer | external_wins | skip_existing
    correlation_id = Column(String(64), nullable=False, index=True)
    triggered_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    started_at = Column(DateTime(timezone=True), server_default=func.now())
    completed_at = Column(DateTime(timezone=True), nullable=True)
    duration_ms = Column(Numeric(12, 2), nullable=False, default=0)

    connector = relationship("IntegrationConnector", back_populates="sync_runs")


class ConnectorSyncCheckpoint(Base):
    __tablename__ = "connector_sync_checkpoints"
    __table_args__ = (
        UniqueConstraint("connector_id", "entity_type", name="uq_connector_sync_cp"),
    )

    id = Column(Integer, primary_key=True)
    connector_id = Column(Integer, ForeignKey("integration_connectors.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_type = Column(String(50), nullable=False)
    cursor_value = Column(String(255), nullable=True)
    last_synced_at = Column(DateTime(timezone=True), nullable=True)
    last_sync_run_id = Column(Integer, ForeignKey("connector_sync_runs.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    connector = relationship("IntegrationConnector", back_populates="checkpoints")


class ConnectorEvent(Base):
    __tablename__ = "connector_events"
    __table_args__ = (
        UniqueConstraint("connector_id", "idempotency_key", name="uq_connector_event_idem"),
    )

    id = Column(Integer, primary_key=True)
    connector_id = Column(Integer, ForeignKey("integration_connectors.id", ondelete="CASCADE"), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    external_event_id = Column(String(120), nullable=True, index=True)
    idempotency_key = Column(String(160), nullable=False, index=True)
    event_type = Column(String(80), nullable=False, index=True)
    signature_valid = Column(Boolean, nullable=False, default=False)
    timestamp_valid = Column(Boolean, nullable=False, default=False)
    status = Column(String(30), nullable=False, default="received", index=True)
    # received | processed | duplicate | rejected | failed | retrying
    payload_hash = Column(String(64), nullable=False)
    payload_json = Column(JSON, nullable=False, default=dict)
    dispatched_event_id = Column(String(64), nullable=True)
    error_reason = Column(Text, nullable=True)
    correlation_id = Column(String(64), nullable=False, index=True)
    attempt_count = Column(Integer, nullable=False, default=1)
    received_at = Column(DateTime(timezone=True), server_default=func.now())
    processed_at = Column(DateTime(timezone=True), nullable=True)

    connector = relationship("IntegrationConnector", back_populates="events")
    deliveries = relationship("ConnectorDeliveryAttempt", back_populates="event", order_by="ConnectorDeliveryAttempt.id", cascade="all, delete-orphan")


class ConnectorDeliveryAttempt(Base):
    __tablename__ = "connector_delivery_attempts"

    id = Column(Integer, primary_key=True)
    connector_event_id = Column(Integer, ForeignKey("connector_events.id", ondelete="CASCADE"), nullable=False, index=True)
    attempt_number = Column(Integer, nullable=False, default=1)
    outcome = Column(String(30), nullable=False)  # succeeded | failed | rejected | duplicate
    error_details = Column(Text, nullable=True)
    duration_ms = Column(Numeric(12, 2), nullable=False, default=0)
    attempted_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    event = relationship("ConnectorEvent", back_populates="deliveries")
