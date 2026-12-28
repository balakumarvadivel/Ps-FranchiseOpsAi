-- Module 8.4: Revenue & Profitability Optimization
-- Minimal Additive, Idempotent Migration (130 -> 133 tables on Module 8.3 baseline)
-- Reuses existing sales, products, inventory, payroll, marketing_campaigns,
-- scenario_simulations (M5), benchmark_runs (M8.1), business_optimization_runs (M8.2),
-- strategic_planning_runs (M8.3), and decision_audit_log (M7) without duplication.
--
-- Adds 3 justified tables:
--   1. revenue_analysis_runs
--   2. revenue_opportunities
--   3. revenue_scenario_evaluations
--
-- Reverse-FK Rollback (manual):
--   DROP TABLE IF EXISTS revenue_scenario_evaluations, revenue_opportunities, revenue_analysis_runs;

BEGIN;

CREATE TABLE IF NOT EXISTS revenue_analysis_runs (
    id SERIAL PRIMARY KEY,
    run_uid VARCHAR(64) NOT NULL UNIQUE,
    idempotency_key VARCHAR(120) UNIQUE,
    title VARCHAR(200) NOT NULL,
    scope_type VARCHAR(30) NOT NULL,
    region VARCHAR(50),
    outlet_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    comparison_days INTEGER NOT NULL,
    methodology_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    status VARCHAR(30) NOT NULL DEFAULT 'COMPLETED',
    data_availability_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    outlet_metrics_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    product_mix_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    trends_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    profitability_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    limitations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    benchmark_run_id INTEGER REFERENCES benchmark_runs(id) ON DELETE SET NULL,
    optimization_run_id INTEGER REFERENCES business_optimization_runs(id) ON DELETE SET NULL,
    strategic_planning_run_id INTEGER REFERENCES strategic_planning_runs(id) ON DELETE SET NULL,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_rev_run_uid ON revenue_analysis_runs(run_uid);
CREATE INDEX IF NOT EXISTS idx_rev_run_idem ON revenue_analysis_runs(idempotency_key);
CREATE INDEX IF NOT EXISTS idx_rev_run_scope_time ON revenue_analysis_runs(scope_type, created_at);
CREATE INDEX IF NOT EXISTS idx_rev_run_region ON revenue_analysis_runs(region);
CREATE INDEX IF NOT EXISTS idx_rev_run_created ON revenue_analysis_runs(created_at);

CREATE TABLE IF NOT EXISTS revenue_opportunities (
    id SERIAL PRIMARY KEY,
    opportunity_uid VARCHAR(64) NOT NULL UNIQUE,
    dedup_key VARCHAR(160) UNIQUE,
    analysis_run_id INTEGER NOT NULL REFERENCES revenue_analysis_runs(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    category VARCHAR(40) NOT NULL,
    priority VARCHAR(20) NOT NULL DEFAULT 'medium',
    priority_score NUMERIC(6, 2) NOT NULL DEFAULT 50.0,
    title VARCHAR(240) NOT NULL,
    evidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    supporting_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    expected_impact_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    assumptions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    uncertainty_note TEXT NOT NULL,
    confidence_level VARCHAR(20) NOT NULL DEFAULT 'LOW',
    resource_requirements_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    execution_complexity VARCHAR(20) NOT NULL DEFAULT 'MEDIUM',
    risk_level VARCHAR(20) NOT NULL DEFAULT 'MEDIUM',
    horizon_days INTEGER NOT NULL DEFAULT 30,
    expires_at TIMESTAMPTZ,
    approval_required BOOLEAN NOT NULL DEFAULT TRUE,
    status VARCHAR(30) NOT NULL DEFAULT 'OPEN',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_rev_opp_uid ON revenue_opportunities(opportunity_uid);
CREATE INDEX IF NOT EXISTS idx_rev_opp_run ON revenue_opportunities(analysis_run_id);
CREATE INDEX IF NOT EXISTS idx_rev_opp_outlet ON revenue_opportunities(outlet_id);
CREATE INDEX IF NOT EXISTS idx_rev_opp_product ON revenue_opportunities(product_id);
CREATE INDEX IF NOT EXISTS idx_rev_opp_cat ON revenue_opportunities(category);
CREATE INDEX IF NOT EXISTS idx_rev_opp_status ON revenue_opportunities(status);

CREATE TABLE IF NOT EXISTS revenue_scenario_evaluations (
    id SERIAL PRIMARY KEY,
    scenario_uid VARCHAR(64) NOT NULL UNIQUE,
    idempotency_key VARCHAR(120) UNIQUE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    scenario_type VARCHAR(40) NOT NULL,
    scenario_name VARCHAR(120) NOT NULL,
    scenario_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    baseline_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    assumptions_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    simulated_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    sensitivity_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    margin_basis VARCHAR(40) NOT NULL DEFAULT 'unavailable',
    uncertainty_note TEXT NOT NULL,
    is_simulation_only BOOLEAN NOT NULL DEFAULT TRUE,
    linked_scenario_simulation_id INTEGER REFERENCES scenario_simulations(id) ON DELETE SET NULL,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_rev_scen_uid ON revenue_scenario_evaluations(scenario_uid);
CREATE INDEX IF NOT EXISTS idx_rev_scen_idem ON revenue_scenario_evaluations(idempotency_key);
CREATE INDEX IF NOT EXISTS idx_rev_scen_outlet ON revenue_scenario_evaluations(outlet_id);
CREATE INDEX IF NOT EXISTS idx_rev_scen_type ON revenue_scenario_evaluations(scenario_type);
CREATE INDEX IF NOT EXISTS idx_rev_scen_created ON revenue_scenario_evaluations(created_at);

COMMIT;
