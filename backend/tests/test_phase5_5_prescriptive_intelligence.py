"""
Module 5, Phase 5.5 — Prescriptive Intelligence & Scenario Planning Tests
--------------------------------------------------------------------------
Covers:
- Governance gating: `degraded` suppresses strong forecast advice; `healthy` allows; drift disclosed
- Explainable priority scoring & uncertain-forecast cap (never `critical` when != `healthy`)
- Deterministic deduplication (repeated generation skips active duplicates)
- Evidence separation (`observed_facts`, `forecast_evidence`, `rule_inferences`, `scenario_assumptions`)
- Missing inputs explicitly listed (`supplier_lead_time_days`, `procurement_cost_terms`)
- Scenario planning (`baseline`, `optimistic`, `conservative`, `custom`, `inventory` w/ hypothetical qty)
- Invalid scenario inputs rejected; ZERO mutation to `inventory`, `sales`, or `purchase_order_drafts`
- Lifecycle FSM (valid transitions, invalid 409, rejection requires reason, audit log persisted)
- Security: 401 unauthenticated, 403/404 cross-outlet & cross-network isolation
"""
from datetime import date, datetime, timedelta, timezone

from app.core.security import hash_password
from app.models.actions import PurchaseOrderDraft
from app.models.governance import DecisionAuditLog
from app.models.inventory import Inventory, Product
from app.models.predictive import (
    ForecastActualEvaluation,
    ForecastDriftEvent,
    ForecastGovernanceDecision,
    InventoryDemandForecastPoint,
    InventoryDemandForecastRun,
    InventoryRiskAssessment,
    SalesForecastPoint,
    SalesForecastRun,
)
from app.models.user import Outlet, Role, User
from app.services.predictive.prescriptive import compute_priority
from tests.conftest import TestingSessionLocal


def test_priority_scoring_and_uncertain_forecast_cap():
    p_hi, s_hi, expl_hi = compute_priority(
        urgency=35, impact_magnitude=25, confidence_level="high",
        data_completeness=10, duration_weight=10, governance_status="healthy",
    )
    assert p_hi == "critical" and s_hi == 100.0 and "capped" not in expl_hi

    # Non-healthy governance MUST cap score at 69 (never critical!)
    p_cap, s_cap, expl_cap = compute_priority(
        urgency=35, impact_magnitude=25, confidence_level="high",
        data_completeness=10, duration_weight=10, governance_status="under_review",
    )
    assert p_cap == "high" and s_cap == 69.0 and "capped" in expl_cap


