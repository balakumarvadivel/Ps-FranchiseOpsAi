"""
Module 5, Phase 5.1 — Predictive Data Foundation Test Suite
-----------------------------------------------------------
Covers:
- Historical data extraction, UTC date normalization, duplicate detection
- Feature engineering calculations & strict leakage prevention
- Zero raw customer PII in predictive feature matrices
- Feature catalog seeding (available / partial / unavailable)
- Data-quality validation (all 9 checks, outliers, invalid numbers, leakage)
- Chronological splitting invariants (no overlap, no random shuffle, ratio checks)
- Reproducible dataset versioning (deterministic SHA-256 content_hash)
- Evaluation metric math (MAE, RMSE, MAPE zero-actual handling, sMAPE, bias)
- Auth (401), RBAC / cross-outlet isolation (403 / 404), invalid request handling
"""
import math
from datetime import date, datetime, timedelta, timezone

import pytest

from app.core.security import hash_password
from app.models.inventory import Inventory, Product
from app.models.sales import Customer, Sale
from app.models.user import Outlet, Role, User
from app.services.predictive.data_extraction import extract_sales_history
from app.services.predictive.data_quality import validate_predictive_data
from app.services.predictive.dataset_manager import create_dataset_version
from app.services.predictive.evaluation import compute_forecast_metrics
from app.services.predictive.feature_catalog import ensure_feature_definitions_seeded
from app.services.predictive.feature_engineering import build_feature_matrix
from app.services.predictive.splitting import chronological_split
from tests.conftest import TestingSessionLocal


def _seed_predictive_fixtures():
    db = TestingSessionLocal()
    try:
        o_north = Outlet(name="Pred North", code="PN-51", city="Delhi", state="DL", region="North", address="1 Pred Rd")
        o_south = Outlet(name="Pred South", code="PS-51", city="Chennai", state="TN", region="South", address="2 Pred Rd")
        db.add_all([o_north, o_south])
        db.flush()

        prod = Product(sku="P51-BEAN", name="Pred Roast", category="Coffee", unit_price=100, cost_price=50, reorder_level=10)
        db.add(prod)
        db.flush()

        cust = Customer(
            full_name="Secret PII Customer",
            phone="9999999999",
            email="pii@example.com",
            outlet_id=o_north.id,
        )
        db.add(cust)
        db.flush()

        db.add(Inventory(outlet_id=o_north.id, product_id=prod.id, quantity=25, warehouse_status="in_stock"))

        # 20-day window starting 2026-01-01, with day 3 (2026-01-04) intentionally missing
        start = date(2026, 1, 1)
        for i in range(20):
            if i == 3:
                continue  # intentional missing calendar day
            d = start + timedelta(days=i)
            dt = datetime(d.year, d.month, d.day, 10, 0, tzinfo=timezone.utc)
            qty = 2 + (i % 4)
            amt = float(qty * 100)
            db.add(Sale(
                outlet_id=o_north.id,
                product_id=prod.id,
                customer_id=cust.id,
                quantity=qty,
                unit_price=100.0,
                total_amount=amt,
                discount=0.0,
                sale_date=dt,
            ))

        # Exact duplicate on 2026-01-01
        dup_dt = datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc)
        db.add(Sale(
            outlet_id=o_north.id,
            product_id=prod.id,
            customer_id=cust.id,
            quantity=2,
            unit_price=100.0,
            total_amount=200.0,
            discount=0.0,
            sale_date=dup_dt,
        ))

        # Invalid negative quantity row on 2026-01-05 (flagged by quality validator!)
        bad_dt = datetime(2026, 1, 5, 11, 0, tzinfo=timezone.utc)
        db.add(Sale(
            outlet_id=o_north.id,
            product_id=prod.id,
            customer_id=None,
            quantity=-1,
            unit_price=100.0,
            total_amount=-100.0,
            discount=0.0,
            sale_date=bad_dt,
        ))

        # South outlet manager user
        om_role = db.query(Role).filter(Role.name == "outlet_manager").first()
        db.add(User(
            full_name="South OM",
            email="south_pred51@test.com",
            hashed_password=hash_password("SouthPred123!"),
            role_id=om_role.id,
            outlet_id=o_south.id,
            is_active=True,
        ))
        db.commit()
        return {"north_id": o_north.id, "south_id": o_south.id, "product_id": prod.id}
    finally:
        db.close()


