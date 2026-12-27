-- Module 7, Phase 7.5: Risk-Aware Autonomous Execution
-- Additive, Idempotent Migration (112 -> 116 tables on Phase 7.4 baseline)
-- Reuses existing `autonomy_policies` and `autonomy_emergency_switches` (Phase 4.8.6)
-- Adds 4 tables:
--   risk_assessments, execution_decisions, autonomy_policy_versions,
--   execution_risk_audit_events
--
-- Rollback (manual, drops Phase 7.5 tables cleanly in FK order):
--   DROP TABLE IF EXISTS execution_risk_audit_events;
--   DROP TABLE IF EXISTS autonomy_policy_versions;
--   DROP TABLE IF EXISTS execution_decisions;
--   DROP TABLE IF EXISTS risk_assessments;

BEGIN;

CREATE TABLE IF NOT EXISTS risk_assessments (
    id SERIAL PRIMARY KEY,
    assessment_uid VARCHAR(64) NOT NULL UNIQUE,
    action_record_id INTEGER REFERENCES action_records(id) ON DELETE SET NULL,
    action_type VARCHAR(60) NOT NULL,
    agent_key VARCHAR(60),
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    policy_id INTEGER REFERENCES autonomy_policies(id) ON DELETE SET NULL,
    policy_version INTEGER,
    risk_score NUMERIC(5, 2) NOT NULL,
    risk_level VARCHAR(20) NOT NULL,
    estimated_cost NUMERIC(14, 2),
    evidence_confidence NUMERIC(5, 2),
    evidence_freshness_hours NUMERIC(10, 2),
    has_conflict BOOLEAN NOT NULL DEFAULT FALSE,
    missing_metrics_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    learning_status VARCHAR(30),
    factor_scores_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    reasons_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    is_reassessment BOOLEAN NOT NULL DEFAULT FALSE,
    assessed_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ra_uid ON risk_assessments(assessment_uid);
CREATE INDEX IF NOT EXISTS idx_ra_action_rec ON risk_assessments(action_record_id);
CREATE INDEX IF NOT EXISTS idx_ra_action_type ON risk_assessments(action_type);
CREATE INDEX IF NOT EXISTS idx_ra_agent ON risk_assessments(agent_key);
CREATE INDEX IF NOT EXISTS idx_ra_outlet ON risk_assessments(outlet_id);
CREATE INDEX IF NOT EXISTS idx_ra_level ON risk_assessments(risk_level);
CREATE INDEX IF NOT EXISTS idx_ra_action_time ON risk_assessments(action_type, created_at);
CREATE INDEX IF NOT EXISTS idx_ra_level_outlet ON risk_assessments(risk_level, outlet_id);

CREATE TABLE IF NOT EXISTS execution_decisions (
    id SERIAL PRIMARY KEY,
    decision_uid VARCHAR(64) NOT NULL UNIQUE,
    risk_assessment_id INTEGER NOT NULL REFERENCES risk_assessments(id) ON DELETE CASCADE,
    action_record_id INTEGER REFERENCES action_records(id) ON DELETE SET NULL,
    action_type VARCHAR(60) NOT NULL,
    agent_key VARCHAR(60),
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    policy_id INTEGER REFERENCES autonomy_policies(id) ON DELETE SET NULL,
    policy_version INTEGER,
    decision VARCHAR(30) NOT NULL,
    decision_reasons_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    blocking_gates_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    checks_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    execution_status VARCHAR(30) NOT NULL DEFAULT 'PREVIEW',
    executed_action_id INTEGER REFERENCES action_records(id) ON DELETE SET NULL,
    executed_at TIMESTAMPTZ,
    idempotency_key VARCHAR(120) UNIQUE,
    requested_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ed_uid ON execution_decisions(decision_uid);
CREATE INDEX IF NOT EXISTS idx_ed_ra ON execution_decisions(risk_assessment_id);
CREATE INDEX IF NOT EXISTS idx_ed_action_rec ON execution_decisions(action_record_id);
CREATE INDEX IF NOT EXISTS idx_ed_action_type ON execution_decisions(action_type);
CREATE INDEX IF NOT EXISTS idx_ed_agent ON execution_decisions(agent_key);
CREATE INDEX IF NOT EXISTS idx_ed_outlet ON execution_decisions(outlet_id);
CREATE INDEX IF NOT EXISTS idx_ed_decision ON execution_decisions(decision);
CREATE INDEX IF NOT EXISTS idx_ed_exec_status ON execution_decisions(execution_status);
CREATE INDEX IF NOT EXISTS idx_ed_decision_outlet ON execution_decisions(decision, outlet_id);
CREATE INDEX IF NOT EXISTS idx_ed_status_time ON execution_decisions(execution_status, created_at);

CREATE TABLE IF NOT EXISTS autonomy_policy_versions (
    id SERIAL PRIMARY KEY,
    version_uid VARCHAR(64) NOT NULL UNIQUE,
    policy_id INTEGER NOT NULL REFERENCES autonomy_policies(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL,
    snapshot_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    change_reason TEXT NOT NULL,
    changed_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    changed_by_email VARCHAR(255) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_apv_policy_version UNIQUE (policy_id, version_number)
);
CREATE INDEX IF NOT EXISTS idx_apv_uid ON autonomy_policy_versions(version_uid);
CREATE INDEX IF NOT EXISTS idx_apv_policy ON autonomy_policy_versions(policy_id);

CREATE TABLE IF NOT EXISTS execution_risk_audit_events (
    id SERIAL PRIMARY KEY,
    event_uid VARCHAR(64) NOT NULL UNIQUE,
    event_type VARCHAR(60) NOT NULL,
    entity_type VARCHAR(40) NOT NULL,
    entity_uid VARCHAR(64) NOT NULL,
    action_type VARCHAR(60),
    agent_key VARCHAR(60),
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    from_state VARCHAR(30),
    to_state VARCHAR(30),
    actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    actor_email VARCHAR(255) NOT NULL,
    reason TEXT,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_erae_uid ON execution_risk_audit_events(event_uid);
CREATE INDEX IF NOT EXISTS idx_erae_type ON execution_risk_audit_events(event_type);
CREATE INDEX IF NOT EXISTS idx_erae_entity ON execution_risk_audit_events(entity_uid);
CREATE INDEX IF NOT EXISTS idx_erae_type_time ON execution_risk_audit_events(event_type, created_at);
CREATE INDEX IF NOT EXISTS idx_erae_outlet ON execution_risk_audit_events(outlet_id);

COMMIT;
