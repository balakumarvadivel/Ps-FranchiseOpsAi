-- Module 7, Phase 7.6: Agent Performance Evaluation & Governance
-- Additive, Idempotent Migration (116 -> 121 tables on Phase 7.5 baseline)
-- Adds 5 tables:
--   agent_evaluation_runs, agent_evaluation_results, agent_governance_states,
--   agent_governance_requests, agent_governance_audit_events
--
-- Rollback (manual, drops Phase 7.6 tables cleanly in FK order):
--   DROP TABLE IF EXISTS agent_governance_audit_events;
--   DROP TABLE IF EXISTS agent_governance_requests;
--   DROP TABLE IF EXISTS agent_governance_states;
--   DROP TABLE IF EXISTS agent_evaluation_results;
--   DROP TABLE IF EXISTS agent_evaluation_runs;

BEGIN;

CREATE TABLE IF NOT EXISTS agent_evaluation_runs (
    id SERIAL PRIMARY KEY,
    eval_run_uid VARCHAR(64) NOT NULL UNIQUE,
    scope_type VARCHAR(30) NOT NULL,
    agent_key VARCHAR(60) REFERENCES agent_registry(key) ON DELETE SET NULL,
    orchestration_run_id INTEGER REFERENCES orchestration_runs(id) ON DELETE SET NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    window_days INTEGER NOT NULL DEFAULT 30,
    policy_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    status VARCHAR(30) NOT NULL DEFAULT 'COMPLETED',
    degradation_count INTEGER NOT NULL DEFAULT 0,
    baseline_eval_run_id INTEGER REFERENCES agent_evaluation_runs(id) ON DELETE SET NULL,
    summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    idempotency_key VARCHAR(120) UNIQUE,
    triggered_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_aer_uid ON agent_evaluation_runs(eval_run_uid);
CREATE INDEX IF NOT EXISTS idx_aer_scope ON agent_evaluation_runs(scope_type);
CREATE INDEX IF NOT EXISTS idx_aer_agent ON agent_evaluation_runs(agent_key);
CREATE INDEX IF NOT EXISTS idx_aer_status ON agent_evaluation_runs(status);
CREATE INDEX IF NOT EXISTS idx_aer_scope_time ON agent_evaluation_runs(scope_type, created_at);
CREATE INDEX IF NOT EXISTS idx_aer_outlet ON agent_evaluation_runs(outlet_id);

CREATE TABLE IF NOT EXISTS agent_evaluation_results (
    id SERIAL PRIMARY KEY,
    result_uid VARCHAR(64) NOT NULL UNIQUE,
    eval_run_id INTEGER NOT NULL REFERENCES agent_evaluation_runs(id) ON DELETE CASCADE,
    agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE RESTRICT,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    sample_count_tasks INTEGER NOT NULL DEFAULT 0,
    sample_count_recommendations INTEGER NOT NULL DEFAULT 0,
    sample_count_delegations INTEGER NOT NULL DEFAULT 0,
    sample_count_decisions INTEGER NOT NULL DEFAULT 0,
    evidence_status VARCHAR(30) NOT NULL DEFAULT 'INSUFFICIENT_DATA',
    confidence_level VARCHAR(20) NOT NULL DEFAULT 'NONE',
    overall_score NUMERIC(5, 2),
    baseline_score NUMERIC(5, 2),
    degradation_detected BOOLEAN NOT NULL DEFAULT FALSE,
    operational_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    decision_quality_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    collaboration_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    governance_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    learning_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    findings_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    warnings_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    recommendations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_aeres_run_agent UNIQUE (eval_run_id, agent_key)
);
CREATE INDEX IF NOT EXISTS idx_aeres_uid ON agent_evaluation_results(result_uid);
CREATE INDEX IF NOT EXISTS idx_aeres_run ON agent_evaluation_results(eval_run_id);
CREATE INDEX IF NOT EXISTS idx_aeres_agent ON agent_evaluation_results(agent_key);
CREATE INDEX IF NOT EXISTS idx_aeres_outlet ON agent_evaluation_results(outlet_id);
CREATE INDEX IF NOT EXISTS idx_aeres_ev_status ON agent_evaluation_results(evidence_status);
CREATE INDEX IF NOT EXISTS idx_aeres_agent_time ON agent_evaluation_results(agent_key, created_at);

CREATE TABLE IF NOT EXISTS agent_governance_states (
    id SERIAL PRIMARY KEY,
    agent_key VARCHAR(60) NOT NULL UNIQUE REFERENCES agent_registry(key) ON DELETE CASCADE,
    lifecycle_status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE',
    restrictions_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    reason TEXT,
    policy_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    version INTEGER NOT NULL DEFAULT 1,
    updated_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    updated_by_email VARCHAR(255),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ags_agent ON agent_governance_states(agent_key);
CREATE INDEX IF NOT EXISTS idx_ags_status ON agent_governance_states(lifecycle_status);

CREATE TABLE IF NOT EXISTS agent_governance_requests (
    id SERIAL PRIMARY KEY,
    request_uid VARCHAR(64) NOT NULL UNIQUE,
    agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE RESTRICT,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    current_status VARCHAR(20) NOT NULL,
    requested_status VARCHAR(20) NOT NULL,
    restrictions_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    reason TEXT NOT NULL,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    status VARCHAR(25) NOT NULL DEFAULT 'PENDING_APPROVAL',
    requested_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    requested_by_email VARCHAR(255) NOT NULL,
    decided_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decided_by_email VARCHAR(255),
    decision_reason TEXT,
    decided_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_agr_uid ON agent_governance_requests(request_uid);
CREATE INDEX IF NOT EXISTS idx_agr_agent ON agent_governance_requests(agent_key);
CREATE INDEX IF NOT EXISTS idx_agr_status ON agent_governance_requests(status);
CREATE INDEX IF NOT EXISTS idx_agr_agent_status ON agent_governance_requests(agent_key, status);
CREATE INDEX IF NOT EXISTS idx_agr_outlet ON agent_governance_requests(outlet_id);

CREATE TABLE IF NOT EXISTS agent_governance_audit_events (
    id SERIAL PRIMARY KEY,
    event_uid VARCHAR(64) NOT NULL UNIQUE,
    agent_key VARCHAR(60) NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    event_type VARCHAR(60) NOT NULL,
    from_state VARCHAR(30),
    to_state VARCHAR(30),
    policy_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    actor_email VARCHAR(255) NOT NULL,
    reason TEXT,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_agae_uid ON agent_governance_audit_events(event_uid);
CREATE INDEX IF NOT EXISTS idx_agae_agent ON agent_governance_audit_events(agent_key);
CREATE INDEX IF NOT EXISTS idx_agae_type ON agent_governance_audit_events(event_type);
CREATE INDEX IF NOT EXISTS idx_agae_agent_time ON agent_governance_audit_events(agent_key, created_at);
CREATE INDEX IF NOT EXISTS idx_agae_outlet ON agent_governance_audit_events(outlet_id);

COMMIT;