def test_extraction_features_duplicates_leakage_safety_and_no_pii():
    fx = _seed_predictive_fixtures()
    db = TestingSessionLocal()
    try:
        catalog = ensure_feature_definitions_seeded(db)
        statuses = {c.availability_status for c in catalog}
        assert {"available", "partial", "unavailable"}.issubset(statuses)

        bundle = extract_sales_history(
            db,
            date_start=date(2026, 1, 1),
            date_end=date(2026, 1, 20),
            granularity="daily",
            outlet_id=fx["north_id"],
        )
        assert bundle.duplicate_count == 1
        assert bundle.current_inventory_snapshot["snapshot_only_not_historical"] is True

        matrix = build_feature_matrix(bundle)
        assert matrix["row_count"] == 20
        assert matrix["missing_date_count"] == 1  # 2026-01-04
        assert matrix["coverage_ratio"] == 0.95

        rows = matrix["rows"]
        # Day 0: no prior lags (strictly leakage-safe!)
        assert rows[0]["period_date"] == "2026-01-01"
        assert rows[0]["sales_total"] == 200.0  # duplicate NOT double-counted!
        assert rows[0]["prev_period_sales"] is None
        assert rows[0]["rolling_avg_7"] is None
        assert rows[0]["sales_lag_7"] is None
        assert rows[0]["unique_customer_count"] == 1

        # Missing day (index 3, 2026-01-04): avg_order_value MUST be None (not 0)
        assert rows[3]["period_date"] == "2026-01-04"
        assert rows[3]["has_sales_observation"] is False
        assert rows[3]["avg_order_value"] is None
        assert rows[3]["prev_period_sales"] == rows[2]["sales_total"]

        # Day 7: sales_lag_7 equals day 0; rolling_avg_7 excludes day 7!
        assert rows[7]["sales_lag_7"] == rows[0]["sales_total"]
        expected_roll7 = round(sum(r["sales_total"] for r in rows[0:7]) / 7.0, 2)
        assert rows[7]["rolling_avg_7"] == expected_roll7

        # Zero raw customer PII anywhere in emitted rows
        serialized = str(rows)
        assert "Secret PII Customer" not in serialized
        assert "9999999999" not in serialized
        assert "pii@example.com" not in serialized
        assert "customer_id" not in rows[0]

        # Data quality catches duplicates, missing day, invalid negative row
        dq = validate_predictive_data(db, bundle, matrix)
        assert dq["overall_status"] == "fail"
        codes = {i["code"] for i in dq["issues"]}
        assert "duplicate_observations" in codes
        assert "missing_calendar_periods" in codes
        assert "invalid_numerical_values" in codes

        # Snapshot leakage request flagged as critical
        dq_leak = validate_predictive_data(
            db, bundle, matrix, requested_features=["sales_total", "current_stock_snapshot"],
        )
        assert any(i["code"] == "data_leakage_risk" for i in dq_leak["issues"])
    finally:
        db.close()


def test_chronological_splitting_and_leakage_guards():
    rows = [{"period_date": (date(2026, 1, 1) + timedelta(days=i)).isoformat(), "sales_total": float(i)} for i in range(20)]
    split = chronological_split(rows, train_ratio=0.7, validation_ratio=0.15, test_ratio=0.15)
    assert split["strategy"] == "chronological"
    assert split["train_count"] == 14
    assert split["validation_count"] == 3
    assert split["test_count"] == 3
    assert split["train_range"]["end"] < split["validation_range"]["start"]
    assert split["validation_range"]["end"] < split["test_range"]["start"]

    # Bad ratio sum rejected
    with pytest.raises(ValueError):
        chronological_split(rows, train_ratio=0.8, validation_ratio=0.2, test_ratio=0.2)

    # Duplicate period keys rejected
    with pytest.raises(ValueError):
        chronological_split([rows[0], rows[0], rows[1]])


def test_evaluation_metrics_and_zero_value_handling():
    m = compute_forecast_metrics([100, 0, 200], [110, 10, 190])
    assert m["sample_count"] == 3
    assert m["mae"] == 10.0
    assert m["rmse"] == 10.0
    assert m["forecast_bias"] == round((10 + 10 - 10) / 3, 4)
    assert m["mape_zero_actuals_skipped"] == 1
    assert m["mape_pct"] == round(((10 / 100) + (10 / 200)) / 2 * 100, 4)
    assert m["smape_zero_pairs_skipped"] == 0
    assert m["smape_pct"] is not None

    # All-zero actuals -> MAPE MUST be None (never inf or fake 0!)
    m_zero = compute_forecast_metrics([0, 0], [0, 5])
    assert m_zero["mape_pct"] is None
    assert m_zero["mape_zero_actuals_skipped"] == 2
    assert m_zero["smape_zero_pairs_skipped"] == 1
    assert m_zero["smape_pct"] == 200.0

    # Invalid inputs rejected
    with pytest.raises(ValueError):
        compute_forecast_metrics([], [])
    with pytest.raises(ValueError):
        compute_forecast_metrics([1, 2], [1])
    with pytest.raises(ValueError):
        compute_forecast_metrics([float("nan")], [1.0])


