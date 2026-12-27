-- Module 5, Phase 5.5: Prescriptive Intelligence & Business Scenario Planning
-- Additive, Idempotent Migration (81 -> 84 tables on Phase 5.4 baseline)
-- Adds 3 tables:
--   prescriptive_recommendations, scenario_simulations, recommendation_feedback
--
-- Rollback (manual, drops Phase 5.5 tables cleanly in FK order):
--   DROP TABLE IF EXISTS recommendation_feedback;
--   DROP TABLE IF EXISTS scenario_simulations;
--   DROP TABLE IF EXISTS prescriptive_recommendations;

BEGIN;

CREATE TABLE IF NOT EXISTS prescriptive_recommendations (
    id SERIAL PRIMARY KEY,
    recommendation_uid VARCHAR(64) NOT NULL UNIQUE,
    dedup_key VARCHAR(220) NOT NULL UNIQUE,
    category VARCHAR(40) NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    title VARCHAR(255) NOT NULL,
    description TEXT NOT NULL,
    recommended_action TEXT NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'generated',
    priority VARCHAR(20) NOT NULL DEFAULT 'medium',
    priority_score NUMERIC(5, 2) NOT NULL DEFAULT 0,
    priority_explanation TEXT NOT NULL,
    confidence_level VARCHAR(20) NOT NULL DEFAULT 'low',
    governance_status VARCHAR(30) NOT NULL DEFAULT 'insufficient_evidence',
    drift_detected BOOLEAN NOT NULL DEFAULT FALSE,
    expected_impact_json JSONB,
    impact_basis TEXT,
    evidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    assumptions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    uncertainty_note TEXT NOT NULL,
    missing_inputs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    supporting_forecast_type VARCHAR(30),
    supporting_forecast_id INTEGER,
    supporting_evaluation_id INTEGER REFERENCES forecast_actual_evaluations(id) ON DELETE SET NULL,
    supporting_governance_id INTEGER REFERENCES forecast_governance_decisions(id) ON DELETE SET NULL,
    supporting_risk_id INTEGER REFERENCES inventory_risk_assessments(id) ON DELETE SET NULL,
    rejection_reason TEXT,
    completion_notes TEXT,
    is_advisory_only BOOLEAN NOT NULL DEFAULT TRUE,
    review_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    reviewed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at TIMESTAMPTZ,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_pr_cat ON prescriptive_recommendations(category);
CREATE INDEX IF NOT EXISTS idx_pr_outlet ON prescriptive_recommendations(outlet_id);
CREATE INDEX IF NOT EXISTS idx_pr_product ON prescriptive_recommendations(product_id);
CREATE INDEX IF NOT EXISTS idx_pr_status ON prescriptive_recommendations(status);
CREATE INDEX IF NOT EXISTS idx_pr_priority ON prescriptive_recommendations(priority);
CREATE INDEX IF NOT EXISTS idx_pr_created ON prescriptive_recommendations(created_at);

CREATE TABLE IF NOT EXISTS scenario_simulations (
    id SERIAL PRIMARY KEY,
    simulation_uid VARCHAR(64) NOT NULL UNIQUE,
    scenario_type VARCHAR(30) NOT NULL,
    scenario_name VARCHAR(60) NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    baseline_ref_type VARCHAR(40) NOT NULL,
    baseline_ref_id INTEGER NOT NULL,
    assumptions_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    changed_inputs_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    baseline_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    scenario_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    points_comparison_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    uncertainty_note TEXT NOT NULL,
    is_simulation_only BOOLEAN NOT NULL DEFAULT TRUE,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_sc_sim_type ON scenario_simulations(scenario_type);
CREATE INDEX IF NOT EXISTS idx_sc_sim_outlet ON scenario_simulations(outlet_id);
CREATE INDEX IF NOT EXISTS idx_sc_sim_created ON scenario_simulations(created_at);

CREATE TABLE IF NOT EXISTS recommendation_feedback (
    id SERIAL PRIMARY KEY,
    recommendation_id INTEGER NOT NULL REFERENCES prescriptive_recommendations(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    rating INTEGER,
    comment TEXT NOT NULL,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_rec_fb_rec ON recommendation_feedback(recommendation_id);
CREATE INDEX IF NOT EXISTS idx_rec_fb_outlet ON recommendation_feedback(outlet_id);

COMMIT;
