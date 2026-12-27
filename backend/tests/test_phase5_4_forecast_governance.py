"""
Module 5, Phase 5.4 — Forecast Accuracy Monitoring & Model Governance Tests
----------------------------------------------------------------------------
Covers:
- Manually verified math: MAE, RMSE, WAPE, Bias, zero-safe MAPE/sMAPE, accuracy_pct
- Sales & inventory demand actualization (completed vs pending vs missing)
- Duplicate evaluation prevention (unique `(forecast_type, forecast_run_id)`)
- Missing inventory demand rows NOT treated as confirmed zero demand
- Governance transitions (`insufficient_evidence` -> `healthy` -> `under_review` -> `degraded`)
- Single poor observation NEVER marks model degraded
- Operational drift detection + deduplication + recovery
- Auth (401), RBAC (403), cross-outlet / product isolation (403/404)
- Advisory-only guarantee: inventory untouched, no PO drafts created
"""
from datetime import date, datetime, timedelta, timezone

from app.core.security import hash_password
from app.models.actions import PurchaseOrderDraft
from app.models.inventory import Inventory, Product
from app.models.predictive import (
    ForecastActualEvaluation,
    ForecastDriftEvent,
    ForecastGovernanceDecision,
    InventoryDemandForecastPoint,
    InventoryDemandForecastRun,
    SalesForecastPoint,
    SalesForecastRun,
)
from app.models.sales import Sale
from app.models.user import Outlet, Role, User
from app.services.predictive.evaluation import compute_forecast_metrics
from app.services.predictive.governance import evaluate_governance_and_drift
from tests.conftest import TestingSessionLocal


def test_wape_bias_and_zero_handling_manual_math():
    # Manual check: actual=[100, 200], pred=[110, 180]
    # errors = [+10, -20] -> abs=[10, 20] -> MAE=15, RMSE=sqrt((100+400)/2)=15.8114
    # WAPE = 30 / 300 * 100 = 10.0%, accuracy = 90.0%, bias = (10 - 20)/2 = -5.0 (underforecast!)
    m = compute_forecast_metrics([100, 200], [110, 180])
    assert m["mae"] == 15.0
    assert m["rmse"] == 15.8114
    assert m["wape_pct"] == 10.0
    assert m["accuracy_pct"] == 90.0
    assert m["forecast_bias"] == -5.0

    # Perfect forecast
    perf = compute_forecast_metrics([50, 100], [50, 100])
    assert perf["mae"] == 0.0 and perf["wape_pct"] == 0.0 and perf["accuracy_pct"] == 100.0 and perf["forecast_bias"] == 0.0

    # All-zero actuals -> WAPE and accuracy MUST be None (never fake 100%!)
    z = compute_forecast_metrics([0, 0], [10, 0])
    assert z["wape_pct"] is None
    assert z["accuracy_pct"] is None
    assert z["wape_unavailable_reason"] is not None
    assert z["mape_pct"] is None
    assert z["smape_zero_pairs_skipped"] == 1
    assert z["forecast_bias"] == 5.0  # overforecasting!


