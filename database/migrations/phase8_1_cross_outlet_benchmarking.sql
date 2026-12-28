-- Module 8.1: Cross-Outlet Intelligence & Benchmarking Foundation
-- Additive, Idempotent Migration (121 -> 125 tables on Module 7.6 baseline)
-- Adds 4 tables:
--   benchmark_profiles, benchmark_runs, benchmark_outlet_scores, benchmark_findings
--
-- Rollback (manual, drops Module 8.1 tables cleanly in FK order):
--   DROP TABLE IF EXISTS benchmark_findings;
--   DROP TABLE IF EXISTS benchmark_outlet_scores;
--   DROP TABLE IF EXISTS benchmark_runs;
--   DROP TABLE IF EXISTS benchmark_profiles;

BEGIN;

CREATE TABLE IF NOT EXISTS benchmark_profiles (
    id SERIAL PRIMARY KEY,
    profile_key VARCHAR(80) NOT NULL UNIQUE,
    name VARCHAR(160) NOT NULL,
    description TEXT,
    methodology_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    domain_weights_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    metric_weights_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    outlier_iqr_multiplier NUMERIC(5, 2) NOT NULL DEFAULT 1.5,
    min_comparable_outlets INTEGER NOT NULL DEFAULT 2,
    min_completeness_pct NUMERIC(5, 2) NOT NULL DEFAULT 35.0,
    include_inactive BOOLEAN NOT NULL DEFAULT FALSE,
    is_default BOOLEAN NOT NULL DEFAULT FALSE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_bm_prof_key ON benchmark_profiles(profile_key);

CREATE TABLE IF NOT EXISTS benchmark_runs (
    id SERIAL PRIMARY KEY,
    run_uid VARCHAR(64) NOT NULL UNIQUE,
    profile_id INTEGER REFERENCES benchmark_profiles(id) ON DELETE SET NULL,
    methodology_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    title VARCHAR(200) NOT NULL,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    comparison_days INTEGER NOT NULL,
    scope_type VARCHAR(30) NOT NULL,
    region VARCHAR(50),
    outlet_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    status VARCHAR(30) NOT NULL DEFAULT 'COMPLETED',
    outlet_count INTEGER NOT NULL DEFAULT 0,
    ranked_count INTEGER NOT NULL DEFAULT 0,
    excluded_count INTEGER NOT NULL DEFAULT 0,
    data_completeness_avg NUMERIC(5, 2),
    weights_snapshot_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    limitations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    orchestration_run_id INTEGER REFERENCES orchestration_runs(id) ON DELETE SET NULL,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_bm_run_uid ON benchmark_runs(run_uid);
CREATE INDEX IF NOT EXISTS idx_bm_run_scope_time ON benchmark_runs(scope_type, created_at);
CREATE INDEX IF NOT EXISTS idx_bm_run_region ON benchmark_runs(region);
CREATE INDEX IF NOT EXISTS idx_bm_run_status ON benchmark_runs(status);
CREATE INDEX IF NOT EXISTS idx_bm_run_created ON benchmark_runs(created_at);

CREATE TABLE IF NOT EXISTS benchmark_outlet_scores (
    id SERIAL PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES benchmark_runs(id) ON DELETE CASCADE,
    outlet_id INTEGER NOT NULL REFERENCES outlets(id) ON DELETE CASCADE,
    outlet_name VARCHAR(150) NOT NULL,
    outlet_code VARCHAR(20) NOT NULL,
    region VARCHAR(50) NOT NULL,
    rank INTEGER,
    tier VARCHAR(30) NOT NULL,
    composite_score NUMERIC(5, 2),
    financial_score NUMERIC(5, 2),
    operational_score NUMERIC(5, 2),
    marketing_score NUMERIC(5, 2),
    data_completeness NUMERIC(5, 2) NOT NULL DEFAULT 0,
    confidence_level VARCHAR(20) NOT NULL DEFAULT 'INSUFFICIENT',
    comparability_group VARCHAR(80) NOT NULL DEFAULT 'standard',
    is_comparable BOOLEAN NOT NULL DEFAULT TRUE,
    exclusion_reason TEXT,
    metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    normalized_scores_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    missing_metrics_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    outlier_flags_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_bm_score_run_outlet UNIQUE (run_id, outlet_id)
);
CREATE INDEX IF NOT EXISTS idx_bm_score_run ON benchmark_outlet_scores(run_id);
CREATE INDEX IF NOT EXISTS idx_bm_score_run_rank ON benchmark_outlet_scores(run_id, rank);
CREATE INDEX IF NOT EXISTS idx_bm_score_outlet ON benchmark_outlet_scores(outlet_id);

CREATE TABLE IF NOT EXISTS benchmark_findings (
    id SERIAL PRIMARY KEY,
    finding_uid VARCHAR(64) NOT NULL UNIQUE,
    run_id INTEGER NOT NULL REFERENCES benchmark_runs(id) ON DELETE CASCADE,
    finding_type VARCHAR(30) NOT NULL,
    domain VARCHAR(30) NOT NULL,
    severity VARCHAR(20) NOT NULL DEFAULT 'medium',
    source_outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    target_outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    metric_key VARCHAR(60),
    delta_value NUMERIC(14, 4),
    observation_kind VARCHAR(20) NOT NULL DEFAULT 'inferred',
    title VARCHAR(240) NOT NULL,
    explanation TEXT NOT NULL,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    recommendation_id INTEGER REFERENCES recommendations(id) ON DELETE SET NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'OPEN',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_bm_find_uid ON benchmark_findings(finding_uid);
CREATE INDEX IF NOT EXISTS idx_bm_find_run ON benchmark_findings(run_id);
CREATE INDEX IF NOT EXISTS idx_bm_find_run_type ON benchmark_findings(run_id, finding_type);
CREATE INDEX IF NOT EXISTS idx_bm_find_domain ON benchmark_findings(domain);
CREATE INDEX IF NOT EXISTS idx_bm_find_severity ON benchmark_findings(severity);
CREATE INDEX IF NOT EXISTS idx_bm_find_status ON benchmark_findings(status);

COMMIT;
