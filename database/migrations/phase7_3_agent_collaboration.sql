-- Module 7, Phase 7.3: Agent Collaboration & Delegation
-- Additive, Idempotent Migration (101 -> 107 tables on Phase 7.2 baseline)
-- Adds 6 tables:
--   agent_collaborations, agent_delegation_policies, agent_shared_contexts,
--   agent_delegations, agent_collaboration_messages, agent_collaborative_findings
--
-- Rollback (manual, drops Phase 7.3 tables cleanly in FK order):
--   DROP TABLE IF EXISTS agent_collaborative_findings;
--   DROP TABLE IF EXISTS agent_collaboration_messages;
--   DROP TABLE IF EXISTS agent_delegations;
--   DROP TABLE IF EXISTS agent_shared_contexts;
--   DROP TABLE IF EXISTS agent_delegation_policies;
--   DROP TABLE IF EXISTS agent_collaborations;

BEGIN;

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

COMMIT;
