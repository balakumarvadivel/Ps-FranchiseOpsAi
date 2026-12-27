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
