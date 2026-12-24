-- Phase 4.3 Safe Additive Migration: Human Approval Engine
-- Preserves all existing data. No tables or columns dropped.
--
-- Rollback (if ever required):
--   DROP TABLE IF EXISTS approval_assignments;
--   DROP TABLE IF EXISTS approval_decisions;
--   DROP TABLE IF EXISTS approval_requests;
--   DROP TABLE IF EXISTS approval_policies;

BEGIN;

CREATE TABLE IF NOT EXISTS approval_policies (
    id                       SERIAL PRIMARY KEY,
    name                     VARCHAR(160) NOT NULL,
    description              TEXT,
    request_type             VARCHAR(60) NOT NULL,
    outlet_id                INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    minimum_amount           NUMERIC(14,2),
    maximum_amount           NUMERIC(14,2),
    risk_class               VARCHAR(30) NOT NULL DEFAULT 'approval_required',
    required_approval_levels INTEGER NOT NULL DEFAULT 1,
    approver_roles_json      JSONB NOT NULL,
    sla_hours                INTEGER NOT NULL DEFAULT 48,
    escalation_after_hours   INTEGER NOT NULL DEFAULT 168,
    is_active                BOOLEAN NOT NULL DEFAULT TRUE,
    version                  INTEGER NOT NULL DEFAULT 1,
    created_by               INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at               TIMESTAMPTZ DEFAULT now(),
    updated_at               TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_approval_policies_type ON approval_policies(request_type);
CREATE INDEX IF NOT EXISTS idx_approval_policies_outlet ON approval_policies(outlet_id);

CREATE TABLE IF NOT EXISTS approval_requests (
    id                         SERIAL PRIMARY KEY,
    request_number             VARCHAR(40) UNIQUE NOT NULL,
    title                      VARCHAR(255) NOT NULL,
    description                TEXT,
    request_type               VARCHAR(60) NOT NULL,
    recommendation_id          INTEGER REFERENCES recommendations(id) ON DELETE SET NULL,
    workflow_instance_id       INTEGER REFERENCES workflow_instances(id) ON DELETE SET NULL,
    workflow_step_execution_id INTEGER REFERENCES workflow_step_executions(id) ON DELETE SET NULL,
    requested_by               INTEGER REFERENCES users(id) ON DELETE SET NULL,
    outlet_id                  INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    correlation_id             VARCHAR(64),
    risk_class                 VARCHAR(30) NOT NULL DEFAULT 'approval_required',
    severity                   VARCHAR(20) NOT NULL DEFAULT 'medium',
    estimated_cost             NUMERIC(14,2),
    currency                   VARCHAR(10) NOT NULL DEFAULT 'INR',
    approval_policy_id         INTEGER REFERENCES approval_policies(id) ON DELETE SET NULL,
    policy_snapshot_json       JSONB,
    payload_snapshot_json      JSONB,
    status                     VARCHAR(30) NOT NULL DEFAULT 'draft',
    current_approval_level     INTEGER NOT NULL DEFAULT 1,
    required_approval_levels   INTEGER NOT NULL DEFAULT 1,
    idempotency_key            VARCHAR(160) UNIQUE,
    version                    INTEGER NOT NULL DEFAULT 1,
    due_at                     TIMESTAMPTZ,
    expires_at                 TIMESTAMPTZ,
    submitted_at               TIMESTAMPTZ,
    escalated_at               TIMESTAMPTZ,
    completed_at               TIMESTAMPTZ,
    created_at                 TIMESTAMPTZ DEFAULT now(),
    updated_at                 TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_approval_req_type ON approval_requests(request_type);
CREATE INDEX IF NOT EXISTS idx_approval_req_status ON approval_requests(status);
CREATE INDEX IF NOT EXISTS idx_approval_req_outlet ON approval_requests(outlet_id);
CREATE INDEX IF NOT EXISTS idx_approval_req_wf ON approval_requests(workflow_instance_id);
CREATE INDEX IF NOT EXISTS idx_approval_req_rec ON approval_requests(recommendation_id);
CREATE INDEX IF NOT EXISTS idx_approval_req_corr ON approval_requests(correlation_id);

CREATE TABLE IF NOT EXISTS approval_decisions (
    id                  SERIAL PRIMARY KEY,
    approval_request_id INTEGER NOT NULL REFERENCES approval_requests(id) ON DELETE CASCADE,
    approval_level      INTEGER NOT NULL,
    decision            VARCHAR(30) NOT NULL,
    decided_by          INTEGER REFERENCES users(id) ON DELETE SET NULL,
    comments            TEXT,
    previous_status     VARCHAR(30) NOT NULL,
    new_status          VARCHAR(30) NOT NULL,
    decided_at          TIMESTAMPTZ DEFAULT now(),
    CONSTRAINT uq_approval_decision_replay UNIQUE (approval_request_id, approval_level, decided_by, decision)
);
CREATE INDEX IF NOT EXISTS idx_approval_dec_req ON approval_decisions(approval_request_id);

CREATE TABLE IF NOT EXISTS approval_assignments (
    id                  SERIAL PRIMARY KEY,
    approval_request_id INTEGER NOT NULL REFERENCES approval_requests(id) ON DELETE CASCADE,
    approval_level      INTEGER NOT NULL,
    assigned_role       VARCHAR(50) NOT NULL,
    assigned_user_id    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    status              VARCHAR(20) NOT NULL DEFAULT 'active',
    assigned_by         INTEGER REFERENCES users(id) ON DELETE SET NULL,
    assigned_at         TIMESTAMPTZ DEFAULT now(),
    completed_at        TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_approval_assign_req ON approval_assignments(approval_request_id);
CREATE INDEX IF NOT EXISTS idx_approval_assign_user ON approval_assignments(assigned_user_id);

COMMIT;
