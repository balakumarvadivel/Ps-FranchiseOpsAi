-- Module 5, Phase 5.4: Forecast Accuracy Monitoring & Model Governance
-- Additive, Idempotent Migration (78 -> 81 tables on Phase 5.3 baseline)
-- Adds 3 tables:
--   forecast_actual_evaluations, forecast_governance_decisions, forecast_drift_events
--
-- Rollback (manual, drops Phase 5.4 tables cleanly):
--   DROP TABLE IF EXISTS forecast_drift_events;
--   DROP TABLE IF EXISTS forecast_governance_decisions;
--   DROP TABLE IF EXISTS forecast_actual_evaluations;

BEGIN;

CREATE TABLE IF NOT EXISTS forecast_actual_evaluations (
    id SERIAL PRIMARY KEY,
    evaluation_uid VARCHAR(64) NOT NULL UNIQUE,
    forecast_type VARCHAR(30) NOT NULL,
    forecast_run_id INTEGER NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    frequency VARCHAR(20) NOT NULL DEFAULT 'daily',
    model_name VARCHAR(80),
    model_version VARCHAR(40),
    evaluation_state VARCHAR(30) NOT NULL DEFAULT 'pending_actuals',
    total_forecast_points INTEGER NOT NULL DEFAULT 0,
    evaluated_points_count INTEGER NOT NULL DEFAULT 0,
    pending_points_count INTEGER NOT NULL DEFAULT 0,
    missing_actual_points_count INTEGER NOT NULL DEFAULT 0,
    possible_censored_demand BOOLEAN NOT NULL DEFAULT FALSE,
    mae NUMERIC(16, 4),
    rmse NUMERIC(16, 4),
    wape_pct NUMERIC(12, 4),
    wape_unavailable_reason TEXT,
    accuracy_pct NUMERIC(12, 4),
    mape_pct NUMERIC(12, 4),
    mape_zero_actuals_skipped INTEGER NOT NULL DEFAULT 0,
    smape_pct NUMERIC(12, 4),
    smape_zero_pairs_skipped INTEGER NOT NULL DEFAULT 0,
    forecast_bias NUMERIC(16, 4),
    evaluation_window_start DATE,
    evaluation_window_end DATE,
    points_detail_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    evaluated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    evaluated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fae_type_run UNIQUE (forecast_type, forecast_run_id)
);
CREATE INDEX IF NOT EXISTS idx_fae_type ON forecast_actual_evaluations(forecast_type);
CREATE INDEX IF NOT EXISTS idx_fae_outlet ON forecast_actual_evaluations(outlet_id);
CREATE INDEX IF NOT EXISTS idx_fae_product ON forecast_actual_evaluations(product_id);
CREATE INDEX IF NOT EXISTS idx_fae_model ON forecast_actual_evaluations(model_name);
CREATE INDEX IF NOT EXISTS idx_fae_state ON forecast_actual_evaluations(evaluation_state);
CREATE INDEX IF NOT EXISTS idx_fae_time ON forecast_actual_evaluations(evaluated_at);

CREATE TABLE IF NOT EXISTS forecast_governance_decisions (
    id SERIAL PRIMARY KEY,
    decision_uid VARCHAR(64) NOT NULL UNIQUE,
    forecast_type VARCHAR(30) NOT NULL,
    model_name VARCHAR(80) NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    status_before VARCHAR(30),
    status_after VARCHAR(30) NOT NULL,
    evaluated_observations INTEGER NOT NULL DEFAULT 0,
    evaluation_runs_count INTEGER NOT NULL DEFAULT 0,
    mae NUMERIC(16, 4),
    rmse NUMERIC(16, 4),
    wape_pct NUMERIC(12, 4),
    forecast_bias NUMERIC(16, 4),
    baseline_wape_pct NUMERIC(12, 4),
    thresholds_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    evaluation_window_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    reason TEXT NOT NULL,
    is_advisory_only BOOLEAN NOT NULL DEFAULT TRUE,
    decided_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decided_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_fgd_type_model ON forecast_governance_decisions(forecast_type, model_name);
CREATE INDEX IF NOT EXISTS idx_fgd_outlet ON forecast_governance_decisions(outlet_id);
CREATE INDEX IF NOT EXISTS idx_fgd_status ON forecast_governance_decisions(status_after);
CREATE INDEX IF NOT EXISTS idx_fgd_time ON forecast_governance_decisions(decided_at);

CREATE TABLE IF NOT EXISTS forecast_drift_events (
    id SERIAL PRIMARY KEY,
    drift_uid VARCHAR(64) NOT NULL UNIQUE,
    dedup_key VARCHAR(200) NOT NULL UNIQUE,
    forecast_type VARCHAR(30) NOT NULL,
    model_name VARCHAR(80) NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    drift_type VARCHAR(40) NOT NULL,
    severity VARCHAR(20) NOT NULL DEFAULT 'medium',
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    detection_method VARCHAR(40) NOT NULL DEFAULT 'operational_threshold',
    recent_window_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    reference_window_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    recent_wape_pct NUMERIC(12, 4),
    reference_wape_pct NUMERIC(12, 4),
    recent_bias NUMERIC(16, 4),
    recent_samples INTEGER NOT NULL DEFAULT 0,
    reference_samples INTEGER NOT NULL DEFAULT 0,
    explanation TEXT NOT NULL,
    detected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    recovered_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_fde_type_model ON forecast_drift_events(forecast_type, model_name);
CREATE INDEX IF NOT EXISTS idx_fde_outlet ON forecast_drift_events(outlet_id);
CREATE INDEX IF NOT EXISTS idx_fde_status ON forecast_drift_events(status);
CREATE INDEX IF NOT EXISTS idx_fde_time ON forecast_drift_events(detected_at);

COMMIT;
