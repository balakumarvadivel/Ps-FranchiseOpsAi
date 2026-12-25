-- Phase 4.1 Safe Additive Migration: Recommendation Traceability & Append-Only Audit Log
-- Preserves all existing data. No tables or columns dropped.
--
-- Rollback (if ever required):
--   DROP TABLE IF EXISTS recommendation_sources;
--   DROP TABLE IF EXISTS decision_audit_log;
--   ALTER TABLE recommendations
--     DROP COLUMN IF EXISTS source_agent,
--     DROP COLUMN IF EXISTS source_execution_id,
--     DROP COLUMN IF EXISTS correlation_id,
--     DROP COLUMN IF EXISTS analysis_method,
--     DROP COLUMN IF EXISTS severity,
--     DROP COLUMN IF EXISTS confidence,
--     DROP COLUMN IF EXISTS expected_impact,
--     DROP COLUMN IF EXISTS estimated_cost,
--     DROP COLUMN IF EXISTS risk_class,
--     DROP COLUMN IF EXISTS recommended_action_type,
--     DROP COLUMN IF EXISTS evidence_json,
--     DROP COLUMN IF EXISTS review_at,
--     DROP COLUMN IF EXISTS expires_at,
--     DROP COLUMN IF EXISTS superseded_by_id;

BEGIN;

ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS source_agent VARCHAR(60);
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS source_execution_id INTEGER REFERENCES agent_executions(id) ON DELETE SET NULL;
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS correlation_id VARCHAR(64);
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS analysis_method VARCHAR(60);
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS severity VARCHAR(20);
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS confidence NUMERIC(5,2);
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS expected_impact TEXT;
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS estimated_cost NUMERIC(14,2);
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS risk_class VARCHAR(30) NOT NULL DEFAULT 'approval_required';
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS recommended_action_type VARCHAR(60);
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS evidence_json JSONB;
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS review_at TIMESTAMPTZ;
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ;
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS superseded_by_id INTEGER REFERENCES recommendations(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_recommendations_source_agent ON recommendations(source_agent);
CREATE INDEX IF NOT EXISTS idx_recommendations_correlation ON recommendations(correlation_id);
CREATE INDEX IF NOT EXISTS idx_recommendations_severity ON recommendations(severity);

CREATE TABLE IF NOT EXISTS recommendation_sources (
    id                SERIAL PRIMARY KEY,
    recommendation_id INTEGER NOT NULL REFERENCES recommendations(id) ON DELETE CASCADE,
    agent_key         VARCHAR(60) NOT NULL,
    execution_id      INTEGER REFERENCES agent_executions(id) ON DELETE SET NULL,
    message_id        INTEGER REFERENCES agent_messages(id) ON DELETE SET NULL,
    evidence_json     JSONB,
    created_at        TIMESTAMPTZ DEFAULT now(),
    CONSTRAINT uq_rec_source_agent_exec UNIQUE (recommendation_id, agent_key, execution_id)
);
CREATE INDEX IF NOT EXISTS idx_rec_sources_rec ON recommendation_sources(recommendation_id);
CREATE INDEX IF NOT EXISTS idx_rec_sources_agent ON recommendation_sources(agent_key);

CREATE TABLE IF NOT EXISTS decision_audit_log (
    id            SERIAL PRIMARY KEY,
    correlation_id VARCHAR(64),
    outlet_id     INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    actor_type    VARCHAR(20) NOT NULL DEFAULT 'system',
    actor_label   VARCHAR(150) NOT NULL,
    entity_type   VARCHAR(50) NOT NULL,
    entity_id     INTEGER NOT NULL,
    event_name    VARCHAR(80) NOT NULL,
    from_state    VARCHAR(40),
    to_state      VARCHAR(40),
    reason        TEXT,
    metadata_json JSONB,
    created_at    TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_audit_log_corr ON decision_audit_log(correlation_id);
CREATE INDEX IF NOT EXISTS idx_audit_log_outlet ON decision_audit_log(outlet_id);
CREATE INDEX IF NOT EXISTS idx_audit_log_entity ON decision_audit_log(entity_type, entity_id);
CREATE INDEX IF NOT EXISTS idx_audit_log_created ON decision_audit_log(created_at DESC);

COMMIT;
