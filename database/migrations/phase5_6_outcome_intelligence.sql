-- Module 5, Phase 5.6: Recommendation Outcome Tracking & Business Impact Measurement
-- Additive, Idempotent Migration (84 -> 87 tables on Phase 5.5 baseline)
-- Adds 3 tables (namespaced to avoid colliding with Phase 4.8 `recommendation_outcomes`):
--   prescriptive_outcomes, prescriptive_outcome_observations, prescriptive_impact_assessments
--
-- Rollback (manual, drops Phase 5.6 tables cleanly in FK order):
--   DROP TABLE IF EXISTS prescriptive_impact_assessments;
--   DROP TABLE IF EXISTS prescriptive_outcome_observations;
--   DROP TABLE IF EXISTS prescriptive_outcomes;

BEGIN;

CREATE TABLE IF NOT EXISTS prescriptive_outcomes (
    id SERIAL PRIMARY KEY,
    outcome_uid VARCHAR(64) NOT NULL UNIQUE,
    recommendation_id INTEGER NOT NULL REFERENCES prescriptive_recommendations(id) ON DELETE CASCADE,
    network_region VARCHAR(50),
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    outcome_type VARCHAR(40) NOT NULL,
    window_label VARCHAR(30) NOT NULL DEFAULT 'initial',
    frequency VARCHAR(20) NOT NULL DEFAULT 'daily',
    baseline_start DATE NOT NULL,
    baseline_end DATE NOT NULL,
    followup_start DATE NOT NULL,
    followup_end DATE NOT NULL,
    metric_name VARCHAR(60) NOT NULL,
    metric_unit VARCHAR(30) NOT NULL,
    baseline_metric NUMERIC(16, 4),
    followup_metric NUMERIC(16, 4),
    absolute_change NUMERIC(16, 4),
    pct_change NUMERIC(12, 4),
    baseline_obs_count INTEGER NOT NULL DEFAULT 0,
    followup_obs_count INTEGER NOT NULL DEFAULT 0,
    expected_impact_json JSONB,
    observed_impact_json JSONB,
    impact_comparison_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    outcome_status VARCHAR(40) NOT NULL DEFAULT 'awaiting_follow_up',
    confidence_level VARCHAR(20) NOT NULL DEFAULT 'none',
    data_completeness_pct NUMERIC(6, 2) NOT NULL DEFAULT 0,
    missing_data_note TEXT,
    attribution_limitation TEXT NOT NULL,
    calculation_basis TEXT NOT NULL,
    is_causal_claim BOOLEAN NOT NULL DEFAULT FALSE,
    source_record_refs_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    last_evaluated_at TIMESTAMPTZ,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_presc_outcome_rec_window UNIQUE (recommendation_id, window_label)
);
CREATE INDEX IF NOT EXISTS idx_po_rec ON prescriptive_outcomes(recommendation_id);
CREATE INDEX IF NOT EXISTS idx_po_outlet ON prescriptive_outcomes(outlet_id);
CREATE INDEX IF NOT EXISTS idx_po_product ON prescriptive_outcomes(product_id);
CREATE INDEX IF NOT EXISTS idx_po_region ON prescriptive_outcomes(network_region);
CREATE INDEX IF NOT EXISTS idx_po_status ON prescriptive_outcomes(outcome_status);
CREATE INDEX IF NOT EXISTS idx_po_type ON prescriptive_outcomes(outcome_type);
CREATE INDEX IF NOT EXISTS idx_po_window ON prescriptive_outcomes(window_label);
CREATE INDEX IF NOT EXISTS idx_po_created ON prescriptive_outcomes(created_at);

CREATE TABLE IF NOT EXISTS prescriptive_outcome_observations (
    id SERIAL PRIMARY KEY,
    outcome_id INTEGER NOT NULL REFERENCES prescriptive_outcomes(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    observation_source VARCHAR(40) NOT NULL,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    metric_name VARCHAR(60) NOT NULL,
    metric_value NUMERIC(16, 4),
    metric_unit VARCHAR(30) NOT NULL,
    is_complete_period BOOLEAN NOT NULL DEFAULT TRUE,
    possible_censored_demand BOOLEAN NOT NULL DEFAULT FALSE,
    source_ref_type VARCHAR(40),
    source_ref_id INTEGER,
    note TEXT,
    recorded_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_presc_obs_dedup UNIQUE (outcome_id, period_start, observation_source, metric_name)
);
CREATE INDEX IF NOT EXISTS idx_poo_outcome ON prescriptive_outcome_observations(outcome_id);
CREATE INDEX IF NOT EXISTS idx_poo_outlet ON prescriptive_outcome_observations(outlet_id);
CREATE INDEX IF NOT EXISTS idx_poo_period ON prescriptive_outcome_observations(period_start);

CREATE TABLE IF NOT EXISTS prescriptive_impact_assessments (
    id SERIAL PRIMARY KEY,
    assessment_uid VARCHAR(64) NOT NULL UNIQUE,
    recommendation_id INTEGER NOT NULL REFERENCES prescriptive_recommendations(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    windows_evaluated INTEGER NOT NULL DEFAULT 0,
    windows_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    sustained_status VARCHAR(40) NOT NULL DEFAULT 'insufficient_history',
    reversal_detected BOOLEAN NOT NULL DEFAULT FALSE,
    repeated_weak_pattern BOOLEAN NOT NULL DEFAULT FALSE,
    advisory_feedback_note TEXT NOT NULL,
    missing_history_note TEXT,
    evaluated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    evaluated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_presc_impact_rec UNIQUE (recommendation_id)
);
CREATE INDEX IF NOT EXISTS idx_pia_outlet ON prescriptive_impact_assessments(outlet_id);
CREATE INDEX IF NOT EXISTS idx_pia_sustained ON prescriptive_impact_assessments(sustained_status);
CREATE INDEX IF NOT EXISTS idx_pia_evaluated ON prescriptive_impact_assessments(evaluated_at);

COMMIT;