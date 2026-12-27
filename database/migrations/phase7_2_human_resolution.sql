-- Module 7, Phase 7.2: Human Conflict Resolution & Controlled Action Proposal
-- Additive, Idempotent Migration (98 -> 101 tables on Phase 7.1 baseline)
-- Adds 3 tables:
--   orchestration_conflict_resolutions,
--   orchestration_reanalysis_requests,
--   orchestration_action_proposals
--
-- Reuses existing `action_records`, `approval_requests`, `workflow_instances`,
-- and `decision_audit_log` (no duplicate workflow/approval/execution tables).
--
-- Rollback (manual, drops Phase 7.2 tables cleanly in FK order):
--   DROP TABLE IF EXISTS orchestration_action_proposals;
--   DROP TABLE IF EXISTS orchestration_reanalysis_requests;
--   DROP TABLE IF EXISTS orchestration_conflict_resolutions;

BEGIN;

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

COMMIT;
