-- Phase 4.9: Production Observability, Reliability & Operational Intelligence
-- Additive, Idempotent Migration (67 -> 71 tables)
-- Rollback (manual, only if needed):
--   DROP TABLE IF EXISTS recovery_attempts;
--   DROP TABLE IF EXISTS circuit_breaker_states;
--   DROP TABLE IF EXISTS operational_incidents;
--   DROP TABLE IF EXISTS operational_telemetry_events;

BEGIN;

CREATE TABLE IF NOT EXISTS operational_telemetry_events (
    id SERIAL PRIMARY KEY,
    event_uid VARCHAR(64) NOT NULL UNIQUE,
    correlation_id VARCHAR(64) NOT NULL,
    parent_event_uid VARCHAR(64),
    source_component VARCHAR(80) NOT NULL,
    event_type VARCHAR(80) NOT NULL,
    category VARCHAR(40) NOT NULL DEFAULT 'execution',
    severity VARCHAR(20) NOT NULL DEFAULT 'info',
    status VARCHAR(30) NOT NULL DEFAULT 'recorded',
    agent_key VARCHAR(60),
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    entity_type VARCHAR(50),
    entity_id INTEGER,
    attempt INTEGER NOT NULL DEFAULT 1,
    retry_count INTEGER NOT NULL DEFAULT 0,
    duration_ms NUMERIC(12, 2),
    failure_category VARCHAR(60),
    error_summary TEXT,
    provider_name VARCHAR(60),
    model_name VARCHAR(80),
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    estimated_cost_usd NUMERIC(10, 6),
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_op_tel_corr ON operational_telemetry_events(correlation_id);
CREATE INDEX IF NOT EXISTS idx_op_tel_parent ON operational_telemetry_events(parent_event_uid);
CREATE INDEX IF NOT EXISTS idx_op_tel_source ON operational_telemetry_events(source_component);
CREATE INDEX IF NOT EXISTS idx_op_tel_type ON operational_telemetry_events(event_type);
CREATE INDEX IF NOT EXISTS idx_op_tel_cat ON operational_telemetry_events(category);
CREATE INDEX IF NOT EXISTS idx_op_tel_sev ON operational_telemetry_events(severity);
CREATE INDEX IF NOT EXISTS idx_op_tel_status ON operational_telemetry_events(status);
CREATE INDEX IF NOT EXISTS idx_op_tel_agent ON operational_telemetry_events(agent_key);
CREATE INDEX IF NOT EXISTS idx_op_tel_outlet ON operational_telemetry_events(outlet_id);
CREATE INDEX IF NOT EXISTS idx_op_tel_fail_cat ON operational_telemetry_events(failure_category);
CREATE INDEX IF NOT EXISTS idx_op_tel_occurred ON operational_telemetry_events(occurred_at);
CREATE INDEX IF NOT EXISTS idx_op_tel_corr_time ON operational_telemetry_events(correlation_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_op_tel_agent_time ON operational_telemetry_events(agent_key, occurred_at);

CREATE TABLE IF NOT EXISTS operational_incidents (
    id SERIAL PRIMARY KEY,
    incident_key VARCHAR(64) NOT NULL UNIQUE,
    dedup_key VARCHAR(180) NOT NULL UNIQUE,
    title VARCHAR(255) NOT NULL,
    description TEXT NOT NULL,
    category VARCHAR(60) NOT NULL,
    severity VARCHAR(20) NOT NULL DEFAULT 'high',
    status VARCHAR(30) NOT NULL DEFAULT 'open',
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    agent_key VARCHAR(60),
    related_entity_type VARCHAR(50),
    related_entity_id INTEGER,
    correlation_id VARCHAR(64),
    occurrence_count INTEGER NOT NULL DEFAULT 1,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    acknowledged_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    acknowledged_at TIMESTAMPTZ,
    resolved_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    resolved_at TIMESTAMPTZ,
    resolution_notes TEXT,
    evidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_op_inc_cat ON operational_incidents(category);
CREATE INDEX IF NOT EXISTS idx_op_inc_sev ON operational_incidents(severity);
CREATE INDEX IF NOT EXISTS idx_op_inc_status ON operational_incidents(status);
CREATE INDEX IF NOT EXISTS idx_op_inc_outlet ON operational_incidents(outlet_id);
CREATE INDEX IF NOT EXISTS idx_op_inc_agent ON operational_incidents(agent_key);
CREATE INDEX IF NOT EXISTS idx_op_inc_corr ON operational_incidents(correlation_id);
CREATE INDEX IF NOT EXISTS idx_op_inc_created ON operational_incidents(created_at);
CREATE INDEX IF NOT EXISTS idx_op_inc_status_sev ON operational_incidents(status, severity);

CREATE TABLE IF NOT EXISTS circuit_breaker_states (
    id SERIAL PRIMARY KEY,
    breaker_key VARCHAR(80) NOT NULL UNIQUE,
    dependency_name VARCHAR(120) NOT NULL,
    state VARCHAR(20) NOT NULL DEFAULT 'closed',
    failure_count INTEGER NOT NULL DEFAULT 0,
    success_count INTEGER NOT NULL DEFAULT 0,
    failure_threshold INTEGER NOT NULL DEFAULT 3,
    recovery_timeout_seconds INTEGER NOT NULL DEFAULT 60,
    last_failure_at TIMESTAMPTZ,
    last_success_at TIMESTAMPTZ,
    opened_at TIMESTAMPTZ,
    last_error_category VARCHAR(60),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_cb_state ON circuit_breaker_states(state);

CREATE TABLE IF NOT EXISTS recovery_attempts (
    id SERIAL PRIMARY KEY,
    attempt_uid VARCHAR(64) NOT NULL UNIQUE,
    operation_type VARCHAR(80) NOT NULL,
    entity_type VARCHAR(50) NOT NULL,
    entity_id INTEGER NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    correlation_id VARCHAR(64) NOT NULL,
    idempotency_key VARCHAR(160) UNIQUE,
    attempt_number INTEGER NOT NULL DEFAULT 1,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    backoff_ms INTEGER NOT NULL DEFAULT 0,
    failure_category VARCHAR(60),
    status VARCHAR(40) NOT NULL DEFAULT 'scheduled',
    error_summary TEXT,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_rec_att_op ON recovery_attempts(operation_type);
CREATE INDEX IF NOT EXISTS idx_rec_att_outlet ON recovery_attempts(outlet_id);
CREATE INDEX IF NOT EXISTS idx_rec_att_corr ON recovery_attempts(correlation_id);
CREATE INDEX IF NOT EXISTS idx_rec_att_status ON recovery_attempts(status);
CREATE INDEX IF NOT EXISTS idx_rec_att_created ON recovery_attempts(created_at);

COMMIT;