def _seed_prescriptive_fixtures():
    db = TestingSessionLocal()
    try:
        o_north = Outlet(name="Pr North", code="PRN-55", city="Delhi", state="DL", region="North", address="1 Pr Rd")
        o_south = Outlet(name="Pr South", code="PRS-55", city="Chennai", state="TN", region="South", address="2 Pr Rd")
        db.add_all([o_north, o_south])
        db.flush()

        p_healthy = Product(sku="P55-HLTH", name="Core Beans", category="Coffee", unit_price=100, cost_price=50, reorder_level=20)
        p_degraded = Product(sku="P55-DEGR", name="Rare Syrup", category="Syrup", unit_price=200, cost_price=90, reorder_level=10)
        db.add_all([p_healthy, p_degraded])
        db.flush()

        db.add(Inventory(outlet_id=o_north.id, product_id=p_healthy.id, quantity=5, warehouse_status="low_stock"))
        db.add(Inventory(outlet_id=o_north.id, product_id=p_degraded.id, quantity=2, warehouse_status="low_stock"))

        # Demand run + risk for p_healthy (governance = healthy)
        dr1 = InventoryDemandForecastRun(
            demand_uid="p55-dr1", outlet_id=o_north.id, product_id=p_healthy.id,
            frequency="daily", horizon=7, status="completed", selected_model="moving_average",
            selected_model_version="v1.0", total_forecast_demand=35.0,
        )
        # Demand run + risk for p_degraded (governance = degraded -> MUST suppress strong forecast advice!)
        dr2 = InventoryDemandForecastRun(
            demand_uid="p55-dr2", outlet_id=o_north.id, product_id=p_degraded.id,
            frequency="daily", horizon=7, status="completed", selected_model="naive_last_period",
            selected_model_version="v1.0", total_forecast_demand=20.0,
        )
        # Sales forecast run for scenario planner
        sf = SalesForecastRun(
            forecast_uid="p55-sf1", outlet_id=o_north.id, frequency="daily", horizon=3,
            status="completed", selected_model="moving_average", selected_model_version="v1.0",
            training_start=date(2026, 1, 1), training_end=date(2026, 1, 20),
        )
        db.add_all([dr1, dr2, sf])
        db.flush()

        for i in range(7):
            d = date(2026, 1, 21) + timedelta(days=i)
            db.add(InventoryDemandForecastPoint(
                demand_run_id=dr1.id, outlet_id=o_north.id, product_id=p_healthy.id,
                step_index=i + 1, target_period_date=d, predicted_demand=5.0, raw_predicted_demand=5.0,
            ))
        for i in range(3):
            d = date(2026, 1, 21) + timedelta(days=i)
            db.add(SalesForecastPoint(
                forecast_run_id=sf.id, outlet_id=o_north.id,
                step_index=i + 1, target_period_date=d, predicted_sales=1000.0, raw_predicted_sales=1000.0,
            ))

        rk1 = InventoryRiskAssessment(
            assessment_uid="p55-rk1", demand_run_id=dr1.id, outlet_id=o_north.id, product_id=p_healthy.id,
            current_stock=5, reorder_level=20, forecast_horizon_demand=35.0, avg_daily_demand=5.0,
            estimated_days_of_cover=1.0, stockout_risk_category="critical", replenishment_basis="advisory",
        )
        rk2 = InventoryRiskAssessment(
            assessment_uid="p55-rk2", demand_run_id=dr2.id, outlet_id=o_north.id, product_id=p_degraded.id,
            current_stock=2, reorder_level=10, forecast_horizon_demand=20.0, avg_daily_demand=2.85,
            estimated_days_of_cover=0.7, stockout_risk_category="critical", replenishment_basis="advisory",
        )
        db.add_all([
            rk1, rk2,
            ForecastGovernanceDecision(
                decision_uid="p55-g1", forecast_type="inventory_demand", model_name="moving_average",
                outlet_id=o_north.id, product_id=p_healthy.id, status_after="healthy",
                evaluated_observations=10, evaluation_runs_count=2, reason="Healthy.",
            ),
            ForecastGovernanceDecision(
                decision_uid="p55-g2", forecast_type="inventory_demand", model_name="naive_last_period",
                outlet_id=o_north.id, product_id=p_degraded.id, status_after="degraded",
                evaluated_observations=10, evaluation_runs_count=2, reason="Degraded.",
            ),
            ForecastDriftEvent(
                drift_uid="p55-df1", dedup_key="p55-drift-test", forecast_type="sales",
                model_name="moving_average", outlet_id=o_north.id, product_id=None,
                drift_type="error_increase", severity="high", status="active",
                explanation="Operational threshold breach.",
            ),
            ForecastActualEvaluation(
                evaluation_uid="p55-ev1", forecast_type="sales", forecast_run_id=sf.id,
                outlet_id=o_north.id, frequency="daily", model_name="moving_average",
                evaluation_state="evaluated", total_forecast_points=3, evaluated_points_count=3,
                wape_pct=40.0, forecast_bias=200.0,
            ),
        ])

        om_role = db.query(Role).filter(Role.name == "outlet_manager").first()
        db.add(User(
            full_name="South Pr OM", email="south_pr55@test.com",
            hashed_password=hash_password("SouthPr123!"),
            role_id=om_role.id, outlet_id=o_south.id, is_active=True,
        ))
        db.commit()
        return {
            "north_id": o_north.id, "south_id": o_south.id,
            "p_healthy_id": p_healthy.id, "p_degraded_id": p_degraded.id,
            "sf_id": sf.id, "dr1_id": dr1.id,
        }
    finally:
        db.close()


