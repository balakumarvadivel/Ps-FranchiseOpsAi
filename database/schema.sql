-- =====================================================================
-- FranchiseOps AI — PostgreSQL Schema
-- Run: psql -U postgres -d franchiseops -f schema.sql
-- =====================================================================

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ---------------------------------------------------------------------
-- ROLES, PERMISSIONS & USERS (Authentication)
-- ---------------------------------------------------------------------
CREATE TABLE roles (
    id              SERIAL PRIMARY KEY,
    name            VARCHAR(50) UNIQUE NOT NULL,        -- admin | regional_manager | outlet_manager
    description     TEXT
);

CREATE TABLE permissions (
    id              SERIAL PRIMARY KEY,
    code            VARCHAR(80) UNIQUE NOT NULL,         -- e.g. 'outlets.write', 'reports.generate'
    description     TEXT
);

CREATE TABLE role_permissions (
    role_id         INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    permission_id   INTEGER NOT NULL REFERENCES permissions(id) ON DELETE CASCADE,
    PRIMARY KEY (role_id, permission_id)
);

-- ---------------------------------------------------------------------
-- REGIONS
-- ---------------------------------------------------------------------
CREATE TABLE regions (
    name            VARCHAR(50) PRIMARY KEY,             -- e.g. 'South' — kept as the PK so outlets.region
                                                            -- can reference it without a breaking column-type change
    description     TEXT
);

