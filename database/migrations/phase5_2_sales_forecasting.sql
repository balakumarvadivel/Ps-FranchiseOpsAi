-- Module 5, Phase 5.2: Sales Forecasting Engine
-- Additive, Idempotent Migration (72 -> 75 tables on Phase 5.1 baseline)
-- Adds 3 immutable forecast tables:
--   sales_forecast_runs, sales_forecast_points, sales_forecast_model_results
--
-- Rollback (manual, drops Phase 5.2 tables cleanly in FK order):
--   DROP TABLE IF EXISTS sales_forecast_model_results;
--   DROP TABLE IF EXISTS sales_forecast_points;
--   DROP TABLE IF EXISTS sales_forecast_runs;

BEGIN;

CREATE TABLE IF NOT EXISTS sales_forecast_runs (
    id SERIAL PRIMARY KEY,
    forecast_uid VARCHAR(64) NOT NULL UNIQUE,
    idempotency_key VARCHAR(160) UNIQUE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    dataset_version_id INTEGER REFERENCES predictive_dataset_versions(id) ON DELETE SET NULL,
    frequency VARCHAR(20) NOT NULL DEFAULT 'daily',
    horizon INTEGER NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'completed',
    status_reason TEXT,
    selected_model VARCHAR(80),
    selected_model_version VARCHAR(40),
    selection_method VARCHAR(50) NOT NULL DEFAULT 'expanding_window_backtest',
    is_baseline_fallback BOOLEAN NOT NULL DEFAULT FALSE,
    training_start DATE,
    training_end DATE,
    training_periods INTEGER NOT NULL DEFAULT 0,
    observed_active_periods INTEGER NOT NULL DEFAULT 0,
    zero_sales_periods INTEGER NOT NULL DEFAULT 0,
    invalid_rows_excluded INTEGER NOT NULL DEFAULT 0,
    duplicate_rows_excluded INTEGER NOT NULL DEFAULT 0,
    monetary_definition VARCHAR(80) NOT NULL DEFAULT 'net_sales_total_amount_utc',
    interval_coverage_pct NUMERIC(5, 2),
    interval_method VARCHAR(80),
    interval_assumptions TEXT,
    clipping_applied BOOLEAN NOT NULL DEFAULT FALSE,
    mae NUMERIC(16, 4),
    rmse NUMERIC(16, 4),
    mape_pct NUMERIC(12, 4),
    smape_pct NUMERIC(12, 4),
    forecast_bias NUMERIC(16, 4),
    historical_tail_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_sf_runs_outlet ON sales_forecast_runs(outlet_id);
CREATE INDEX IF NOT EXISTS idx_sf_runs_freq ON sales_forecast_runs(frequency);
CREATE INDEX IF NOT EXISTS idx_sf_runs_status ON sales_forecast_runs(status);
CREATE INDEX IF NOT EXISTS idx_sf_runs_dsv ON sales_forecast_runs(dataset_version_id);
CREATE INDEX IF NOT EXISTS idx_sf_runs_created ON sales_forecast_runs(created_at);

CREATE TABLE IF NOT EXISTS sales_forecast_points (
    id SERIAL PRIMARY KEY,
    forecast_run_id INTEGER NOT NULL REFERENCES sales_forecast_runs(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    step_index INTEGER NOT NULL,
    target_period_date DATE NOT NULL,
    predicted_sales NUMERIC(16, 4) NOT NULL,
    raw_predicted_sales NUMERIC(16, 4) NOT NULL,
    was_clipped BOOLEAN NOT NULL DEFAULT FALSE,
    lower_bound NUMERIC(16, 4),
    upper_bound NUMERIC(16, 4),
    interval_coverage_pct NUMERIC(5, 2),
    CONSTRAINT uq_sf_point_step UNIQUE (forecast_run_id, step_index)
);
CREATE INDEX IF NOT EXISTS idx_sf_pts_run ON sales_forecast_points(forecast_run_id);
CREATE INDEX IF NOT EXISTS idx_sf_pts_outlet ON sales_forecast_points(outlet_id);
CREATE INDEX IF NOT EXISTS idx_sf_pts_date ON sales_forecast_points(target_period_date);

CREATE TABLE IF NOT EXISTS sales_forecast_model_results (
    id SERIAL PRIMARY KEY,
    forecast_run_id INTEGER NOT NULL REFERENCES sales_forecast_runs(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    model_name VARCHAR(80) NOT NULL,
    model_version VARCHAR(40) NOT NULL DEFAULT 'v1.0',
    model_family VARCHAR(30) NOT NULL DEFAULT 'baseline',
    status VARCHAR(40) NOT NULL DEFAULT 'evaluated',
    skip_reason TEXT,
    is_selected BOOLEAN NOT NULL DEFAULT FALSE,
    is_baseline BOOLEAN NOT NULL DEFAULT FALSE,
    params_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    backtest_folds INTEGER NOT NULL DEFAULT 0,
    backtest_samples INTEGER NOT NULL DEFAULT 0,
    training_window_json JSONB,
    validation_window_json JSONB,
    mae NUMERIC(16, 4),
    rmse NUMERIC(16, 4),
    mape_pct NUMERIC(12, 4),
    mape_zero_actuals_skipped INTEGER NOT NULL DEFAULT 0,
    smape_pct NUMERIC(12, 4),
    smape_zero_pairs_skipped INTEGER NOT NULL DEFAULT 0,
    forecast_bias NUMERIC(16, 4),
    evaluated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_sf_mr_run ON sales_forecast_model_results(forecast_run_id);
CREATE INDEX IF NOT EXISTS idx_sf_mr_outlet ON sales_forecast_model_results(outlet_id);
CREATE INDEX IF NOT EXISTS idx_sf_mr_model ON sales_forecast_model_results(model_name);

COMMIT;
