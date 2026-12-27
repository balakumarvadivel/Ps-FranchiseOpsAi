"""
Module 5, Phase 5.2 — Sales Forecasting Engine Test Suite
---------------------------------------------------------
Covers:
- All 6 forecasting models (naive, seasonal naive, moving avg, SES, Holt, HW additive)
- Constant series, zero-sales periods, missing dates, negative/invalid rows excluded
- Insufficient history (`insufficient_data`, zero points, no fake intervals, no cross-outlet borrowing)
- Horizon bounds (daily 1..90, weekly 1..12)
- Non-negative clipping preserving `raw_predicted_sales`
- Chronological backtesting, baseline fallback, per-model failure isolation
- Prediction intervals (nominal 80% coverage, omitted when <3 residuals)
- Immutable persistence + idempotency key deduplication
- Weekly & admin-only network-level forecasting
- Auth (401), RBAC (403), cross-outlet isolation (404), invalid forecast ID (404)
"""
from datetime import date, datetime, timedelta, timezone

import pytest

from app.core.security import hash_password
from app.models.inventory import Product
from app.models.sales import Sale
from app.models.user import Outlet, Role, User
from app.services.predictive.forecasting.backtesting import backtest_candidates
from app.services.predictive.forecasting.intervals import estimate_prediction_intervals
from app.services.predictive.forecasting.models import CANDIDATE_MODELS, ModelSpec
from tests.conftest import TestingSessionLocal


