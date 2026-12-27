-- Module 7, Phase 7.1: Multi-Agent Orchestration & Coordination
-- Additive, Idempotent Migration (91 -> 98 tables on Phase 6 integrated baseline)
-- Adds 7 tables:
--   orchestration_runs, orchestration_tasks, orchestration_task_dependencies,
--   orchestration_agent_executions, orchestration_results,
--   orchestration_conflicts, orchestration_state_transitions
--
-- Reuses existing agent_registry, agent_executions, and decision_audit_log.
--
-- Rollback (manual, drops Phase 7.1 tables cleanly in FK order):
--   DROP TABLE IF EXISTS orchestration_state_transitions;
--   DROP TABLE IF EXISTS orchestration_conflicts;
--   DROP TABLE IF EXISTS orchestration_results;
--   DROP TABLE IF EXISTS orchestration_agent_executions;
--   DROP TABLE IF EXISTS orchestration_task_dependencies;
--   DROP TABLE IF EXISTS orchestration_tasks;
--   DROP TABLE IF EXISTS orchestration_runs;

BEGIN;

CREATE TABLE IF NOT EXISTS orchestration_runs (
    id SERIAL PRIMARY KEY,
    run_uid VARCHAR(64) NOT NULL UNIQUE,
    correlation_id VARCHAR(64) NOT NULL,
    idempotency_key VARCHAR(120) UNIQUE,
    title VARCHAR(200) NOT NULL,
    objective TEXT NOT NULL,
    trigger_type VARCHAR(30) NOT NULL DEFAULT 'manual',
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    network_region VARCHAR(50),
    status VARCHAR(30) NOT NULL DEFAULT 'CREATED',
    priority VARCHAR(20) NOT NULL DEFAULT 'medium',
    max_concurrency INTEGER NOT NULL DEFAULT 3,
    max_retries INTEGER NOT NULL DEFAULT 2,
    default_timeout_seconds INTEGER NOT NULL DEFAULT 30,
    requires_human_review BOOLEAN NOT NULL DEFAULT FALSE,
    approval_required BOOLEAN NOT NULL DEFAULT FALSE,
    execution_plan_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    aggregated_result_json JSONB,
    error_summary TEXT,
    requested_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    cancelled_at TIMESTAMPTZ,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_orch_runs_uid ON orchestration_runs(run_uid);
CREATE INDEX IF NOT EXISTS idx_orch_runs_corr ON orchestration_runs(correlation_id);
CREATE INDEX IF NOT EXISTS idx_orch_runs_outlet ON orchestration_runs(outlet_id);
CREATE INDEX IF NOT EXISTS idx_orch_runs_region ON orchestration_runs(network_region);
CREATE INDEX IF NOT EXISTS idx_orch_runs_status ON orchestration_runs(status);
CREATE INDEX IF NOT EXISTS idx_orch_runs_requested_by ON orchestration_runs(requested_by);
CREATE INDEX IF NOT EXISTS idx_orch_runs_created ON orchestration_runs(created_at);
CREATE INDEX IF NOT EXISTS idx_orch_runs_status_created ON orchestration_runs(status, created_at);
CREATE INDEX IF NOT EXISTS idx_orch_runs_outlet_status ON orchestration_runs(outlet_id, status);

CREATE TABLE IF NOT EXISTS orchestration_tasks (
    id SERIAL PRIMARY KEY,
    task_uid VARCHAR(64) NOT NULL UNIQUE,
    run_id INTEGER NOT NULL REFERENCES orchestration_runs(id) ON DELETE CASCADE,
    task_key VARCHAR(80) NOT NULL,
    title VARCHAR(200) NOT NULL,
    task_type VARCHAR(60) NOT NULL,
    assigned_agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE RESTRICT,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    priority INTEGER NOT NULL DEFAULT 50,
    execution_order INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(30) NOT NULL DEFAULT 'PENDING',
    inputs_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    required_capabilities_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    timeout_seconds INTEGER NOT NULL DEFAULT 30,
    max_retries INTEGER NOT NULL DEFAULT 2,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    error_message TEXT,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_orch_task_run_key UNIQUE (run_id, task_key)
);
CREATE INDEX IF NOT EXISTS idx_orch_tasks_uid ON orchestration_tasks(task_uid);
CREATE INDEX IF NOT EXISTS idx_orch_tasks_run ON orchestration_tasks(run_id);
CREATE INDEX IF NOT EXISTS idx_orch_tasks_type ON orchestration_tasks(task_type);
CREATE INDEX IF NOT EXISTS idx_orch_tasks_agent ON orchestration_tasks(assigned_agent_key);
CREATE INDEX IF NOT EXISTS idx_orch_tasks_outlet ON orchestration_tasks(outlet_id);
CREATE INDEX IF NOT EXISTS idx_orch_tasks_status ON orchestration_tasks(status);
CREATE INDEX IF NOT EXISTS idx_orch_tasks_run_order ON orchestration_tasks(run_id, execution_order);
CREATE INDEX IF NOT EXISTS idx_orch_tasks_agent_status ON orchestration_tasks(assigned_agent_key, status);

CREATE TABLE IF NOT EXISTS orchestration_task_dependencies (
    id SERIAL PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES orchestration_runs(id) ON DELETE CASCADE,
    task_id INTEGER NOT NULL REFERENCES orchestration_tasks(id) ON DELETE CASCADE,
    depends_on_task_id INTEGER NOT NULL REFERENCES orchestration_tasks(id) ON DELETE CASCADE,
    dependency_type VARCHAR(20) NOT NULL DEFAULT 'required',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_orch_task_dep_edge UNIQUE (task_id, depends_on_task_id),
    CONSTRAINT chk_orch_task_dep_no_self CHECK (task_id <> depends_on_task_id)
);
CREATE INDEX IF NOT EXISTS idx_orch_task_deps_run ON orchestration_task_dependencies(run_id);
CREATE INDEX IF NOT EXISTS idx_orch_task_deps_task ON orchestration_task_dependencies(task_id);
CREATE INDEX IF NOT EXISTS idx_orch_task_deps_parent ON orchestration_task_dependencies(depends_on_task_id);

CREATE TABLE IF NOT EXISTS orchestration_agent_executions (
    id SERIAL PRIMARY KEY,
    execution_uid VARCHAR(64) NOT NULL UNIQUE,
    run_id INTEGER NOT NULL REFERENCES orchestration_runs(id) ON DELETE CASCADE,
    task_id INTEGER NOT NULL REFERENCES orchestration_tasks(id) ON DELETE CASCADE,
    agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE RESTRICT,
    agent_execution_id INTEGER REFERENCES agent_executions(id) ON DELETE SET NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    attempt INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(20) NOT NULL DEFAULT 'RUNNING',
    duration_ms NUMERIC(12, 2),
    raw_output_json JSONB,
    error_message TEXT,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ,
    CONSTRAINT uq_orch_agent_exec_task_attempt UNIQUE (task_id, attempt)
);
CREATE INDEX IF NOT EXISTS idx_orch_agent_exec_uid ON orchestration_agent_executions(execution_uid);
CREATE INDEX IF NOT EXISTS idx_orch_agent_exec_run ON orchestration_agent_executions(run_id);
CREATE INDEX IF NOT EXISTS idx_orch_agent_exec_task ON orchestration_agent_executions(task_id);
CREATE INDEX IF NOT EXISTS idx_orch_agent_exec_agent ON orchestration_agent_executions(agent_key);
CREATE INDEX IF NOT EXISTS idx_orch_agent_exec_aeid ON orchestration_agent_executions(agent_execution_id);
CREATE INDEX IF NOT EXISTS idx_orch_agent_exec_outlet ON orchestration_agent_executions(outlet_id);
CREATE INDEX IF NOT EXISTS idx_orch_agent_exec_status ON orchestration_agent_executions(status);
CREATE INDEX IF NOT EXISTS idx_orch_agent_exec_run_status ON orchestration_agent_executions(run_id, status);

CREATE TABLE IF NOT EXISTS orchestration_results (
    id SERIAL PRIMARY KEY,
    result_uid VARCHAR(64) NOT NULL UNIQUE,
    run_id INTEGER NOT NULL REFERENCES orchestration_runs(id) ON DELETE CASCADE,
    task_id INTEGER NOT NULL REFERENCES orchestration_tasks(id) ON DELETE CASCADE,
    agent_key VARCHAR(60) NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    validation_status VARCHAR(20) NOT NULL DEFAULT 'VALID',
    validation_errors_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    result_kind VARCHAR(30) NOT NULL DEFAULT 'fact',
    signal_direction VARCHAR(40) NOT NULL DEFAULT 'neutral',
    severity VARCHAR(20) NOT NULL DEFAULT 'info',
    summary TEXT NOT NULL,
    structured_data_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    confidence NUMERIC(5, 2),
    data_timestamp TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_orch_result_task UNIQUE (task_id)
);
CREATE INDEX IF NOT EXISTS idx_orch_results_uid ON orchestration_results(result_uid);
CREATE INDEX IF NOT EXISTS idx_orch_results_run ON orchestration_results(run_id);
CREATE INDEX IF NOT EXISTS idx_orch_results_agent ON orchestration_results(agent_key);
CREATE INDEX IF NOT EXISTS idx_orch_results_outlet ON orchestration_results(outlet_id);
CREATE INDEX IF NOT EXISTS idx_orch_results_valid ON orchestration_results(validation_status);
CREATE INDEX IF NOT EXISTS idx_orch_results_kind ON orchestration_results(result_kind);
CREATE INDEX IF NOT EXISTS idx_orch_results_sig ON orchestration_results(signal_direction);
CREATE INDEX IF NOT EXISTS idx_orch_results_run_valid ON orchestration_results(run_id, validation_status);

CREATE TABLE IF NOT EXISTS orchestration_conflicts (
    id SERIAL PRIMARY KEY,
    conflict_uid VARCHAR(64) NOT NULL UNIQUE,
    run_id INTEGER NOT NULL REFERENCES orchestration_runs(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    conflict_type VARCHAR(60) NOT NULL,
    severity VARCHAR(20) NOT NULL DEFAULT 'high',
    status VARCHAR(30) NOT NULL DEFAULT 'DETECTED',
    title VARCHAR(255) NOT NULL,
    description TEXT NOT NULL,
    involved_agents_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    involved_result_uids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    resolution_strategy VARCHAR(60),
    resolution_explanation TEXT,
    winning_result_uid VARCHAR(64),
    requires_human_review BOOLEAN NOT NULL DEFAULT FALSE,
    resolved_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_orch_conflicts_uid ON orchestration_conflicts(conflict_uid);
CREATE INDEX IF NOT EXISTS idx_orch_conflicts_run ON orchestration_conflicts(run_id);
CREATE INDEX IF NOT EXISTS idx_orch_conflicts_outlet ON orchestration_conflicts(outlet_id);
CREATE INDEX IF NOT EXISTS idx_orch_conflicts_type ON orchestration_conflicts(conflict_type);
CREATE INDEX IF NOT EXISTS idx_orch_conflicts_status ON orchestration_conflicts(status);
CREATE INDEX IF NOT EXISTS idx_orch_conflicts_run_status ON orchestration_conflicts(run_id, status);

CREATE TABLE IF NOT EXISTS orchestration_state_transitions (
    id SERIAL PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES orchestration_runs(id) ON DELETE CASCADE,
    from_state VARCHAR(30),
    to_state VARCHAR(30) NOT NULL,
    actor_type VARCHAR(30) NOT NULL DEFAULT 'system',
    actor_label VARCHAR(150) NOT NULL DEFAULT 'orchestration_coordinator',
    actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reason TEXT,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    transitioned_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_orch_trans_run ON orchestration_state_transitions(run_id);
CREATE INDEX IF NOT EXISTS idx_orch_trans_to_state ON orchestration_state_transitions(to_state);
CREATE INDEX IF NOT EXISTS idx_orch_trans_run_time ON orchestration_state_transitions(run_id, transitioned_at);

COMMIT;
