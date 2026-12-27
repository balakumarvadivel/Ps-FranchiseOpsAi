# FranchiseOps AI — Module 7.3: Agent Collaboration & Delegation Architecture

**Worktree:** `d:\programs\psFranchiseOpsAi-module7`  
**Branch:** `feature/module-7-agentic-automation`  
**Base Checkpoint:** `4265cd7c5e7e644697c9685d1f7fd2fdb9094f60` (on top of Phase 7.1 & 7.2 local changes)  
**Schema Baseline → Target:** `101` → **`107` tables** (+6 additive collaboration tables)

---

## 1. Collaboration Architecture

```text
Orchestration Coordinator (Phase 7.1)
              │
              ▼
    CollaborationManager               (backend/app/services/collaboration/manager.py)
        ├── DelegationPolicyEngine     (policies.py — 11 explicit allowlisted agent pairs)
        ├── SharedContextManager       (context.py — v1.0 schema, <=16 KB, PII/secret redaction)
        ├── AgentCommunicationProtocol (protocol.py — 9 message types, v1.0, <=8 KB, idempotent)
        ├── Delegation Lifecycle       (lifecycle.py — 11 states, strict transition guard)
        ├── Finding Validator          (identity, schema, confidence, SHA-256 evidence fingerprint)
        └── CollaborationAggregator    (aggregator.py — duplicate-evidence detection + reuses Phase 7.1 conflict engine)
              │
              ▼
   Validated Collaborative Result  ──(unresolved conflicts)──▶  Phase 7.2 Human Review Center
```

### Current Collaboration Limitations Addressed
- Phase 7.1 ran agents strictly in static DAG waves without runtime subtask delegation or structured inter-agent messaging.
- Agents could not share minimal, sanitized, versioned context snapshots with provenance references.
- Duplicate underlying evidence across two agents was not fingerprinted, risking false "independent corroboration."

### Real Registered Agents Involved
Uses **only** the 7 real agents in `AGENT_REGISTRY` (`outlet_performance`, `inventory`, `workforce`, `marketing`, `audit`, `intelligence_orchestrator`, `notification_action`). Zero duplicate registries or fabricated agents.

---

## 2. Deterministic Delegation Policy Matrix (`policies.py`)

Hard bounds enforced deterministically (zero LLM involvement):
- `DEFAULT_MAX_DEPTH = 2`
- `DEFAULT_MAX_SUBTASKS_PER_PARENT = 4`
- `DEFAULT_MAX_CONCURRENT = 3`
- `DEFAULT_TIMEOUT_SECONDS = 30`
- `DEFAULT_MAX_RETRIES = 2`

Explicitly allowlisted pairs (11 seeded rules in `agent_delegation_policies`):
- `intelligence_orchestrator` → `outlet_performance`, `inventory`, `workforce`, `marketing`, `audit`
- `outlet_performance` → `inventory`, `marketing`, `workforce`
- `marketing` → `inventory` (`stockout_detection`, `demand_forecasting`)
- `inventory` → `marketing` (`roi_monitoring`, `campaign_expiry_alerts`)
- `audit` → `outlet_performance` (`zscore_anomaly_detection`, `health_scoring`)

All other pairs, self-delegations, circular ancestor chains, disabled/unknown agents, unpermitted capabilities, cross-outlet attempts, and depth > 2 are rejected with HTTP `400`.

---

## 3. Database Tables (`database/migrations/phase7_3_agent_collaboration.sql`)

| Table | Purpose | Key Constraints |
| --- | --- | --- |
| `agent_collaborations` | One collaboration session per orchestration run | `UNIQUE(run_id)`, `UNIQUE(collaboration_uid)` |
| `agent_delegation_policies` | Deterministic allowlist policy table | `UNIQUE(source_agent_key, target_agent_key)` |
| `agent_shared_contexts` | Minimal, redacted, versioned context snapshots | `(collaboration_id, version)`, `size_bytes <= 16384` |
| `agent_delegations` | Bounded parent-child delegation lifecycle records | `CHECK(requesting_agent_key <> target_agent_key)`, `UNIQUE(idempotency_key)` |
| `agent_collaboration_messages` | Structured protocol messages (9 types, v1.0) | `UNIQUE(idempotency_key)`, `(delegation_id, created_at)` |
| `agent_collaborative_findings` | Validated findings with SHA-256 evidence fingerprint | `is_duplicate_evidence`, `corroboration_independent`, `(collaboration_id, validation_status)` |

---

## 4. Communication Protocol & Shared Context

### 9 Structured Message Types (`schema_version = "1.0"`, max `8192` bytes)
`DELEGATION_REQUEST`, `DELEGATION_ACCEPTED`, `DELEGATION_REJECTED`, `TASK_PROGRESS`, `FINDING_SUBMITTED`, `EVIDENCE_ATTACHED`, `RESULT_VALIDATED`, `DELEGATION_COMPLETED`, `DELEGATION_FAILED`.
- Sender and receiver MUST belong to the delegation's authorized pair.
- All payloads pass through `redact_intelligence_data` (strips secrets, tokens, API keys, PII emails/phones).
- Duplicate `idempotency_key` returns the original message without re-inserting.

### Finding Evidence Fingerprinting
Each finding computes a canonical SHA-256 `evidence_fingerprint` from sorted `source` + `record_ids`. If another validated finding in the same collaboration carries the same fingerprint, the new finding is flagged `is_duplicate_evidence = True` and `corroboration_independent = False`.

---

## 5. Security & Governance Boundaries
- **Zero duplicate conflict engine:** `CollaborationAggregator` reuses Phase 7.1 `detect_and_resolve_conflicts` and inserts `OrchestrationConflict` rows directly into the run so unresolved disagreements flow straight into Phase 7.2 Human Review Center.
- **Zero direct business mutations:** Subtask execution runs inside read-only worker sessions (`w_db.rollback()` in `finally:`).
- **No arbitrary code execution or direct agent-to-agent function calls:** All delegation passes through `CollaborationManager`.
