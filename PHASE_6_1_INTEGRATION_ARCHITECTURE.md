# Phase 6.1 — Integrated Platform Architecture (Phase 4.9 + Module 5)

**Integration Worktree:** `d:\programs\psFranchiseOpsAi-integration`  
**Branch:** `feature/phase-6-integrated-platform`  
**Common Base Commit:** `545b0429d8ba8a60986ee7895b6596e8ea8f3a9e`  
**Total Database Tables:** **`91`** (`67` Phase 4.8 base + `4` Phase 4.9 + `20` Module 5)  
**Total OpenAPI Paths:** **`237`** (`14` Operations Center + `45` Predictive Center)

---

## 1. Unified Architecture

```mermaid
flowchart TB
    BASE["Core Platform (Phases 1–4.8)\n67 tables · Auth/RBAC · Scoping · Realtime WS · Safe Actions"]
    OPS["Phase 4.9 — Production Observability & Reliability\n+4 tables (operational_telemetry_events, operational_incidents,\ncircuit_breaker_states, recovery_attempts)\nRouter: /api/v1/operations (14 paths)\nUI: /app/operations (OperationsCenter.jsx)"]
    PRED["Module 5 — Predictive Intelligence (Phases 5.1–5.6)\n+20 tables (data foundation, sales/demand forecasts,\ngovernance/drift, prescriptive recs, scenarios, outcomes)\nRouter: /api/v1/predictive (45 paths)\nUI: /app/predictive (PredictiveCenter.jsx, 9 tabs)"]

    BASE --> OPS
    BASE --> PRED
```

- **Zero cross-module code coupling:** Neither Phase 4.9 nor Module 5 imports the other's models or services.
- **Zero autonomous business actions:** All Module 5 recommendations remain strictly `is_advisory_only = TRUE`, scenarios remain `is_simulation_only = TRUE`, and outcomes remain `is_causal_claim = FALSE`. Phase 4.4 approval/authorization semantics are completely untouched.
- **Shared controls preserved:** JWT authentication, `scoped_outlet_ids()` / `apply_outlet_scope()`, `test_query_scoping_guard.py`, `DecisionAuditLog`, and `LiveEventsContext.jsx`.

---

## 2. Frontend Navigation & Bundle Health

- `/app/operations` (`OperationsCenter-B1Rev8Yd.js`, `18.42 kB | gzip: 4.97 kB`) — telemetry, incidents, recovery, and circuit breakers.
- `/app/predictive` (`PredictiveCenter-Clbp2CUC.js`, `63.61 kB | gzip: 13.43 kB`) — all 9 tabs (`Sales Forecasting`, `Inventory Demand`, `Forecast Intelligence`, `Prescriptive Intelligence`, `Outcome Intelligence`, `Data Coverage`, `Datasets & Splits`, `Feature Catalog`, `Quality & Evaluations`).
- Verified OpenAPI alignment: `predictiveService.js` (`38/38` calls matched), `operationsService.js` (`13/13` calls matched), `0` missing endpoints.
