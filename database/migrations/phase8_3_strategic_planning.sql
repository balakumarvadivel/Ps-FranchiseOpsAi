-- Module 8.3: Multi-Agent Strategic Planning
-- Minimal Additive, Idempotent Migration (126 -> 130 tables on Module 8.2 baseline)
-- Reuses ALL existing Module 5 (forecasts, risks, prescriptive, scenarios, outcomes),
-- Module 7 (agent_registry, orchestration_runs, orchestration_conflicts, approval_requests,
-- agent_learning_outcomes, decision_audit_log), Module 8.1 (benchmark_runs), and
-- Module 8.2 (business_optimization_runs) tables without duplication.
--
-- Adds 4 justified tables:
--   1. strategic_planning_runs
--   2. strategic_agent_contributions
--   3. strategic_planning_conflicts
--   4. strategic_plans
--
-- Reverse-FK Rollback (manual):
--   DROP TABLE IF EXISTS strategic_plans, strategic_planning_conflicts, strategic_agent_contributions, strategic_planning_runs;

BEGIN;

CREATE TABLE IF NOT EXISTS strategic_planning_runs (
    id SERIAL PRIMARY KEY,
    run_uid VARCHAR(64) NOT NULL UNIQUE,
    idempotency_key VARCHAR(120) UNIQUE,
    title VARCHAR(200) NOT NULL,
    objective_type VARCHAR(50) NOT NULL,
    objective_text TEXT NOT NULL,
    scope_type VARCHAR(30) NOT NULL,
    region VARCHAR(50),
    outlet_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    horizon_days INTEGER NOT NULL DEFAULT 30,
    lookback_days INTEGER NOT NULL DEFAULT 30,
    methodology_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    weights_version VARCHAR(20) NOT NULL DEFAULT 'weights_v1.0',
    weights_snapshot_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(30) NOT NULL DEFAULT 'CREATED',
    participating_agents_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    agent_summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    missing_inputs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    limitations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    orchestration_run_id INTEGER REFERENCES orchestration_runs(id) ON DELETE SET NULL,
    optimization_run_id INTEGER REFERENCES business_optimization_runs(id) ON DELETE SET NULL,
    benchmark_run_id INTEGER REFERENCES benchmark_runs(id) ON DELETE SET NULL,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_sp_run_uid ON strategic_planning_runs(run_uid);
CREATE INDEX IF NOT EXISTS idx_sp_run_idem ON strategic_planning_runs(idempotency_key);
CREATE INDEX IF NOT EXISTS idx_sp_run_obj_type ON strategic_planning_runs(objective_type);
CREATE INDEX IF NOT EXISTS idx_sp_run_scope_time ON strategic_planning_runs(scope_type, created_at);
CREATE INDEX IF NOT EXISTS idx_sp_run_region ON strategic_planning_runs(region);
CREATE INDEX IF NOT EXISTS idx_sp_run_status ON strategic_planning_runs(status);
CREATE INDEX IF NOT EXISTS idx_sp_run_created ON strategic_planning_runs(created_at);

CREATE TABLE IF NOT EXISTS strategic_agent_contributions (
    id SERIAL PRIMARY KEY,
    contribution_uid VARCHAR(64) NOT NULL UNIQUE,
    planning_run_id INTEGER NOT NULL REFERENCES strategic_planning_runs(id) ON DELETE CASCADE,
    agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE RESTRICT,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    orchestration_result_uid VARCHAR(64),
    domain VARCHAR(40) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'AVAILABLE',
    signal_direction VARCHAR(40) NOT NULL DEFAULT 'neutral',
    confidence NUMERIC(5, 2),
    summary TEXT NOT NULL,
    recommendations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    assumptions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    missing_data_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    data_timestamp TIMESTAMPTZ,
    duration_ms NUMERIC(12, 2),
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_sp_contrib_uid ON strategic_agent_contributions(contribution_uid);
CREATE INDEX IF NOT EXISTS idx_sp_contrib_run ON strategic_agent_contributions(planning_run_id);
CREATE INDEX IF NOT EXISTS idx_sp_contrib_agent ON strategic_agent_contributions(agent_key);
CREATE INDEX IF NOT EXISTS idx_sp_contrib_outlet ON strategic_agent_contributions(outlet_id);
CREATE INDEX IF NOT EXISTS idx_sp_contrib_run_agent ON strategic_agent_contributions(planning_run_id, agent_key);
CREATE INDEX IF NOT EXISTS idx_sp_contrib_status ON strategic_agent_contributions(status);

CREATE TABLE IF NOT EXISTS strategic_planning_conflicts (
    id SERIAL PRIMARY KEY,
    conflict_uid VARCHAR(64) NOT NULL UNIQUE,
    planning_run_id INTEGER NOT NULL REFERENCES strategic_planning_runs(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    conflict_category VARCHAR(40) NOT NULL,
    severity VARCHAR(20) NOT NULL DEFAULT 'high',
    status VARCHAR(30) NOT NULL DEFAULT 'DETECTED',
    involved_agents_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    conflicting_recommendations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    title VARCHAR(240) NOT NULL,
    description TEXT NOT NULL,
    resolution_method VARCHAR(40),
    final_resolution TEXT,
    requires_human_intervention BOOLEAN NOT NULL DEFAULT TRUE,
    resolved_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    resolved_at TIMESTAMPTZ,
    orchestration_conflict_id INTEGER REFERENCES orchestration_conflicts(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_sp_conflict_uid ON strategic_planning_conflicts(conflict_uid);
CREATE INDEX IF NOT EXISTS idx_sp_conflict_run ON strategic_planning_conflicts(planning_run_id);
CREATE INDEX IF NOT EXISTS idx_sp_conflict_run_status ON strategic_planning_conflicts(planning_run_id, status);
CREATE INDEX IF NOT EXISTS idx_sp_conflict_cat ON strategic_planning_conflicts(conflict_category);
CREATE INDEX IF NOT EXISTS idx_sp_conflict_outlet ON strategic_planning_conflicts(outlet_id);
CREATE INDEX IF NOT EXISTS idx_sp_conflict_status ON strategic_planning_conflicts(status);

CREATE TABLE IF NOT EXISTS strategic_plans (
    id SERIAL PRIMARY KEY,
    plan_uid VARCHAR(64) NOT NULL UNIQUE,
    planning_run_id INTEGER NOT NULL REFERENCES strategic_planning_runs(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    strategy_key VARCHAR(60) NOT NULL,
    title VARCHAR(240) NOT NULL,
    objective_type VARCHAR(50) NOT NULL,
    summary TEXT NOT NULL,
    is_candidate BOOLEAN NOT NULL DEFAULT TRUE,
    is_selected BOOLEAN NOT NULL DEFAULT FALSE,
    rank INTEGER,
    status VARCHAR(30) NOT NULL DEFAULT 'DRAFT',
    initiatives_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    expected_outcome_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    assumptions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    uncertainty_note TEXT NOT NULL,
    resource_requirements_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    financial_implications_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    constraints_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    hard_constraints_passed BOOLEAN NOT NULL DEFAULT TRUE,
    constraint_violations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    unknown_constraints_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    evaluation_scores_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    weighted_score NUMERIC(6, 2),
    confidence_level VARCHAR(20) NOT NULL DEFAULT 'LOW',
    execution_complexity VARCHAR(20) NOT NULL DEFAULT 'MEDIUM',
    operational_risk_level VARCHAR(20) NOT NULL DEFAULT 'MEDIUM',
    horizon_days INTEGER NOT NULL DEFAULT 30,
    dependencies_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    conflict_uids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    scenario_simulation_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    approval_request_id INTEGER REFERENCES approval_requests(id) ON DELETE SET NULL,
    submitted_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decided_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decision_reason TEXT,
    submitted_at TIMESTAMPTZ,
    decided_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    outcome_evaluation_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_sp_plan_run_key_outlet UNIQUE (planning_run_id, strategy_key, outlet_id)
);
CREATE INDEX IF NOT EXISTS idx_sp_plan_uid ON strategic_plans(plan_uid);
CREATE INDEX IF NOT EXISTS idx_sp_plan_run ON strategic_plans(planning_run_id);
CREATE INDEX IF NOT EXISTS idx_sp_plan_run_rank ON strategic_plans(planning_run_id, rank);
CREATE INDEX IF NOT EXISTS idx_sp_plan_outlet ON strategic_plans(outlet_id);
CREATE INDEX IF NOT EXISTS idx_sp_plan_status ON strategic_plans(status);
CREATE INDEX IF NOT EXISTS idx_sp_plan_selected ON strategic_plans(is_selected);
CREATE INDEX IF NOT EXISTS idx_sp_plan_approval ON strategic_plans(approval_request_id);
CREATE INDEX IF NOT EXISTS idx_sp_plan_created ON strategic_plans(created_at);

COMMIT;
