-- Phase 4.8: Advanced Agent Intelligence, Multi-Agent Collaboration,
-- Decision Intelligence & Controlled Autonomy (Additive, Idempotent)
-- Adds 10 tables (57 -> 67):
--   agent_investigations, investigation_tasks, agent_findings,
--   investigation_evidence, investigation_conflicts, decision_reports,
--   recommendation_outcomes, autonomy_policies, autonomy_emergency_switches,
--   llm_call_ledger
--
-- Rollback (manual, drops Phase 4.8 tables cleanly in FK order):
--   DROP TABLE IF EXISTS llm_call_ledger;
--   DROP TABLE IF EXISTS autonomy_emergency_switches;
--   DROP TABLE IF EXISTS autonomy_policies;
--   DROP TABLE IF EXISTS recommendation_outcomes;
--   DROP TABLE IF EXISTS decision_reports;
--   DROP TABLE IF EXISTS investigation_conflicts;
--   DROP TABLE IF EXISTS investigation_evidence;
--   DROP TABLE IF EXISTS agent_findings;
--   DROP TABLE IF EXISTS investigation_tasks;
--   DROP TABLE IF EXISTS agent_investigations;

BEGIN;

CREATE TABLE IF NOT EXISTS agent_investigations (
    id SERIAL PRIMARY KEY,
    investigation_id VARCHAR(64) NOT NULL UNIQUE,
    correlation_id VARCHAR(64) NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    initiator_agent VARCHAR(60) NOT NULL,
    objective TEXT NOT NULL,
    trigger_type VARCHAR(30) NOT NULL DEFAULT 'manual',
    trigger_event_id VARCHAR(64),
    status VARCHAR(30) NOT NULL DEFAULT 'pending',
    reasoning_mode VARCHAR(30) NOT NULL DEFAULT 'deterministic',
    time_window_start TIMESTAMPTZ,
    time_window_end TIMESTAMPTZ,
    allowed_outlet_ids_json JSONB,
    data_completeness NUMERIC(5, 2),
    execution_budget_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    summary TEXT,
    error_message TEXT,
    max_depth INTEGER NOT NULL DEFAULT 2,
    max_tasks INTEGER NOT NULL DEFAULT 12,
    version INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_agent_inv_corr ON agent_investigations(correlation_id);
CREATE INDEX IF NOT EXISTS idx_agent_inv_outlet ON agent_investigations(outlet_id);
CREATE INDEX IF NOT EXISTS idx_agent_inv_initiator ON agent_investigations(initiator_agent);
CREATE INDEX IF NOT EXISTS idx_agent_inv_status ON agent_investigations(status);
CREATE INDEX IF NOT EXISTS idx_agent_inv_created ON agent_investigations(created_at);

CREATE TABLE IF NOT EXISTS investigation_tasks (
    id SERIAL PRIMARY KEY,
    task_id VARCHAR(64) NOT NULL UNIQUE,
    investigation_id INTEGER NOT NULL REFERENCES agent_investigations(id) ON DELETE CASCADE,
    parent_task_id INTEGER REFERENCES investigation_tasks(id) ON DELETE SET NULL,
    assigned_agent VARCHAR(60) NOT NULL,
    objective TEXT NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    depth INTEGER NOT NULL DEFAULT 0,
    dedup_key VARCHAR(160) NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'pending',
    time_window_start TIMESTAMPTZ,
    time_window_end TIMESTAMPTZ,
    deadline_at TIMESTAMPTZ,
    execution_budget_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    result_summary TEXT,
    error_message TEXT,
    execution_id INTEGER REFERENCES agent_executions(id) ON DELETE SET NULL,
    duration_ms NUMERIC(12, 2) NOT NULL DEFAULT 0,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_inv_task_dedup UNIQUE (investigation_id, dedup_key)
);
CREATE INDEX IF NOT EXISTS idx_inv_task_inv ON investigation_tasks(investigation_id);
CREATE INDEX IF NOT EXISTS idx_inv_task_agent ON investigation_tasks(assigned_agent);
CREATE INDEX IF NOT EXISTS idx_inv_task_outlet ON investigation_tasks(outlet_id);
CREATE INDEX IF NOT EXISTS idx_inv_task_dedup ON investigation_tasks(dedup_key);
CREATE INDEX IF NOT EXISTS idx_inv_task_status ON investigation_tasks(status);

CREATE TABLE IF NOT EXISTS agent_findings (
    id SERIAL PRIMARY KEY,
    finding_id VARCHAR(64) NOT NULL UNIQUE,
    investigation_id INTEGER NOT NULL REFERENCES agent_investigations(id) ON DELETE CASCADE,
    task_id INTEGER REFERENCES investigation_tasks(id) ON DELETE SET NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    agent_key VARCHAR(60) NOT NULL,
    domain VARCHAR(40) NOT NULL,
    finding_type VARCHAR(80) NOT NULL,
    severity VARCHAR(20) NOT NULL DEFAULT 'info',
    summary TEXT NOT NULL,
    metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    hypotheses_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    confidence NUMERIC(5, 2),
    confidence_kind VARCHAR(30),
    data_completeness NUMERIC(5, 2),
    analysis_method VARCHAR(60) NOT NULL,
    execution_id INTEGER REFERENCES agent_executions(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_finding_inv ON agent_findings(investigation_id);
CREATE INDEX IF NOT EXISTS idx_finding_outlet ON agent_findings(outlet_id);
CREATE INDEX IF NOT EXISTS idx_finding_agent ON agent_findings(agent_key);
CREATE INDEX IF NOT EXISTS idx_finding_domain ON agent_findings(domain);
CREATE INDEX IF NOT EXISTS idx_finding_type ON agent_findings(finding_type);
CREATE INDEX IF NOT EXISTS idx_finding_sev ON agent_findings(severity);
CREATE INDEX IF NOT EXISTS idx_finding_created ON agent_findings(created_at);
CREATE INDEX IF NOT EXISTS idx_finding_inv_agent ON agent_findings(investigation_id, agent_key);

CREATE TABLE IF NOT EXISTS investigation_evidence (
    id SERIAL PRIMARY KEY,
    evidence_id VARCHAR(64) NOT NULL UNIQUE,
    investigation_id INTEGER NOT NULL REFERENCES agent_investigations(id) ON DELETE CASCADE,
    finding_id INTEGER REFERENCES agent_findings(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    source_table VARCHAR(80) NOT NULL,
    source_record_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    observation_start TIMESTAMPTZ,
    observation_end TIMESTAMPTZ,
    measured_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    metric_name VARCHAR(100) NOT NULL,
    metric_value_json JSONB,
    calculation_method VARCHAR(120) NOT NULL,
    producing_agent VARCHAR(60) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_inv_ev_inv ON investigation_evidence(investigation_id);
CREATE INDEX IF NOT EXISTS idx_inv_ev_finding ON investigation_evidence(finding_id);
CREATE INDEX IF NOT EXISTS idx_inv_ev_outlet ON investigation_evidence(outlet_id);
CREATE INDEX IF NOT EXISTS idx_inv_ev_metric ON investigation_evidence(metric_name);
CREATE INDEX IF NOT EXISTS idx_inv_ev_agent ON investigation_evidence(producing_agent);

CREATE TABLE IF NOT EXISTS investigation_conflicts (
    id SERIAL PRIMARY KEY,
    conflict_id VARCHAR(64) NOT NULL UNIQUE,
    investigation_id INTEGER NOT NULL REFERENCES agent_investigations(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    conflict_type VARCHAR(80) NOT NULL,
    severity VARCHAR(20) NOT NULL DEFAULT 'high',
    finding_a_id INTEGER NOT NULL REFERENCES agent_findings(id) ON DELETE CASCADE,
    finding_b_id INTEGER NOT NULL REFERENCES agent_findings(id) ON DELETE CASCADE,
    agent_a VARCHAR(60) NOT NULL,
    agent_b VARCHAR(60) NOT NULL,
    description TEXT NOT NULL,
    resolution_status VARCHAR(30) NOT NULL DEFAULT 'resolved',
    resolution_rule VARCHAR(120) NOT NULL,
    resolution_rationale TEXT NOT NULL,
    blocked_action_type VARCHAR(80),
    suggested_alternative TEXT,
    evidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    resolved_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_inv_conf_inv ON investigation_conflicts(investigation_id);
CREATE INDEX IF NOT EXISTS idx_inv_conf_outlet ON investigation_conflicts(outlet_id);
CREATE INDEX IF NOT EXISTS idx_inv_conf_type ON investigation_conflicts(conflict_type);

CREATE TABLE IF NOT EXISTS decision_reports (
    id SERIAL PRIMARY KEY,
    report_id VARCHAR(64) NOT NULL UNIQUE,
    investigation_id INTEGER NOT NULL REFERENCES agent_investigations(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    correlation_id VARCHAR(64) NOT NULL,
    business_problem TEXT NOT NULL,
    supporting_evidence_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    findings_by_agent_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    conflicts_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    proposed_decisions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    alternatives_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    impact_scenarios_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    assumptions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    risks_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    uncertainty_notes TEXT,
    evidence_quality_score NUMERIC(5, 2),
    required_approvals_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    reasoning_mode VARCHAR(30) NOT NULL DEFAULT 'deterministic',
    status VARCHAR(30) NOT NULL DEFAULT 'generated',
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_dec_rep_inv ON decision_reports(investigation_id);
CREATE INDEX IF NOT EXISTS idx_dec_rep_outlet ON decision_reports(outlet_id);
CREATE INDEX IF NOT EXISTS idx_dec_rep_corr ON decision_reports(correlation_id);
CREATE INDEX IF NOT EXISTS idx_dec_rep_status ON decision_reports(status);
CREATE INDEX IF NOT EXISTS idx_dec_rep_created ON decision_reports(created_at);

CREATE TABLE IF NOT EXISTS recommendation_outcomes (
    id SERIAL PRIMARY KEY,
    recommendation_id INTEGER NOT NULL REFERENCES recommendations(id) ON DELETE CASCADE,
    investigation_id INTEGER REFERENCES agent_investigations(id) ON DELETE SET NULL,
    decision_report_id INTEGER REFERENCES decision_reports(id) ON DELETE SET NULL,
    action_record_id INTEGER REFERENCES action_records(id) ON DELETE SET NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    metric_name VARCHAR(80) NOT NULL,
    evaluation_horizon_days INTEGER NOT NULL DEFAULT 14,
    outcome_status VARCHAR(40) NOT NULL DEFAULT 'pending_implementation',
    implemented_at TIMESTAMPTZ,
    evaluation_due_at TIMESTAMPTZ,
    evaluated_at TIMESTAMPTZ,
    baseline_value NUMERIC(16, 4),
    followup_value NUMERIC(16, 4),
    observed_delta NUMERIC(16, 4),
    observed_delta_pct NUMERIC(10, 2),
    attribution_label VARCHAR(60) NOT NULL DEFAULT 'insufficient_evidence_for_attribution',
    confounders_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    notes TEXT,
    rule_version VARCHAR(30) NOT NULL DEFAULT 'v1.0',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_rec_out_rec ON recommendation_outcomes(recommendation_id);
CREATE INDEX IF NOT EXISTS idx_rec_out_inv ON recommendation_outcomes(investigation_id);
CREATE INDEX IF NOT EXISTS idx_rec_out_outlet ON recommendation_outcomes(outlet_id);
CREATE INDEX IF NOT EXISTS idx_rec_out_status ON recommendation_outcomes(outcome_status);

CREATE TABLE IF NOT EXISTS autonomy_policies (
    id SERIAL PRIMARY KEY,
    policy_key VARCHAR(80) NOT NULL UNIQUE,
    name VARCHAR(160) NOT NULL,
    description TEXT,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    action_type VARCHAR(80) NOT NULL,
    risk_category VARCHAR(30) NOT NULL DEFAULT 'high',
    autonomy_level VARCHAR(30) NOT NULL DEFAULT 'approval_required',
    requires_approval BOOLEAN NOT NULL DEFAULT TRUE,
    is_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    conditions_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    limits_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    expires_at TIMESTAMPTZ,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_auto_pol_outlet ON autonomy_policies(outlet_id);
CREATE INDEX IF NOT EXISTS idx_auto_pol_action ON autonomy_policies(action_type);

CREATE TABLE IF NOT EXISTS autonomy_emergency_switches (
    id SERIAL PRIMARY KEY,
    switch_key VARCHAR(60) NOT NULL UNIQUE,
    is_halted BOOLEAN NOT NULL DEFAULT FALSE,
    reason TEXT,
    updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS llm_call_ledger (
    id SERIAL PRIMARY KEY,
    call_id VARCHAR(64) NOT NULL UNIQUE,
    investigation_id INTEGER REFERENCES agent_investigations(id) ON DELETE SET NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    provider_name VARCHAR(60) NOT NULL,
    model_name VARCHAR(80) NOT NULL,
    mode VARCHAR(30) NOT NULL,
    purpose VARCHAR(80) NOT NULL,
    status VARCHAR(30) NOT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd NUMERIC(10, 6) NOT NULL DEFAULT 0,
    latency_ms NUMERIC(12, 2) NOT NULL DEFAULT 0,
    error_code VARCHAR(60),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_llm_ledger_inv ON llm_call_ledger(investigation_id);
CREATE INDEX IF NOT EXISTS idx_llm_ledger_outlet ON llm_call_ledger(outlet_id);
CREATE INDEX IF NOT EXISTS idx_llm_ledger_created ON llm_call_ledger(created_at);

INSERT INTO autonomy_emergency_switches (switch_key, is_halted, reason)
VALUES ('global', FALSE, 'Default inactive emergency stop switch (AUTONOMY_MODE remains advisory by default).')
ON CONFLICT (switch_key) DO NOTHING;

COMMIT;
