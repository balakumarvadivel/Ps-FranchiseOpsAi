# Module 8.5 — Explainable Business Decision Intelligence Architecture

**Repository:** `balakumarvadivel/Ps-FranchiseOpsAi`  
**Worktree:** `d:\programs\psFranchiseOpsAi-module7`  
**Branch:** `feature/module-7-agentic-automation`  
**Base Commit (HEAD):** `4c47ee3aa263601f05871fcc99932f85ccc3e459`  
**Schema Progression:** `121` → `125` (M8.1) → `126` (M8.2) → `130` (M8.3) → `133` (M8.4) → **`136`** (M8.5, local)

---

## 1. Objective & Design Principle
**Core principle: Explain only what the system can substantiate.** Module 8.5 adds an evidence-backed, versioned explainability layer on top of existing recommendations, benchmarks, optimizations, strategic plans, and revenue opportunities without duplicating any existing engine or registry.

## 2. Additive Database Schema (`133 → 136`, 3 Tables)
Migration: [phase8_5_explainable_intelligence.sql](./database/migrations/phase8_5_explainable_intelligence.sql)  
Models: [decision_intelligence.py](./backend/app/models/decision_intelligence.py)

1. **`decision_explanations`** — Normalized explanation per `(source_module, source_entity, source_record_id)` storing summary, evidence, 9-step reasoning chain, assumptions, limitations, confidence, alternatives, risk, 11-check quality evaluation, and approval requirements.
2. **`decision_explanation_versions`** — Immutable historical snapshots preserving every prior version on update (`UNIQUE(explanation_id, version_number)`).
3. **`decision_explanation_outcomes`** — Append-only outcome records linked to explanation version, actor identity/role, approval ref, execution ref, and idempotency key.

## 3. Source Adapters & Coverage Matrix
| Source Module | Source Table | Status | Alternatives |
| --- | --- | --- | --- |
| `module7_recommendation` | `recommendations` | `SUPPORTED` | None recorded |
| `module8_1_benchmark_finding` | `benchmark_findings` | `SUPPORTED` | None recorded |
| `module8_2_optimization_run` | `business_optimization_runs` | `PARTIALLY_SUPPORTED` | None recorded |
| `module8_3_strategic_plan` | `strategic_plans` | `SUPPORTED` | **Yes** (real sibling candidates) |
| `module8_4_revenue_opportunity` | `revenue_opportunities` | `SUPPORTED` | None recorded |
