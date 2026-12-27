"""
Module 5, Phase 5.3 — Inventory Demand & Stockout Risk Test Suite
------------------------------------------------------------------
Covers:
- Historical demand aggregation (`units_sold`) & zero demand vs missing calendar days
- Invalid negative rows (returns/adjustments proxy) excluded transparently
- Intermittent demand detection & Croston-SBA estimation
- Insufficient history (`insufficient_data`, zero points, no cross-outlet borrowing)
- Stockout risk categories (`critical` / `high` / `medium` / `low` / `unknown`)
- Days of stock cover & advisory replenishment arithmetic (NO fake lead time!)
- Advisory-only guarantee: inventory quantity NEVER mutated; no PO drafts created
- Auth (401), RBAC (403), cross-outlet isolation (404), idempotency
"""
import math
from datetime import date, datetime, timedelta, timezone

from app.core.security import hash_password
from app.models.actions import PurchaseOrderDraft
from app.models.inventory import Inventory, Product
from app.models.sales import Sale
from app.models.user import Outlet, Role, User
from app.services.predictive.demand_engine import _classify_stockout_risk, _croston_sba
from tests.conftest import TestingSessionLocal


def _seed_demand_fixtures():
    db = TestingSessionLocal()
    try:
        o_north = Outlet(name="Dem North", code="DN-53", city="Delhi", state="DL", region="North", address="1 Dem Rd")
        o_south = Outlet(name="Dem South", code="DS-53", city="Chennai", state="TN", region="South", address="2 Dem Rd")
        db.add_all([o_north, o_south])
        db.flush()

        p_fast = Product(sku="P53-FAST", name="Espresso Beans", category="Coffee", unit_price=150, cost_price=80, reorder_level=20)
        p_sparse = Product(sku="P53-SPARSE", name="Limited Roast", category="Coffee", unit_price=300, cost_price=150, reorder_level=5)
        p_inter = Product(sku="P53-INTER", name="Syrup Pump", category="Gear", unit_price=200, cost_price=90, reorder_level=4)
        db.add_all([p_fast, p_sparse, p_inter])
        db.flush()

        # Low stock on p_fast so stockout risk is critical/high and advisory replenishment > 0
        db.add(Inventory(outlet_id=o_north.id, product_id=p_fast.id, quantity=15, warehouse_status="low_stock"))
        db.add(Inventory(outlet_id=o_north.id, product_id=p_sparse.id, quantity=0, warehouse_status="out_of_stock"))
        db.add(Inventory(outlet_id=o_north.id, product_id=p_inter.id, quantity=10, warehouse_status="in_stock"))

        start = date(2026, 1, 1)
        # Fast-moving product: 28 daily sales of 8-12 units + 1 negative invalid return row
        for i in range(28):
            d = start + timedelta(days=i)
            qty = 8 + (i % 5)
            db.add(Sale(
                outlet_id=o_north.id, product_id=p_fast.id,
                quantity=qty, unit_price=150.0, total_amount=float(qty * 150), discount=0.0,
                sale_date=datetime(d.year, d.month, d.day, 10, 0, tzinfo=timezone.utc),
            ))
        db.add(Sale(
            outlet_id=o_north.id, product_id=p_fast.id,
            quantity=-3, unit_price=150.0, total_amount=-450.0, discount=0.0,
            sale_date=datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc),
        ))

        # Sparse product: only 3 sales (must return insufficient_data)
        for i in range(3):
            d = start + timedelta(days=i)
            db.add(Sale(
                outlet_id=o_north.id, product_id=p_sparse.id,
                quantity=1, unit_price=300.0, total_amount=300.0, discount=0.0,
                sale_date=datetime(d.year, d.month, d.day, 10, 0, tzinfo=timezone.utc),
            ))

        # Intermittent product: demand only every 4 days over 24 days (>= 70% zero-demand periods)
        for i in range(0, 24, 4):
            d = start + timedelta(days=i)
            db.add(Sale(
                outlet_id=o_north.id, product_id=p_inter.id,
                quantity=3, unit_price=200.0, total_amount=600.0, discount=0.0,
                sale_date=datetime(d.year, d.month, d.day, 10, 0, tzinfo=timezone.utc),
            ))

        om_role = db.query(Role).filter(Role.name == "outlet_manager").first()
        db.add(User(
            full_name="South Demand OM",
            email="south_dem53@test.com",
            hashed_password=hash_password("SouthDem123!"),
            role_id=om_role.id,
            outlet_id=o_south.id,
            is_active=True,
        ))
        db.commit()
        return {
            "north_id": o_north.id,
            "south_id": o_south.id,
            "p_fast_id": p_fast.id,
            "p_sparse_id": p_sparse.id,
            "p_inter_id": p_inter.id,
        }
    finally:
        db.close()


