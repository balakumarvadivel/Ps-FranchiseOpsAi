-- Phase 4.2 Safe Additive Migration: Reusable Workflow Engine
-- Preserves all existing data. No tables or columns dropped.
--
-- Rollback (if ever required):
--   DROP TABLE IF EXISTS workflow_step_executions;
--   DROP TABLE IF EXISTS workflow_instances;
--   DROP TABLE IF EXISTS workflow_steps;
--   DROP TABLE IF EXISTS workflow_definitions;

BEGIN;

CREATE TABLE IF NOT EXISTS workflow_definitions (
    id                 SERIAL PRIMARY KEY,
    key                VARCHAR(80) NOT NULL,
    name               VARCHAR(160) NOT NULL,
    description        TEXT,
    version            INTEGER NOT NULL DEFAULT 1,
    category           VARCHAR(60) NOT NULL DEFAULT 'operations',
    configuration_json JSONB,
    is_active          BOOLEAN NOT NULL DEFAULT TRUE,
    created_by         INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at         TIMESTAMPTZ DEFAULT now(),
    updated_at         TIMESTAMPTZ DEFAULT now(),
    CONSTRAINT uq_wf_def_key_version UNIQUE (key, version)
);
CREATE INDEX IF NOT EXISTS idx_wf_def_key ON workflow_definitions(key);
CREATE INDEX IF NOT EXISTS idx_wf_def_category ON workflow_definitions(category);

CREATE TABLE IF NOT EXISTS workflow_steps (
    id                     SERIAL PRIMARY KEY,
    workflow_definition_id INTEGER NOT NULL REFERENCES workflow_definitions(id) ON DELETE CASCADE,
    step_key               VARCHAR(80) NOT NULL,
    name                   VARCHAR(160) NOT NULL,
    step_type              VARCHAR(50) NOT NULL,
    configuration_json     JSONB,
    sequence               INTEGER NOT NULL DEFAULT 1,
    timeout_seconds        INTEGER NOT NULL DEFAULT 30,
    retry_limit            INTEGER NOT NULL DEFAULT 1,
    next_step_key          VARCHAR(80),
    CONSTRAINT uq_wf_step_def_key UNIQUE (workflow_definition_id, step_key)
);
CREATE INDEX IF NOT EXISTS idx_wf_steps_def ON workflow_steps(workflow_definition_id);

CREATE TABLE IF NOT EXISTS workflow_instances (
    id                     SERIAL PRIMARY KEY,
    workflow_definition_id INTEGER NOT NULL REFERENCES workflow_definitions(id) ON DELETE RESTRICT,
    recommendation_id      INTEGER REFERENCES recommendations(id) ON DELETE SET NULL,
    outlet_id              INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    correlation_id         VARCHAR(64) NOT NULL,
    idempotency_key        VARCHAR(160) UNIQUE,
    initiated_by           INTEGER REFERENCES users(id) ON DELETE SET NULL,
    status                 VARCHAR(20) NOT NULL DEFAULT 'draft',
    current_step           VARCHAR(80),
    input_data_json        JSONB,
    result_data_json       JSONB,
    error_details          TEXT,
    version                INTEGER NOT NULL DEFAULT 1,
    started_at             TIMESTAMPTZ,
    completed_at           TIMESTAMPTZ,
    paused_at              TIMESTAMPTZ,
    expires_at             TIMESTAMPTZ,
    created_at             TIMESTAMPTZ DEFAULT now(),
    updated_at             TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_wf_inst_def ON workflow_instances(workflow_definition_id);
CREATE INDEX IF NOT EXISTS idx_wf_inst_rec ON workflow_instances(recommendation_id);
CREATE INDEX IF NOT EXISTS idx_wf_inst_outlet ON workflow_instances(outlet_id);
CREATE INDEX IF NOT EXISTS idx_wf_inst_corr ON workflow_instances(correlation_id);
CREATE INDEX IF NOT EXISTS idx_wf_inst_status ON workflow_instances(status);

CREATE TABLE IF NOT EXISTS workflow_step_executions (
    id                   SERIAL PRIMARY KEY,
    workflow_instance_id INTEGER NOT NULL REFERENCES workflow_instances(id) ON DELETE CASCADE,
    workflow_step_id     INTEGER NOT NULL REFERENCES workflow_steps(id) ON DELETE CASCADE,
    step_key             VARCHAR(80) NOT NULL,
    status               VARCHAR(20) NOT NULL DEFAULT 'pending',
    attempt_number       INTEGER NOT NULL DEFAULT 1,
    input_data_json      JSONB,
    output_data_json     JSONB,
    error_details        TEXT,
    started_at           TIMESTAMPTZ,
    completed_at         TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_wf_step_exec_inst ON workflow_step_executions(workflow_instance_id);
CREATE INDEX IF NOT EXISTS idx_wf_step_exec_step ON workflow_step_executions(workflow_step_id);

COMMIT;