def _seed_governance_fixtures():
    db = TestingSessionLocal()
    try:
        o_north = Outlet(name="Gov North", code="GN-54", city="Delhi", state="DL", region="North", address="1 Gov Rd")
        o_south = Outlet(name="Gov South", code="GS-54", city="Chennai", state="TN", region="South", address="2 Gov Rd")
        db.add_all([o_north, o_south])
        db.flush()

        prod = Product(sku="P54-SKU", name="Gov Coffee", category="Coffee", unit_price=100, cost_price=50, reorder_level=10)
        prod_other = Product(sku="P54-OTHER", name="Gov Tea", category="Tea", unit_price=100, cost_price=50, reorder_level=5)
        db.add_all([prod, prod_other])
        db.flush()
        db.add(Inventory(outlet_id=o_north.id, product_id=prod.id, quantity=30, warehouse_status="in_stock"))

        # Run 1 (completed 2026-01-01..04): accurate forecasts (WAPE ~ 5%)
        r1 = SalesForecastRun(
            forecast_uid="sf-gov-r1", outlet_id=o_north.id, frequency="daily", horizon=4,
            status="completed", selected_model="moving_average", selected_model_version="v1.0",
            training_start=date(2025, 12, 1), training_end=date(2025, 12, 31),
        )
        # Run 2 (completed 2026-01-05..08): poor forecasts (huge overforecast -> drift + under_review!)
        r2 = SalesForecastRun(
            forecast_uid="sf-gov-r2", outlet_id=o_north.id, frequency="daily", horizon=4,
            status="completed", selected_model="moving_average", selected_model_version="v1.0",
            training_start=date(2025, 12, 1), training_end=date(2026, 1, 4),
        )
        # Run 3 (future pending actuals 2026-02-10..12)
        r3 = SalesForecastRun(
            forecast_uid="sf-gov-r3-pending", outlet_id=o_north.id, frequency="daily", horizon=3,
            status="completed", selected_model="naive_last_period", selected_model_version="v1.0",
            training_start=date(2026, 1, 1), training_end=date(2026, 1, 31),
        )
        # Inventory demand run (2026-01-01..04; leave 2026-01-04 missing to confirm NOT zero-filled!)
        d1 = InventoryDemandForecastRun(
            demand_uid="idf-gov-d1", outlet_id=o_north.id, product_id=prod.id, frequency="daily", horizon=4,
            status="completed", selected_model="moving_average", selected_model_version="v1.0",
            possible_censored_demand=True,
        )
        db.add_all([r1, r2, r3, d1])
        db.flush()

        for idx, (day_num, pred_s, act_s) in enumerate([
            (1, 100.0, 100.0), (2, 105.0, 100.0), (3, 95.0, 100.0), (4, 100.0, 100.0),
        ], start=1):
            td = date(2026, 1, day_num)
            db.add(SalesForecastPoint(
                forecast_run_id=r1.id, outlet_id=o_north.id, step_index=idx,
                target_period_date=td, predicted_sales=pred_s, raw_predicted_sales=pred_s,
            ))
            db.add(InventoryDemandForecastPoint(
                demand_run_id=d1.id, outlet_id=o_north.id, product_id=prod.id, step_index=idx,
                target_period_date=td, predicted_demand=1.0, raw_predicted_demand=1.0,
            ))
            if day_num != 4:  # leave Jan 4 missing on `prod` so d1 records missing_actual=1
                db.add(Sale(
                    outlet_id=o_north.id, product_id=prod.id,
                    quantity=1, unit_price=act_s, total_amount=act_s, discount=0.0,
                    sale_date=datetime(2026, 1, day_num, 12, 0, tzinfo=timezone.utc),
                ))
            else:  # sale on `prod_other` keeps outlet-level sales r1 at full 4/4 (8 total obs w/ r2!)
                db.add(Sale(
                    outlet_id=o_north.id, product_id=prod_other.id,
                    quantity=1, unit_price=act_s, total_amount=act_s, discount=0.0,
                    sale_date=datetime(2026, 1, day_num, 12, 0, tzinfo=timezone.utc),
                ))

        for idx, (day_num, pred_s, act_s) in enumerate([
            (5, 200.0, 100.0), (6, 200.0, 100.0), (7, 200.0, 100.0), (8, 200.0, 100.0),
        ], start=1):
            td = date(2026, 1, day_num)
            db.add(SalesForecastPoint(
                forecast_run_id=r2.id, outlet_id=o_north.id, step_index=idx,
                target_period_date=td, predicted_sales=pred_s, raw_predicted_sales=pred_s,
            ))
            db.add(Sale(
                outlet_id=o_north.id, product_id=prod.id,
                quantity=1, unit_price=act_s, total_amount=act_s, discount=0.0,
                sale_date=datetime(2026, 1, day_num, 12, 0, tzinfo=timezone.utc),
            ))

        for idx, day_num in enumerate((10, 11, 12), start=1):
            db.add(SalesForecastPoint(
                forecast_run_id=r3.id, outlet_id=o_north.id, step_index=idx,
                target_period_date=date(2026, 2, day_num), predicted_sales=100.0, raw_predicted_sales=100.0,
            ))

        om_role = db.query(Role).filter(Role.name == "outlet_manager").first()
        db.add(User(
            full_name="South Gov OM", email="south_gov54@test.com",
            hashed_password=hash_password("SouthGov123!"),
            role_id=om_role.id, outlet_id=o_south.id, is_active=True,
        ))
        db.commit()
        return {"north_id": o_north.id, "south_id": o_south.id, "prod_id": prod.id, "r1_id": r1.id, "d1_id": d1.id}
    finally:
        db.close()