def test_croston_sba_and_stockout_risk_classification():
    # Croston-SBA on intermittent pattern (demand 4 every 4 periods -> rate ~ 0.9 with SBA bias factor)
    inter = [4, 0, 0, 0, 4, 0, 0, 0, 4, 0, 0, 0, 4, 0, 0, 0]
    preds, params = _croston_sba(inter, 7, "daily")
    assert len(preds) == 7
    assert 0.8 <= preds[0] <= 1.0
    assert params["avg_interval"] == 4.0

    # Risk categories
    assert _classify_stockout_risk(current_stock=0, reorder_level=10, avg_daily_demand=2.0, has_forecast=True) == ("critical", 0.0)
    assert _classify_stockout_risk(current_stock=5, reorder_level=10, avg_daily_demand=2.0, has_forecast=True)[0] == "critical"
    assert _classify_stockout_risk(current_stock=10, reorder_level=10, avg_daily_demand=2.0, has_forecast=True)[0] == "high"
    assert _classify_stockout_risk(current_stock=20, reorder_level=5, avg_daily_demand=2.0, has_forecast=True)[0] == "medium"
    assert _classify_stockout_risk(current_stock=100, reorder_level=5, avg_daily_demand=2.0, has_forecast=True)[0] == "low"
    assert _classify_stockout_risk(current_stock=10, reorder_level=5, avg_daily_demand=None, has_forecast=False) == ("unknown", None)


def test_demand_forecast_risk_advisory_safety_and_isolation(client, admin_token):
    fx = _seed_demand_fixtures()
    admin_hdr = {"Authorization": f"Bearer {admin_token}"}

    # Unauthenticated -> 401
    assert client.get("/api/v1/predictive/demand").status_code == 401

    # 1. Fast-moving product: normal forecast + advisory replenishment + idempotency
    req = {
        "outlet_id": fx["north_id"],
        "product_id": fx["p_fast_id"],
        "frequency": "daily",
        "horizon": 14,
        "date_start": "2026-01-01",
        "date_end": "2026-01-28",
        "idempotency_key": "dem-fast-idem-1",
    }
    r1 = client.post("/api/v1/predictive/demand", headers=admin_hdr, json=req)
    r2 = client.post("/api/v1/predictive/demand", headers=admin_hdr, json=req)
    assert r1.status_code == 201 and r2.status_code == 201
    assert r1.json()["created"] is True and r2.json()["created"] is False

    df = r1.json()["demand_forecast"]
    rk = r1.json()["risk_assessment"]
    assert df["status"] in ("completed", "baseline_fallback")
    assert df["invalid_rows_excluded"] == 1
    assert df["possible_censored_demand"] is True
    assert df["is_intermittent"] is False
    assert len(r1.json()["points"]) == 14

    # Verify exact advisory replenishment arithmetic (NO lead time fabricated!)
    expected_qty = max(0, math.ceil(df["total_forecast_demand"]) + 20 - 15)
    assert rk["current_stock"] == 15
    assert rk["reorder_level"] == 20
    assert rk["lead_time_days_used"] is None
    assert rk["is_advisory_only"] is True
    assert rk["suggested_replenishment_qty"] == expected_qty
    assert rk["stockout_risk_category"] in ("critical", "high")

    # Advisory-only safety: inventory & PO drafts MUST remain untouched!
    db = TestingSessionLocal()
    try:
        inv = db.query(Inventory).filter(
            Inventory.outlet_id == fx["north_id"], Inventory.product_id == fx["p_fast_id"],
        ).first()
        assert inv.quantity == 15
        assert db.query(PurchaseOrderDraft).count() == 0
    finally:
        db.close()

    # 2. Intermittent product -> flagged is_intermittent=True & croston_sba evaluated!
    ri = client.post(
        "/api/v1/predictive/demand",
        headers=admin_hdr,
        json={
            "outlet_id": fx["north_id"],
            "product_id": fx["p_inter_id"],
            "frequency": "daily",
            "horizon": 7,
            "date_start": "2026-01-01",
            "date_end": "2026-01-24",
        },
    )
    assert ri.status_code == 201
    assert ri.json()["demand_forecast"]["is_intermittent"] is True
    assert any(m["model_name"] == "croston_sba" for m in ri.json()["demand_forecast"]["model_comparison"])

    # 3. Sparse product -> insufficient_data, zero points, replenishment withheld
    rs = client.post(
        "/api/v1/predictive/demand",
        headers=admin_hdr,
        json={
            "outlet_id": fx["north_id"],
            "product_id": fx["p_sparse_id"],
            "frequency": "daily",
            "horizon": 7,
            "date_start": "2026-01-01",
            "date_end": "2026-01-10",
        },
    )
    assert rs.status_code == 201
    assert rs.json()["demand_forecast"]["status"] == "insufficient_data"
    assert rs.json()["points"] == []
    assert rs.json()["risk_assessment"]["suggested_replenishment_qty"] is None
    assert rs.json()["risk_assessment"]["stockout_risk_category"] == "critical"  # stock=0!

    # 4. Detail & risk listing
    did = df["id"]
    assert client.get(f"/api/v1/predictive/demand/{did}", headers=admin_hdr).status_code == 200
    assert len(client.get(f"/api/v1/predictive/inventory-risk?outlet_id={fx['north_id']}", headers=admin_hdr).json()["items"]) == 3

    # 5. RBAC & cross-outlet isolation for South OM
    om_tok = client.post(
        "/api/v1/auth/login-json",
        json={"email": "south_dem53@test.com", "password": "SouthDem123!"},
    ).json()["access_token"]
    om_hdr = {"Authorization": f"Bearer {om_tok}"}

    assert client.get(f"/api/v1/predictive/demand/{did}", headers=om_hdr).status_code == 404
    assert client.get(f"/api/v1/predictive/inventory-risk?outlet_id={fx['north_id']}", headers=om_hdr).status_code == 403
    assert client.post(
        "/api/v1/predictive/demand",
        headers=om_hdr,
        json={"outlet_id": fx["north_id"], "product_id": fx["p_fast_id"], "frequency": "daily", "horizon": 7},
    ).status_code == 403
