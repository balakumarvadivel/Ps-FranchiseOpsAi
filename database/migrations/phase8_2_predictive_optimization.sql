-- Module 8.2: Predictive Business Optimization
-- Minimal Additive, Idempotent Migration (125 -> 126 tables on Module 8.1 baseline)
-- Reuses ALL Module 5 (forecasts, demand, risk, governance, drift, prescriptive,
-- scenarios, outcomes), Module 7 (orchestration, evaluations, audit), and
-- Module 8.1 (benchmarking) tables without duplication.
--
-- Adds 1 table: business_optimization_runs
--
-- Rollback (manual):
--   DROP TABLE IF EXISTS business_optimization_runs;

BEGIN;

CREATE TABLE IF NOT EXISTS business_optimization_runs (
    id SERIAL PRIMARY KEY,
    run_uid VARCHAR(64) NOT NULL UNIQUE,
    title VARCHAR(200) NOT NULL,
    scope_type VARCHAR(30) NOT NULL,
    region VARCHAR(50),
    outlet_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    horizon_days INTEGER NOT NULL DEFAULT 14,
    lookback_days INTEGER NOT NULL DEFAULT 30,
    as_of_date DATE NOT NULL,
    methodology_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    status VARCHAR(30) NOT NULL DEFAULT 'COMPLETED',
    outlet_count INTEGER NOT NULL DEFAULT 0,
    high_risk_count INTEGER NOT NULL DEFAULT 0,
    opportunity_count INTEGER NOT NULL DEFAULT 0,
    data_completeness_avg NUMERIC(5, 2),
    summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    outlet_assessments_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    opportunities_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    limitations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    benchmark_run_id INTEGER REFERENCES benchmark_runs(id) ON DELETE SET NULL,
    orchestration_run_id INTEGER REFERENCES orchestration_runs(id) ON DELETE SET NULL,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_bopt_run_uid ON business_optimization_runs(run_uid);
CREATE INDEX IF NOT EXISTS idx_bopt_run_scope_time ON business_optimization_runs(scope_type, created_at);
CREATE INDEX IF NOT EXISTS idx_bopt_run_region ON business_optimization_runs(region);
CREATE INDEX IF NOT EXISTS idx_bopt_run_status ON business_optimization_runs(status);
CREATE INDEX IF NOT EXISTS idx_bopt_run_created ON business_optimization_runs(created_at);

COMMIT;
