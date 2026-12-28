# Module 8.6 — Enterprise Optimization Governance & Evaluation Architecture

**Repository:** `balakumarvadivel/Ps-FranchiseOpsAi`  
**Worktree:** `d:\programs\psFranchiseOpsAi-module7`  
**Branch:** `feature/module-7-agentic-automation`  
**Base Commit (HEAD):** `4c47ee3aa263601f05871fcc99932f85ccc3e459`  
**Schema Progression:** `121` → `125` (M8.1) → `126` (M8.2) → `130` (M8.3) → `133` (M8.4) → `136` (M8.5) → **`140`** (M8.6, local)

---

## 1. Purpose
Unifies governance, policy evaluation, dimension-level scorecards, monitoring, and deduplicated risk/compliance issue tracking across Modules 7 and 8.1–8.5 — strictly observational and reusing every existing engine without duplication.

## 2. Additive Schema (`136 → 140`, 4 Tables)
Migration: [phase8_6_enterprise_governance.sql](./database/migrations/phase8_6_enterprise_governance.sql)  
Models: [enterprise_governance.py](./backend/app/models/enterprise_governance.py)
1. `enterprise_governance_policies`
2. `enterprise_policy_versions` (immutable history)
3. `enterprise_governance_runs` (immutable evaluation snapshots)
4. `enterprise_governance_issues` (deduplicated register with append-only `history_json`)
