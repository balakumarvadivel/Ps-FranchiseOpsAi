-- Module 5, Phase 5.3: Inventory Demand Prediction & Stockout Risk Intelligence
-- Additive, Idempotent Migration (75 -> 78 tables on Phase 5.2 baseline)
-- Adds 3 tables:
--   inventory_demand_forecast_runs, inventory_demand_forecast_points,
--   inventory_risk_assessments
--
-- Rollback (manual, drops Phase 5.3 tables cleanly in FK order):
--   DROP TABLE IF EXISTS inventory_risk_assessments;
--   DROP TABLE IF EXISTS inventory_demand_forecast_points;
--   DROP TABLE IF EXISTS inventory_demand_forecast_runs;

BEGIN;

CREATE TABLE IF NOT EXISTS inventory_demand_forecast_runs (
    id SERIAL PRIMARY KEY,
    demand_uid VARCHAR(64) NOT NULL UNIQUE,
    idempotency_key VARCHAR(160) UNIQUE,
    outlet_id INTEGER NOT NULL REFERENCES outlets(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    frequency VARCHAR(20) NOT NULL DEFAULT 'daily',
    horizon INTEGER NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'completed',
    status_reason TEXT,
    selected_model VARCHAR(80),
    selected_model_version VARCHAR(40),
    selection_method VARCHAR(50) NOT NULL DEFAULT 'expanding_window_backtest',
    is_baseline_fallback BOOLEAN NOT NULL DEFAULT FALSE,
    is_intermittent BOOLEAN NOT NULL DEFAULT FALSE,
    zero_demand_ratio NUMERIC(6, 4) NOT NULL DEFAULT 0,
    possible_censored_demand BOOLEAN NOT NULL DEFAULT TRUE,
    censored_demand_note TEXT,
    training_start DATE,
    training_end DATE,
    training_periods INTEGER NOT NULL DEFAULT 0,
    observed_active_periods INTEGER NOT NULL DEFAULT 0,
    zero_demand_periods INTEGER NOT NULL DEFAULT 0,
    missing_calendar_periods INTEGER NOT NULL DEFAULT 0,
    invalid_rows_excluded INTEGER NOT NULL DEFAULT 0,
    duplicate_rows_excluded INTEGER NOT NULL DEFAULT 0,
    total_forecast_demand NUMERIC(16, 4),
    mae NUMERIC(16, 4),
    rmse NUMERIC(16, 4),
    mape_pct NUMERIC(12, 4),
    smape_pct NUMERIC(12, 4),
    forecast_bias NUMERIC(16, 4),
    model_comparison_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    historical_tail_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_idf_runs_outlet ON inventory_demand_forecast_runs(outlet_id);
CREATE INDEX IF NOT EXISTS idx_idf_runs_product ON inventory_demand_forecast_runs(product_id);
CREATE INDEX IF NOT EXISTS idx_idf_runs_outlet_prod ON inventory_demand_forecast_runs(outlet_id, product_id);
CREATE INDEX IF NOT EXISTS idx_idf_runs_status ON inventory_demand_forecast_runs(status);
CREATE INDEX IF NOT EXISTS idx_idf_runs_created ON inventory_demand_forecast_runs(created_at);

CREATE TABLE IF NOT EXISTS inventory_demand_forecast_points (
    id SERIAL PRIMARY KEY,
    demand_run_id INTEGER NOT NULL REFERENCES inventory_demand_forecast_runs(id) ON DELETE CASCADE,
    outlet_id INTEGER NOT NULL REFERENCES outlets(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    step_index INTEGER NOT NULL,
    target_period_date DATE NOT NULL,
    predicted_demand NUMERIC(16, 4) NOT NULL,
    raw_predicted_demand NUMERIC(16, 4) NOT NULL,
    was_clipped BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT uq_idf_point_step UNIQUE (demand_run_id, step_index)
);
CREATE INDEX IF NOT EXISTS idx_idf_pts_run ON inventory_demand_forecast_points(demand_run_id);
CREATE INDEX IF NOT EXISTS idx_idf_pts_outlet ON inventory_demand_forecast_points(outlet_id);
CREATE INDEX IF NOT EXISTS idx_idf_pts_date ON inventory_demand_forecast_points(target_period_date);

CREATE TABLE IF NOT EXISTS inventory_risk_assessments (
    id SERIAL PRIMARY KEY,
    assessment_uid VARCHAR(64) NOT NULL UNIQUE,
    demand_run_id INTEGER NOT NULL REFERENCES inventory_demand_forecast_runs(id) ON DELETE CASCADE,
    outlet_id INTEGER NOT NULL REFERENCES outlets(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    current_stock INTEGER NOT NULL,
    reorder_level INTEGER NOT NULL DEFAULT 0,
    forecast_horizon_demand NUMERIC(16, 4),
    avg_daily_demand NUMERIC(16, 4),
    estimated_days_of_cover NUMERIC(12, 2),
    expected_depletion_date DATE,
    stockout_risk_category VARCHAR(20) NOT NULL DEFAULT 'unknown',
    suggested_replenishment_qty INTEGER,
    replenishment_basis TEXT NOT NULL,
    lead_time_days_used INTEGER,
    safety_stock_used INTEGER,
    is_advisory_only BOOLEAN NOT NULL DEFAULT TRUE,
    assumptions_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_inv_risk_run ON inventory_risk_assessments(demand_run_id);
CREATE INDEX IF NOT EXISTS idx_inv_risk_outlet ON inventory_risk_assessments(outlet_id);
CREATE INDEX IF NOT EXISTS idx_inv_risk_prod ON inventory_risk_assessments(product_id);
CREATE INDEX IF NOT EXISTS idx_inv_risk_cat ON inventory_risk_assessments(stockout_risk_category);
CREATE INDEX IF NOT EXISTS idx_inv_risk_created ON inventory_risk_assessments(created_at);

COMMIT;
