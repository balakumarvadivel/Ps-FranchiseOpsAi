"""
Module 8.1 — Cross-Outlet Intelligence & Benchmarking Tests
-----------------------------------------------------------
Covers:
1. Pure deterministic scoring math (normalization, direction, zero-variance,
   Tukey IQR winsorization, missing-data renormalization, minimum peer sample,
   single-outlet scope, invalid weight validation).
2. Full API integration with real DB rows (zero fabrication, unavailable metrics
   explicitly disclosed, trends, findings detection: GAP/BEST_PRACTICE/CONFLICT/
   DATA_QUALITY/OUTLIER, configurable profiles).
3. Strict JWT + outlet-level authorization isolation (admin vs regional_manager
   vs outlet_manager; cross-outlet 403 rejection; run listing scope isolation;
   invalid input validation).
4. Module 7 reuse (routing finding to Recommendation + audit log; triggering real
   OrchestrationCoordinator run).
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.agents.runtime import ensure_agents_seeded
from app.models.inventory import Inventory, Product
from app.models.marketing_audit import Audit, MarketingCampaign
from app.models.operations import OperationalIncident
from app.models.sales import Sale
from app.models.staff import Attendance, Employee, Payroll, Shift
from app.models.user import Outlet, Region, Role, User
from app.core.security import hash_password
from app.services.benchmarking.scoring import (
    compute_iqr_bounds,
    normalize_metric_values,
    score_outlets,
    validate_weights,
)


def _auth_header(client, email: str, password: str) -> dict[str, str]:
    r = client.post("/api/v1/auth/login-json", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _seed_benchmark_fixture(db):
    ensure_agents_seeded(db)
    for rname in ("South", "North"):
        if not db.query(Region).filter(Region.name == rname).first():
            db.add(Region(name=rname, description=f"{rname} region"))
    for role_name in ("admin", "regional_manager", "outlet_manager"):
        if not db.query(Role).filter(Role.name == role_name).first():
            db.add(Role(name=role_name, description=role_name))
    db.flush()

    roles = {r.name: r for r in db.query(Role).all()}
    o1 = Outlet(name="Alpha Flagship", code="BM-ALP", city="Chennai", state="TN", region="South", status="active", opened_on=date.today() - timedelta(days=365))
    o2 = Outlet(name="Beta Hub", code="BM-BET", city="Madurai", state="TN", region="South", status="active", opened_on=date.today() - timedelta(days=300))
    o3 = Outlet(name="Gamma North", code="BM-GAM", city="Delhi", state="DL", region="North", status="active", opened_on=date.today() - timedelta(days=250))
    o4 = Outlet(name="Delta New", code="BM-DEL", city="Coimbatore", state="TN", region="South", status="active", opened_on=date.today() - timedelta(days=10))
    db.add_all([o1, o2, o3, o4])
    db.flush()

    admin = User(full_name="BM Admin", email="bm_admin@test.com", hashed_password=hash_password("BmAdmin123!"), role_id=roles["admin"].id, is_active=True)
    rm_south = User(full_name="BM South RM", email="bm_rm_south@test.com", hashed_password=hash_password("BmRmSouth123!"), role_id=roles["regional_manager"].id, region="South", is_active=True)
    om_alpha = User(full_name="BM Alpha OM", email="bm_om_alpha@test.com", hashed_password=hash_password("BmOmAlpha123!"), role_id=roles["outlet_manager"].id, outlet_id=o1.id, is_active=True)
    db.add_all([admin, rm_south, om_alpha])

    p1 = Product(sku="BM-SKU-1", name="Coffee Pack", category="Beverages", unit_price=Decimal("100.00"), cost_price=Decimal("40.00"), reorder_level=10)
    db.add(p1)
    db.flush()

    now = datetime.now(timezone.utc)
    today = date.today()
    # Alpha: strong revenue, strong inventory, strong attendance, WEAK audit compliance -> triggers CONFLICT + BEST_PRACTICE
    db.add(Sale(outlet_id=o1.id, product_id=p1.id, quantity=100, unit_price=Decimal("100.00"), discount=Decimal("100.00"), total_amount=Decimal("9900.00"), sale_date=now - timedelta(days=5)))
    db.add(Inventory(outlet_id=o1.id, product_id=p1.id, quantity=50, warehouse_status="in_stock"))
    e1 = Employee(outlet_id=o1.id, full_name="Emp A1", designation="Cashier", status="active")
    db.add(e1)
    db.flush()
    db.add(Attendance(employee_id=e1.id, date=today - timedelta(days=2), status="present"))
    db.add(Shift(employee_id=e1.id, shift_date=today - timedelta(days=2), start_time=datetime.strptime("09:00", "%H:%M").time(), end_time=datetime.strptime("17:00", "%H:%M").time(), status="completed"))
    db.add(Payroll(employee_id=e1.id, month=today.replace(day=1), base_salary=Decimal("1500.00"), net_pay=Decimal("1500.00")))
    db.add(Audit(outlet_id=o1.id, scheduled_date=today - timedelta(days=10), completed_date=today - timedelta(days=8), status="completed", compliance_score=Decimal("42.00")))
    db.add(MarketingCampaign(outlet_id=o1.id, name="Alpha Promo", channel="social", start_date=today - timedelta(days=15), end_date=today, budget=Decimal("500.00"), ad_cost=Decimal("400.00"), revenue_generated=Decimal("2000.00"), leads=100, conversions=20, status="active"))

    # Beta: lower revenue, weaker inventory (out_of_stock), high audit score, weaker campaign ROI
    db.add(Sale(outlet_id=o2.id, product_id=p1.id, quantity=20, unit_price=Decimal("100.00"), discount=Decimal("200.00"), total_amount=Decimal("1800.00"), sale_date=now - timedelta(days=5)))
    db.add(Inventory(outlet_id=o2.id, product_id=p1.id, quantity=0, warehouse_status="out_of_stock"))
    e2 = Employee(outlet_id=o2.id, full_name="Emp B1", designation="Cashier", status="active")
    db.add(e2)
    db.flush()
    db.add(Attendance(employee_id=e2.id, date=today - timedelta(days=2), status="absent"))
    db.add(Shift(employee_id=e2.id, shift_date=today - timedelta(days=2), start_time=datetime.strptime("09:00", "%H:%M").time(), end_time=datetime.strptime("17:00", "%H:%M").time(), status="missed"))
    db.add(Payroll(employee_id=e2.id, month=today.replace(day=1), base_salary=Decimal("1200.00"), net_pay=Decimal("1200.00")))
    db.add(Audit(outlet_id=o2.id, scheduled_date=today - timedelta(days=10), completed_date=today - timedelta(days=8), status="completed", compliance_score=Decimal("95.00")))
    db.add(MarketingCampaign(outlet_id=o2.id, name="Beta Promo", channel="print", start_date=today - timedelta(days=15), end_date=today, budget=Decimal("600.00"), ad_cost=Decimal("500.00"), revenue_generated=Decimal("600.00"), leads=80, conversions=4, status="active"))
    db.add(OperationalIncident(incident_key="bm-inc-beta-1", dedup_key="bm-dedup-beta-1", title="POS Retry", description="Repeated retry", category="timeout", severity="medium", status="open", outlet_id=o2.id))

    # Gamma (North region): medium data
    db.add(Sale(outlet_id=o3.id, product_id=p1.id, quantity=60, unit_price=Decimal("100.00"), discount=Decimal("0.00"), total_amount=Decimal("6000.00"), sale_date=now - timedelta(days=4)))
    db.add(Inventory(outlet_id=o3.id, product_id=p1.id, quantity=30, warehouse_status="in_stock"))
    db.add(Audit(outlet_id=o3.id, scheduled_date=today - timedelta(days=6), completed_date=today - timedelta(days=5), status="completed", compliance_score=Decimal("82.00")))
    # Network-wide campaign (outlet_id=None) must NOT distort per-outlet attribution
    db.add(MarketingCampaign(outlet_id=None, name="Global Brand Push", channel="social", start_date=today - timedelta(days=10), end_date=today, budget=Decimal("5000.00"), ad_cost=Decimal("5000.00"), revenue_generated=Decimal("50000.00"), leads=1000, conversions=100, status="active"))

    db.commit()
    return {"o1": o1.id, "o2": o2.id, "o3": o3.id, "o4": o4.id}


def test_scoring_math_normalization_outliers_and_missing_data():
    # Tukey IQR bounds + winsorization preserves raw & flags outlier
    fences = compute_iqr_bounds([10, 12, 13, 14, 15, 100], multiplier=1.5)
    assert fences is not None and fences["upper_fence"] < 100
    norm = normalize_metric_values({1: 10, 2: 12, 3: 14, 4: 15, 5: 100}, "higher_is_better")
    assert norm["outliers"][5] == "HIGH_OUTLIER"
    assert norm["scores"][5] == 100.0
    assert norm["raw_max"] == 100.0

    # Lower is better inversion
    low_norm = normalize_metric_values({1: 5.0, 2: 25.0}, "lower_is_better")
    assert low_norm["scores"][1] == 100.0 and low_norm["scores"][2] == 0.0

    # Zero variance gives neutral 50.0 (no division by zero)
    tie_norm = normalize_metric_values({1: 42.0, 2: 42.0}, "higher_is_better")
    assert tie_norm["zero_variance"] is True
    assert tie_norm["scores"][1] == 50.0 and tie_norm["scores"][2] == 50.0

    # Minimum comparable peers check
    one_norm = normalize_metric_values({1: 50.0, 2: None}, "higher_is_better", min_comparable_outlets=2)
    assert one_norm["insufficient_peers"] is True
    assert one_norm["scores"][1] is None

    # Invalid weights rejected
    with pytest.raises(ValueError):
        validate_weights({"financial": -1.0, "operational": 1.0, "marketing": 0.0}, {})
    with pytest.raises(ValueError):
        validate_weights({"financial": 0.0, "operational": 0.0, "marketing": 0.0}, {})

    # Missing data lowers completeness without artificial neutral 60 default
    res, _ = score_outlets({
        1: {"revenue": {"value": 1000.0}, "inventory_health_pct": {"value": 90.0}},
        2: {"revenue": {"value": 500.0}},  # missing inventory
    })
    assert res[1]["data_completeness"] > res[2]["data_completeness"]
    assert res[2]["confidence_level"] == "INSUFFICIENT"
    assert res[2]["rank"] is None and res[2]["tier"] == "INSUFFICIENT_DATA"


def test_benchmark_api_scoring_isolation_and_module7_integration(client):
    import tests.conftest as cf

    db_session = cf.TestingSessionLocal()
    try:
        fx = _seed_benchmark_fixture(db_session)
    finally:
        db_session.close()
    admin_hdr = _auth_header(client, "bm_admin@test.com", "BmAdmin123!")
    rm_hdr = _auth_header(client, "bm_rm_south@test.com", "BmRmSouth123!")
    om_hdr = _auth_header(client, "bm_om_alpha@test.com", "BmOmAlpha123!")

    # Methodology endpoint & explicit unavailable metrics disclosure
    meth = client.get("/api/v1/benchmarking/methodology", headers=admin_hdr)
    assert meth.status_code == 200
    unavail_keys = {u["metric_key"] for u in meth.json()["unavailable_metrics"]}
    assert "operating_expenses_total" in unavail_keys and "net_profit" in unavail_keys

    # Create configurable profile (admin allowed, regional_manager forbidden)
    prof_payload = {"profile_key": "ops_focus", "name": "Ops Focus", "domain_weights": {"financial": 0.2, "operational": 0.6, "marketing": 0.2}}
    assert client.post("/api/v1/benchmarking/profiles", json=prof_payload, headers=rm_hdr).status_code == 403
    p_resp = client.post("/api/v1/benchmarking/profiles", json=prof_payload, headers=admin_hdr)
    assert p_resp.status_code == 201, p_resp.text

    # Admin runs network-wide benchmark across all active outlets (Delta excluded as <30d new outlet!)
    run_resp = client.post("/api/v1/benchmarking/runs", json={"days": 30}, headers=admin_hdr)
    assert run_resp.status_code == 201, run_resp.text
    run_data = run_resp.json()
    run_id = run_data["id"]
    assert run_data["outlet_count"] == 4
    by_code = {s["outlet_code"]: s for s in run_data["scores"]}
    assert by_code["BM-DEL"]["is_comparable"] is False
    assert "New outlet" in (by_code["BM-DEL"]["exclusion_reason"] or "")
    assert by_code["BM-ALP"]["rank"] == 1
    assert by_code["BM-ALP"]["metrics_json"]["revenue"]["value"] == 9900.0
    # Network-wide campaign was NOT attributed to Gamma
    assert by_code["BM-GAM"]["metrics_json"]["campaign_roi_pct"]["value"] is None

    # Compare + metric-level breakdown + trends
    cmp_resp = client.get(f"/api/v1/benchmarking/runs/{run_id}/compare", headers=admin_hdr)
    assert cmp_resp.status_code == 200 and len(cmp_resp.json()["metrics"]) == 14
    m_resp = client.get(f"/api/v1/benchmarking/runs/{run_id}/metrics/revenue", headers=admin_hdr)
    assert m_resp.status_code == 200 and m_resp.json()["observation_kind"] == "observed"
    assert client.get(f"/api/v1/benchmarking/runs/{run_id}/metrics/nonexistent", headers=admin_hdr).status_code == 404

    # Findings include CONFLICT (Alpha high rev + low audit) and GAP / DATA_QUALITY
    f_resp = client.get(f"/api/v1/benchmarking/runs/{run_id}/findings", headers=admin_hdr)
    assert f_resp.status_code == 200
    f_types = {f["finding_type"] for f in f_resp.json()}
    assert "CONFLICT" in f_types and "DATA_QUALITY" in f_types

    # Route finding -> existing Recommendation governance flow
    target_finding = next(f for f in f_resp.json() if f["finding_type"] in ("GAP", "CONFLICT", "BEST_PRACTICE"))
    rec_resp = client.post(f"/api/v1/benchmarking/findings/{target_finding['id']}/recommend", headers=admin_hdr)
    assert rec_resp.status_code == 200, rec_resp.text
    assert rec_resp.json()["recommendation_status"] == "open"

    # Trigger real Module 7 orchestration run
    orch_resp = client.post(f"/api/v1/benchmarking/runs/{run_id}/orchestrate", headers=admin_hdr)
    assert orch_resp.status_code == 200, orch_resp.text
    assert orch_resp.json()["orchestration_run_id"] > 0

    # --- STRICT OUTLET ISOLATION ---
    # Unauthenticated rejected
    assert client.get("/api/v1/benchmarking/runs").status_code == 401
    # Regional manager (South) CANNOT view admin's network run containing North outlet Gamma
    assert client.get(f"/api/v1/benchmarking/runs/{run_id}", headers=rm_hdr).status_code == 403
    assert client.get(f"/api/v1/benchmarking/runs/{run_id}/compare", headers=rm_hdr).status_code == 403
    assert client.post("/api/v1/benchmarking/runs", json={"days": 30, "outlet_ids": [fx["o3"]]}, headers=rm_hdr).status_code == 403
    assert client.post("/api/v1/benchmarking/runs", json={"days": 30, "region": "North"}, headers=rm_hdr).status_code == 403
    assert client.get("/api/v1/benchmarking/trends?region=North", headers=rm_hdr).status_code == 403
    assert len(client.get("/api/v1/benchmarking/runs", headers=rm_hdr).json()) == 0

    # Regional manager CAN run South-only benchmark
    rm_run = client.post("/api/v1/benchmarking/runs", json={"days": 30}, headers=rm_hdr)
    assert rm_run.status_code == 201, rm_run.text
    assert {s["region"] for s in rm_run.json()["scores"]} == {"South"}

    # Outlet manager (Alpha) CANNOT access network or Beta, gets SINGLE_OUTLET_SCOPE on own run
    assert client.get(f"/api/v1/benchmarking/runs/{run_id}", headers=om_hdr).status_code == 403
    assert client.get(f"/api/v1/benchmarking/runs/{rm_run.json()['id']}", headers=om_hdr).status_code == 403
    assert client.post("/api/v1/benchmarking/runs", json={"days": 30, "outlet_ids": [fx["o2"]]}, headers=om_hdr).status_code == 403
    om_run = client.post("/api/v1/benchmarking/runs", json={"days": 30}, headers=om_hdr)
    assert om_run.status_code == 201, om_run.text
    assert om_run.json()["scope_type"] == "single_outlet"
    assert om_run.json()["scores"][0]["tier"] == "SINGLE_OUTLET_SCOPE"
    assert om_run.json()["scores"][0]["outlet_id"] == fx["o1"]

    # Trends scoped cleanly
    tr = client.get("/api/v1/benchmarking/trends?periods=3&bucket_days=30", headers=om_hdr)
    assert tr.status_code == 200
    assert [s["outlet_id"] for s in tr.json()["series"]] == [fx["o1"]]

    # Validation checks
    assert client.post("/api/v1/benchmarking/runs", json={"days": 0}, headers=admin_hdr).status_code == 422
    assert client.post("/api/v1/benchmarking/runs", json={"period_start": "2026-12-20", "period_end": "2026-12-01"}, headers=admin_hdr).status_code == 400
    assert client.get(f"/api/v1/benchmarking/runs/{run_id}/compare?outlet_ids=abc", headers=admin_hdr).status_code == 400
    assert client.get("/api/v1/benchmarking/runs/999999", headers=admin_hdr).status_code == 404

    # Additional negative authorization checks on actions & idempotency
    assert client.post(f"/api/v1/benchmarking/findings/{target_finding['id']}/recommend", headers=rm_hdr).status_code == 403
    assert client.post(f"/api/v1/benchmarking/findings/{target_finding['id']}/recommend", headers=om_hdr).status_code == 403
    assert client.post(f"/api/v1/benchmarking/runs/{run_id}/orchestrate", headers=rm_hdr).status_code == 403
    assert client.post(f"/api/v1/benchmarking/runs/{run_id}/orchestrate", headers=om_hdr).status_code == 403
    assert client.get(f"/api/v1/benchmarking/runs/{rm_run.json()['id']}/compare?outlet_ids={fx['o3']}", headers=rm_hdr).status_code == 403

    # Idempotency: re-routing same finding or re-orchestrating same run reuses existing record
    rec_resp_2 = client.post(f"/api/v1/benchmarking/findings/{target_finding['id']}/recommend", headers=admin_hdr)
    assert rec_resp_2.status_code == 200 and rec_resp_2.json()["recommendation_id"] == rec_resp.json()["recommendation_id"]
    orch_resp_2 = client.post(f"/api/v1/benchmarking/runs/{run_id}/orchestrate", headers=admin_hdr)
    assert orch_resp_2.status_code == 200 and orch_resp_2.json()["orchestration_run_id"] == orch_resp.json()["orchestration_run_id"]
    assert orch_resp_2.json()["reused"] is True


def test_scoring_edge_cases_all_missing_zero_negative_and_ties():
    # All metrics missing -> composite None, completeness 0%, INSUFFICIENT_DATA, unranked
    res_empty, _ = score_outlets({1: {}, 2: {}})
    for oid in (1, 2):
        assert res_empty[oid]["composite_score"] is None
        assert res_empty[oid]["data_completeness"] == 0.0
        assert res_empty[oid]["confidence_level"] == "INSUFFICIENT"
        assert res_empty[oid]["rank"] is None
        assert res_empty[oid]["tier"] == "INSUFFICIENT_DATA"

    # Zero-valued metrics are NOT treated as missing
    zero_norm = normalize_metric_values({1: 0.0, 2: 0.0}, "lower_is_better")
    assert zero_norm["zero_variance"] is True
    assert zero_norm["scores"][1] == 50.0 and zero_norm["scores"][2] == 50.0

    # Negative valid values (e.g., negative campaign ROI %)
    neg_norm = normalize_metric_values({1: -50.0, 2: 100.0}, "higher_is_better")
    assert neg_norm["scores"][1] == 0.0 and neg_norm["scores"][2] == 100.0
    assert neg_norm["raw_min"] == -50.0

    # Equal performance across full metric set -> AVERAGE (never misleading LEADER/LAGGING)
    full_identical = {
        mk: {"value": 10.0}
        for mk in (
            "revenue", "gross_margin_pct", "discount_rate_pct", "payroll_cost_ratio_pct",
            "inventory_health_pct", "stockout_rate_pct", "inventory_turnover",
            "attendance_rate_pct", "shift_completion_pct", "audit_compliance_score",
            "incident_count", "campaign_roi_pct", "conversion_rate_pct", "cost_per_conversion",
        )
    }
    res_tie, _ = score_outlets({1: full_identical, 2: full_identical})
    assert res_tie[1]["composite_score"] == 50.0 and res_tie[2]["composite_score"] == 50.0
    assert res_tie[1]["tier"] == "AVERAGE" and res_tie[2]["tier"] == "AVERAGE"
    assert res_tie[1]["confidence_level"] == "HIGH"
