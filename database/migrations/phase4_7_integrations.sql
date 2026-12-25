-- Phase 4.7: External Integration & Connector Foundation (Additive, Idempotent)
-- Rollback (manual, only if needed):
--   DROP TABLE IF EXISTS connector_delivery_attempts;
--   DROP TABLE IF EXISTS connector_events;
--   DROP TABLE IF EXISTS connector_sync_checkpoints;
--   DROP TABLE IF EXISTS connector_sync_runs;
--   DROP TABLE IF EXISTS connector_health_checks;
--   DROP TABLE IF EXISTS connector_configuration_versions;
--   DROP TABLE IF EXISTS connector_credential_references;
--   DROP TABLE IF EXISTS integration_connectors;

BEGIN;

CREATE TABLE IF NOT EXISTS integration_connectors (
    id SERIAL PRIMARY KEY,
    connector_key VARCHAR(80) NOT NULL UNIQUE,
    name VARCHAR(160) NOT NULL,
    category VARCHAR(40) NOT NULL,
    provider_type VARCHAR(60) NOT NULL,
    description TEXT,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'draft',
    health_status VARCHAR(20) NOT NULL DEFAULT 'unknown',
    is_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    auth_method VARCHAR(40) NOT NULL DEFAULT 'none',
    config_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    config_version INTEGER NOT NULL DEFAULT 1,
    capabilities_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    failure_count INTEGER NOT NULL DEFAULT 0,
    last_connected_at TIMESTAMPTZ,
    last_failed_at TIMESTAMPTZ,
    last_health_check_at TIMESTAMPTZ,
    last_sync_at TIMESTAMPTZ,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_int_conn_category ON integration_connectors(category);
CREATE INDEX IF NOT EXISTS idx_int_conn_provider ON integration_connectors(provider_type);
CREATE INDEX IF NOT EXISTS idx_int_conn_outlet ON integration_connectors(outlet_id);
CREATE INDEX IF NOT EXISTS idx_int_conn_status ON integration_connectors(status);

CREATE TABLE IF NOT EXISTS connector_credential_references (
    id SERIAL PRIMARY KEY,
    connector_id INTEGER NOT NULL REFERENCES integration_connectors(id) ON DELETE CASCADE,
    slot_name VARCHAR(60) NOT NULL,
    provider_kind VARCHAR(30) NOT NULL DEFAULT 'env',
    reference_key VARCHAR(120) NOT NULL,
    rotation_version INTEGER NOT NULL DEFAULT 1,
    rotated_at TIMESTAMPTZ,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_connector_cred_slot UNIQUE (connector_id, slot_name)
);
CREATE INDEX IF NOT EXISTS idx_conn_cred_connector ON connector_credential_references(connector_id);

CREATE TABLE IF NOT EXISTS connector_configuration_versions (
    id SERIAL PRIMARY KEY,
    connector_id INTEGER NOT NULL REFERENCES integration_connectors(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    config_json JSONB NOT NULL,
    changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_connector_cfg_ver UNIQUE (connector_id, version)
);
CREATE INDEX IF NOT EXISTS idx_conn_cfg_ver_connector ON connector_configuration_versions(connector_id);

CREATE TABLE IF NOT EXISTS connector_health_checks (
    id SERIAL PRIMARY KEY,
    connector_id INTEGER NOT NULL REFERENCES integration_connectors(id) ON DELETE CASCADE,
    check_type VARCHAR(30) NOT NULL DEFAULT 'connection_test',
    success BOOLEAN NOT NULL DEFAULT FALSE,
    status_code INTEGER,
    duration_ms NUMERIC(12, 2) NOT NULL DEFAULT 0,
    error_category VARCHAR(60),
    diagnostic_summary TEXT,
    correlation_id VARCHAR(64) NOT NULL,
    checked_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    checked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_conn_hc_connector ON connector_health_checks(connector_id);
CREATE INDEX IF NOT EXISTS idx_conn_hc_corr ON connector_health_checks(correlation_id);

CREATE TABLE IF NOT EXISTS connector_sync_runs (
    id SERIAL PRIMARY KEY,
    connector_id INTEGER NOT NULL REFERENCES integration_connectors(id) ON DELETE CASCADE,
    entity_type VARCHAR(50) NOT NULL DEFAULT 'inventory',
    sync_mode VARCHAR(20) NOT NULL DEFAULT 'incremental',
    status VARCHAR(30) NOT NULL DEFAULT 'running',
    records_discovered INTEGER NOT NULL DEFAULT 0,
    records_created INTEGER NOT NULL DEFAULT 0,
    records_updated INTEGER NOT NULL DEFAULT 0,
    records_skipped INTEGER NOT NULL DEFAULT 0,
    records_rejected INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0,
    error_summary TEXT,
    conflict_policy VARCHAR(30) NOT NULL DEFAULT 'internal_wins_newer',
    correlation_id VARCHAR(64) NOT NULL,
    triggered_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ,
    duration_ms NUMERIC(12, 2) NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_conn_sync_connector ON connector_sync_runs(connector_id);
CREATE INDEX IF NOT EXISTS idx_conn_sync_status ON connector_sync_runs(status);
CREATE INDEX IF NOT EXISTS idx_conn_sync_corr ON connector_sync_runs(correlation_id);

CREATE TABLE IF NOT EXISTS connector_sync_checkpoints (
    id SERIAL PRIMARY KEY,
    connector_id INTEGER NOT NULL REFERENCES integration_connectors(id) ON DELETE CASCADE,
    entity_type VARCHAR(50) NOT NULL,
    cursor_value VARCHAR(255),
    last_synced_at TIMESTAMPTZ,
    last_sync_run_id INTEGER REFERENCES connector_sync_runs(id) ON DELETE SET NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_connector_sync_cp UNIQUE (connector_id, entity_type)
);
CREATE INDEX IF NOT EXISTS idx_conn_cp_connector ON connector_sync_checkpoints(connector_id);

CREATE TABLE IF NOT EXISTS connector_events (
    id SERIAL PRIMARY KEY,
    connector_id INTEGER NOT NULL REFERENCES integration_connectors(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    external_event_id VARCHAR(120),
    idempotency_key VARCHAR(160) NOT NULL,
    event_type VARCHAR(80) NOT NULL,
    signature_valid BOOLEAN NOT NULL DEFAULT FALSE,
    timestamp_valid BOOLEAN NOT NULL DEFAULT FALSE,
    status VARCHAR(30) NOT NULL DEFAULT 'received',
    payload_hash VARCHAR(64) NOT NULL,
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    dispatched_event_id VARCHAR(64),
    error_reason TEXT,
    correlation_id VARCHAR(64) NOT NULL,
    attempt_count INTEGER NOT NULL DEFAULT 1,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    processed_at TIMESTAMPTZ,
    CONSTRAINT uq_connector_event_idem UNIQUE (connector_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_conn_evt_connector ON connector_events(connector_id);
CREATE INDEX IF NOT EXISTS idx_conn_evt_outlet ON connector_events(outlet_id);
CREATE INDEX IF NOT EXISTS idx_conn_evt_ext_id ON connector_events(external_event_id);
CREATE INDEX IF NOT EXISTS idx_conn_evt_type ON connector_events(event_type);
CREATE INDEX IF NOT EXISTS idx_conn_evt_status ON connector_events(status);
CREATE INDEX IF NOT EXISTS idx_conn_evt_corr ON connector_events(correlation_id);

CREATE TABLE IF NOT EXISTS connector_delivery_attempts (
    id SERIAL PRIMARY KEY,
    connector_event_id INTEGER NOT NULL REFERENCES connector_events(id) ON DELETE CASCADE,
    attempt_number INTEGER NOT NULL DEFAULT 1,
    outcome VARCHAR(30) NOT NULL,
    error_details TEXT,
    duration_ms NUMERIC(12, 2) NOT NULL DEFAULT 0,
    attempted_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_conn_deliv_evt ON connector_delivery_attempts(connector_event_id);

COMMIT;
