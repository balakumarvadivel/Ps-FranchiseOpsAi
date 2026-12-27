-- Module 5, Phase 5.1: Predictive Data Foundation
-- Additive, Idempotent Migration (67 -> 72 tables on Phase 4.8 baseline)
-- Adds 5 tables:
--   predictive_feature_definitions, predictive_datasets,
--   predictive_dataset_versions, predictive_data_quality_reports,
--   predictive_model_evaluations
--
-- Rollback (manual, drops Phase 5.1 tables cleanly in FK order):
--   DROP TABLE IF EXISTS predictive_model_evaluations;
--   DROP TABLE IF EXISTS predictive_data_quality_reports;
--   DROP TABLE IF EXISTS predictive_dataset_versions;
--   DROP TABLE IF EXISTS predictive_datasets;
--   DROP TABLE IF EXISTS predictive_feature_definitions;

BEGIN;

CREATE TABLE IF NOT EXISTS predictive_feature_definitions (
    id SERIAL PRIMARY KEY,
    feature_key VARCHAR(80) NOT NULL UNIQUE,
    name VARCHAR(160) NOT NULL,
    feature_group VARCHAR(40) NOT NULL,
    source_tables_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    aggregation_level VARCHAR(30) NOT NULL DEFAULT 'daily',
    value_type VARCHAR(30) NOT NULL DEFAULT 'numeric',
    availability_status VARCHAR(20) NOT NULL DEFAULT 'available',
    is_leakage_safe BOOLEAN NOT NULL DEFAULT TRUE,
    requires_future_source TEXT,
    formula_summary TEXT NOT NULL,
    description TEXT NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_pred_feat_group ON predictive_feature_definitions(feature_group);
CREATE INDEX IF NOT EXISTS idx_pred_feat_avail ON predictive_feature_definitions(availability_status);

CREATE TABLE IF NOT EXISTS predictive_datasets (
    id SERIAL PRIMARY KEY,
    dataset_key VARCHAR(120) NOT NULL UNIQUE,
    name VARCHAR(160) NOT NULL,
    description TEXT,
    scope_type VARCHAR(30) NOT NULL DEFAULT 'outlet',
    granularity VARCHAR(20) NOT NULL DEFAULT 'daily',
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_pred_ds_outlet ON predictive_datasets(outlet_id);
CREATE INDEX IF NOT EXISTS idx_pred_ds_product ON predictive_datasets(product_id);
CREATE INDEX IF NOT EXISTS idx_pred_ds_scope ON predictive_datasets(scope_type);

CREATE TABLE IF NOT EXISTS predictive_dataset_versions (
    id SERIAL PRIMARY KEY,
    version_uid VARCHAR(64) NOT NULL UNIQUE,
    dataset_id INTEGER NOT NULL REFERENCES predictive_datasets(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    granularity VARCHAR(20) NOT NULL DEFAULT 'daily',
    date_start DATE NOT NULL,
    date_end DATE NOT NULL,
    feature_keys_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    row_count INTEGER NOT NULL DEFAULT 0,
    source_row_count INTEGER NOT NULL DEFAULT 0,
    duplicate_rows_detected INTEGER NOT NULL DEFAULT 0,
    missing_date_count INTEGER NOT NULL DEFAULT 0,
    coverage_ratio NUMERIC(6, 4) NOT NULL DEFAULT 0,
    content_hash VARCHAR(64) NOT NULL,
    split_policy_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    train_count INTEGER NOT NULL DEFAULT 0,
    validation_count INTEGER NOT NULL DEFAULT 0,
    test_count INTEGER NOT NULL DEFAULT 0,
    train_range_json JSONB,
    validation_range_json JSONB,
    test_range_json JSONB,
    rows_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    status VARCHAR(30) NOT NULL DEFAULT 'ready',
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_pred_ds_ver UNIQUE (dataset_id, version_number)
);
CREATE INDEX IF NOT EXISTS idx_pred_dsv_dataset ON predictive_dataset_versions(dataset_id);
CREATE INDEX IF NOT EXISTS idx_pred_dsv_outlet ON predictive_dataset_versions(outlet_id);
CREATE INDEX IF NOT EXISTS idx_pred_dsv_hash ON predictive_dataset_versions(content_hash);
CREATE INDEX IF NOT EXISTS idx_pred_dsv_created ON predictive_dataset_versions(created_at);

CREATE TABLE IF NOT EXISTS predictive_data_quality_reports (
    id SERIAL PRIMARY KEY,
    report_uid VARCHAR(64) NOT NULL UNIQUE,
    dataset_version_id INTEGER REFERENCES predictive_dataset_versions(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    granularity VARCHAR(20) NOT NULL DEFAULT 'daily',
    date_start DATE NOT NULL,
    date_end DATE NOT NULL,
    overall_status VARCHAR(20) NOT NULL DEFAULT 'pass',
    quality_score NUMERIC(5, 2) NOT NULL DEFAULT 100,
    total_records_checked INTEGER NOT NULL DEFAULT 0,
    checks_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    issues_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_pred_dq_dsv ON predictive_data_quality_reports(dataset_version_id);
CREATE INDEX IF NOT EXISTS idx_pred_dq_outlet ON predictive_data_quality_reports(outlet_id);
CREATE INDEX IF NOT EXISTS idx_pred_dq_status ON predictive_data_quality_reports(overall_status);
CREATE INDEX IF NOT EXISTS idx_pred_dq_created ON predictive_data_quality_reports(created_at);

CREATE TABLE IF NOT EXISTS predictive_model_evaluations (
    id SERIAL PRIMARY KEY,
    evaluation_uid VARCHAR(64) NOT NULL UNIQUE,
    dataset_version_id INTEGER NOT NULL REFERENCES predictive_dataset_versions(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    model_identifier VARCHAR(80) NOT NULL,
    model_version VARCHAR(40) NOT NULL DEFAULT 'v1',
    training_period_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    evaluation_period_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    sample_count INTEGER NOT NULL,
    mae NUMERIC(16, 4) NOT NULL,
    rmse NUMERIC(16, 4) NOT NULL,
    mape_pct NUMERIC(12, 4),
    mape_zero_actuals_skipped INTEGER NOT NULL DEFAULT 0,
    smape_pct NUMERIC(12, 4),
    smape_zero_pairs_skipped INTEGER NOT NULL DEFAULT 0,
    forecast_bias NUMERIC(16, 4) NOT NULL,
    notes TEXT,
    evaluated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    evaluated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_pred_eval_dsv ON predictive_model_evaluations(dataset_version_id);
CREATE INDEX IF NOT EXISTS idx_pred_eval_outlet ON predictive_model_evaluations(outlet_id);
CREATE INDEX IF NOT EXISTS idx_pred_eval_model ON predictive_model_evaluations(model_identifier);
CREATE INDEX IF NOT EXISTS idx_pred_eval_time ON predictive_model_evaluations(evaluated_at);

COMMIT;