def test_dataset_reproducibility_api_rbac_and_outlet_isolation(client, admin_token):
    fx = _seed_predictive_fixtures()
    admin_hdr = {"Authorization": f"Bearer {admin_token}"}

    # Unauthenticated -> 401
    assert client.get("/api/v1/predictive/data/coverage").status_code == 401
    assert client.get("/api/v1/predictive/features").status_code == 401

    # Admin coverage & features
    cov = client.get(f"/api/v1/predictive/data/coverage?outlet_id={fx['north_id']}", headers=admin_hdr)
    assert cov.status_code == 200
    assert cov.json()["inventory_snapshot"]["historical_movements_available"] is False

    feat = client.get("/api/v1/predictive/features", headers=admin_hdr)
    assert feat.status_code == 200
    assert feat.json()["available_count"] >= 10
    assert feat.json()["unavailable_count"] >= 5

    # Invalid date range -> 400
    bad_ds = client.post(
        "/api/v1/predictive/datasets",
        headers=admin_hdr,
        json={
            "dataset_key": "bad-dates",
            "name": "Bad Dates",
            "outlet_id": fx["north_id"],
            "date_start": "2026-01-20",
            "date_end": "2026-01-01",
        },
    )
    assert bad_ds.status_code == 400

    # Create two versions of same dataset -> identical SHA-256 content_hash!
    payload = {
        "dataset_key": "north-daily-sales-v1",
        "name": "North Daily Sales",
        "scope_type": "outlet",
        "granularity": "daily",
        "outlet_id": fx["north_id"],
        "date_start": "2026-01-01",
        "date_end": "2026-01-20",
    }
    r1 = client.post("/api/v1/predictive/datasets", headers=admin_hdr, json=payload)
    r2 = client.post("/api/v1/predictive/datasets", headers=admin_hdr, json=payload)
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json()["version"]["content_hash"] == r2.json()["version"]["content_hash"]
    assert r1.json()["version"]["version_number"] == 1
    assert r2.json()["version"]["version_number"] == 2
    ds_id = r1.json()["dataset"]["id"]
    ver_id = r1.json()["version"]["id"]

    # Record honest evaluation metrics linked to version
    ev = client.post(
        "/api/v1/predictive/evaluation",
        headers=admin_hdr,
        json={
            "dataset_version_id": ver_id,
            "model_identifier": "test_baseline_only",
            "model_version": "0.1",
            "training_period": {"start": "2026-01-01", "end": "2026-01-14"},
            "evaluation_period": {"start": "2026-01-15", "end": "2026-01-20"},
            "actuals": [200, 0, 300],
            "predictions": [210, 0, 290],
            "notes": "Unit test verification — not a production model score.",
        },
    )
    assert ev.status_code == 201
    assert ev.json()["mape_zero_actuals_skipped"] == 1
    assert ev.json()["smape_zero_pairs_skipped"] == 1

    # On-demand quality validate endpoint
    qv = client.post(
        "/api/v1/predictive/quality/validate",
        headers=admin_hdr,
        json={
            "outlet_id": fx["north_id"],
            "granularity": "daily",
            "date_start": "2026-01-01",
            "date_end": "2026-01-20",
        },
    )
    assert qv.status_code == 200 and qv.json()["overall_status"] == "fail"

    # Cross-outlet isolation: South OM MUST be blocked from North dataset, version, eval, coverage
    om_tok = client.post(
        "/api/v1/auth/login-json",
        json={"email": "south_pred51@test.com", "password": "SouthPred123!"},
    ).json()["access_token"]
    om_hdr = {"Authorization": f"Bearer {om_tok}"}

    assert client.get(f"/api/v1/predictive/data/coverage?outlet_id={fx['north_id']}", headers=om_hdr).status_code == 403
    assert client.get(f"/api/v1/predictive/datasets/{ds_id}", headers=om_hdr).status_code == 404
    assert client.get(f"/api/v1/predictive/datasets/{ds_id}/versions/{ver_id}", headers=om_hdr).status_code == 404
    assert client.post(
        "/api/v1/predictive/datasets",
        headers=om_hdr,
        json={**payload, "dataset_key": "south-steal-north"},
    ).status_code == 403
    assert client.post(
        "/api/v1/predictive/datasets",
        headers=om_hdr,
        json={**payload, "dataset_key": "south-network-try", "outlet_id": None},
    ).status_code == 403
    assert client.post(
        "/api/v1/predictive/evaluation",
        headers=om_hdr,
        json={
            "dataset_version_id": ver_id,
            "model_identifier": "blocked",
            "model_version": "0.1",
            "actuals": [1],
            "predictions": [1],
        },
    ).status_code == 404
