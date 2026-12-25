-- Phase 4.4 Safe Additive Migration: Safe Action Execution Engine
-- Preserves all existing data. No tables or columns dropped.
--
-- Rollback (if ever required):
--   DROP TABLE IF EXISTS purchase_order_drafts;
--   DROP TABLE IF EXISTS action_execution_logs;
--   DROP TABLE IF EXISTS action_executions;
--   DROP TABLE IF EXISTS action_records;

BEGIN;

CREATE TABLE IF NOT EXISTS action_records (
    id                                SERIAL PRIMARY KEY,
    outlet_id                         INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    action_type                       VARCHAR(60) NOT NULL,
    title                             VARCHAR(255) NOT NULL,
    description                       TEXT,
    source_recommendation_id          INTEGER REFERENCES recommendations(id) ON DELETE SET NULL,
    source_workflow_instance_id       INTEGER REFERENCES workflow_instances(id) ON DELETE SET NULL,
    source_workflow_step_execution_id INTEGER REFERENCES workflow_step_executions(id) ON DELETE SET NULL,
    approval_request_id               INTEGER REFERENCES approval_requests(id) ON DELETE SET NULL,
    requester_id                      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    correlation_id                    VARCHAR(64) NOT NULL,
    status                            VARCHAR(30) NOT NULL DEFAULT 'draft',
    risk_class                        VARCHAR(20) NOT NULL DEFAULT 'medium',
    requires_approval                 BOOLEAN NOT NULL DEFAULT TRUE,
    estimated_cost                    NUMERIC(14,2),
    payload_json                      JSONB NOT NULL,
    payload_hash                      VARCHAR(64) NOT NULL,
    policy_snapshot_json              JSONB,
    approval_snapshot_json            JSONB,
    compensation_data_json            JSONB,
    manual_intervention_required      BOOLEAN NOT NULL DEFAULT FALSE,
    manual_intervention_reason        TEXT,
    idempotency_key                   VARCHAR(160) UNIQUE,
    version                           INTEGER NOT NULL DEFAULT 1,
    approved_at                       TIMESTAMPTZ,
    started_at                        TIMESTAMPTZ,
    completed_at                      TIMESTAMPTZ,
    expires_at                        TIMESTAMPTZ,
    created_at                        TIMESTAMPTZ DEFAULT now(),
    updated_at                        TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_action_rec_outlet ON action_records(outlet_id);
CREATE INDEX IF NOT EXISTS idx_action_rec_type ON action_records(action_type);
CREATE INDEX IF NOT EXISTS idx_action_rec_status ON action_records(status);
CREATE INDEX IF NOT EXISTS idx_action_rec_hash ON action_records(payload_hash);
CREATE INDEX IF NOT EXISTS idx_action_rec_corr ON action_records(correlation_id);
CREATE INDEX IF NOT EXISTS idx_action_rec_wf ON action_records(source_workflow_instance_id);
CREATE INDEX IF NOT EXISTS idx_action_rec_apr ON action_records(approval_request_id);
CREATE INDEX IF NOT EXISTS idx_action_rec_src_rec ON action_records(source_recommendation_id);

CREATE TABLE IF NOT EXISTS action_executions (
    id                       SERIAL PRIMARY KEY,
    action_id                INTEGER NOT NULL REFERENCES action_records(id) ON DELETE CASCADE,
    attempt_number           INTEGER NOT NULL DEFAULT 1,
    executor_type            VARCHAR(30) NOT NULL DEFAULT 'execute',
    execution_status         VARCHAR(30) NOT NULL DEFAULT 'running',
    input_snapshot_json      JSONB,
    result_json              JSONB,
    verification_result_json JSONB,
    error_code               VARCHAR(60),
    error_details            TEXT,
    worker_id                VARCHAR(64) NOT NULL,
    idempotency_ref          VARCHAR(160),
    duration_ms              NUMERIC(12,2) NOT NULL DEFAULT 0,
    compensation_ref_id      INTEGER REFERENCES action_executions(id) ON DELETE SET NULL,
    started_at               TIMESTAMPTZ DEFAULT now(),
    completed_at             TIMESTAMPTZ,
    CONSTRAINT uq_action_exec_attempt UNIQUE (action_id, attempt_number, executor_type)
);
CREATE INDEX IF NOT EXISTS idx_action_exec_action ON action_executions(action_id);

CREATE TABLE IF NOT EXISTS action_execution_logs (
    id            SERIAL PRIMARY KEY,
    action_id     INTEGER NOT NULL REFERENCES action_records(id) ON DELETE CASCADE,
    execution_id  INTEGER REFERENCES action_executions(id) ON DELETE SET NULL,
    event_name    VARCHAR(80) NOT NULL,
    actor_type    VARCHAR(20) NOT NULL DEFAULT 'system',
    actor_label   VARCHAR(150) NOT NULL,
    message       TEXT NOT NULL,
    metadata_json JSONB,
    created_at    TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_action_logs_action ON action_execution_logs(action_id);
CREATE INDEX IF NOT EXISTS idx_action_logs_event ON action_execution_logs(event_name);

CREATE TABLE IF NOT EXISTS purchase_order_drafts (
    id                         SERIAL PRIMARY KEY,
    po_number                  VARCHAR(40) UNIQUE NOT NULL,
    outlet_id                  INTEGER NOT NULL REFERENCES outlets(id) ON DELETE CASCADE,
    supplier_id                INTEGER REFERENCES suppliers(id) ON DELETE SET NULL,
    action_record_id           INTEGER REFERENCES action_records(id) ON DELETE SET NULL,
    workflow_instance_id       INTEGER REFERENCES workflow_instances(id) ON DELETE SET NULL,
    status                     VARCHAR(40) NOT NULL DEFAULT 'draft_approved_internal',
    currency                   VARCHAR(10) NOT NULL DEFAULT 'INR',
    total_cost                 NUMERIC(14,2) NOT NULL DEFAULT 0,
    items_json                 JSONB NOT NULL,
    notes                      TEXT,
    external_submission_status VARCHAR(40) NOT NULL DEFAULT 'not_connected',
    created_by                 INTEGER REFERENCES users(id) ON DELETE SET NULL,
    approved_by_request_id     INTEGER REFERENCES approval_requests(id) ON DELETE SET NULL,
    created_at                 TIMESTAMPTZ DEFAULT now(),
    updated_at                 TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_po_drafts_outlet ON purchase_order_drafts(outlet_id);
CREATE INDEX IF NOT EXISTS idx_po_drafts_action ON purchase_order_drafts(action_record_id);

COMMIT;
