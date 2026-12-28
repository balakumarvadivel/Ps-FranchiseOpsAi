-- Module 8.6: Enterprise Optimization Governance & Evaluation
-- Minimal Additive, Idempotent Migration (136 -> 140 tables on Module 8.5 baseline)
-- Reuses ALL existing Module 5, 7, and 8.1-8.5 tables without duplication.
--
-- Adds 4 justified tables:
--   1. enterprise_governance_policies
--   2. enterprise_policy_versions
--   3. enterprise_governance_runs
--   4. enterprise_governance_issues
--
-- Reverse-FK Rollback (manual):
--   DROP TABLE IF EXISTS enterprise_governance_issues, enterprise_governance_runs, enterprise_policy_versions, enterprise_governance_policies;

BEGIN;

CREATE TABLE IF NOT EXISTS enterprise_governance_policies (
    id SERIAL PRIMARY KEY,
    policy_key VARCHAR(80) NOT NULL UNIQUE,
    name VARCHAR(180) NOT NULL,
    category VARCHAR(40) NOT NULL,
    description TEXT NOT NULL,
    current_version INTEGER NOT NULL DEFAULT 1,
    thresholds_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    severity VARCHAR(20) NOT NULL DEFAULT 'high',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    is_blocking BOOLEAN NOT NULL DEFAULT FALSE,
    source_reference VARCHAR(120),
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_egp_key ON enterprise_governance_policies(policy_key);
CREATE INDEX IF NOT EXISTS idx_egp_category ON enterprise_governance_policies(category);
CREATE INDEX IF NOT EXISTS idx_egp_active ON enterprise_governance_policies(is_active);

CREATE TABLE IF NOT EXISTS enterprise_policy_versions (
    id SERIAL PRIMARY KEY,
    version_uid VARCHAR(64) NOT NULL UNIQUE,
    policy_id INTEGER NOT NULL REFERENCES enterprise_governance_policies(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL,
    thresholds_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    change_reason TEXT NOT NULL,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_egpv_policy_ver UNIQUE (policy_id, version_number)
);
CREATE INDEX IF NOT EXISTS idx_egpv_uid ON enterprise_policy_versions(version_uid);
CREATE INDEX IF NOT EXISTS idx_egpv_policy ON enterprise_policy_versions(policy_id);

CREATE TABLE IF NOT EXISTS enterprise_governance_runs (
    id SERIAL PRIMARY KEY,
    run_uid VARCHAR(64) NOT NULL UNIQUE,
    idempotency_key VARCHAR(120) UNIQUE,
    title VARCHAR(200) NOT NULL,
    scope_type VARCHAR(30) NOT NULL,
    region VARCHAR(50),
    outlet_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    methodology_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    status VARCHAR(30) NOT NULL DEFAULT 'COMPLETED',
    policy_results_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    policy_summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    scorecard_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    monitoring_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    limitations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_egr_uid ON enterprise_governance_runs(run_uid);
CREATE INDEX IF NOT EXISTS idx_egr_idem ON enterprise_governance_runs(idempotency_key);
CREATE INDEX IF NOT EXISTS idx_egr_scope_time ON enterprise_governance_runs(scope_type, created_at);
CREATE INDEX IF NOT EXISTS idx_egr_region ON enterprise_governance_runs(region);
CREATE INDEX IF NOT EXISTS idx_egr_created ON enterprise_governance_runs(created_at);

CREATE TABLE IF NOT EXISTS enterprise_governance_issues (
    id SERIAL PRIMARY KEY,
    issue_uid VARCHAR(64) NOT NULL UNIQUE,
    dedup_key VARCHAR(180) NOT NULL UNIQUE,
    governance_run_id INTEGER REFERENCES enterprise_governance_runs(id) ON DELETE SET NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    category VARCHAR(50) NOT NULL,
    severity VARCHAR(20) NOT NULL DEFAULT 'high',
    source_module VARCHAR(50) NOT NULL,
    source_entity VARCHAR(60) NOT NULL,
    source_record_id INTEGER,
    title VARCHAR(240) NOT NULL,
    description TEXT NOT NULL,
    evidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    remediation TEXT NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'OPEN',
    history_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    resolved_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    resolved_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_egi_uid ON enterprise_governance_issues(issue_uid);
CREATE INDEX IF NOT EXISTS idx_egi_dedup ON enterprise_governance_issues(dedup_key);
CREATE INDEX IF NOT EXISTS idx_egi_run ON enterprise_governance_issues(governance_run_id);
CREATE INDEX IF NOT EXISTS idx_egi_outlet ON enterprise_governance_issues(outlet_id);
CREATE INDEX IF NOT EXISTS idx_egi_cat ON enterprise_governance_issues(category);
CREATE INDEX IF NOT EXISTS idx_egi_sev ON enterprise_governance_issues(severity);
CREATE INDEX IF NOT EXISTS idx_egi_status ON enterprise_governance_issues(status);

COMMIT;