CREATE TABLE outlets (
    id              SERIAL PRIMARY KEY,
    name            VARCHAR(150) NOT NULL,
    code            VARCHAR(20) UNIQUE NOT NULL,
    city            VARCHAR(100) NOT NULL,
    state           VARCHAR(100) NOT NULL,
    region          VARCHAR(50) NOT NULL REFERENCES regions(name),
    address         TEXT,
    latitude        NUMERIC(9,6),
    longitude       NUMERIC(9,6),
    opened_on       DATE,
    status          VARCHAR(20) DEFAULT 'active',         -- active | inactive | closed
    created_at      TIMESTAMPTZ DEFAULT now(),
    updated_at      TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX idx_outlets_region ON outlets(region);
CREATE INDEX idx_outlets_status ON outlets(status);

CREATE TABLE users (
    id              SERIAL PRIMARY KEY,
    full_name       VARCHAR(150) NOT NULL,
    email           VARCHAR(150) UNIQUE NOT NULL,
    hashed_password VARCHAR(255) NOT NULL,
    role_id         INTEGER NOT NULL REFERENCES roles(id),
    outlet_id       INTEGER REFERENCES outlets(id),       -- for outlet_manager
    region          VARCHAR(50) REFERENCES regions(name),  -- for regional_manager
    is_active       BOOLEAN DEFAULT TRUE,
    reset_token_hash VARCHAR(255),                          -- SHA-256 hash, never the raw token
    reset_token_expires TIMESTAMPTZ,
    created_at      TIMESTAMPTZ DEFAULT now(),
    updated_at      TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX idx_users_email ON users(email);
CREATE INDEX idx_users_role ON users(role_id);

-- ---------------------------------------------------------------------
-- PRODUCTS, SUPPLIERS, INVENTORY
-- ---------------------------------------------------------------------
CREATE TABLE suppliers (
    id              SERIAL PRIMARY KEY,
    name            VARCHAR(150) NOT NULL,
    contact_person  VARCHAR(100),
    phone           VARCHAR(20),
    email           VARCHAR(150),
    address         TEXT,
    rating          NUMERIC(2,1) DEFAULT 0,
    created_at      TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE products (
    id              SERIAL PRIMARY KEY,
    sku             VARCHAR(50) UNIQUE NOT NULL,
    name            VARCHAR(150) NOT NULL,
    category        VARCHAR(100) NOT NULL,
    unit_price      NUMERIC(12,2) NOT NULL,
    cost_price      NUMERIC(12,2) NOT NULL,
    reorder_level   INTEGER DEFAULT 20,
    supplier_id     INTEGER REFERENCES suppliers(id),
    created_at      TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX idx_products_category ON products(category);

CREATE TABLE inventory (
    id              SERIAL PRIMARY KEY,
    outlet_id       INTEGER NOT NULL REFERENCES outlets(id) ON DELETE CASCADE,
    product_id      INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    quantity        INTEGER NOT NULL DEFAULT 0,
    warehouse_status VARCHAR(20) DEFAULT 'in_stock',       -- in_stock | low_stock | out_of_stock | overstock
    last_restocked  TIMESTAMPTZ,
    updated_at      TIMESTAMPTZ DEFAULT now(),
    UNIQUE (outlet_id, product_id)
);
CREATE INDEX idx_inventory_outlet ON inventory(outlet_id);
CREATE INDEX idx_inventory_status ON inventory(warehouse_status);

CREATE TABLE inventory_batches (
    id              SERIAL PRIMARY KEY,
    inventory_id    INTEGER NOT NULL REFERENCES inventory(id) ON DELETE CASCADE,
    batch_number    VARCHAR(50) NOT NULL,
    quantity        INTEGER NOT NULL,
    manufactured_on DATE,
    expiry_date     DATE,
    created_at      TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX idx_batches_expiry ON inventory_batches(expiry_date);

-- ---------------------------------------------------------------------
-- SALES
-- ---------------------------------------------------------------------
CREATE TABLE customers (
    id              SERIAL PRIMARY KEY,
    full_name       VARCHAR(150),
    phone           VARCHAR(20),
    email           VARCHAR(150),
    outlet_id       INTEGER REFERENCES outlets(id),
    first_visit     DATE,
    last_visit      DATE,
    total_spent     NUMERIC(14,2) DEFAULT 0,
    visit_count     INTEGER DEFAULT 0,
    created_at      TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX idx_customers_outlet ON customers(outlet_id);

CREATE TABLE sales (
    id              SERIAL PRIMARY KEY,
    outlet_id       INTEGER NOT NULL REFERENCES outlets(id) ON DELETE CASCADE,
    product_id      INTEGER NOT NULL REFERENCES products(id),
    customer_id     INTEGER REFERENCES customers(id),
    quantity        INTEGER NOT NULL,
    unit_price      NUMERIC(12,2) NOT NULL,
    total_amount    NUMERIC(14,2) NOT NULL,
    discount        NUMERIC(12,2) DEFAULT 0,
    sale_date       TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at      TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX idx_sales_outlet_date ON sales(outlet_id, sale_date);
CREATE INDEX idx_sales_product ON sales(product_id);

-- ---------------------------------------------------------------------
-- EMPLOYEES / STAFF
-- ---------------------------------------------------------------------
CREATE TABLE employees (
    id              SERIAL PRIMARY KEY,
    outlet_id       INTEGER NOT NULL REFERENCES outlets(id) ON DELETE CASCADE,
    user_id         INTEGER REFERENCES users(id),
    full_name       VARCHAR(150) NOT NULL,
    designation     VARCHAR(100),
    date_joined     DATE,
    status          VARCHAR(20) DEFAULT 'active',          -- active | on_leave | resigned
    created_at      TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX idx_employees_outlet ON employees(outlet_id);

CREATE TABLE shifts (
    id              SERIAL PRIMARY KEY,
    employee_id     INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    shift_date      DATE NOT NULL,
    start_time      TIME NOT NULL,
    end_time        TIME NOT NULL,
    status          VARCHAR(20) DEFAULT 'scheduled'         -- scheduled | completed | missed
);
CREATE INDEX idx_shifts_employee_date ON shifts(employee_id, shift_date);

CREATE TABLE attendance (
    id              SERIAL PRIMARY KEY,
    employee_id     INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    date            DATE NOT NULL,
    check_in        TIMESTAMPTZ,
    check_out       TIMESTAMPTZ,
    status          VARCHAR(20) DEFAULT 'present',           -- present | absent | half_day | leave
    UNIQUE (employee_id, date)
);
CREATE INDEX idx_attendance_employee ON attendance(employee_id);

CREATE TABLE payroll (
    id              SERIAL PRIMARY KEY,
    employee_id     INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    month           DATE NOT NULL,                          -- first day of the month
    base_salary     NUMERIC(12,2) NOT NULL,
    overtime_pay    NUMERIC(12,2) DEFAULT 0,
    deductions      NUMERIC(12,2) DEFAULT 0,
    net_pay         NUMERIC(12,2) NOT NULL,
    paid_on         DATE,
    UNIQUE (employee_id, month)
);

CREATE TABLE leave_requests (
    id              SERIAL PRIMARY KEY,
    employee_id     INTEGER NOT NULL REFERENCES employees(id) ON DELETE CASCADE,
    leave_type      VARCHAR(30) NOT NULL DEFAULT 'casual',   -- casual | sick | earned | unpaid
    start_date      DATE NOT NULL,
    end_date        DATE NOT NULL,
    reason          TEXT,
    status          VARCHAR(20) DEFAULT 'pending',            -- pending | approved | rejected
    requested_at    TIMESTAMPTZ DEFAULT now(),
    decided_at      TIMESTAMPTZ,
    decided_by      INTEGER REFERENCES users(id)
);
CREATE INDEX idx_leave_employee ON leave_requests(employee_id);
CREATE INDEX idx_leave_status ON leave_requests(status);

-- ---------------------------------------------------------------------
-- MARKETING
-- ---------------------------------------------------------------------
CREATE TABLE marketing_campaigns (
    id              SERIAL PRIMARY KEY,
    outlet_id       INTEGER REFERENCES outlets(id),         -- NULL = network-wide campaign
    name            VARCHAR(150) NOT NULL,
    channel         VARCHAR(50),                            -- social | print | in-store | email
    campaign_type   VARCHAR(50) DEFAULT 'promotional',       -- promotional | seasonal | loyalty | launch
    start_date      DATE NOT NULL,
    end_date        DATE,
    budget          NUMERIC(12,2) NOT NULL,
    ad_cost         NUMERIC(12,2) DEFAULT 0,
    revenue_generated NUMERIC(14,2) DEFAULT 0,
    customer_reach  INTEGER DEFAULT 0,
    leads           INTEGER DEFAULT 0,
    conversions     INTEGER DEFAULT 0,
    coupon_code     VARCHAR(30),
    coupon_redemptions INTEGER DEFAULT 0,
    status          VARCHAR(20) DEFAULT 'active',            -- active | completed | paused
    created_at      TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX idx_campaigns_outlet ON marketing_campaigns(outlet_id);

-- ---------------------------------------------------------------------
-- AUDIT
-- ---------------------------------------------------------------------
CREATE TABLE audits (
    id              SERIAL PRIMARY KEY,
    outlet_id       INTEGER NOT NULL REFERENCES outlets(id) ON DELETE CASCADE,
    scheduled_date  DATE NOT NULL,
    completed_date  DATE,
    status          VARCHAR(20) DEFAULT 'pending',           -- pending | completed | overdue
    compliance_score NUMERIC(5,2),
    risk_score      NUMERIC(5,2),
    verification_score NUMERIC(5,2),                          -- how thoroughly evidence was verified
    approval_score  NUMERIC(5,2),                              -- reviewer confidence in the audit's findings
    approval_stage  VARCHAR(30) DEFAULT 'auditor_review',      -- auditor_review | supervisor_review | manager_approval | final_approval | approved | rejected | changes_requested
    auditor_name    VARCHAR(150),
    created_at      TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX idx_audits_outlet ON audits(outlet_id);
CREATE INDEX idx_audits_status ON audits(status);

CREATE TABLE audit_reports (
    id              SERIAL PRIMARY KEY,
    audit_id        INTEGER NOT NULL REFERENCES audits(id) ON DELETE CASCADE,
    category        VARCHAR(100),                           -- hygiene | financial | safety | inventory
    finding         TEXT NOT NULL,
    severity        VARCHAR(20) DEFAULT 'low',               -- low | medium | high | critical
    is_violation    BOOLEAN DEFAULT FALSE,
    resolved        BOOLEAN DEFAULT FALSE,
    responsible_person VARCHAR(150),
    due_date        DATE,
    resolution      TEXT,
    created_at      TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE audit_evidence (
    id              SERIAL PRIMARY KEY,
    audit_id        INTEGER NOT NULL REFERENCES audits(id) ON DELETE CASCADE,
    evidence_type   VARCHAR(50) NOT NULL,                     -- photo | document | receipt | checklist | log
    description     VARCHAR(255),
    submitted_date  DATE NOT NULL,
    verification_status VARCHAR(20) DEFAULT 'pending',         -- pending | verified | rejected
    verification_score NUMERIC(5,2),
    expiry_date     DATE,                                      -- e.g. a license/certificate that itself expires
    created_at      TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX idx_evidence_audit ON audit_evidence(audit_id);

CREATE TABLE audit_approvals (
    id              SERIAL PRIMARY KEY,
    audit_id        INTEGER NOT NULL REFERENCES audits(id) ON DELETE CASCADE,
    stage           VARCHAR(30) NOT NULL,                      -- auditor_review | supervisor_review | manager_approval | final_approval
    approver_name   VARCHAR(150),
    status          VARCHAR(20) DEFAULT 'pending',              -- pending | approved | rejected | changes_requested
    decided_at      TIMESTAMPTZ,
    comments        TEXT,
    created_at      TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX idx_approvals_audit ON audit_approvals(audit_id);

-- ---------------------------------------------------------------------
-- AI, ALERTS, NOTIFICATIONS, RECOMMENDATIONS
-- ---------------------------------------------------------------------
CREATE TABLE ai_insights (
    id              SERIAL PRIMARY KEY,
    outlet_id       INTEGER REFERENCES outlets(id),          -- NULL = network-wide insight
    category        VARCHAR(50) NOT NULL,                    -- sales | inventory | staff | marketing | audit | intelligence
    title           VARCHAR(255) NOT NULL,
    summary         TEXT NOT NULL,
    confidence      NUMERIC(5,2),                             -- 0-100
    generated_at    TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX idx_ai_insights_outlet ON ai_insights(outlet_id);

CREATE TABLE recommendations (
    id              SERIAL PRIMARY KEY,
    outlet_id       INTEGER REFERENCES outlets(id),
    title           VARCHAR(255) NOT NULL,
    description     TEXT,
    priority        VARCHAR(20) NOT NULL,                    -- critical | high | medium | low
    category        VARCHAR(50),                             -- inventory | marketing | staff | audit | finance
    status          VARCHAR(20) DEFAULT 'open',               -- open | in_progress | resolved | dismissed
    created_at      TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX idx_recommendations_priority ON recommendations(priority);

CREATE TABLE alerts (
    id              SERIAL PRIMARY KEY,
    outlet_id       INTEGER REFERENCES outlets(id),
    type            VARCHAR(50) NOT NULL,                    -- low_stock | expiring | poor_performance | staff_shortage | audit_due | cost_spike
    message         TEXT NOT NULL,
    severity        VARCHAR(20) DEFAULT 'medium',             -- critical | high | medium | low
    is_read         BOOLEAN DEFAULT FALSE,
    created_at      TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX idx_alerts_outlet ON alerts(outlet_id);
CREATE INDEX idx_alerts_severity ON alerts(severity);

CREATE TABLE notifications (
    id              SERIAL PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title           VARCHAR(255) NOT NULL,
    message         TEXT,
    is_read         BOOLEAN DEFAULT FALSE,
    created_at      TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX idx_notifications_user ON notifications(user_id);

CREATE TABLE reports (
    id              SERIAL PRIMARY KEY,
    generated_by    INTEGER REFERENCES users(id),
    report_type     VARCHAR(50) NOT NULL,                    -- sales | inventory | staff | marketing | audit | overall
    format          VARCHAR(10) NOT NULL,                    -- pdf | excel | csv
    file_path       TEXT,
    date_from       DATE,
    date_to         DATE,
    created_at      TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE settings (
    id              SERIAL PRIMARY KEY,
    user_id         INTEGER UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    theme           VARCHAR(10) DEFAULT 'light',              -- light | dark
    notifications_enabled BOOLEAN DEFAULT TRUE,
    email_alerts    BOOLEAN DEFAULT TRUE,
    updated_at      TIMESTAMPTZ DEFAULT now()
);

-- ---------------------------------------------------------------------
-- SEED ROLES, REGIONS & PERMISSIONS
-- ---------------------------------------------------------------------
INSERT INTO roles (name, description) VALUES
    ('admin', 'Full system access across all outlets'),
    ('regional_manager', 'Access to all outlets within an assigned region'),
    ('outlet_manager', 'Access limited to a single assigned outlet')
ON CONFLICT DO NOTHING;

INSERT INTO regions (name, description) VALUES
    ('North', 'Northern region outlets'),
    ('South', 'Southern region outlets'),
    ('East', 'Eastern region outlets'),
    ('West', 'Western region outlets')
ON CONFLICT DO NOTHING;

INSERT INTO permissions (code, description) VALUES
    ('outlets.read', 'View outlet data'),
    ('outlets.write', 'Create/edit/delete outlets'),
    ('users.manage', 'Manage user accounts and roles'),
    ('reports.generate', 'Generate and download reports'),
    ('recommendations.refresh', 'Trigger a full recommendation engine refresh'),
    ('audits.manage', 'Schedule audits and record findings'),
    ('data.import', 'Upload and commit validated data')
ON CONFLICT DO NOTHING;

-- admin: everything
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id FROM roles r CROSS JOIN permissions p WHERE r.name = 'admin'
ON CONFLICT DO NOTHING;

-- regional_manager: everything except user management
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id FROM roles r CROSS JOIN permissions p
WHERE r.name = 'regional_manager' AND p.code != 'users.manage'
ON CONFLICT DO NOTHING;

-- outlet_manager: read-only + data import
INSERT INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id FROM roles r CROSS JOIN permissions p
WHERE r.name = 'outlet_manager' AND p.code IN ('outlets.read', 'data.import')
ON CONFLICT DO NOTHING;

-- ---------------------------------------------------------------------
-- MULTI-AGENT FRAMEWORK, REAL-TIME EVENTS, CORRELATIONS & WORKFLOWS
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agent_registry (
    id                        SERIAL PRIMARY KEY,
    key                       VARCHAR(60) UNIQUE NOT NULL,
    name                      VARCHAR(120) NOT NULL,
    responsibility            TEXT NOT NULL,
    analysis_method           VARCHAR(60) NOT NULL,
    capabilities_json         JSONB,
    schedule_minutes          INTEGER DEFAULT 15,
    timeout_seconds           INTEGER NOT NULL DEFAULT 30,
    max_retries               INTEGER NOT NULL DEFAULT 2,
    config_json               JSONB,
    is_enabled                BOOLEAN NOT NULL DEFAULT TRUE,
    status                    VARCHAR(30) NOT NULL DEFAULT 'idle',
    current_task              VARCHAR(255),
    last_run_at               TIMESTAMPTZ,
    next_run_at               TIMESTAMPTZ,
    last_error                TEXT,
    total_runs                INTEGER NOT NULL DEFAULT 0,
    successful_runs           INTEGER NOT NULL DEFAULT 0,
    failed_runs               INTEGER NOT NULL DEFAULT 0,
    alerts_generated          INTEGER NOT NULL DEFAULT 0,
    recommendations_generated INTEGER NOT NULL DEFAULT 0,
    total_duration_ms         NUMERIC(14,2) NOT NULL DEFAULT 0,
    updated_at                TIMESTAMPTZ DEFAULT now()
);

-- Safe additive upgrades for databases created before Phase 2 enhancements
ALTER TABLE agent_registry ADD COLUMN IF NOT EXISTS capabilities_json JSONB;
ALTER TABLE agent_registry ADD COLUMN IF NOT EXISTS timeout_seconds INTEGER NOT NULL DEFAULT 30;
ALTER TABLE agent_registry ADD COLUMN IF NOT EXISTS max_retries INTEGER NOT NULL DEFAULT 2;
ALTER TABLE agent_registry ADD COLUMN IF NOT EXISTS config_json JSONB;

-- Phase 3 safe additive columns for persistent Notification Center
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL;
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS severity VARCHAR(20) NOT NULL DEFAULT 'medium';
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS status VARCHAR(20) NOT NULL DEFAULT 'unread';
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS dedup_key VARCHAR(160);
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS acknowledged_at TIMESTAMPTZ;
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS resolved_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_notifications_dedup ON notifications(dedup_key);
CREATE INDEX IF NOT EXISTS idx_notifications_status ON notifications(status);
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'uq_notifications_user_dedup_key'
          AND conrelid = 'notifications'::regclass
    ) THEN
        ALTER TABLE notifications
            ADD CONSTRAINT uq_notifications_user_dedup_key
            UNIQUE (user_id, dedup_key);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS agent_events (
    id             SERIAL PRIMARY KEY,
    event_id       VARCHAR(64) UNIQUE NOT NULL,
    dedup_key      VARCHAR(160),
    event_type     VARCHAR(80) NOT NULL,
    source         VARCHAR(80) NOT NULL,
    outlet_id      INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    correlation_id VARCHAR(64) NOT NULL,
    depth          INTEGER NOT NULL DEFAULT 0,
    severity       VARCHAR(20) NOT NULL DEFAULT 'low',
    payload_json   JSONB,
    status         VARCHAR(20) NOT NULL DEFAULT 'pending',
    created_at     TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_agent_events_type ON agent_events(event_type);
CREATE INDEX IF NOT EXISTS idx_agent_events_dedup ON agent_events(dedup_key);
CREATE INDEX IF NOT EXISTS idx_agent_events_corr ON agent_events(correlation_id);

CREATE TABLE IF NOT EXISTS agent_executions (
    id                      SERIAL PRIMARY KEY,
    agent_key               VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE CASCADE,
    trigger_type            VARCHAR(30) NOT NULL,
    correlation_id          VARCHAR(64) NOT NULL,
    event_id                INTEGER REFERENCES agent_events(id) ON DELETE SET NULL,
    outlet_id               INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    status                  VARCHAR(20) NOT NULL DEFAULT 'running',
    attempt                 INTEGER NOT NULL DEFAULT 1,
    started_at              TIMESTAMPTZ DEFAULT now(),
    finished_at             TIMESTAMPTZ,
    duration_ms             NUMERIC(12,2) NOT NULL DEFAULT 0,
    summary                 TEXT,
    analysis_method         VARCHAR(60),
    alerts_created          INTEGER NOT NULL DEFAULT 0,
    recommendations_created INTEGER NOT NULL DEFAULT 0,
    messages_sent           INTEGER NOT NULL DEFAULT 0,
    error_message           TEXT,
    logs_json               JSONB
);
CREATE INDEX IF NOT EXISTS idx_agent_exec_agent ON agent_executions(agent_key, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_exec_corr ON agent_executions(correlation_id);

CREATE TABLE IF NOT EXISTS agent_messages (
    id                    SERIAL PRIMARY KEY,
    event_id              VARCHAR(64) NOT NULL,
    correlation_id        VARCHAR(64) NOT NULL,
    source_agent          VARCHAR(60) NOT NULL,
    target_agent          VARCHAR(60) NOT NULL,
    outlet_id             INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    event_type            VARCHAR(80) NOT NULL,
    severity              VARCHAR(20) NOT NULL DEFAULT 'medium',
    analysis_method       VARCHAR(60) NOT NULL,
    evidence_json         JSONB,
    recommended_next_step TEXT,
    created_at            TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_agent_msg_corr ON agent_messages(correlation_id);
CREATE INDEX IF NOT EXISTS idx_agent_msg_outlet ON agent_messages(outlet_id);

CREATE TABLE IF NOT EXISTS agent_correlations (
    id                 SERIAL PRIMARY KEY,
    correlation_id     VARCHAR(64) NOT NULL,
    outlet_id          INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    title              VARCHAR(255) NOT NULL,
    severity           VARCHAR(20) NOT NULL DEFAULT 'high',
    signals_json       JSONB,
    explanation        TEXT NOT NULL,
    recommended_action TEXT NOT NULL,
    analysis_method    VARCHAR(60) NOT NULL DEFAULT 'deterministic_rules',
    status             VARCHAR(20) NOT NULL DEFAULT 'open',
    created_at         TIMESTAMPTZ DEFAULT now(),
    resolved_at        TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_agent_corr_outlet ON agent_correlations(outlet_id);

CREATE TABLE IF NOT EXISTS action_workflows (
    id                SERIAL PRIMARY KEY,
    correlation_id    VARCHAR(64) NOT NULL,
    source_agent      VARCHAR(60) NOT NULL,
    outlet_id         INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    action_type       VARCHAR(60) NOT NULL,
    title             VARCHAR(255) NOT NULL,
    description       TEXT,
    evidence_json     JSONB,
    priority          VARCHAR(20) NOT NULL DEFAULT 'medium',
    requires_approval BOOLEAN NOT NULL DEFAULT TRUE,
    status            VARCHAR(30) NOT NULL DEFAULT 'pending_approval',
    assigned_role     VARCHAR(50) NOT NULL DEFAULT 'regional_manager',
    due_date          DATE,
    decided_by        INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decided_at        TIMESTAMPTZ,
    decision_notes    TEXT,
    created_at        TIMESTAMPTZ DEFAULT now(),
    updated_at        TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_action_wf_status ON action_workflows(status);
CREATE INDEX IF NOT EXISTS idx_action_wf_outlet ON action_workflows(outlet_id);

CREATE TABLE IF NOT EXISTS integration_sources (
    id           SERIAL PRIMARY KEY,
    key          VARCHAR(60) UNIQUE NOT NULL,
    name         VARCHAR(120) NOT NULL,
    category     VARCHAR(50) NOT NULL,
    status       VARCHAR(30) NOT NULL DEFAULT 'not_connected',
    last_sync_at TIMESTAMPTZ,
    config_hint  TEXT,
    updated_at   TIMESTAMPTZ DEFAULT now()
);

-- ---------------------------------------------------------------------
-- PHASE 4.1: STRUCTURED RECOMMENDATIONS & APPEND-ONLY AUDIT LEDGER
-- ---------------------------------------------------------------------
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS source_agent VARCHAR(60);
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS source_execution_id INTEGER REFERENCES agent_executions(id) ON DELETE SET NULL;
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS correlation_id VARCHAR(64);
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS analysis_method VARCHAR(60);
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS severity VARCHAR(20);
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS confidence NUMERIC(5,2);
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS expected_impact TEXT;
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS estimated_cost NUMERIC(14,2);
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS risk_class VARCHAR(30) NOT NULL DEFAULT 'approval_required';
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS recommended_action_type VARCHAR(60);
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS evidence_json JSONB;
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS review_at TIMESTAMPTZ;
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ;
ALTER TABLE recommendations ADD COLUMN IF NOT EXISTS superseded_by_id INTEGER REFERENCES recommendations(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS idx_recommendations_source_agent ON recommendations(source_agent);
CREATE INDEX IF NOT EXISTS idx_recommendations_correlation ON recommendations(correlation_id);
CREATE INDEX IF NOT EXISTS idx_recommendations_severity ON recommendations(severity);

CREATE TABLE IF NOT EXISTS recommendation_sources (
    id                SERIAL PRIMARY KEY,
    recommendation_id INTEGER NOT NULL REFERENCES recommendations(id) ON DELETE CASCADE,
    agent_key         VARCHAR(60) NOT NULL,
    execution_id      INTEGER REFERENCES agent_executions(id) ON DELETE SET NULL,
    message_id        INTEGER REFERENCES agent_messages(id) ON DELETE SET NULL,
    evidence_json     JSONB,
    created_at        TIMESTAMPTZ DEFAULT now(),
    CONSTRAINT uq_rec_source_agent_exec UNIQUE (recommendation_id, agent_key, execution_id)
);
CREATE INDEX IF NOT EXISTS idx_rec_sources_rec ON recommendation_sources(recommendation_id);
CREATE INDEX IF NOT EXISTS idx_rec_sources_agent ON recommendation_sources(agent_key);

CREATE TABLE IF NOT EXISTS decision_audit_log (
    id             SERIAL PRIMARY KEY,
    correlation_id VARCHAR(64),
    outlet_id      INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    actor_user_id  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    actor_type     VARCHAR(20) NOT NULL DEFAULT 'system',
    actor_label    VARCHAR(150) NOT NULL,
    entity_type    VARCHAR(50) NOT NULL,
    entity_id      INTEGER NOT NULL,
    event_name     VARCHAR(80) NOT NULL,
    from_state     VARCHAR(40),
    to_state       VARCHAR(40),
    reason         TEXT,
    metadata_json  JSONB,
    created_at     TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_audit_log_corr ON decision_audit_log(correlation_id);
CREATE INDEX IF NOT EXISTS idx_audit_log_outlet ON decision_audit_log(outlet_id);
CREATE INDEX IF NOT EXISTS idx_audit_log_entity ON decision_audit_log(entity_type, entity_id);
CREATE INDEX IF NOT EXISTS idx_audit_log_created ON decision_audit_log(created_at DESC);

-- ---------------------------------------------------------------------
-- PHASE 4.2: REUSABLE WORKFLOW ENGINE
-- ---------------------------------------------------------------------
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

-- ---------------------------------------------------------------------
-- PHASE 4.3: HUMAN APPROVAL ENGINE
-- ---------------------------------------------------------------------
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

-- ---------------------------------------------------------------------
-- PHASE 4.4: SAFE ACTION EXECUTION ENGINE
-- ---------------------------------------------------------------------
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

-- ---------------------------------------------------------------------
-- PHASE 4.7: EXTERNAL INTEGRATION & CONNECTOR FOUNDATION
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS integration_connectors (
    id SERIAL PRIMARY KEY,
    connector_key VARCHAR(80) NOT NULL UNIQUE,
    name VARCHAR(160) NOT NULL,
    category VARCHAR(40) NOT NULL,
    provider_type VARCHAR(60) NOT NULL,
    description TEXT,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'draft',
    health_status VARCHAR(20) NOT NULL DEFAULT 'unknown',
    is_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    auth_method VARCHAR(40) NOT NULL DEFAULT 'none',
    config_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    config_version INTEGER NOT NULL DEFAULT 1,
    capabilities_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    failure_count INTEGER NOT NULL DEFAULT 0,
    last_connected_at TIMESTAMPTZ,
    last_failed_at TIMESTAMPTZ,
    last_health_check_at TIMESTAMPTZ,
    last_sync_at TIMESTAMPTZ,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_int_conn_category ON integration_connectors(category);
CREATE INDEX IF NOT EXISTS idx_int_conn_provider ON integration_connectors(provider_type);
CREATE INDEX IF NOT EXISTS idx_int_conn_outlet ON integration_connectors(outlet_id);
CREATE INDEX IF NOT EXISTS idx_int_conn_status ON integration_connectors(status);

CREATE TABLE IF NOT EXISTS connector_credential_references (
    id SERIAL PRIMARY KEY,
    connector_id INTEGER NOT NULL REFERENCES integration_connectors(id) ON DELETE CASCADE,
    slot_name VARCHAR(60) NOT NULL,
    provider_kind VARCHAR(30) NOT NULL DEFAULT 'env',
    reference_key VARCHAR(120) NOT NULL,
    rotation_version INTEGER NOT NULL DEFAULT 1,
    rotated_at TIMESTAMPTZ,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_connector_cred_slot UNIQUE (connector_id, slot_name)
);
CREATE INDEX IF NOT EXISTS idx_conn_cred_connector ON connector_credential_references(connector_id);

CREATE TABLE IF NOT EXISTS connector_configuration_versions (
    id SERIAL PRIMARY KEY,
    connector_id INTEGER NOT NULL REFERENCES integration_connectors(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    config_json JSONB NOT NULL,
    changed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_connector_cfg_ver UNIQUE (connector_id, version)
);
CREATE INDEX IF NOT EXISTS idx_conn_cfg_ver_connector ON connector_configuration_versions(connector_id);

CREATE TABLE IF NOT EXISTS connector_health_checks (
    id SERIAL PRIMARY KEY,
    connector_id INTEGER NOT NULL REFERENCES integration_connectors(id) ON DELETE CASCADE,
    check_type VARCHAR(30) NOT NULL DEFAULT 'connection_test',
    success BOOLEAN NOT NULL DEFAULT FALSE,
    status_code INTEGER,
    duration_ms NUMERIC(12, 2) NOT NULL DEFAULT 0,
    error_category VARCHAR(60),
    diagnostic_summary TEXT,
    correlation_id VARCHAR(64) NOT NULL,
    checked_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    checked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_conn_hc_connector ON connector_health_checks(connector_id);
CREATE INDEX IF NOT EXISTS idx_conn_hc_corr ON connector_health_checks(correlation_id);

CREATE TABLE IF NOT EXISTS connector_sync_runs (
    id SERIAL PRIMARY KEY,
    connector_id INTEGER NOT NULL REFERENCES integration_connectors(id) ON DELETE CASCADE,
    entity_type VARCHAR(50) NOT NULL DEFAULT 'inventory',
    sync_mode VARCHAR(20) NOT NULL DEFAULT 'incremental',
    status VARCHAR(30) NOT NULL DEFAULT 'running',
    records_discovered INTEGER NOT NULL DEFAULT 0,
    records_created INTEGER NOT NULL DEFAULT 0,
    records_updated INTEGER NOT NULL DEFAULT 0,
    records_skipped INTEGER NOT NULL DEFAULT 0,
    records_rejected INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0,
    error_summary TEXT,
    conflict_policy VARCHAR(30) NOT NULL DEFAULT 'internal_wins_newer',
    correlation_id VARCHAR(64) NOT NULL,
    triggered_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ,
    duration_ms NUMERIC(12, 2) NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_conn_sync_connector ON connector_sync_runs(connector_id);
CREATE INDEX IF NOT EXISTS idx_conn_sync_status ON connector_sync_runs(status);
CREATE INDEX IF NOT EXISTS idx_conn_sync_corr ON connector_sync_runs(correlation_id);

CREATE TABLE IF NOT EXISTS connector_sync_checkpoints (
    id SERIAL PRIMARY KEY,
    connector_id INTEGER NOT NULL REFERENCES integration_connectors(id) ON DELETE CASCADE,
    entity_type VARCHAR(50) NOT NULL,
    cursor_value VARCHAR(255),
    last_synced_at TIMESTAMPTZ,
    last_sync_run_id INTEGER REFERENCES connector_sync_runs(id) ON DELETE SET NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_connector_sync_cp UNIQUE (connector_id, entity_type)
);
CREATE INDEX IF NOT EXISTS idx_conn_cp_connector ON connector_sync_checkpoints(connector_id);

CREATE TABLE IF NOT EXISTS connector_events (
    id SERIAL PRIMARY KEY,
    connector_id INTEGER NOT NULL REFERENCES integration_connectors(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    external_event_id VARCHAR(120),
    idempotency_key VARCHAR(160) NOT NULL,
    event_type VARCHAR(80) NOT NULL,
    signature_valid BOOLEAN NOT NULL DEFAULT FALSE,
    timestamp_valid BOOLEAN NOT NULL DEFAULT FALSE,
    status VARCHAR(30) NOT NULL DEFAULT 'received',
    payload_hash VARCHAR(64) NOT NULL,
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    dispatched_event_id VARCHAR(64),
    error_reason TEXT,
    correlation_id VARCHAR(64) NOT NULL,
    attempt_count INTEGER NOT NULL DEFAULT 1,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    processed_at TIMESTAMPTZ,
    CONSTRAINT uq_connector_event_idem UNIQUE (connector_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_conn_evt_connector ON connector_events(connector_id);
CREATE INDEX IF NOT EXISTS idx_conn_evt_outlet ON connector_events(outlet_id);
CREATE INDEX IF NOT EXISTS idx_conn_evt_ext_id ON connector_events(external_event_id);
CREATE INDEX IF NOT EXISTS idx_conn_evt_type ON connector_events(event_type);
CREATE INDEX IF NOT EXISTS idx_conn_evt_status ON connector_events(status);
CREATE INDEX IF NOT EXISTS idx_conn_evt_corr ON connector_events(correlation_id);

CREATE TABLE IF NOT EXISTS connector_delivery_attempts (
    id SERIAL PRIMARY KEY,
    connector_event_id INTEGER NOT NULL REFERENCES connector_events(id) ON DELETE CASCADE,
    attempt_number INTEGER NOT NULL DEFAULT 1,
    outcome VARCHAR(30) NOT NULL,
    error_details TEXT,
    duration_ms NUMERIC(12, 2) NOT NULL DEFAULT 0,
    attempted_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_conn_deliv_evt ON connector_delivery_attempts(connector_event_id);

-- =========================================================================
-- Phase 4.8: Advanced Agent Intelligence, Collaboration, Decision & Autonomy
-- =========================================================================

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

-- =========================================================================
-- Phase 4.9: Production Observability, Reliability & Operational Intelligence
-- =========================================================================

CREATE TABLE IF NOT EXISTS operational_telemetry_events (
    id SERIAL PRIMARY KEY,
    event_uid VARCHAR(64) NOT NULL UNIQUE,
    correlation_id VARCHAR(64) NOT NULL,
    parent_event_uid VARCHAR(64),
    source_component VARCHAR(80) NOT NULL,
    event_type VARCHAR(80) NOT NULL,
    category VARCHAR(40) NOT NULL DEFAULT 'execution',
    severity VARCHAR(20) NOT NULL DEFAULT 'info',
    status VARCHAR(30) NOT NULL DEFAULT 'recorded',
    agent_key VARCHAR(60),
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    entity_type VARCHAR(50),
    entity_id INTEGER,
    attempt INTEGER NOT NULL DEFAULT 1,
    retry_count INTEGER NOT NULL DEFAULT 0,
    duration_ms NUMERIC(12, 2),
    failure_category VARCHAR(60),
    error_summary TEXT,
    provider_name VARCHAR(60),
    model_name VARCHAR(80),
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    estimated_cost_usd NUMERIC(10, 6),
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_op_tel_corr ON operational_telemetry_events(correlation_id);
CREATE INDEX IF NOT EXISTS idx_op_tel_parent ON operational_telemetry_events(parent_event_uid);
CREATE INDEX IF NOT EXISTS idx_op_tel_source ON operational_telemetry_events(source_component);
CREATE INDEX IF NOT EXISTS idx_op_tel_type ON operational_telemetry_events(event_type);
CREATE INDEX IF NOT EXISTS idx_op_tel_cat ON operational_telemetry_events(category);
CREATE INDEX IF NOT EXISTS idx_op_tel_sev ON operational_telemetry_events(severity);
CREATE INDEX IF NOT EXISTS idx_op_tel_status ON operational_telemetry_events(status);
CREATE INDEX IF NOT EXISTS idx_op_tel_agent ON operational_telemetry_events(agent_key);
CREATE INDEX IF NOT EXISTS idx_op_tel_outlet ON operational_telemetry_events(outlet_id);
CREATE INDEX IF NOT EXISTS idx_op_tel_fail_cat ON operational_telemetry_events(failure_category);
CREATE INDEX IF NOT EXISTS idx_op_tel_occurred ON operational_telemetry_events(occurred_at);
CREATE INDEX IF NOT EXISTS idx_op_tel_corr_time ON operational_telemetry_events(correlation_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_op_tel_agent_time ON operational_telemetry_events(agent_key, occurred_at);

CREATE TABLE IF NOT EXISTS operational_incidents (
    id SERIAL PRIMARY KEY,
    incident_key VARCHAR(64) NOT NULL UNIQUE,
    dedup_key VARCHAR(180) NOT NULL UNIQUE,
    title VARCHAR(255) NOT NULL,
    description TEXT NOT NULL,
    category VARCHAR(60) NOT NULL,
    severity VARCHAR(20) NOT NULL DEFAULT 'high',
    status VARCHAR(30) NOT NULL DEFAULT 'open',
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    agent_key VARCHAR(60),
    related_entity_type VARCHAR(50),
    related_entity_id INTEGER,
    correlation_id VARCHAR(64),
    occurrence_count INTEGER NOT NULL DEFAULT 1,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    acknowledged_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    acknowledged_at TIMESTAMPTZ,
    resolved_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    resolved_at TIMESTAMPTZ,
    resolution_notes TEXT,
    evidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_op_inc_cat ON operational_incidents(category);
CREATE INDEX IF NOT EXISTS idx_op_inc_sev ON operational_incidents(severity);
CREATE INDEX IF NOT EXISTS idx_op_inc_status ON operational_incidents(status);
CREATE INDEX IF NOT EXISTS idx_op_inc_outlet ON operational_incidents(outlet_id);
CREATE INDEX IF NOT EXISTS idx_op_inc_agent ON operational_incidents(agent_key);
CREATE INDEX IF NOT EXISTS idx_op_inc_corr ON operational_incidents(correlation_id);
CREATE INDEX IF NOT EXISTS idx_op_inc_created ON operational_incidents(created_at);
CREATE INDEX IF NOT EXISTS idx_op_inc_status_sev ON operational_incidents(status, severity);

CREATE TABLE IF NOT EXISTS circuit_breaker_states (
    id SERIAL PRIMARY KEY,
    breaker_key VARCHAR(80) NOT NULL UNIQUE,
    dependency_name VARCHAR(120) NOT NULL,
    state VARCHAR(20) NOT NULL DEFAULT 'closed',
    failure_count INTEGER NOT NULL DEFAULT 0,
    success_count INTEGER NOT NULL DEFAULT 0,
    failure_threshold INTEGER NOT NULL DEFAULT 3,
    recovery_timeout_seconds INTEGER NOT NULL DEFAULT 60,
    last_failure_at TIMESTAMPTZ,
    last_success_at TIMESTAMPTZ,
    opened_at TIMESTAMPTZ,
    last_error_category VARCHAR(60),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_cb_state ON circuit_breaker_states(state);

CREATE TABLE IF NOT EXISTS recovery_attempts (
    id SERIAL PRIMARY KEY,
    attempt_uid VARCHAR(64) NOT NULL UNIQUE,
    operation_type VARCHAR(80) NOT NULL,
    entity_type VARCHAR(50) NOT NULL,
    entity_id INTEGER NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    correlation_id VARCHAR(64) NOT NULL,
    idempotency_key VARCHAR(160) UNIQUE,
    attempt_number INTEGER NOT NULL DEFAULT 1,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    backoff_ms INTEGER NOT NULL DEFAULT 0,
    failure_category VARCHAR(60),
    status VARCHAR(40) NOT NULL DEFAULT 'scheduled',
    error_summary TEXT,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_rec_att_op ON recovery_attempts(operation_type);
CREATE INDEX IF NOT EXISTS idx_rec_att_outlet ON recovery_attempts(outlet_id);
CREATE INDEX IF NOT EXISTS idx_rec_att_corr ON recovery_attempts(correlation_id);
CREATE INDEX IF NOT EXISTS idx_rec_att_status ON recovery_attempts(status);
CREATE INDEX IF NOT EXISTS idx_rec_att_created ON recovery_attempts(created_at);


-- ---------------------------------------------------------------------
-- MODULE 5, PHASE 5.1: PREDICTIVE DATA FOUNDATION (67 -> 72 tables)
-- ---------------------------------------------------------------------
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

-- ---------------------------------------------------------------------
-- MODULE 5, PHASE 5.2: SALES FORECASTING ENGINE (72 -> 75 tables)
-- ---------------------------------------------------------------------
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

-- ---------------------------------------------------------------------
-- MODULE 5, PHASE 5.3: INVENTORY DEMAND & STOCKOUT RISK (75 -> 78 tables)
-- ---------------------------------------------------------------------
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

-- ---------------------------------------------------------------------
-- MODULE 5, PHASE 5.4: FORECAST ACCURACY & GOVERNANCE (78 -> 81 tables)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS forecast_actual_evaluations (
    id SERIAL PRIMARY KEY,
    evaluation_uid VARCHAR(64) NOT NULL UNIQUE,
    forecast_type VARCHAR(30) NOT NULL,
    forecast_run_id INTEGER NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    frequency VARCHAR(20) NOT NULL DEFAULT 'daily',
    model_name VARCHAR(80),
    model_version VARCHAR(40),
    evaluation_state VARCHAR(30) NOT NULL DEFAULT 'pending_actuals',
    total_forecast_points INTEGER NOT NULL DEFAULT 0,
    evaluated_points_count INTEGER NOT NULL DEFAULT 0,
    pending_points_count INTEGER NOT NULL DEFAULT 0,
    missing_actual_points_count INTEGER NOT NULL DEFAULT 0,
    possible_censored_demand BOOLEAN NOT NULL DEFAULT FALSE,
    mae NUMERIC(16, 4),
    rmse NUMERIC(16, 4),
    wape_pct NUMERIC(12, 4),
    wape_unavailable_reason TEXT,
    accuracy_pct NUMERIC(12, 4),
    mape_pct NUMERIC(12, 4),
    mape_zero_actuals_skipped INTEGER NOT NULL DEFAULT 0,
    smape_pct NUMERIC(12, 4),
    smape_zero_pairs_skipped INTEGER NOT NULL DEFAULT 0,
    forecast_bias NUMERIC(16, 4),
    evaluation_window_start DATE,
    evaluation_window_end DATE,
    points_detail_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    evaluated_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    evaluated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_fae_type_run UNIQUE (forecast_type, forecast_run_id)
);
CREATE INDEX IF NOT EXISTS idx_fae_type ON forecast_actual_evaluations(forecast_type);
CREATE INDEX IF NOT EXISTS idx_fae_outlet ON forecast_actual_evaluations(outlet_id);
CREATE INDEX IF NOT EXISTS idx_fae_product ON forecast_actual_evaluations(product_id);
CREATE INDEX IF NOT EXISTS idx_fae_model ON forecast_actual_evaluations(model_name);
CREATE INDEX IF NOT EXISTS idx_fae_state ON forecast_actual_evaluations(evaluation_state);
CREATE INDEX IF NOT EXISTS idx_fae_time ON forecast_actual_evaluations(evaluated_at);

CREATE TABLE IF NOT EXISTS forecast_governance_decisions (
    id SERIAL PRIMARY KEY,
    decision_uid VARCHAR(64) NOT NULL UNIQUE,
    forecast_type VARCHAR(30) NOT NULL,
    model_name VARCHAR(80) NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    status_before VARCHAR(30),
    status_after VARCHAR(30) NOT NULL,
    evaluated_observations INTEGER NOT NULL DEFAULT 0,
    evaluation_runs_count INTEGER NOT NULL DEFAULT 0,
    mae NUMERIC(16, 4),
    rmse NUMERIC(16, 4),
    wape_pct NUMERIC(12, 4),
    forecast_bias NUMERIC(16, 4),
    baseline_wape_pct NUMERIC(12, 4),
    thresholds_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    evaluation_window_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    reason TEXT NOT NULL,
    is_advisory_only BOOLEAN NOT NULL DEFAULT TRUE,
    decided_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decided_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_fgd_type_model ON forecast_governance_decisions(forecast_type, model_name);
CREATE INDEX IF NOT EXISTS idx_fgd_outlet ON forecast_governance_decisions(outlet_id);
CREATE INDEX IF NOT EXISTS idx_fgd_status ON forecast_governance_decisions(status_after);
CREATE INDEX IF NOT EXISTS idx_fgd_time ON forecast_governance_decisions(decided_at);

CREATE TABLE IF NOT EXISTS forecast_drift_events (
    id SERIAL PRIMARY KEY,
    drift_uid VARCHAR(64) NOT NULL UNIQUE,
    dedup_key VARCHAR(200) NOT NULL UNIQUE,
    forecast_type VARCHAR(30) NOT NULL,
    model_name VARCHAR(80) NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    drift_type VARCHAR(40) NOT NULL,
    severity VARCHAR(20) NOT NULL DEFAULT 'medium',
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    detection_method VARCHAR(40) NOT NULL DEFAULT 'operational_threshold',
    recent_window_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    reference_window_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    recent_wape_pct NUMERIC(12, 4),
    reference_wape_pct NUMERIC(12, 4),
    recent_bias NUMERIC(16, 4),
    recent_samples INTEGER NOT NULL DEFAULT 0,
    reference_samples INTEGER NOT NULL DEFAULT 0,
    explanation TEXT NOT NULL,
    detected_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    recovered_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_fde_type_model ON forecast_drift_events(forecast_type, model_name);
CREATE INDEX IF NOT EXISTS idx_fde_outlet ON forecast_drift_events(outlet_id);
CREATE INDEX IF NOT EXISTS idx_fde_status ON forecast_drift_events(status);
CREATE INDEX IF NOT EXISTS idx_fde_time ON forecast_drift_events(detected_at);

-- ---------------------------------------------------------------------
-- MODULE 5, PHASE 5.5: PRESCRIPTIVE INTELLIGENCE & SCENARIOS (81 -> 84)
-- ---------------------------------------------------------------------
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

-- Module 5, Phase 5.6: Recommendation Outcome Tracking & Business Impact Measurement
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

-- Module 7, Phase 7.1: Multi-Agent Orchestration & Coordination (7 tables)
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

-- Module 7, Phase 7.2: Human Conflict Resolution & Controlled Action Proposal (3 tables)
CREATE TABLE IF NOT EXISTS orchestration_conflict_resolutions (
    id SERIAL PRIMARY KEY,
    resolution_uid VARCHAR(64) NOT NULL UNIQUE,
    conflict_id INTEGER NOT NULL REFERENCES orchestration_conflicts(id) ON DELETE CASCADE,
    run_id INTEGER NOT NULL REFERENCES orchestration_runs(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    reviewer_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reviewer_email VARCHAR(255) NOT NULL,
    decision_type VARCHAR(40) NOT NULL,
    selected_result_uid VARCHAR(64),
    selected_agent_key VARCHAR(60),
    reason TEXT NOT NULL,
    supporting_evidence_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    previous_conflict_status VARCHAR(30) NOT NULL,
    resulting_conflict_status VARCHAR(30) NOT NULL,
    idempotency_key VARCHAR(120) UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_orch_cres_uid ON orchestration_conflict_resolutions(resolution_uid);
CREATE INDEX IF NOT EXISTS idx_orch_cres_conflict ON orchestration_conflict_resolutions(conflict_id);
CREATE INDEX IF NOT EXISTS idx_orch_cres_conflict_time ON orchestration_conflict_resolutions(conflict_id, created_at);
CREATE INDEX IF NOT EXISTS idx_orch_cres_run ON orchestration_conflict_resolutions(run_id);
CREATE INDEX IF NOT EXISTS idx_orch_cres_outlet ON orchestration_conflict_resolutions(outlet_id);
CREATE INDEX IF NOT EXISTS idx_orch_cres_reviewer ON orchestration_conflict_resolutions(reviewer_user_id);
CREATE INDEX IF NOT EXISTS idx_orch_cres_decision ON orchestration_conflict_resolutions(decision_type);

CREATE TABLE IF NOT EXISTS orchestration_reanalysis_requests (
    id SERIAL PRIMARY KEY,
    request_uid VARCHAR(64) NOT NULL UNIQUE,
    original_run_id INTEGER NOT NULL REFERENCES orchestration_runs(id) ON DELETE CASCADE,
    conflict_id INTEGER NOT NULL REFERENCES orchestration_conflicts(id) ON DELETE CASCADE,
    new_run_id INTEGER REFERENCES orchestration_runs(id) ON DELETE SET NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    requested_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    requested_by_email VARCHAR(255) NOT NULL,
    reason TEXT NOT NULL,
    reconsideration_notes TEXT,
    evidence_focus_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    reanalysis_depth INTEGER NOT NULL DEFAULT 1,
    attempt_number INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(30) NOT NULL DEFAULT 'REQUESTED',
    idempotency_key VARCHAR(120) UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_orch_reanalysis_conflict_attempt UNIQUE (conflict_id, attempt_number)
);
CREATE INDEX IF NOT EXISTS idx_orch_reanalysis_uid ON orchestration_reanalysis_requests(request_uid);
CREATE INDEX IF NOT EXISTS idx_orch_reanalysis_orig_run ON orchestration_reanalysis_requests(original_run_id);
CREATE INDEX IF NOT EXISTS idx_orch_reanalysis_conflict ON orchestration_reanalysis_requests(conflict_id);
CREATE INDEX IF NOT EXISTS idx_orch_reanalysis_new_run ON orchestration_reanalysis_requests(new_run_id);
CREATE INDEX IF NOT EXISTS idx_orch_reanalysis_outlet ON orchestration_reanalysis_requests(outlet_id);
CREATE INDEX IF NOT EXISTS idx_orch_reanalysis_req_by ON orchestration_reanalysis_requests(requested_by_user_id);
CREATE INDEX IF NOT EXISTS idx_orch_reanalysis_status ON orchestration_reanalysis_requests(status);

CREATE TABLE IF NOT EXISTS orchestration_action_proposals (
    id SERIAL PRIMARY KEY,
    proposal_uid VARCHAR(64) NOT NULL UNIQUE,
    run_id INTEGER NOT NULL REFERENCES orchestration_runs(id) ON DELETE CASCADE,
    conflict_id INTEGER REFERENCES orchestration_conflicts(id) ON DELETE SET NULL,
    resolution_id INTEGER REFERENCES orchestration_conflict_resolutions(id) ON DELETE SET NULL,
    source_task_id INTEGER REFERENCES orchestration_tasks(id) ON DELETE SET NULL,
    source_result_uid VARCHAR(64) NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    action_type VARCHAR(60) NOT NULL,
    validated_payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    payload_hash VARCHAR(64) NOT NULL,
    business_justification TEXT NOT NULL,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    estimated_cost NUMERIC(14, 2),
    risk_class VARCHAR(20) NOT NULL,
    approval_required BOOLEAN NOT NULL DEFAULT TRUE,
    status VARCHAR(30) NOT NULL DEFAULT 'PROPOSED',
    action_record_id INTEGER REFERENCES action_records(id) ON DELETE SET NULL,
    approval_request_id INTEGER REFERENCES approval_requests(id) ON DELETE SET NULL,
    workflow_instance_id INTEGER REFERENCES workflow_instances(id) ON DELETE SET NULL,
    idempotency_key VARCHAR(120) UNIQUE,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_by_email VARCHAR(255) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_orch_prop_uid ON orchestration_action_proposals(proposal_uid);
CREATE INDEX IF NOT EXISTS idx_orch_prop_run ON orchestration_action_proposals(run_id);
CREATE INDEX IF NOT EXISTS idx_orch_prop_run_status ON orchestration_action_proposals(run_id, status);
CREATE INDEX IF NOT EXISTS idx_orch_prop_conflict ON orchestration_action_proposals(conflict_id);
CREATE INDEX IF NOT EXISTS idx_orch_prop_resolution ON orchestration_action_proposals(resolution_id);
CREATE INDEX IF NOT EXISTS idx_orch_prop_source_task ON orchestration_action_proposals(source_task_id);
CREATE INDEX IF NOT EXISTS idx_orch_prop_source_res ON orchestration_action_proposals(source_result_uid);
CREATE INDEX IF NOT EXISTS idx_orch_prop_outlet ON orchestration_action_proposals(outlet_id);
CREATE INDEX IF NOT EXISTS idx_orch_prop_action_type ON orchestration_action_proposals(action_type);
CREATE INDEX IF NOT EXISTS idx_orch_prop_hash ON orchestration_action_proposals(payload_hash);
CREATE INDEX IF NOT EXISTS idx_orch_prop_status ON orchestration_action_proposals(status);
CREATE INDEX IF NOT EXISTS idx_orch_prop_action_rec ON orchestration_action_proposals(action_record_id);
CREATE INDEX IF NOT EXISTS idx_orch_prop_approval ON orchestration_action_proposals(approval_request_id);
CREATE INDEX IF NOT EXISTS idx_orch_prop_workflow ON orchestration_action_proposals(workflow_instance_id);
CREATE INDEX IF NOT EXISTS idx_orch_prop_created_by ON orchestration_action_proposals(created_by_user_id);

-- Module 7, Phase 7.3: Agent Collaboration & Delegation (6 tables)
CREATE TABLE IF NOT EXISTS agent_collaborations (
    id SERIAL PRIMARY KEY,
    collaboration_uid VARCHAR(64) NOT NULL UNIQUE,
    run_id INTEGER NOT NULL REFERENCES orchestration_runs(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    objective TEXT NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'CREATED',
    participating_agents_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    missing_information_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    duplicate_evidence_count INTEGER NOT NULL DEFAULT 0,
    requires_human_review BOOLEAN NOT NULL DEFAULT FALSE,
    summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_agent_collab_run UNIQUE (run_id)
);
CREATE INDEX IF NOT EXISTS idx_agent_collab_uid ON agent_collaborations(collaboration_uid);
CREATE INDEX IF NOT EXISTS idx_agent_collab_run ON agent_collaborations(run_id);
CREATE INDEX IF NOT EXISTS idx_agent_collab_outlet ON agent_collaborations(outlet_id);
CREATE INDEX IF NOT EXISTS idx_agent_collab_status ON agent_collaborations(status);
CREATE INDEX IF NOT EXISTS idx_agent_collab_outlet_status ON agent_collaborations(outlet_id, status);

CREATE TABLE IF NOT EXISTS agent_delegation_policies (
    id SERIAL PRIMARY KEY,
    policy_key VARCHAR(120) NOT NULL UNIQUE,
    source_agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE CASCADE,
    target_agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE CASCADE,
    allowed_capabilities_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    max_depth INTEGER NOT NULL DEFAULT 2,
    max_subtasks_per_parent INTEGER NOT NULL DEFAULT 4,
    max_concurrent INTEGER NOT NULL DEFAULT 3,
    timeout_seconds INTEGER NOT NULL DEFAULT 30,
    max_retries INTEGER NOT NULL DEFAULT 2,
    is_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    description TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_deleg_policy_pair UNIQUE (source_agent_key, target_agent_key)
);
CREATE INDEX IF NOT EXISTS idx_deleg_policy_key ON agent_delegation_policies(policy_key);
CREATE INDEX IF NOT EXISTS idx_deleg_policy_src ON agent_delegation_policies(source_agent_key);
CREATE INDEX IF NOT EXISTS idx_deleg_policy_tgt ON agent_delegation_policies(target_agent_key);
CREATE INDEX IF NOT EXISTS idx_deleg_policy_enabled ON agent_delegation_policies(is_enabled);

CREATE TABLE IF NOT EXISTS agent_shared_contexts (
    id SERIAL PRIMARY KEY,
    context_uid VARCHAR(64) NOT NULL UNIQUE,
    collaboration_id INTEGER NOT NULL REFERENCES agent_collaborations(id) ON DELETE CASCADE,
    run_id INTEGER NOT NULL REFERENCES orchestration_runs(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    version INTEGER NOT NULL DEFAULT 1,
    schema_version VARCHAR(20) NOT NULL DEFAULT '1.0',
    owner_agent_key VARCHAR(60) NOT NULL,
    approved_facts_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    source_task_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    recommendation_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    is_sanitized BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_shared_ctx_uid ON agent_shared_contexts(context_uid);
CREATE INDEX IF NOT EXISTS idx_shared_ctx_collab ON agent_shared_contexts(collaboration_id);
CREATE INDEX IF NOT EXISTS idx_shared_ctx_collab_ver ON agent_shared_contexts(collaboration_id, version);
CREATE INDEX IF NOT EXISTS idx_shared_ctx_run ON agent_shared_contexts(run_id);
CREATE INDEX IF NOT EXISTS idx_shared_ctx_outlet ON agent_shared_contexts(outlet_id);

CREATE TABLE IF NOT EXISTS agent_delegations (
    id SERIAL PRIMARY KEY,
    delegation_uid VARCHAR(64) NOT NULL UNIQUE,
    collaboration_id INTEGER NOT NULL REFERENCES agent_collaborations(id) ON DELETE CASCADE,
    run_id INTEGER NOT NULL REFERENCES orchestration_runs(id) ON DELETE CASCADE,
    parent_task_id INTEGER REFERENCES orchestration_tasks(id) ON DELETE SET NULL,
    parent_delegation_id INTEGER REFERENCES agent_delegations(id) ON DELETE SET NULL,
    requesting_agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE RESTRICT,
    target_agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE RESTRICT,
    purpose TEXT NOT NULL,
    requested_capability VARCHAR(80) NOT NULL,
    context_id INTEGER REFERENCES agent_shared_contexts(id) ON DELETE SET NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    priority INTEGER NOT NULL DEFAULT 50,
    depth INTEGER NOT NULL DEFAULT 1,
    max_depth INTEGER NOT NULL DEFAULT 2,
    timeout_seconds INTEGER NOT NULL DEFAULT 30,
    max_retries INTEGER NOT NULL DEFAULT 2,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(30) NOT NULL DEFAULT 'CREATED',
    rejection_reason TEXT,
    error_message TEXT,
    idempotency_key VARCHAR(120) UNIQUE,
    inputs_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    result_summary_json JSONB,
    requested_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    cancelled_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_deleg_no_self_agent CHECK (requesting_agent_key <> target_agent_key)
);
CREATE INDEX IF NOT EXISTS idx_deleg_uid ON agent_delegations(delegation_uid);
CREATE INDEX IF NOT EXISTS idx_deleg_collab ON agent_delegations(collaboration_id);
CREATE INDEX IF NOT EXISTS idx_deleg_collab_status ON agent_delegations(collaboration_id, status);
CREATE INDEX IF NOT EXISTS idx_deleg_run ON agent_delegations(run_id);
CREATE INDEX IF NOT EXISTS idx_deleg_run_depth ON agent_delegations(run_id, depth);
CREATE INDEX IF NOT EXISTS idx_deleg_parent_task ON agent_delegations(parent_task_id);
CREATE INDEX IF NOT EXISTS idx_deleg_parent_deleg ON agent_delegations(parent_delegation_id);
CREATE INDEX IF NOT EXISTS idx_deleg_req_agent ON agent_delegations(requesting_agent_key);
CREATE INDEX IF NOT EXISTS idx_deleg_tgt_agent ON agent_delegations(target_agent_key);
CREATE INDEX IF NOT EXISTS idx_deleg_cap ON agent_delegations(requested_capability);
CREATE INDEX IF NOT EXISTS idx_deleg_ctx ON agent_delegations(context_id);
CREATE INDEX IF NOT EXISTS idx_deleg_outlet ON agent_delegations(outlet_id);
CREATE INDEX IF NOT EXISTS idx_deleg_status ON agent_delegations(status);

CREATE TABLE IF NOT EXISTS agent_collaboration_messages (
    id SERIAL PRIMARY KEY,
    message_uid VARCHAR(64) NOT NULL UNIQUE,
    collaboration_id INTEGER NOT NULL REFERENCES agent_collaborations(id) ON DELETE CASCADE,
    delegation_id INTEGER NOT NULL REFERENCES agent_delegations(id) ON DELETE CASCADE,
    correlation_id VARCHAR(64) NOT NULL,
    sender_agent_key VARCHAR(60) NOT NULL,
    receiver_agent_key VARCHAR(60) NOT NULL,
    message_type VARCHAR(40) NOT NULL,
    schema_version VARCHAR(20) NOT NULL DEFAULT '1.0',
    payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    idempotency_key VARCHAR(120) UNIQUE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_collab_msg_uid ON agent_collaboration_messages(message_uid);
CREATE INDEX IF NOT EXISTS idx_collab_msg_collab ON agent_collaboration_messages(collaboration_id);
CREATE INDEX IF NOT EXISTS idx_collab_msg_deleg ON agent_collaboration_messages(delegation_id);
CREATE INDEX IF NOT EXISTS idx_collab_msg_deleg_time ON agent_collaboration_messages(delegation_id, created_at);
CREATE INDEX IF NOT EXISTS idx_collab_msg_corr ON agent_collaboration_messages(correlation_id);
CREATE INDEX IF NOT EXISTS idx_collab_msg_sender ON agent_collaboration_messages(sender_agent_key);
CREATE INDEX IF NOT EXISTS idx_collab_msg_receiver ON agent_collaboration_messages(receiver_agent_key);
CREATE INDEX IF NOT EXISTS idx_collab_msg_type ON agent_collaboration_messages(message_type);
CREATE INDEX IF NOT EXISTS idx_collab_msg_outlet ON agent_collaboration_messages(outlet_id);

CREATE TABLE IF NOT EXISTS agent_collaborative_findings (
    id SERIAL PRIMARY KEY,
    finding_uid VARCHAR(64) NOT NULL UNIQUE,
    collaboration_id INTEGER NOT NULL REFERENCES agent_collaborations(id) ON DELETE CASCADE,
    delegation_id INTEGER NOT NULL REFERENCES agent_delegations(id) ON DELETE CASCADE,
    run_id INTEGER NOT NULL REFERENCES orchestration_runs(id) ON DELETE CASCADE,
    source_task_id INTEGER REFERENCES orchestration_tasks(id) ON DELETE SET NULL,
    originating_agent_key VARCHAR(60) NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    finding_type VARCHAR(30) NOT NULL DEFAULT 'fact',
    signal_direction VARCHAR(40) NOT NULL DEFAULT 'neutral',
    severity VARCHAR(20) NOT NULL DEFAULT 'info',
    summary TEXT NOT NULL,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    evidence_fingerprint VARCHAR(64) NOT NULL,
    is_duplicate_evidence BOOLEAN NOT NULL DEFAULT FALSE,
    corroboration_independent BOOLEAN NOT NULL DEFAULT TRUE,
    data_timestamp TIMESTAMPTZ NOT NULL,
    confidence NUMERIC(5, 2),
    validation_status VARCHAR(20) NOT NULL DEFAULT 'VALID',
    validation_errors_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    structured_data_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_collab_find_uid ON agent_collaborative_findings(finding_uid);
CREATE INDEX IF NOT EXISTS idx_collab_find_collab ON agent_collaborative_findings(collaboration_id);
CREATE INDEX IF NOT EXISTS idx_collab_find_collab_valid ON agent_collaborative_findings(collaboration_id, validation_status);
CREATE INDEX IF NOT EXISTS idx_collab_find_deleg ON agent_collaborative_findings(delegation_id);
CREATE INDEX IF NOT EXISTS idx_collab_find_run ON agent_collaborative_findings(run_id);
CREATE INDEX IF NOT EXISTS idx_collab_find_agent ON agent_collaborative_findings(originating_agent_key);
CREATE INDEX IF NOT EXISTS idx_collab_find_type ON agent_collaborative_findings(finding_type);
CREATE INDEX IF NOT EXISTS idx_collab_find_sig ON agent_collaborative_findings(signal_direction);
CREATE INDEX IF NOT EXISTS idx_collab_find_fp ON agent_collaborative_findings(evidence_fingerprint);
CREATE INDEX IF NOT EXISTS idx_collab_find_outlet ON agent_collaborative_findings(outlet_id);
CREATE INDEX IF NOT EXISTS idx_collab_find_valid ON agent_collaborative_findings(validation_status);

-- Module 7, Phase 7.4: Adaptive Learning & Feedback (5 tables)
CREATE TABLE IF NOT EXISTS agent_learning_feedback (
    id SERIAL PRIMARY KEY,
    feedback_uid VARCHAR(64) NOT NULL UNIQUE,
    agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE RESTRICT,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    run_id INTEGER REFERENCES orchestration_runs(id) ON DELETE SET NULL,
    delegation_id INTEGER REFERENCES agent_delegations(id) ON DELETE SET NULL,
    recommendation_id INTEGER REFERENCES recommendations(id) ON DELETE SET NULL,
    conflict_resolution_id INTEGER REFERENCES orchestration_conflict_resolutions(id) ON DELETE SET NULL,
    feedback_type VARCHAR(20) NOT NULL,
    feedback_source VARCHAR(30) NOT NULL DEFAULT 'human_reviewer',
    notes TEXT NOT NULL,
    correction_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    confidence NUMERIC(5, 2),
    verification_status VARCHAR(20) NOT NULL DEFAULT 'UNVERIFIED',
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    evidence_fingerprint VARCHAR(64) NOT NULL,
    is_duplicate_evidence BOOLEAN NOT NULL DEFAULT FALSE,
    submitted_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    submitted_by_email VARCHAR(255) NOT NULL,
    verified_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    verified_at TIMESTAMPTZ,
    idempotency_key VARCHAR(120) UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_alf_uid ON agent_learning_feedback(feedback_uid);
CREATE INDEX IF NOT EXISTS idx_alf_agent ON agent_learning_feedback(agent_key);
CREATE INDEX IF NOT EXISTS idx_alf_outlet ON agent_learning_feedback(outlet_id);
CREATE INDEX IF NOT EXISTS idx_alf_agent_outlet ON agent_learning_feedback(agent_key, outlet_id);
CREATE INDEX IF NOT EXISTS idx_alf_run ON agent_learning_feedback(run_id);
CREATE INDEX IF NOT EXISTS idx_alf_deleg ON agent_learning_feedback(delegation_id);
CREATE INDEX IF NOT EXISTS idx_alf_rec ON agent_learning_feedback(recommendation_id);
CREATE INDEX IF NOT EXISTS idx_alf_type ON agent_learning_feedback(feedback_type);
CREATE INDEX IF NOT EXISTS idx_alf_verif ON agent_learning_feedback(verification_status);
CREATE INDEX IF NOT EXISTS idx_alf_verif_created ON agent_learning_feedback(verification_status, created_at);
CREATE INDEX IF NOT EXISTS idx_alf_fp ON agent_learning_feedback(evidence_fingerprint);
CREATE INDEX IF NOT EXISTS idx_alf_sub_user ON agent_learning_feedback(submitted_by_user_id);

CREATE TABLE IF NOT EXISTS agent_learning_outcomes (
    id SERIAL PRIMARY KEY,
    outcome_uid VARCHAR(64) NOT NULL UNIQUE,
    agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE RESTRICT,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    run_id INTEGER REFERENCES orchestration_runs(id) ON DELETE SET NULL,
    delegation_id INTEGER REFERENCES agent_delegations(id) ON DELETE SET NULL,
    recommendation_id INTEGER REFERENCES recommendations(id) ON DELETE SET NULL,
    linked_outcome_table VARCHAR(60),
    linked_outcome_id INTEGER,
    expected_summary TEXT NOT NULL,
    expected_metric_value NUMERIC(14, 4),
    observed_summary TEXT,
    observed_metric_value NUMERIC(14, 4),
    outcome_alignment VARCHAR(30) NOT NULL DEFAULT 'pending',
    verification_status VARCHAR(30) NOT NULL DEFAULT 'PENDING_OBSERVATION',
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    evidence_fingerprint VARCHAR(64) NOT NULL,
    is_duplicate_evidence BOOLEAN NOT NULL DEFAULT FALSE,
    recorded_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    verified_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    observed_at TIMESTAMPTZ,
    verified_at TIMESTAMPTZ,
    idempotency_key VARCHAR(120) UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_alo_uid ON agent_learning_outcomes(outcome_uid);
CREATE INDEX IF NOT EXISTS idx_alo_agent ON agent_learning_outcomes(agent_key);
CREATE INDEX IF NOT EXISTS idx_alo_outlet ON agent_learning_outcomes(outlet_id);
CREATE INDEX IF NOT EXISTS idx_alo_agent_outlet ON agent_learning_outcomes(agent_key, outlet_id);
CREATE INDEX IF NOT EXISTS idx_alo_run ON agent_learning_outcomes(run_id);
CREATE INDEX IF NOT EXISTS idx_alo_align ON agent_learning_outcomes(outcome_alignment);
CREATE INDEX IF NOT EXISTS idx_alo_verif_status ON agent_learning_outcomes(verification_status);
CREATE INDEX IF NOT EXISTS idx_alo_fp ON agent_learning_outcomes(evidence_fingerprint);

CREATE TABLE IF NOT EXISTS agent_learning_evaluations (
    id SERIAL PRIMARY KEY,
    evaluation_uid VARCHAR(64) NOT NULL UNIQUE,
    agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE RESTRICT,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    window_days INTEGER NOT NULL DEFAULT 30,
    sample_size_total INTEGER NOT NULL DEFAULT 0,
    verified_feedback_count INTEGER NOT NULL DEFAULT 0,
    verified_outcome_count INTEGER NOT NULL DEFAULT 0,
    unverified_or_missing_count INTEGER NOT NULL DEFAULT 0,
    duplicate_evidence_count INTEGER NOT NULL DEFAULT 0,
    evidence_quality_status VARCHAR(30) NOT NULL DEFAULT 'EVALUATION_ONLY',
    confidence_score NUMERIC(5, 2),
    performance_score NUMERIC(5, 2),
    baseline_score NUMERIC(5, 2),
    degradation_detected BOOLEAN NOT NULL DEFAULT FALSE,
    dominant_user_ratio NUMERIC(5, 2),
    metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    explanation TEXT NOT NULL,
    evaluated_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ale_uid ON agent_learning_evaluations(evaluation_uid);
CREATE INDEX IF NOT EXISTS idx_ale_agent ON agent_learning_evaluations(agent_key);
CREATE INDEX IF NOT EXISTS idx_ale_agent_time ON agent_learning_evaluations(agent_key, created_at);
CREATE INDEX IF NOT EXISTS idx_ale_outlet ON agent_learning_evaluations(outlet_id);
CREATE INDEX IF NOT EXISTS idx_ale_quality ON agent_learning_evaluations(evidence_quality_status);

CREATE TABLE IF NOT EXISTS agent_learning_profiles (
    id SERIAL PRIMARY KEY,
    profile_uid VARCHAR(64) NOT NULL UNIQUE,
    agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE RESTRICT,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    outlet_scope_key VARCHAR(40) NOT NULL DEFAULT 'global',
    version INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(20) NOT NULL DEFAULT 'PROPOSED',
    parameters_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    evidence_summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    evaluation_id INTEGER REFERENCES agent_learning_evaluations(id) ON DELETE SET NULL,
    previous_active_profile_id INTEGER REFERENCES agent_learning_profiles(id) ON DELETE SET NULL,
    proposed_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    proposed_by_email VARCHAR(255) NOT NULL,
    approved_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    approved_by_email VARCHAR(255),
    rejected_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decision_reason TEXT,
    approved_at TIMESTAMPTZ,
    rejected_at TIMESTAMPTZ,
    rolled_back_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_alp_agent_scope_ver UNIQUE (agent_key, outlet_scope_key, version)
);
CREATE INDEX IF NOT EXISTS idx_alp_uid ON agent_learning_profiles(profile_uid);
CREATE INDEX IF NOT EXISTS idx_alp_agent ON agent_learning_profiles(agent_key);
CREATE INDEX IF NOT EXISTS idx_alp_agent_status ON agent_learning_profiles(agent_key, status);
CREATE INDEX IF NOT EXISTS idx_alp_outlet ON agent_learning_profiles(outlet_id);
CREATE INDEX IF NOT EXISTS idx_alp_status ON agent_learning_profiles(status);

CREATE TABLE IF NOT EXISTS agent_learning_audit_events (
    id SERIAL PRIMARY KEY,
    event_uid VARCHAR(64) NOT NULL UNIQUE,
    agent_key VARCHAR(60) NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    entity_type VARCHAR(40) NOT NULL,
    entity_uid VARCHAR(64) NOT NULL,
    event_type VARCHAR(60) NOT NULL,
    from_state VARCHAR(30),
    to_state VARCHAR(30),
    actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    actor_email VARCHAR(255) NOT NULL,
    reason TEXT,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_alae_uid ON agent_learning_audit_events(event_uid);
CREATE INDEX IF NOT EXISTS idx_alae_agent ON agent_learning_audit_events(agent_key);
CREATE INDEX IF NOT EXISTS idx_alae_agent_time ON agent_learning_audit_events(agent_key, created_at);
CREATE INDEX IF NOT EXISTS idx_alae_outlet ON agent_learning_audit_events(outlet_id);
CREATE INDEX IF NOT EXISTS idx_alae_entity ON agent_learning_audit_events(entity_uid);
CREATE INDEX IF NOT EXISTS idx_alae_type ON agent_learning_audit_events(event_type);

-- ---------------------------------------------------------------------
-- MODULE 7, PHASE 7.5: RISK-AWARE AUTONOMOUS EXECUTION (112 -> 116 tables)
-- Reuses existing autonomy_policies & autonomy_emergency_switches (P4.8.6)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS risk_assessments (
    id SERIAL PRIMARY KEY,
    assessment_uid VARCHAR(64) NOT NULL UNIQUE,
    action_record_id INTEGER REFERENCES action_records(id) ON DELETE SET NULL,
    action_type VARCHAR(60) NOT NULL,
    agent_key VARCHAR(60),
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    policy_id INTEGER REFERENCES autonomy_policies(id) ON DELETE SET NULL,
    policy_version INTEGER,
    risk_score NUMERIC(5, 2) NOT NULL,
    risk_level VARCHAR(20) NOT NULL,
    estimated_cost NUMERIC(14, 2),
    evidence_confidence NUMERIC(5, 2),
    evidence_freshness_hours NUMERIC(10, 2),
    has_conflict BOOLEAN NOT NULL DEFAULT FALSE,
    missing_metrics_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    learning_status VARCHAR(30),
    factor_scores_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    reasons_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    is_reassessment BOOLEAN NOT NULL DEFAULT FALSE,
    assessed_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ra_uid ON risk_assessments(assessment_uid);
CREATE INDEX IF NOT EXISTS idx_ra_action_rec ON risk_assessments(action_record_id);
CREATE INDEX IF NOT EXISTS idx_ra_action_type ON risk_assessments(action_type);
CREATE INDEX IF NOT EXISTS idx_ra_agent ON risk_assessments(agent_key);
CREATE INDEX IF NOT EXISTS idx_ra_outlet ON risk_assessments(outlet_id);
CREATE INDEX IF NOT EXISTS idx_ra_level ON risk_assessments(risk_level);
CREATE INDEX IF NOT EXISTS idx_ra_action_time ON risk_assessments(action_type, created_at);
CREATE INDEX IF NOT EXISTS idx_ra_level_outlet ON risk_assessments(risk_level, outlet_id);

CREATE TABLE IF NOT EXISTS execution_decisions (
    id SERIAL PRIMARY KEY,
    decision_uid VARCHAR(64) NOT NULL UNIQUE,
    risk_assessment_id INTEGER NOT NULL REFERENCES risk_assessments(id) ON DELETE CASCADE,
    action_record_id INTEGER REFERENCES action_records(id) ON DELETE SET NULL,
    action_type VARCHAR(60) NOT NULL,
    agent_key VARCHAR(60),
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    policy_id INTEGER REFERENCES autonomy_policies(id) ON DELETE SET NULL,
    policy_version INTEGER,
    decision VARCHAR(30) NOT NULL,
    decision_reasons_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    blocking_gates_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    checks_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    execution_status VARCHAR(30) NOT NULL DEFAULT 'PREVIEW',
    executed_action_id INTEGER REFERENCES action_records(id) ON DELETE SET NULL,
    executed_at TIMESTAMPTZ,
    idempotency_key VARCHAR(120) UNIQUE,
    requested_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ed_uid ON execution_decisions(decision_uid);
CREATE INDEX IF NOT EXISTS idx_ed_ra ON execution_decisions(risk_assessment_id);
CREATE INDEX IF NOT EXISTS idx_ed_action_rec ON execution_decisions(action_record_id);
CREATE INDEX IF NOT EXISTS idx_ed_action_type ON execution_decisions(action_type);
CREATE INDEX IF NOT EXISTS idx_ed_agent ON execution_decisions(agent_key);
CREATE INDEX IF NOT EXISTS idx_ed_outlet ON execution_decisions(outlet_id);
CREATE INDEX IF NOT EXISTS idx_ed_decision ON execution_decisions(decision);
CREATE INDEX IF NOT EXISTS idx_ed_exec_status ON execution_decisions(execution_status);
CREATE INDEX IF NOT EXISTS idx_ed_decision_outlet ON execution_decisions(decision, outlet_id);
CREATE INDEX IF NOT EXISTS idx_ed_status_time ON execution_decisions(execution_status, created_at);

CREATE TABLE IF NOT EXISTS autonomy_policy_versions (
    id SERIAL PRIMARY KEY,
    version_uid VARCHAR(64) NOT NULL UNIQUE,
    policy_id INTEGER NOT NULL REFERENCES autonomy_policies(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL,
    snapshot_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    change_reason TEXT NOT NULL,
    changed_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    changed_by_email VARCHAR(255) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_apv_policy_version UNIQUE (policy_id, version_number)
);
CREATE INDEX IF NOT EXISTS idx_apv_uid ON autonomy_policy_versions(version_uid);
CREATE INDEX IF NOT EXISTS idx_apv_policy ON autonomy_policy_versions(policy_id);

CREATE TABLE IF NOT EXISTS execution_risk_audit_events (
    id SERIAL PRIMARY KEY,
    event_uid VARCHAR(64) NOT NULL UNIQUE,
    event_type VARCHAR(60) NOT NULL,
    entity_type VARCHAR(40) NOT NULL,
    entity_uid VARCHAR(64) NOT NULL,
    action_type VARCHAR(60),
    agent_key VARCHAR(60),
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    from_state VARCHAR(30),
    to_state VARCHAR(30),
    actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    actor_email VARCHAR(255) NOT NULL,
    reason TEXT,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_erae_uid ON execution_risk_audit_events(event_uid);
CREATE INDEX IF NOT EXISTS idx_erae_type ON execution_risk_audit_events(event_type);
CREATE INDEX IF NOT EXISTS idx_erae_entity ON execution_risk_audit_events(entity_uid);
CREATE INDEX IF NOT EXISTS idx_erae_type_time ON execution_risk_audit_events(event_type, created_at);
CREATE INDEX IF NOT EXISTS idx_erae_outlet ON execution_risk_audit_events(outlet_id);

-- ---------------------------------------------------------------------
-- MODULE 7, PHASE 7.6: AGENT PERFORMANCE EVALUATION & GOVERNANCE (116 -> 121 tables)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agent_evaluation_runs (
    id SERIAL PRIMARY KEY,
    eval_run_uid VARCHAR(64) NOT NULL UNIQUE,
    scope_type VARCHAR(30) NOT NULL,
    agent_key VARCHAR(60) REFERENCES agent_registry(key) ON DELETE SET NULL,
    orchestration_run_id INTEGER REFERENCES orchestration_runs(id) ON DELETE SET NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    window_days INTEGER NOT NULL DEFAULT 30,
    policy_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    status VARCHAR(30) NOT NULL DEFAULT 'COMPLETED',
    degradation_count INTEGER NOT NULL DEFAULT 0,
    baseline_eval_run_id INTEGER REFERENCES agent_evaluation_runs(id) ON DELETE SET NULL,
    summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    idempotency_key VARCHAR(120) UNIQUE,
    triggered_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_aer_uid ON agent_evaluation_runs(eval_run_uid);
CREATE INDEX IF NOT EXISTS idx_aer_scope ON agent_evaluation_runs(scope_type);
CREATE INDEX IF NOT EXISTS idx_aer_agent ON agent_evaluation_runs(agent_key);
CREATE INDEX IF NOT EXISTS idx_aer_status ON agent_evaluation_runs(status);
CREATE INDEX IF NOT EXISTS idx_aer_scope_time ON agent_evaluation_runs(scope_type, created_at);
CREATE INDEX IF NOT EXISTS idx_aer_outlet ON agent_evaluation_runs(outlet_id);

CREATE TABLE IF NOT EXISTS agent_evaluation_results (
    id SERIAL PRIMARY KEY,
    result_uid VARCHAR(64) NOT NULL UNIQUE,
    eval_run_id INTEGER NOT NULL REFERENCES agent_evaluation_runs(id) ON DELETE CASCADE,
    agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE RESTRICT,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    sample_count_tasks INTEGER NOT NULL DEFAULT 0,
    sample_count_recommendations INTEGER NOT NULL DEFAULT 0,
    sample_count_delegations INTEGER NOT NULL DEFAULT 0,
    sample_count_decisions INTEGER NOT NULL DEFAULT 0,
    evidence_status VARCHAR(30) NOT NULL DEFAULT 'INSUFFICIENT_DATA',
    confidence_level VARCHAR(20) NOT NULL DEFAULT 'NONE',
    overall_score NUMERIC(5, 2),
    baseline_score NUMERIC(5, 2),
    degradation_detected BOOLEAN NOT NULL DEFAULT FALSE,
    operational_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    decision_quality_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    collaboration_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    governance_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    learning_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    findings_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    warnings_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    recommendations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_aeres_run_agent UNIQUE (eval_run_id, agent_key)
);
CREATE INDEX IF NOT EXISTS idx_aeres_uid ON agent_evaluation_results(result_uid);
CREATE INDEX IF NOT EXISTS idx_aeres_run ON agent_evaluation_results(eval_run_id);
CREATE INDEX IF NOT EXISTS idx_aeres_agent ON agent_evaluation_results(agent_key);
CREATE INDEX IF NOT EXISTS idx_aeres_outlet ON agent_evaluation_results(outlet_id);
CREATE INDEX IF NOT EXISTS idx_aeres_ev_status ON agent_evaluation_results(evidence_status);
CREATE INDEX IF NOT EXISTS idx_aeres_agent_time ON agent_evaluation_results(agent_key, created_at);

CREATE TABLE IF NOT EXISTS agent_governance_states (
    id SERIAL PRIMARY KEY,
    agent_key VARCHAR(60) NOT NULL UNIQUE REFERENCES agent_registry(key) ON DELETE CASCADE,
    lifecycle_status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE',
    restrictions_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    reason TEXT,
    policy_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    version INTEGER NOT NULL DEFAULT 1,
    updated_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    updated_by_email VARCHAR(255),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ags_agent ON agent_governance_states(agent_key);
CREATE INDEX IF NOT EXISTS idx_ags_status ON agent_governance_states(lifecycle_status);

CREATE TABLE IF NOT EXISTS agent_governance_requests (
    id SERIAL PRIMARY KEY,
    request_uid VARCHAR(64) NOT NULL UNIQUE,
    agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE RESTRICT,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    current_status VARCHAR(20) NOT NULL,
    requested_status VARCHAR(20) NOT NULL,
    restrictions_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    reason TEXT NOT NULL,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    status VARCHAR(25) NOT NULL DEFAULT 'PENDING_APPROVAL',
    requested_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    requested_by_email VARCHAR(255) NOT NULL,
    decided_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decided_by_email VARCHAR(255),
    decision_reason TEXT,
    decided_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_agr_uid ON agent_governance_requests(request_uid);
CREATE INDEX IF NOT EXISTS idx_agr_agent ON agent_governance_requests(agent_key);
CREATE INDEX IF NOT EXISTS idx_agr_status ON agent_governance_requests(status);
CREATE INDEX IF NOT EXISTS idx_agr_agent_status ON agent_governance_requests(agent_key, status);
CREATE INDEX IF NOT EXISTS idx_agr_outlet ON agent_governance_requests(outlet_id);

CREATE TABLE IF NOT EXISTS agent_governance_audit_events (
    id SERIAL PRIMARY KEY,
    event_uid VARCHAR(64) NOT NULL UNIQUE,
    agent_key VARCHAR(60) NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    event_type VARCHAR(60) NOT NULL,
    from_state VARCHAR(30),
    to_state VARCHAR(30),
    policy_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    actor_email VARCHAR(255) NOT NULL,
    reason TEXT,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_agae_uid ON agent_governance_audit_events(event_uid);
CREATE INDEX IF NOT EXISTS idx_agae_agent ON agent_governance_audit_events(agent_key);
CREATE INDEX IF NOT EXISTS idx_agae_type ON agent_governance_audit_events(event_type);
CREATE INDEX IF NOT EXISTS idx_agae_agent_time ON agent_governance_audit_events(agent_key, created_at);
CREATE INDEX IF NOT EXISTS idx_agae_outlet ON agent_governance_audit_events(outlet_id);

-- Module 8.1: Cross-Outlet Intelligence & Benchmarking Foundation (121 -> 125)
CREATE TABLE IF NOT EXISTS benchmark_profiles (
    id SERIAL PRIMARY KEY,
    profile_key VARCHAR(80) NOT NULL UNIQUE,
    name VARCHAR(160) NOT NULL,
    description TEXT,
    methodology_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    domain_weights_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    metric_weights_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    outlier_iqr_multiplier NUMERIC(5, 2) NOT NULL DEFAULT 1.5,
    min_comparable_outlets INTEGER NOT NULL DEFAULT 2,
    min_completeness_pct NUMERIC(5, 2) NOT NULL DEFAULT 35.0,
    include_inactive BOOLEAN NOT NULL DEFAULT FALSE,
    is_default BOOLEAN NOT NULL DEFAULT FALSE,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_bm_prof_key ON benchmark_profiles(profile_key);

CREATE TABLE IF NOT EXISTS benchmark_runs (
    id SERIAL PRIMARY KEY,
    run_uid VARCHAR(64) NOT NULL UNIQUE,
    profile_id INTEGER REFERENCES benchmark_profiles(id) ON DELETE SET NULL,
    methodology_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    title VARCHAR(200) NOT NULL,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    comparison_days INTEGER NOT NULL,
    scope_type VARCHAR(30) NOT NULL,
    region VARCHAR(50),
    outlet_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    status VARCHAR(30) NOT NULL DEFAULT 'COMPLETED',
    outlet_count INTEGER NOT NULL DEFAULT 0,
    ranked_count INTEGER NOT NULL DEFAULT 0,
    excluded_count INTEGER NOT NULL DEFAULT 0,
    data_completeness_avg NUMERIC(5, 2),
    weights_snapshot_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    limitations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    orchestration_run_id INTEGER REFERENCES orchestration_runs(id) ON DELETE SET NULL,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_bm_run_uid ON benchmark_runs(run_uid);
CREATE INDEX IF NOT EXISTS idx_bm_run_scope_time ON benchmark_runs(scope_type, created_at);
CREATE INDEX IF NOT EXISTS idx_bm_run_region ON benchmark_runs(region);
CREATE INDEX IF NOT EXISTS idx_bm_run_status ON benchmark_runs(status);
CREATE INDEX IF NOT EXISTS idx_bm_run_created ON benchmark_runs(created_at);

CREATE TABLE IF NOT EXISTS benchmark_outlet_scores (
    id SERIAL PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES benchmark_runs(id) ON DELETE CASCADE,
    outlet_id INTEGER NOT NULL REFERENCES outlets(id) ON DELETE CASCADE,
    outlet_name VARCHAR(150) NOT NULL,
    outlet_code VARCHAR(20) NOT NULL,
    region VARCHAR(50) NOT NULL,
    rank INTEGER,
    tier VARCHAR(30) NOT NULL,
    composite_score NUMERIC(5, 2),
    financial_score NUMERIC(5, 2),
    operational_score NUMERIC(5, 2),
    marketing_score NUMERIC(5, 2),
    data_completeness NUMERIC(5, 2) NOT NULL DEFAULT 0,
    confidence_level VARCHAR(20) NOT NULL DEFAULT 'INSUFFICIENT',
    comparability_group VARCHAR(80) NOT NULL DEFAULT 'standard',
    is_comparable BOOLEAN NOT NULL DEFAULT TRUE,
    exclusion_reason TEXT,
    metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    normalized_scores_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    missing_metrics_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    outlier_flags_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_bm_score_run_outlet UNIQUE (run_id, outlet_id)
);
CREATE INDEX IF NOT EXISTS idx_bm_score_run ON benchmark_outlet_scores(run_id);
CREATE INDEX IF NOT EXISTS idx_bm_score_run_rank ON benchmark_outlet_scores(run_id, rank);
CREATE INDEX IF NOT EXISTS idx_bm_score_outlet ON benchmark_outlet_scores(outlet_id);

CREATE TABLE IF NOT EXISTS benchmark_findings (
    id SERIAL PRIMARY KEY,
    finding_uid VARCHAR(64) NOT NULL UNIQUE,
    run_id INTEGER NOT NULL REFERENCES benchmark_runs(id) ON DELETE CASCADE,
    finding_type VARCHAR(30) NOT NULL,
    domain VARCHAR(30) NOT NULL,
    severity VARCHAR(20) NOT NULL DEFAULT 'medium',
    source_outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    target_outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    metric_key VARCHAR(60),
    delta_value NUMERIC(14, 4),
    observation_kind VARCHAR(20) NOT NULL DEFAULT 'inferred',
    title VARCHAR(240) NOT NULL,
    explanation TEXT NOT NULL,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    recommendation_id INTEGER REFERENCES recommendations(id) ON DELETE SET NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'OPEN',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_bm_find_uid ON benchmark_findings(finding_uid);
CREATE INDEX IF NOT EXISTS idx_bm_find_run ON benchmark_findings(run_id);
CREATE INDEX IF NOT EXISTS idx_bm_find_run_type ON benchmark_findings(run_id, finding_type);
CREATE INDEX IF NOT EXISTS idx_bm_find_domain ON benchmark_findings(domain);
CREATE INDEX IF NOT EXISTS idx_bm_find_severity ON benchmark_findings(severity);
CREATE INDEX IF NOT EXISTS idx_bm_find_status ON benchmark_findings(status);

-- Module 8.2: Predictive Business Optimization (125 -> 126)
CREATE TABLE IF NOT EXISTS business_optimization_runs (
    id SERIAL PRIMARY KEY,
    run_uid VARCHAR(64) NOT NULL UNIQUE,
    title VARCHAR(200) NOT NULL,
    scope_type VARCHAR(30) NOT NULL,
    region VARCHAR(50),
    outlet_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    horizon_days INTEGER NOT NULL DEFAULT 14,
    lookback_days INTEGER NOT NULL DEFAULT 30,
    as_of_date DATE NOT NULL,
    methodology_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    status VARCHAR(30) NOT NULL DEFAULT 'COMPLETED',
    outlet_count INTEGER NOT NULL DEFAULT 0,
    high_risk_count INTEGER NOT NULL DEFAULT 0,
    opportunity_count INTEGER NOT NULL DEFAULT 0,
    data_completeness_avg NUMERIC(5, 2),
    summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    outlet_assessments_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    opportunities_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    limitations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    benchmark_run_id INTEGER REFERENCES benchmark_runs(id) ON DELETE SET NULL,
    orchestration_run_id INTEGER REFERENCES orchestration_runs(id) ON DELETE SET NULL,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_bopt_run_uid ON business_optimization_runs(run_uid);
CREATE INDEX IF NOT EXISTS idx_bopt_run_scope_time ON business_optimization_runs(scope_type, created_at);
CREATE INDEX IF NOT EXISTS idx_bopt_run_region ON business_optimization_runs(region);
CREATE INDEX IF NOT EXISTS idx_bopt_run_status ON business_optimization_runs(status);
CREATE INDEX IF NOT EXISTS idx_bopt_run_created ON business_optimization_runs(created_at);

-- Module 8.3: Multi-Agent Strategic Planning (126 -> 130)
CREATE TABLE IF NOT EXISTS strategic_planning_runs (
    id SERIAL PRIMARY KEY,
    run_uid VARCHAR(64) NOT NULL UNIQUE,
    idempotency_key VARCHAR(120) UNIQUE,
    title VARCHAR(200) NOT NULL,
    objective_type VARCHAR(50) NOT NULL,
    objective_text TEXT NOT NULL,
    scope_type VARCHAR(30) NOT NULL,
    region VARCHAR(50),
    outlet_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    horizon_days INTEGER NOT NULL DEFAULT 30,
    lookback_days INTEGER NOT NULL DEFAULT 30,
    methodology_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    weights_version VARCHAR(20) NOT NULL DEFAULT 'weights_v1.0',
    weights_snapshot_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(30) NOT NULL DEFAULT 'CREATED',
    participating_agents_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    agent_summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    missing_inputs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    limitations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    orchestration_run_id INTEGER REFERENCES orchestration_runs(id) ON DELETE SET NULL,
    optimization_run_id INTEGER REFERENCES business_optimization_runs(id) ON DELETE SET NULL,
    benchmark_run_id INTEGER REFERENCES benchmark_runs(id) ON DELETE SET NULL,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_sp_run_uid ON strategic_planning_runs(run_uid);
CREATE INDEX IF NOT EXISTS idx_sp_run_idem ON strategic_planning_runs(idempotency_key);
CREATE INDEX IF NOT EXISTS idx_sp_run_obj_type ON strategic_planning_runs(objective_type);
CREATE INDEX IF NOT EXISTS idx_sp_run_scope_time ON strategic_planning_runs(scope_type, created_at);
CREATE INDEX IF NOT EXISTS idx_sp_run_region ON strategic_planning_runs(region);
CREATE INDEX IF NOT EXISTS idx_sp_run_status ON strategic_planning_runs(status);
CREATE INDEX IF NOT EXISTS idx_sp_run_created ON strategic_planning_runs(created_at);

CREATE TABLE IF NOT EXISTS strategic_agent_contributions (
    id SERIAL PRIMARY KEY,
    contribution_uid VARCHAR(64) NOT NULL UNIQUE,
    planning_run_id INTEGER NOT NULL REFERENCES strategic_planning_runs(id) ON DELETE CASCADE,
    agent_key VARCHAR(60) NOT NULL REFERENCES agent_registry(key) ON DELETE RESTRICT,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    orchestration_result_uid VARCHAR(64),
    domain VARCHAR(40) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'AVAILABLE',
    signal_direction VARCHAR(40) NOT NULL DEFAULT 'neutral',
    confidence NUMERIC(5, 2),
    summary TEXT NOT NULL,
    recommendations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    assumptions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    missing_data_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    data_timestamp TIMESTAMPTZ,
    duration_ms NUMERIC(12, 2),
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_sp_contrib_uid ON strategic_agent_contributions(contribution_uid);
CREATE INDEX IF NOT EXISTS idx_sp_contrib_run ON strategic_agent_contributions(planning_run_id);
CREATE INDEX IF NOT EXISTS idx_sp_contrib_agent ON strategic_agent_contributions(agent_key);
CREATE INDEX IF NOT EXISTS idx_sp_contrib_outlet ON strategic_agent_contributions(outlet_id);
CREATE INDEX IF NOT EXISTS idx_sp_contrib_run_agent ON strategic_agent_contributions(planning_run_id, agent_key);
CREATE INDEX IF NOT EXISTS idx_sp_contrib_status ON strategic_agent_contributions(status);

CREATE TABLE IF NOT EXISTS strategic_planning_conflicts (
    id SERIAL PRIMARY KEY,
    conflict_uid VARCHAR(64) NOT NULL UNIQUE,
    planning_run_id INTEGER NOT NULL REFERENCES strategic_planning_runs(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    conflict_category VARCHAR(40) NOT NULL,
    severity VARCHAR(20) NOT NULL DEFAULT 'high',
    status VARCHAR(30) NOT NULL DEFAULT 'DETECTED',
    involved_agents_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    conflicting_recommendations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    title VARCHAR(240) NOT NULL,
    description TEXT NOT NULL,
    resolution_method VARCHAR(40),
    final_resolution TEXT,
    requires_human_intervention BOOLEAN NOT NULL DEFAULT TRUE,
    resolved_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    resolved_at TIMESTAMPTZ,
    orchestration_conflict_id INTEGER REFERENCES orchestration_conflicts(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_sp_conflict_uid ON strategic_planning_conflicts(conflict_uid);
CREATE INDEX IF NOT EXISTS idx_sp_conflict_run ON strategic_planning_conflicts(planning_run_id);
CREATE INDEX IF NOT EXISTS idx_sp_conflict_run_status ON strategic_planning_conflicts(planning_run_id, status);
CREATE INDEX IF NOT EXISTS idx_sp_conflict_cat ON strategic_planning_conflicts(conflict_category);
CREATE INDEX IF NOT EXISTS idx_sp_conflict_outlet ON strategic_planning_conflicts(outlet_id);
CREATE INDEX IF NOT EXISTS idx_sp_conflict_status ON strategic_planning_conflicts(status);

CREATE TABLE IF NOT EXISTS strategic_plans (
    id SERIAL PRIMARY KEY,
    plan_uid VARCHAR(64) NOT NULL UNIQUE,
    planning_run_id INTEGER NOT NULL REFERENCES strategic_planning_runs(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    strategy_key VARCHAR(60) NOT NULL,
    title VARCHAR(240) NOT NULL,
    objective_type VARCHAR(50) NOT NULL,
    summary TEXT NOT NULL,
    is_candidate BOOLEAN NOT NULL DEFAULT TRUE,
    is_selected BOOLEAN NOT NULL DEFAULT FALSE,
    rank INTEGER,
    status VARCHAR(30) NOT NULL DEFAULT 'DRAFT',
    initiatives_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    expected_outcome_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    assumptions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    uncertainty_note TEXT NOT NULL,
    resource_requirements_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    financial_implications_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    constraints_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    hard_constraints_passed BOOLEAN NOT NULL DEFAULT TRUE,
    constraint_violations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    unknown_constraints_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    evaluation_scores_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    weighted_score NUMERIC(6, 2),
    confidence_level VARCHAR(20) NOT NULL DEFAULT 'LOW',
    execution_complexity VARCHAR(20) NOT NULL DEFAULT 'MEDIUM',
    operational_risk_level VARCHAR(20) NOT NULL DEFAULT 'MEDIUM',
    horizon_days INTEGER NOT NULL DEFAULT 30,
    dependencies_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    conflict_uids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    scenario_simulation_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    approval_request_id INTEGER REFERENCES approval_requests(id) ON DELETE SET NULL,
    submitted_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decided_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    decision_reason TEXT,
    submitted_at TIMESTAMPTZ,
    decided_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    outcome_evaluation_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_sp_plan_run_key_outlet UNIQUE (planning_run_id, strategy_key, outlet_id)
);
CREATE INDEX IF NOT EXISTS idx_sp_plan_uid ON strategic_plans(plan_uid);
CREATE INDEX IF NOT EXISTS idx_sp_plan_run ON strategic_plans(planning_run_id);
CREATE INDEX IF NOT EXISTS idx_sp_plan_run_rank ON strategic_plans(planning_run_id, rank);
CREATE INDEX IF NOT EXISTS idx_sp_plan_outlet ON strategic_plans(outlet_id);
CREATE INDEX IF NOT EXISTS idx_sp_plan_status ON strategic_plans(status);
CREATE INDEX IF NOT EXISTS idx_sp_plan_selected ON strategic_plans(is_selected);
CREATE INDEX IF NOT EXISTS idx_sp_plan_approval ON strategic_plans(approval_request_id);
CREATE INDEX IF NOT EXISTS idx_sp_plan_created ON strategic_plans(created_at);

-- Module 8.4: Revenue & Profitability Optimization (130 -> 133)
CREATE TABLE IF NOT EXISTS revenue_analysis_runs (
    id SERIAL PRIMARY KEY,
    run_uid VARCHAR(64) NOT NULL UNIQUE,
    idempotency_key VARCHAR(120) UNIQUE,
    title VARCHAR(200) NOT NULL,
    scope_type VARCHAR(30) NOT NULL,
    region VARCHAR(50),
    outlet_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    period_start DATE NOT NULL,
    period_end DATE NOT NULL,
    comparison_days INTEGER NOT NULL,
    methodology_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    status VARCHAR(30) NOT NULL DEFAULT 'COMPLETED',
    data_availability_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    outlet_metrics_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    product_mix_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    trends_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    profitability_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    limitations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    benchmark_run_id INTEGER REFERENCES benchmark_runs(id) ON DELETE SET NULL,
    optimization_run_id INTEGER REFERENCES business_optimization_runs(id) ON DELETE SET NULL,
    strategic_planning_run_id INTEGER REFERENCES strategic_planning_runs(id) ON DELETE SET NULL,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_rev_run_uid ON revenue_analysis_runs(run_uid);
CREATE INDEX IF NOT EXISTS idx_rev_run_idem ON revenue_analysis_runs(idempotency_key);
CREATE INDEX IF NOT EXISTS idx_rev_run_scope_time ON revenue_analysis_runs(scope_type, created_at);
CREATE INDEX IF NOT EXISTS idx_rev_run_region ON revenue_analysis_runs(region);
CREATE INDEX IF NOT EXISTS idx_rev_run_created ON revenue_analysis_runs(created_at);

CREATE TABLE IF NOT EXISTS revenue_opportunities (
    id SERIAL PRIMARY KEY,
    opportunity_uid VARCHAR(64) NOT NULL UNIQUE,
    dedup_key VARCHAR(160) UNIQUE,
    analysis_run_id INTEGER NOT NULL REFERENCES revenue_analysis_runs(id) ON DELETE CASCADE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    category VARCHAR(40) NOT NULL,
    priority VARCHAR(20) NOT NULL DEFAULT 'medium',
    priority_score NUMERIC(6, 2) NOT NULL DEFAULT 50.0,
    title VARCHAR(240) NOT NULL,
    evidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    supporting_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    expected_impact_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    assumptions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    uncertainty_note TEXT NOT NULL,
    confidence_level VARCHAR(20) NOT NULL DEFAULT 'LOW',
    resource_requirements_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    execution_complexity VARCHAR(20) NOT NULL DEFAULT 'MEDIUM',
    risk_level VARCHAR(20) NOT NULL DEFAULT 'MEDIUM',
    horizon_days INTEGER NOT NULL DEFAULT 30,
    expires_at TIMESTAMPTZ,
    approval_required BOOLEAN NOT NULL DEFAULT TRUE,
    status VARCHAR(30) NOT NULL DEFAULT 'OPEN',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_rev_opp_uid ON revenue_opportunities(opportunity_uid);
CREATE INDEX IF NOT EXISTS idx_rev_opp_run ON revenue_opportunities(analysis_run_id);
CREATE INDEX IF NOT EXISTS idx_rev_opp_outlet ON revenue_opportunities(outlet_id);
CREATE INDEX IF NOT EXISTS idx_rev_opp_product ON revenue_opportunities(product_id);
CREATE INDEX IF NOT EXISTS idx_rev_opp_cat ON revenue_opportunities(category);
CREATE INDEX IF NOT EXISTS idx_rev_opp_status ON revenue_opportunities(status);

CREATE TABLE IF NOT EXISTS revenue_scenario_evaluations (
    id SERIAL PRIMARY KEY,
    scenario_uid VARCHAR(64) NOT NULL UNIQUE,
    idempotency_key VARCHAR(120) UNIQUE,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    scenario_type VARCHAR(40) NOT NULL,
    scenario_name VARCHAR(120) NOT NULL,
    scenario_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    baseline_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    assumptions_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    simulated_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    sensitivity_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    margin_basis VARCHAR(40) NOT NULL DEFAULT 'unavailable',
    uncertainty_note TEXT NOT NULL,
    is_simulation_only BOOLEAN NOT NULL DEFAULT TRUE,
    linked_scenario_simulation_id INTEGER REFERENCES scenario_simulations(id) ON DELETE SET NULL,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_rev_scen_uid ON revenue_scenario_evaluations(scenario_uid);
CREATE INDEX IF NOT EXISTS idx_rev_scen_idem ON revenue_scenario_evaluations(idempotency_key);
CREATE INDEX IF NOT EXISTS idx_rev_scen_outlet ON revenue_scenario_evaluations(outlet_id);
CREATE INDEX IF NOT EXISTS idx_rev_scen_type ON revenue_scenario_evaluations(scenario_type);
CREATE INDEX IF NOT EXISTS idx_rev_scen_created ON revenue_scenario_evaluations(created_at);

-- Module 8.5: Explainable Business Decision Intelligence (133 -> 136)
CREATE TABLE IF NOT EXISTS decision_explanations (
    id SERIAL PRIMARY KEY,
    explanation_uid VARCHAR(64) NOT NULL UNIQUE,
    source_module VARCHAR(50) NOT NULL,
    source_entity VARCHAR(60) NOT NULL,
    source_record_id INTEGER NOT NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    domain VARCHAR(40) NOT NULL,
    title VARCHAR(255) NOT NULL,
    category VARCHAR(60) NOT NULL,
    priority VARCHAR(20) NOT NULL DEFAULT 'medium',
    status VARCHAR(30) NOT NULL DEFAULT 'ACTIVE',
    coverage_status VARCHAR(30) NOT NULL DEFAULT 'SUPPORTED',
    current_version INTEGER NOT NULL DEFAULT 1,
    methodology_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    confidence_methodology_version VARCHAR(20) NOT NULL DEFAULT 'conf_v1.0',
    decision_summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    evidence_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    reasoning_chain_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    assumptions_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    limitations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    confidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    alternatives_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    risk_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    quality_evaluation_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    approval_requirements_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    strategic_planning_run_id INTEGER REFERENCES strategic_planning_runs(id) ON DELETE SET NULL,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_dec_expl_source UNIQUE (source_module, source_entity, source_record_id)
);
CREATE INDEX IF NOT EXISTS idx_dec_expl_uid ON decision_explanations(explanation_uid);
CREATE INDEX IF NOT EXISTS idx_dec_expl_source ON decision_explanations(source_module, source_entity, source_record_id);
CREATE INDEX IF NOT EXISTS idx_dec_expl_outlet ON decision_explanations(outlet_id);
CREATE INDEX IF NOT EXISTS idx_dec_expl_domain ON decision_explanations(domain);
CREATE INDEX IF NOT EXISTS idx_dec_expl_status ON decision_explanations(status);
CREATE INDEX IF NOT EXISTS idx_dec_expl_coverage ON decision_explanations(coverage_status);
CREATE INDEX IF NOT EXISTS idx_dec_expl_created ON decision_explanations(created_at);

CREATE TABLE IF NOT EXISTS decision_explanation_versions (
    id SERIAL PRIMARY KEY,
    version_uid VARCHAR(64) NOT NULL UNIQUE,
    explanation_id INTEGER NOT NULL REFERENCES decision_explanations(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL,
    methodology_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    snapshot_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    change_reason TEXT NOT NULL,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_dec_expl_ver_num UNIQUE (explanation_id, version_number)
);
CREATE INDEX IF NOT EXISTS idx_dec_expl_ver_uid ON decision_explanation_versions(version_uid);
CREATE INDEX IF NOT EXISTS idx_dec_expl_ver_expl ON decision_explanation_versions(explanation_id);

CREATE TABLE IF NOT EXISTS decision_explanation_outcomes (
    id SERIAL PRIMARY KEY,
    outcome_uid VARCHAR(64) NOT NULL UNIQUE,
    explanation_id INTEGER NOT NULL REFERENCES decision_explanations(id) ON DELETE CASCADE,
    explanation_version INTEGER NOT NULL,
    decision_status VARCHAR(30) NOT NULL,
    previous_status VARCHAR(30),
    actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    actor_role VARCHAR(40) NOT NULL,
    actor_email VARCHAR(255) NOT NULL,
    reason TEXT,
    approval_request_id INTEGER REFERENCES approval_requests(id) ON DELETE SET NULL,
    execution_ref VARCHAR(120),
    outcome_metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    idempotency_key VARCHAR(120) UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_dec_expl_out_uid ON decision_explanation_outcomes(outcome_uid);
CREATE INDEX IF NOT EXISTS idx_dec_expl_out_expl ON decision_explanation_outcomes(explanation_id);
CREATE INDEX IF NOT EXISTS idx_dec_expl_out_status ON decision_explanation_outcomes(decision_status);
CREATE INDEX IF NOT EXISTS idx_dec_expl_out_idem ON decision_explanation_outcomes(idempotency_key);

-- Module 8.6: Enterprise Optimization Governance & Evaluation (136 -> 140)
CREATE TABLE IF NOT EXISTS enterprise_governance_policies (
    id SERIAL PRIMARY KEY,
    policy_key VARCHAR(80) NOT NULL UNIQUE,
    name VARCHAR(180) NOT NULL,
    category VARCHAR(40) NOT NULL,
    description TEXT NOT NULL,
    current_version INTEGER NOT NULL DEFAULT 1,
    thresholds_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    severity VARCHAR(20) NOT NULL DEFAULT 'high',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    is_blocking BOOLEAN NOT NULL DEFAULT FALSE,
    source_reference VARCHAR(120),
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_egp_key ON enterprise_governance_policies(policy_key);
CREATE INDEX IF NOT EXISTS idx_egp_category ON enterprise_governance_policies(category);
CREATE INDEX IF NOT EXISTS idx_egp_active ON enterprise_governance_policies(is_active);

CREATE TABLE IF NOT EXISTS enterprise_policy_versions (
    id SERIAL PRIMARY KEY,
    version_uid VARCHAR(64) NOT NULL UNIQUE,
    policy_id INTEGER NOT NULL REFERENCES enterprise_governance_policies(id) ON DELETE CASCADE,
    version_number INTEGER NOT NULL,
    thresholds_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    change_reason TEXT NOT NULL,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_egpv_policy_ver UNIQUE (policy_id, version_number)
);
CREATE INDEX IF NOT EXISTS idx_egpv_uid ON enterprise_policy_versions(version_uid);
CREATE INDEX IF NOT EXISTS idx_egpv_policy ON enterprise_policy_versions(policy_id);

CREATE TABLE IF NOT EXISTS enterprise_governance_runs (
    id SERIAL PRIMARY KEY,
    run_uid VARCHAR(64) NOT NULL UNIQUE,
    idempotency_key VARCHAR(120) UNIQUE,
    title VARCHAR(200) NOT NULL,
    scope_type VARCHAR(30) NOT NULL,
    region VARCHAR(50),
    outlet_ids_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    methodology_version VARCHAR(20) NOT NULL DEFAULT 'v1.0',
    status VARCHAR(30) NOT NULL DEFAULT 'COMPLETED',
    policy_results_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    policy_summary_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    scorecard_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    monitoring_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    limitations_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_egr_uid ON enterprise_governance_runs(run_uid);
CREATE INDEX IF NOT EXISTS idx_egr_idem ON enterprise_governance_runs(idempotency_key);
CREATE INDEX IF NOT EXISTS idx_egr_scope_time ON enterprise_governance_runs(scope_type, created_at);
CREATE INDEX IF NOT EXISTS idx_egr_region ON enterprise_governance_runs(region);
CREATE INDEX IF NOT EXISTS idx_egr_created ON enterprise_governance_runs(created_at);

CREATE TABLE IF NOT EXISTS enterprise_governance_issues (
    id SERIAL PRIMARY KEY,
    issue_uid VARCHAR(64) NOT NULL UNIQUE,
    dedup_key VARCHAR(180) NOT NULL UNIQUE,
    governance_run_id INTEGER REFERENCES enterprise_governance_runs(id) ON DELETE SET NULL,
    outlet_id INTEGER REFERENCES outlets(id) ON DELETE SET NULL,
    category VARCHAR(50) NOT NULL,
    severity VARCHAR(20) NOT NULL DEFAULT 'high',
    source_module VARCHAR(50) NOT NULL,
    source_entity VARCHAR(60) NOT NULL,
    source_record_id INTEGER,
    title VARCHAR(240) NOT NULL,
    description TEXT NOT NULL,
    evidence_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    remediation TEXT NOT NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'OPEN',
    history_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    resolved_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    resolved_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_egi_uid ON enterprise_governance_issues(issue_uid);
CREATE INDEX IF NOT EXISTS idx_egi_dedup ON enterprise_governance_issues(dedup_key);
CREATE INDEX IF NOT EXISTS idx_egi_run ON enterprise_governance_issues(governance_run_id);
CREATE INDEX IF NOT EXISTS idx_egi_outlet ON enterprise_governance_issues(outlet_id);
CREATE INDEX IF NOT EXISTS idx_egi_cat ON enterprise_governance_issues(category);
CREATE INDEX IF NOT EXISTS idx_egi_sev ON enterprise_governance_issues(severity);
CREATE INDEX IF NOT EXISTS idx_egi_status ON enterprise_governance_issues(status);
