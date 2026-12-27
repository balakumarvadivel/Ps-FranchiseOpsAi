-- Module 7, Phase 7.4: Adaptive Learning & Feedback
-- Additive, Idempotent Migration (107 -> 112 tables on Phase 7.3 baseline)
-- Adds 5 tables:
--   agent_learning_feedback, agent_learning_outcomes, agent_learning_evaluations,
--   agent_learning_profiles, agent_learning_audit_events
--
-- Rollback (manual, drops Phase 7.4 tables cleanly in FK order):
--   DROP TABLE IF EXISTS agent_learning_audit_events;
--   DROP TABLE IF EXISTS agent_learning_profiles;
--   DROP TABLE IF EXISTS agent_learning_evaluations;
--   DROP TABLE IF EXISTS agent_learning_outcomes;
--   DROP TABLE IF EXISTS agent_learning_feedback;

BEGIN;

CREATE TABLE IF NOT EXISTS agent_learning_feedback (
    id SERIAL PRIMARY KEY,
    feedback_uid VARCHAR(64) NOT NULL UNIQUE,
    agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE RESTRICT,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    run_id INTEGER REFERENCES orchestration_runs(id) ON DELETE SET NULL,
    delegation_id INTEGER REFERENCES agent_delegations(id) ON DELETE SET NULL,
    recommendation_id INTEGER REFERENCES recommendations(id) ON DELETE SET NULL,
    conflict_resolution_id INTEGER REFERENCES orchestration_conflict_resolutions(id) ON DELETE SET NULL,
    feedback_type VARCHAR(20) NOT NULL,
    feedback_source VARCHAR(30) NOT NULL DEFAULT 'human_reviewer',
    notes TEXT NOT NULL,
    correction_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    confidence NUMERIC(5, 2),
    verification_status VARCHAR(20) NOT NULL DEFAULT 'UNVERIFIED',
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    evidence_fingerprint VARCHAR(64) NOT NULL,
    is_duplicate_evidence BOOLEAN NOT NULL DEFAULT FALSE,
    submitted_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    submitted_by_email VARCHAR(255) NOT NULL,
    verified_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    verified_at TIMESTAMPTZ,
    idempotency_key VARCHAR(120) UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_alf_uid ON agent_learning_feedback(feedback_uid);
CREATE INDEX IF NOT EXISTS idx_alf_agent ON agent_learning_feedback(agent_key);
CREATE INDEX IF NOT EXISTS idx_alf_outlet ON agent_learning_feedback(outlet_id);
CREATE INDEX IF NOT EXISTS idx_alf_agent_outlet ON agent_learning_feedback(agent_key, outlet_id);
CREATE INDEX IF NOT EXISTS idx_alf_run ON agent_learning_feedback(run_id);
CREATE INDEX IF NOT EXISTS idx_alf_deleg ON agent_learning_feedback(delegation_id);
CREATE INDEX IF NOT EXISTS idx_alf_rec ON agent_learning_feedback(recommendation_id);
CREATE INDEX IF NOT EXISTS idx_alf_type ON agent_learning_feedback(feedback_type);
CREATE INDEX IF NOT EXISTS idx_alf_verif ON agent_learning_feedback(verification_status);
CREATE INDEX IF NOT EXISTS idx_alf_verif_created ON agent_learning_feedback(verification_status, created_at);
CREATE INDEX IF NOT EXISTS idx_alf_fp ON agent_learning_feedback(evidence_fingerprint);
CREATE INDEX IF NOT EXISTS idx_alf_sub_user ON agent_learning_feedback(submitted_by_user_id);

CREATE TABLE IF NOT EXISTS agent_learning_outcomes (
    id SERIAL PRIMARY KEY,
    outcome_uid VARCHAR(64) NOT NULL UNIQUE,
    agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE RESTRICT,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    run_id INTEGER REFERENCES orchestration_runs(id) ON DELETE SET NULL,
    delegation_id INTEGER REFERENCES agent_delegations(id) ON DELETE SET NULL,
    recommendation_id INTEGER REFERENCES recommendations(id) ON DELETE SET NULL,
    linked_outcome_table VARCHAR(60),
    linked_outcome_id INTEGER,
    expected_summary TEXT NOT NULL,
    expected_metric_value NUMERIC(14, 4),
    observed_summary TEXT,
    observed_metric_value NUMERIC(14, 4),
    outcome_alignment VARCHAR(30) NOT NULL DEFAULT 'pending',
    verification_status VARCHAR(30) NOT NULL DEFAULT 'PENDING_OBSERVATION',
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    evidence_fingerprint VARCHAR(64) NOT NULL,
    is_duplicate_evidence BOOLEAN NOT NULL DEFAULT FALSE,
    recorded_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    verified_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    observed_at TIMESTAMPTZ,
    verified_at TIMESTAMPTZ,
    idempotency_key VARCHAR(120) UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_alo_uid ON agent_learning_outcomes(outcome_uid);
CREATE INDEX IF NOT EXISTS idx_alo_agent ON agent_learning_outcomes(agent_key);
CREATE INDEX IF NOT EXISTS idx_alo_outlet ON agent_learning_outcomes(outlet_id);
CREATE INDEX IF NOT EXISTS idx_alo_agent_outlet ON agent_learning_outcomes(agent_key, outlet_id);
CREATE INDEX IF NOT EXISTS idx_alo_run ON agent_learning_outcomes(run_id);
CREATE INDEX IF NOT EXISTS idx_alo_align ON agent_learning_outcomes(outcome_alignment);
CREATE INDEX IF NOT EXISTS idx_alo_verif_status ON agent_learning_outcomes(verification_status);
CREATE INDEX IF NOT EXISTS idx_alo_fp ON agent_learning_outcomes(evidence_fingerprint);

CREATE TABLE IF NOT EXISTS agent_learning_evaluations (
    id SERIAL PRIMARY KEY,
    evaluation_uid VARCHAR(64) NOT NULL UNIQUE,
    agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE RESTRICT,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    window_days INTEGER NOT NULL DEFAULT 30,
    sample_size_total INTEGER NOT NULL DEFAULT 0,
    verified_feedback_count INTEGER NOT NULL DEFAULT 0,
    verified_outcome_count INTEGER NOT NULL DEFAULT 0,
    unverified_or_missing_count INTEGER NOT NULL DEFAULT 0,
    duplicate_evidence_count INTEGER NOT NULL DEFAULT 0,
    evidence_quality_status VARCHAR(30) NOT NULL DEFAULT 'EVALUATION_ONLY',
    confidence_score NUMERIC(5, 2),
    performance_score NUMERIC(5, 2),
    baseline_score NUMERIC(5, 2),
    degradation_detected BOOLEAN NOT NULL DEFAULT FALSE,
    dominant_user_ratio NUMERIC(5, 2),
    metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    explanation TEXT NOT NULL,
    evaluated_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ale_uid ON agent_learning_evaluations(evaluation_uid);
CREATE INDEX IF NOT EXISTS idx_ale_agent ON agent_learning_evaluations(agent_key);
CREATE INDEX IF NOT EXISTS idx_ale_agent_time ON agent_learning_evaluations(agent_key, created_at);
CREATE INDEX IF NOT EXISTS idx_ale_outlet ON agent_learning_evaluations(outlet_id);
CREATE INDEX IF NOT EXISTS idx_ale_quality ON agent_learning_evaluations(evidence_quality_status);

CREATE TABLE IF NOT EXISTS agent_learning_profiles (
    id SERIAL PRIMARY KEY,
    profile_uid VARCHAR(64) NOT NULL UNIQUE,
    agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE RESTRICT,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    outlet_scope_key VARCHAR(40) NOT NULL DEFAULT 'global',
    version INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(20) NOT NULL DEFAULT 'PROPOSED',
    parameters_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    evidence_summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    evaluation_id INTEGER REFERENCES agent_learning_evaluations(id) ON DELETE SET NULL,
    previous_active_profile_id INTEGER REFERENCES agent_learning_profiles(id) ON DELETE SET NULL,
    proposed_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    proposed_by_email VARCHAR(255) NOT NULL,
    approved_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    approved_by_email VARCHAR(255),
    rejected_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decision_reason TEXT,
    approved_at TIMESTAMPTZ,
    rejected_at TIMESTAMPTZ,
    rolled_back_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_alp_agent_scope_ver UNIQUE (agent_key, outlet_scope_key, version)
);
CREATE INDEX IF NOT EXISTS idx_alp_uid ON agent_learning_profiles(profile_uid);
CREATE INDEX IF NOT EXISTS idx_alp_agent ON agent_learning_profiles(agent_key);
CREATE INDEX IF NOT EXISTS idx_alp_agent_status ON agent_learning_profiles(agent_key, status);
CREATE INDEX IF NOT EXISTS idx_alp_outlet ON agent_learning_profiles(outlet_id);
CREATE INDEX IF NOT EXISTS idx_alp_status ON agent_learning_profiles(status);

CREATE TABLE IF NOT EXISTS agent_learning_audit_events (
    id SERIAL PRIMARY KEY,
    event_uid VARCHAR(64) NOT NULL UNIQUE,
    agent_key VARCHAR(60) NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    entity_type VARCHAR(40) NOT NULL,
    entity_uid VARCHAR(64) NOT NULL,
    event_type VARCHAR(60) NOT NULL,
    from_state VARCHAR(30),
    to_state VARCHAR(30),
    actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    actor_email VARCHAR(255) NOT NULL,
    reason TEXT,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_alae_uid ON agent_learning_audit_events(event_uid);
CREATE INDEX IF NOT EXISTS idx_alae_agent ON agent_learning_audit_events(agent_key);
CREATE INDEX IF NOT EXISTS idx_alae_agent_time ON agent_learning_audit_events(agent_key, created_at);
CREATE INDEX IF NOT EXISTS idx_alae_outlet ON agent_learning_audit_events(outlet_id);
CREATE INDEX IF NOT EXISTS idx_alae_entity ON agent_learning_audit_events(entity_uid);
CREATE INDEX IF NOT EXISTS idx_alae_type ON agent_learning_audit_events(event_type);

COMMIT;