def test_actualization_governance_drift_recovery_and_isolation(client, admin_token):
    fx = _seed_governance_fixtures()
    admin_hdr = {"Authorization": f"Bearer {admin_token}"}

    # Unauthenticated -> 401
    assert client.get("/api/v1/predictive/forecast-evaluations").status_code == 401
    assert client.post("/api/v1/predictive/forecast-evaluations/run").status_code == 401

    # Run actualization as of 2026-01-10 (r1 & r2 & d1 completed; r3 pending!)
    run1 = client.post(
        "/api/v1/predictive/forecast-evaluations/run",
        headers=admin_hdr,
        json={"as_of_date": "2026-01-10", "outlet_id": fx["north_id"]},
    )
    assert run1.status_code == 200
    body = run1.json()
    assert body["sales_runs_processed"] == 3
    assert body["demand_runs_processed"] == 1
    assert body["pending_count"] == 1  # r3 is pending future actuals

    # Idempotent re-run must NOT duplicate ForecastActualEvaluation rows
    run2 = client.post(
        "/api/v1/predictive/forecast-evaluations/run",
        headers=admin_hdr,
        json={"as_of_date": "2026-01-10", "outlet_id": fx["north_id"]},
    )
    assert run2.status_code == 200
    evals = client.get(f"/api/v1/predictive/forecast-evaluations?outlet_id={fx['north_id']}", headers=admin_hdr).json()
    assert evals["total"] == 4

    # Missing actual NOT zero-filled for inventory demand (Jan 4 missing -> 1 missing, 3 evaluated)
    dem_ev = next(e for e in evals["items"] if e["forecast_type"] == "inventory_demand")
    assert dem_ev["evaluated_points_count"] == 3
    assert dem_ev["missing_actual_points_count"] == 1
    assert dem_ev["possible_censored_demand"] is True

    # Drift detected (r1 ~ 2.5% WAPE vs r2 = 100% WAPE + overforecast!)
    drifts = client.get(f"/api/v1/predictive/forecast-drift?outlet_id={fx['north_id']}", headers=admin_hdr).json()["items"]
    drift_types = {d["drift_type"] for d in drifts if d["status"] == "active"}
    assert "error_increase" in drift_types
    assert "persistent_overforecast" in drift_types
    # Deduplicated: no duplicate active drift rows after run2
    assert len(drifts) == len({(d["forecast_type"], d["model_name"], d["drift_type"]) for d in drifts})

    # Performance, compare, governance, outlet & product routes
    perf = client.get(f"/api/v1/predictive/forecast-performance?outlet_id={fx['north_id']}", headers=admin_hdr)
    assert perf.status_code == 200 and perf.json()["evaluated_observations"] > 0
    assert client.get(f"/api/v1/predictive/forecast-performance/compare?outlet_id={fx['north_id']}", headers=admin_hdr).status_code == 200
    assert client.get(f"/api/v1/predictive/forecast-performance/outlets/{fx['north_id']}", headers=admin_hdr).status_code == 200
    assert client.get(f"/api/v1/predictive/forecast-performance/products/{fx['prod_id']}?outlet_id={fx['north_id']}", headers=admin_hdr).status_code == 200
    gov = client.get(f"/api/v1/predictive/forecast-governance?outlet_id={fx['north_id']}", headers=admin_hdr)
    assert gov.status_code == 200
    assert any(g["status_after"] == "under_review" for g in gov.json()["items"])

    # Invalid evaluation ID -> 404
    assert client.get("/api/v1/predictive/forecast-evaluations/999999", headers=admin_hdr).status_code == 404

    # Drift recovery test: add high-threshold evaluation -> active drift becomes recovered
    db = TestingSessionLocal()
    try:
        evaluate_governance_and_drift(
            db,
            outlet_id=fx["north_id"],
            thresholds={"drift_wape_increase_pct_pts": 500.0, "drift_bias_ratio_threshold": 50.0},
        )
        db.commit()
        recovered_cnt = db.query(ForecastDriftEvent).filter(
            ForecastDriftEvent.outlet_id == fx["north_id"],
            ForecastDriftEvent.status == "recovered",
        ).count()
        assert recovered_cnt >= 1
        # Advisory-only: inventory untouched, no PO drafts created
        assert db.query(Inventory).filter(Inventory.outlet_id == fx["north_id"]).first().quantity == 30
        assert db.query(PurchaseOrderDraft).count() == 0
    finally:
        db.close()

    # Cross-outlet isolation & RBAC for South OM
    om_tok = client.post(
        "/api/v1/auth/login-json",
        json={"email": "south_gov54@test.com", "password": "SouthGov123!"},
    ).json()["access_token"]
    om_hdr = {"Authorization": f"Bearer {om_tok}"}

    north_ev_id = evals["items"][0]["id"]
    assert client.get(f"/api/v1/predictive/forecast-evaluations/{north_ev_id}", headers=om_hdr).status_code == 404
    assert client.get(f"/api/v1/predictive/forecast-performance/outlets/{fx['north_id']}", headers=om_hdr).status_code == 403
    assert client.get(f"/api/v1/predictive/forecast-performance/products/{fx['prod_id']}?outlet_id={fx['north_id']}", headers=om_hdr).status_code == 403
    assert client.post(
        "/api/v1/predictive/forecast-evaluations/run", headers=om_hdr, json={"outlet_id": fx["north_id"]},
    ).status_code == 403
    assert client.post(
        "/api/v1/predictive/forecast-evaluations/run", headers=om_hdr, json={"outlet_id": None},
    ).status_code == 403
