-- Module 8.5: Explainable Business Decision Intelligence
-- Minimal Additive, Idempotent Migration (133 -> 136 tables on Module 8.4 baseline)
-- Reuses existing recommendations (M7), benchmark_findings (M8.1),
-- business_optimization_runs (M8.2), strategic_plans / strategic_planning_runs (M8.3),
-- revenue_opportunities (M8.4), approval_requests (M7), and decision_audit_log (M7).
--
-- Adds 3 justified tables:
--   1. decision_explanations
--   2. decision_explanation_versions
--   3. decision_explanation_outcomes
--
-- Reverse-FK Rollback (manual):
--   DROP TABLE IF EXISTS decision_explanation_outcomes, decision_explanation_versions, decision_explanations;

BEGIN;

CREATE TABLE IF NOT EXISTS decision_explanations (
    id SERIAL PRIMARY KEY,
    explanation_uid VARCHAR(64) NOT NULL UNIQUE,
    source_module VARCHAR(50) NOT NULL,
    source_entity VARCHAR(60) NOT NULL,
    source_record_id INTEGER NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    domain VARCHAR(40) NOT NULL,
    title VARCHAR(255) NOT NULL,
    category VARCHAR(60) NOT NULL,
    priority VARCHAR(20) NOT NULL DEFAULT 'medium',
    status VARCHAR(30) NOT NULL DEFAULT 'ACTIVE',
    coverage_status VARCHAR(30) NOT NULL DEFAULT 'SUPPORTED',
    current_version INTEGER NOT NULL DEFAULT 1,
    methodology_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    confidence_methodology_version VARCHAR(20) NOT NULL DEFAULT 'conf_v1.0',
    decision_summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    evidence_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    reasoning_chain_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    assumptions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    limitations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    confidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    alternatives_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    risk_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    quality_evaluation_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    approval_requirements_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    strategic_planning_run_id INTEGER REFERENCES strategic_planning_runs(id) ON DELETE SET NULL,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_dec_expl_source UNIQUE (source_module, source_entity, source_record_id)
);
CREATE INDEX IF NOT EXISTS idx_dec_expl_uid ON decision_explanations(explanation_uid);
CREATE INDEX IF NOT EXISTS idx_dec_expl_source ON decision_explanations(source_module, source_entity, source_record_id);
CREATE INDEX IF NOT EXISTS idx_dec_expl_outlet ON decision_explanations(outlet_id);
CREATE INDEX IF NOT EXISTS idx_dec_expl_domain ON decision_explanations(domain);
CREATE INDEX IF NOT EXISTS idx_dec_expl_status ON decision_explanations(status);
CREATE INDEX IF NOT EXISTS idx_dec_expl_coverage ON decision_explanations(coverage_status);
CREATE INDEX IF NOT EXISTS idx_dec_expl_created ON decision_explanations(created_at);

CREATE TABLE IF NOT EXISTS decision_explanation_versions (
    id SERIAL PRIMARY KEY,
    version_uid VARCHAR(64) NOT NULL UNIQUE,
    explanation_id INTEGER NOT NULL REFERENCES decision_explanations(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL,
    methodology_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    snapshot_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    change_reason TEXT NOT NULL,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_dec_expl_ver_num UNIQUE (explanation_id, version_number)
);
CREATE INDEX IF NOT EXISTS idx_dec_expl_ver_uid ON decision_explanation_versions(version_uid);
CREATE INDEX IF NOT EXISTS idx_dec_expl_ver_expl ON decision_explanation_versions(explanation_id);

CREATE TABLE IF NOT EXISTS decision_explanation_outcomes (
    id SERIAL PRIMARY KEY,
    outcome_uid VARCHAR(64) NOT NULL UNIQUE,
    explanation_id INTEGER NOT NULL REFERENCES decision_explanations(id) ON DELETE CASCADE,
    explanation_version INTEGER NOT NULL,
    decision_status VARCHAR(30) NOT NULL,
    previous_status VARCHAR(30),
    actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    actor_role VARCHAR(40) NOT NULL,
    actor_email VARCHAR(255) NOT NULL,
    reason TEXT,
    approval_request_id INTEGER REFERENCES approval_requests(id) ON DELETE SET NULL,
    execution_ref VARCHAR(120),
    outcome_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    idempotency_key VARCHAR(120) UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_dec_expl_out_uid ON decision_explanation_outcomes(outcome_uid);
CREATE INDEX IF NOT EXISTS idx_dec_expl_out_expl ON decision_explanation_outcomes(explanation_id);
CREATE INDEX IF NOT EXISTS idx_dec_expl_out_status ON decision_explanation_outcomes(decision_status);
CREATE INDEX IF NOT EXISTS idx_dec_expl_out_idem ON decision_explanation_outcomes(idempotency_key);

COMMIT;