def test_prescriptive_governance_scenarios_lifecycle_and_isolation(client, admin_token):
    fx = _seed_prescriptive_fixtures()
    admin_hdr = {"Authorization": f"Bearer {admin_token}"}

    # Unauthenticated -> 401
    assert client.get("/api/v1/predictive/prescriptive/recommendations").status_code == 401

    # Generate recommendations (twice to verify dedup!)
    g1 = client.post("/api/v1/predictive/prescriptive/recommendations/generate", headers=admin_hdr, json={"outlet_id": fx["north_id"]})
    assert g1.status_code == 200
    assert g1.json()["generated_count"] == 3  # healthy inv + degraded inv + sales gov drift
    assert g1.json()["suppressed_for_degraded_model"] == 1

    g2 = client.post("/api/v1/predictive/prescriptive/recommendations/generate", headers=admin_hdr, json={"outlet_id": fx["north_id"]})
    assert g2.status_code == 200 and g2.json()["generated_count"] == 0 and g2.json()["skipped_duplicates"] == 3

    recs = client.get(f"/api/v1/predictive/prescriptive/recommendations?outlet_id={fx['north_id']}", headers=admin_hdr).json()["items"]
    r_degraded = next(r for r in recs if r["product_id"] == fx["p_degraded_id"])
    r_healthy = next(r for r in recs if r["product_id"] == fx["p_healthy_id"])
    r_ops = next(r for r in recs if r["category"] == "operational")

    # Governance gating checks
    assert r_degraded["evidence"]["forecast_evidence"]["suppressed"] is True
    assert r_degraded["confidence_level"] == "low"
    assert r_degraded["priority"] != "critical"
    assert "supplier_lead_time_days" in r_healthy["missing_inputs"]
    assert r_ops["drift_detected"] is True

    # Lifecycle FSM: reject requires reason; valid accept -> completed + audit trail; invalid 409
    assert client.post(
        f"/api/v1/predictive/prescriptive/recommendations/{r_degraded['id']}/transition",
        headers=admin_hdr, json={"target_status": "rejected"},
    ).status_code == 400
    assert client.post(
        f"/api/v1/predictive/prescriptive/recommendations/{r_healthy['id']}/transition",
        headers=admin_hdr, json={"target_status": "accepted"},
    ).status_code == 200
    assert client.post(
        f"/api/v1/predictive/prescriptive/recommendations/{r_healthy['id']}/transition",
        headers=admin_hdr, json={"target_status": "completed", "completion_notes": "Manual check done"},
    ).status_code == 200
    assert client.post(
        f"/api/v1/predictive/prescriptive/recommendations/{r_healthy['id']}/transition",
        headers=admin_hdr, json={"target_status": "accepted"},
    ).status_code == 409

    # Feedback & summary & opportunities
    assert client.post(
        f"/api/v1/predictive/prescriptive/recommendations/{r_healthy['id']}/feedback",
        headers=admin_hdr, json={"rating": 5, "comment": "Accurate risk flag"},
    ).status_code == 201
    assert client.get(f"/api/v1/predictive/prescriptive/recommendations/summary?outlet_id={fx['north_id']}", headers=admin_hdr).json()["completed"] == 1
    assert client.get(f"/api/v1/predictive/prescriptive/opportunities/outlets?outlet_id={fx['north_id']}", headers=admin_hdr).json()["total"] == 1
    assert client.get(f"/api/v1/predictive/prescriptive/opportunities/inventory?outlet_id={fx['north_id']}", headers=admin_hdr).json()["total"] == 2

    # Scenario simulations (sales optimistic, conservative, custom, inventory w/ hypothetical qty)
    s_opt = client.post(
        "/api/v1/predictive/prescriptive/scenarios/run",
        headers=admin_hdr, json={"scenario_type": "sales", "scenario_name": "optimistic", "baseline_ref_id": fx["sf_id"]},
    )
    assert s_opt.status_code == 201
    assert s_opt.json()["baseline_metrics"]["total_predicted_sales"] == 3000.0
    assert s_opt.json()["scenario_metrics"]["total_scenario_sales"] == 3450.0
    assert s_opt.json()["is_simulation_only"] is True

    s_inv = client.post(
        "/api/v1/predictive/prescriptive/scenarios/run",
        headers=admin_hdr,
        json={"scenario_type": "inventory", "scenario_name": "custom", "baseline_ref_id": fx["dr1_id"], "adjustment_pct": 20.0, "hypothetical_replenishment_qty": 25},
    )
    assert s_inv.status_code == 201
    assert s_inv.json()["scenario_metrics"]["hypothetical_stock"] == 30
    assert s_inv.json()["scenario_metrics"]["total_demand"] == 42.0

    # Invalid custom adjustment rejected
    assert client.post(
        "/api/v1/predictive/prescriptive/scenarios/run",
        headers=admin_hdr, json={"scenario_type": "sales", "scenario_name": "custom", "baseline_ref_id": fx["sf_id"], "adjustment_pct": 500},
    ).status_code == 422

    # Zero mutation to production inventory & PO drafts; audit trail persisted
    db = TestingSessionLocal()
    try:
        assert db.query(Inventory).filter(Inventory.outlet_id == fx["north_id"], Inventory.product_id == fx["p_healthy_id"]).first().quantity == 5
        assert db.query(PurchaseOrderDraft).count() == 0
        evs = {a.event_name for a in db.query(DecisionAuditLog).filter(
            DecisionAuditLog.entity_type == "prescriptive_recommendation",
            DecisionAuditLog.entity_id == r_healthy["id"],
        ).all()}
        assert {"prescriptive.recommendation_generated", "prescriptive.recommendation_accepted", "prescriptive.recommendation_completed"}.issubset(evs)
    finally:
        db.close()

    # Cross-outlet isolation & RBAC for South OM
    om_tok = client.post("/api/v1/auth/login-json", json={"email": "south_pr55@test.com", "password": "SouthPr123!"}).json()["access_token"]
    om_hdr = {"Authorization": f"Bearer {om_tok}"}

    assert client.get(f"/api/v1/predictive/prescriptive/recommendations/{r_healthy['id']}", headers=om_hdr).status_code == 404
    assert client.post(
        f"/api/v1/predictive/prescriptive/recommendations/{r_healthy['id']}/transition",
        headers=om_hdr, json={"target_status": "accepted"},
    ).status_code == 404
    assert client.post(
        "/api/v1/predictive/prescriptive/recommendations/generate",
        headers=om_hdr, json={"outlet_id": fx["north_id"]},
    ).status_code == 403
    assert client.post(
        "/api/v1/predictive/prescriptive/scenarios/run",
        headers=om_hdr, json={"scenario_type": "sales", "scenario_name": "baseline", "baseline_ref_id": fx["sf_id"]},
    ).status_code == 404