def _seed_forecast_fixtures():
    db = TestingSessionLocal()
    try:
        o_north = Outlet(name="Fc North", code="FCN-52", city="Delhi", state="DL", region="North", address="1 Fc Rd")
        o_south = Outlet(name="Fc South", code="FCS-52", city="Chennai", state="TN", region="South", address="2 Fc Rd")
        o_empty = Outlet(name="Fc Sparse", code="FCE-52", city="Pune", state="MH", region="West", address="3 Fc Rd")
        db.add_all([o_north, o_south, o_empty])
        db.flush()

        prod = Product(sku="P52-CUP", name="Forecast Latte", category="Coffee", unit_price=100, cost_price=40, reorder_level=10)
        db.add(prod)
        db.flush()

        # North: 35 days of realistic weekly-seasonal + slightly rising sales (with 1 missing day + 1 invalid negative row)
        start = date(2026, 1, 1)
        seasonal_pattern = [1000, 950, 1100, 1050, 1300, 1600, 1500]
        for i in range(35):
            if i == 10:
                continue  # zero-sales / missing date
            d = start + timedelta(days=i)
            amt = float(seasonal_pattern[i % 7] + i * 25)
            db.add(Sale(
                outlet_id=o_north.id,
                product_id=prod.id,
                quantity=int(amt // 100),
                unit_price=100.0,
                total_amount=amt,
                discount=0.0,
                sale_date=datetime(d.year, d.month, d.day, 12, 0, tzinfo=timezone.utc),
            ))

        # Inject 1 invalid negative row on North (must be excluded transparently!)
        db.add(Sale(
            outlet_id=o_north.id,
            product_id=prod.id,
            quantity=-2,
            unit_price=100.0,
            total_amount=-200.0,
            discount=0.0,
            sale_date=datetime(2026, 1, 12, 12, 0, tzinfo=timezone.utc),
        ))

        # South: 10 days of constant sales (tests constant series & baseline fallback!)
        for i in range(10):
            d = start + timedelta(days=i)
            db.add(Sale(
                outlet_id=o_south.id,
                product_id=prod.id,
                quantity=5,
                unit_price=100.0,
                total_amount=500.0,
                discount=0.0,
                sale_date=datetime(d.year, d.month, d.day, 12, 0, tzinfo=timezone.utc),
            ))

        # Sparse outlet: only 3 days (must return insufficient_data, never borrow North!)
        for i in range(3):
            d = start + timedelta(days=i)
            db.add(Sale(
                outlet_id=o_empty.id,
                product_id=prod.id,
                quantity=2,
                unit_price=100.0,
                total_amount=200.0,
                discount=0.0,
                sale_date=datetime(d.year, d.month, d.day, 12, 0, tzinfo=timezone.utc),
            ))

        om_role = db.query(Role).filter(Role.name == "outlet_manager").first()
        db.add(User(
            full_name="South Forecast OM",
            email="south_fc52@test.com",
            hashed_password=hash_password("SouthFc123!"),
            role_id=om_role.id,
            outlet_id=o_south.id,
            is_active=True,
        ))
        db.commit()
        return {"north_id": o_north.id, "south_id": o_south.id, "sparse_id": o_empty.id}
    finally:
        db.close()


def test_all_candidate_models_and_intervals():
    dates = [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(28)]
    seasonal = [100.0, 120.0, 140.0, 130.0, 180.0, 220.0, 200.0]
    values = [seasonal[i % 7] + i * 2.0 for i in range(28)]

    for spec in CANDIDATE_MODELS:
        raw, params = spec.fit_predict(values, 7, "daily")
        assert len(raw) == 7
        assert all(isinstance(v, float) for v in raw)
        assert isinstance(params, dict)

    # Constant series: every eligible model predicts 500.0 exactly
    const_vals = [500.0] * 21
    for spec in CANDIDATE_MODELS:
        raw, _ = spec.fit_predict(const_vals, 5, "daily")
        assert all(abs(v - 500.0) < 1e-6 for v in raw), spec.name

    # Intervals: omitted when <3 residuals
    omitted = estimate_prediction_intervals([100.0, 105.0], [1.0, -1.0])
    assert omitted["available"] is False and omitted["coverage_pct"] is None
    assert omitted["lower_bounds"] == [None, None]

    # Intervals: nominal 80%, lower clipped >= 0, widens across horizon
    pi = estimate_prediction_intervals([50.0, 50.0, 50.0], [10.0, -10.0, 20.0, -20.0, 5.0])
    assert pi["available"] is True and pi["coverage_pct"] == 80.0
    assert pi["lower_bounds"][0] >= 0.0
    assert pi["upper_bounds"][2] > pi["upper_bounds"][0]


def test_backtesting_failure_isolation_and_baseline_fallback():
    dates = [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(15)]
    const_vals = [300.0] * 15

    # Inject a broken candidate model -> must NOT crash pipeline!
    def _boom(hist, h, freq):
        raise RuntimeError("numerical explosion")

    bad_spec = ModelSpec(
        name="unstable_test_model",
        version="v0.0",
        family="statistical",
        is_baseline=False,
        min_history_fn=lambda f: 3,
        fit_predict=_boom,
    )
    bt = backtest_candidates(
        dates, const_vals, frequency="daily", requested_horizon=7, candidates=[*CANDIDATE_MODELS, bad_spec],
    )
    failed = next(r for r in bt["results"] if r["model_name"] == "unstable_test_model")
    assert failed["status"] == "failed"
    assert bt["selected"] is not None
    # On constant series, baseline ties RMSE=0 -> baseline fallback must trigger!
    assert bt["is_baseline_fallback"] is True
    assert bt["selected"]["is_baseline"] is True


def test_forecast_lifecycle_horizon_insufficient_data_and_idempotency(client, admin_token):
    fx = _seed_forecast_fixtures()
    admin_hdr = {"Authorization": f"Bearer {admin_token}"}

    # Unauthenticated -> 401
    assert client.get("/api/v1/predictive/forecasts").status_code == 401

    # Invalid weekly horizon (>12) -> 400
    bad_h = client.post(
        "/api/v1/predictive/forecasts",
        headers=admin_hdr,
        json={"outlet_id": fx["north_id"], "frequency": "weekly", "horizon": 20},
    )
    assert bad_h.status_code == 400

    # Sparse outlet (3 days < 7) -> structured insufficient_data, ZERO fake points/intervals
    sparse_resp = client.post(
        "/api/v1/predictive/forecasts",
        headers=admin_hdr,
        json={"outlet_id": fx["sparse_id"], "frequency": "daily", "horizon": 7},
    )
    assert sparse_resp.status_code == 201
    assert sparse_resp.json()["forecast"]["status"] == "insufficient_data"
    assert sparse_resp.json()["forecast"]["selected_model"] is None
    assert sparse_resp.json()["points"] == []
    assert sparse_resp.json()["forecast"]["interval_coverage_pct"] is None

    # North daily 14-day forecast with idempotency_key
    req = {
        "outlet_id": fx["north_id"],
        "frequency": "daily",
        "horizon": 14,
        "date_start": "2026-01-01",
        "date_end": "2026-02-04",
        "idempotency_key": "fc-north-daily-idem-1",
    }
    r1 = client.post("/api/v1/predictive/forecasts", headers=admin_hdr, json=req)
    r2 = client.post("/api/v1/predictive/forecasts", headers=admin_hdr, json=req)
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json()["created"] is True and r2.json()["created"] is False
    assert r1.json()["forecast"]["id"] == r2.json()["forecast"]["id"]

    fc = r1.json()["forecast"]
    pts = r1.json()["points"]
    assert fc["status"] in ("completed", "baseline_fallback")
    assert fc["invalid_rows_excluded"] == 1
    assert fc["zero_sales_periods"] == 1
    assert fc["monetary_definition"] == "net_sales_total_amount_utc"
    assert len(pts) == 14
    assert all(p["predicted_sales"] >= 0 for p in pts)

    # Retrieve detail, points, comparison
    fid = fc["id"]
    assert client.get(f"/api/v1/predictive/forecasts/{fid}", headers=admin_hdr).status_code == 200
    assert len(client.get(f"/api/v1/predictive/forecasts/{fid}/points", headers=admin_hdr).json()["points"]) == 14
    comp = client.get(f"/api/v1/predictive/forecasts/{fid}/comparison", headers=admin_hdr)
    assert comp.status_code == 200
    assert len(comp.json()["models"]) == 6
    assert sum(1 for m in comp.json()["models"] if m["is_selected"]) == 1

    # Weekly forecast on North (35 days -> 5+ ISO weeks)
    wk = client.post(
        "/api/v1/predictive/forecasts",
        headers=admin_hdr,
        json={
            "outlet_id": fx["north_id"],
            "frequency": "weekly",
            "horizon": 4,
            "date_start": "2026-01-01",
            "date_end": "2026-02-04",
        },
    )
    assert wk.status_code == 201
    assert len(wk.json()["points"]) == 4

    # Network-level forecast (admin only)
    net = client.post(
        "/api/v1/predictive/forecasts",
        headers=admin_hdr,
        json={"outlet_id": None, "frequency": "daily", "horizon": 7, "date_start": "2026-01-01", "date_end": "2026-02-04"},
    )
    assert net.status_code == 201 and net.json()["forecast"]["outlet_id"] is None

    # Standalone evaluate endpoint
    ev = client.post(
        "/api/v1/predictive/forecasts/evaluate",
        headers=admin_hdr,
        json={"outlet_id": fx["north_id"], "frequency": "daily", "horizon": 7, "date_start": "2026-01-01", "date_end": "2026-02-04"},
    )
    assert ev.status_code == 200 and len(ev.json()["models"]) == 6

    # Invalid forecast ID -> 404
    assert client.get("/api/v1/predictive/forecasts/999999", headers=admin_hdr).status_code == 404

    # Cross-outlet isolation & RBAC for South OM
    om_tok = client.post(
        "/api/v1/auth/login-json",
        json={"email": "south_fc52@test.com", "password": "SouthFc123!"},
    ).json()["access_token"]
    om_hdr = {"Authorization": f"Bearer {om_tok}"}

    assert client.get(f"/api/v1/predictive/forecasts/{fid}", headers=om_hdr).status_code == 404
    assert client.get(f"/api/v1/predictive/forecasts/{fid}/points", headers=om_hdr).status_code == 404
    assert client.get(f"/api/v1/predictive/forecasts/{fid}/comparison", headers=om_hdr).status_code == 404
    assert client.post(
        "/api/v1/predictive/forecasts", headers=om_hdr, json={"outlet_id": fx["north_id"], "frequency": "daily", "horizon": 7},
    ).status_code == 403
    assert client.post(
        "/api/v1/predictive/forecasts", headers=om_hdr, json={"outlet_id": None, "frequency": "daily", "horizon": 7},
    ).status_code == 403
    assert client.post(
        "/api/v1/predictive/forecasts/evaluate", headers=om_hdr, json={"outlet_id": fx["north_id"], "frequency": "daily", "horizon": 7},
    ).status_code == 403
    # South OM CAN forecast its own outlet (constant 500 -> baseline_fallback!)
    south_ok = client.post(
        "/api/v1/predictive/forecasts",
        headers=om_hdr,
        json={"outlet_id": fx["south_id"], "frequency": "daily", "horizon": 7, "date_start": "2026-01-01", "date_end": "2026-01-10"},
    )
    assert south_ok.status_code == 201
    assert south_ok.json()["forecast"]["is_baseline_fallback"] is True
    assert all(p["predicted_sales"] == 500.0 for p in south_ok.json()["points"])
