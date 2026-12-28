# Module 8.6 — Implementation Report

**Schema:** `136 → 140` tables (4 additive tables; local uncommitted).

## New Source & Test Files (10)
- [phase8_6_enterprise_governance.sql](./database/migrations/phase8_6_enterprise_governance.sql)
- [enterprise_governance.py (model)](./backend/app/models/enterprise_governance.py)
- [enterprise_governance.py (schema)](./backend/app/schemas/enterprise_governance.py)
- [__init__.py](./backend/app/services/enterprise_governance/__init__.py)
- [engine.py](./backend/app/services/enterprise_governance/engine.py)
- [enterprise_governance.py (router)](./backend/app/routers/enterprise_governance.py)
- [test_phase8_6_enterprise_governance.py](./backend/tests/test_phase8_6_enterprise_governance.py)
- [e2e_browser_phase8_6_enterprise_governance.py](./backend/tests/e2e_browser_phase8_6_enterprise_governance.py)
- [enterpriseGovernanceService.js](./frontend/src/services/enterpriseGovernanceService.js)
- [EnterpriseGovernanceCenter.jsx](./frontend/src/pages/enterprise-governance/EnterpriseGovernanceCenter.jsx)

## Cumulative Modified Tracked Files (6)
- `.github/workflows/ci.yml` (`140`-table chain, reverse-FK rollbacks, zero `CASCADE`, P8.6 E2E)
- `backend/app/main.py`
- `backend/app/models/__init__.py`
- `database/schema.sql`
- `frontend/src/components/layout/Sidebar.jsx`
- `frontend/src/routes/AppRoutes.jsx`
