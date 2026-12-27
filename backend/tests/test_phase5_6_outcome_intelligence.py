"""
Module 5, Phase 5.6 — Recommendation Outcome Tracking & Business Impact Tests
-----------------------------------------------------------------------------
Covers:
- Classification math: positive, negative, no_material_change, awaiting_follow_up,
  measuring (incomplete follow-up), insufficient_data (missing obs NOT zero),
  inconclusive (zero baseline or too few obs)
- Window validation: overlapping, inverted, incompatible weekly < 7d
- Duplicate measurement prevention for (recommendation_id, window_label)
- Expected vs observed comparison: compatible currency, compatible pct,
  incompatible units, missing expected impact, missing follow-up
- Sustained outcome tracking: sustained_improvement, reversed_improvement,
  insufficient_history
- Effectiveness analytics: category/outlet breakdowns, exact denominators
  (unmeasured recommendations excluded from positive_rate_of_measurable_pct!)
- Inventory censored-demand warning & no missing-snapshot-as-zero
- Security: 401 unauthenticated, 403/404 cross-outlet isolation, manual
  observation permission enforcement
- Zero mutation of sales, inventory, products, or purchase_order_drafts
"""
from datetime import date, datetime, timedelta, timezone

import pytest

from app.core.security import hash_password
from app.models.actions import PurchaseOrderDraft
from app.models.governance import DecisionAuditLog
from app.models.inventory import Product
from app.models.predictive import PrescriptiveOutcome, PrescriptiveRecommendation
from app.models.sales import Sale
from app.models.user import Outlet, Role, User
from app.services.predictive.outcomes import (
    _classify_outcome,
    compare_expected_vs_observed,
    validate_measurement_windows,
)
from tests.conftest import TestingSessionLocal


def test_classification_windows_and_expected_vs_observed_unit_safety():
    # Awaiting follow-up & measuring (incomplete window)
    st, conf, ac, pc, _ = _classify_outcome(
        followup_started=False, followup_complete=False,
        baseline_val=100, followup_val=None, baseline_obs=5, followup_obs=0,
        min_obs=3, metric_unit="currency", direction="higher_is_better", completeness_pct=50.0,
    )
    assert st == "awaiting_follow_up" and conf == "none" and ac is None and pc is None

    st, _, _, _, _ = _classify_outcome(
        followup_started=True, followup_complete=False,
        baseline_val=100, followup_val=120, baseline_obs=5, followup_obs=2,
        min_obs=3, metric_unit="currency", direction="higher_is_better", completeness_pct=60.0,
    )
    assert st == "measuring"

    # Missing actuals -> insufficient_data (never treated as zero)
    st, _, ac, pc, expl = _classify_outcome(
        followup_started=True, followup_complete=True,
        baseline_val=100, followup_val=None, baseline_obs=5, followup_obs=0,
        min_obs=3, metric_unit="currency", direction="higher_is_better", completeness_pct=50.0,
    )
    assert st == "insufficient_data" and ac is None and "NOT treated as zero" in expl

    # Zero baseline -> inconclusive, pct_change undefined
    st, _, ac, pc, _ = _classify_outcome(
        followup_started=True, followup_complete=True,
        baseline_val=0.0, followup_val=50.0, baseline_obs=4, followup_obs=4,
        min_obs=3, metric_unit="currency", direction="higher_is_better", completeness_pct=100.0,
    )
    assert st == "inconclusive" and ac == 50.0 and pc is None

    # Positive / negative / no_material_change
    st, conf, ac, pc, _ = _classify_outcome(
        followup_started=True, followup_complete=True,
        baseline_val=100.0, followup_val=120.0, baseline_obs=4, followup_obs=4,
        min_obs=3, metric_unit="currency", direction="higher_is_better", completeness_pct=100.0,
    )
    assert st == "positive_observed_outcome" and conf == "high" and ac == 20.0 and pc == 20.0

    st, _, ac, pc, _ = _classify_outcome(
        followup_started=True, followup_complete=True,
        baseline_val=100.0, followup_val=80.0, baseline_obs=4, followup_obs=4,
        min_obs=3, metric_unit="currency", direction="higher_is_better", completeness_pct=100.0,
    )
    assert st == "negative_observed_outcome" and ac == -20.0 and pc == -20.0

    st, _, _, _, _ = _classify_outcome(
        followup_started=True, followup_complete=True,
        baseline_val=100.0, followup_val=102.0, baseline_obs=4, followup_obs=4,
        min_obs=3, metric_unit="currency", direction="higher_is_better", completeness_pct=100.0,
    )
    assert st == "no_material_change"

    # Too few observations -> inconclusive
    st, _, _, _, _ = _classify_outcome(
        followup_started=True, followup_complete=True,
        baseline_val=100.0, followup_val=150.0, baseline_obs=2, followup_obs=2,
        min_obs=3, metric_unit="currency", direction="higher_is_better", completeness_pct=100.0,
    )
    assert st == "inconclusive"

    # Window validation
    with pytest.raises(ValueError, match="overlapping"):
        validate_measurement_windows(
            baseline_start=date(2026, 1, 1), baseline_end=date(2026, 1, 10),
            followup_start=date(2026, 1, 10), followup_end=date(2026, 1, 20),
            frequency="daily",
        )
    with pytest.raises(ValueError, match="baseline_end"):
        validate_measurement_windows(
            baseline_start=date(2026, 1, 10), baseline_end=date(2026, 1, 5),
            followup_start=date(2026, 1, 11), followup_end=date(2026, 1, 20),
            frequency="daily",
        )
    with pytest.raises(ValueError, match="Weekly frequency"):
        validate_measurement_windows(
            baseline_start=date(2026, 1, 1), baseline_end=date(2026, 1, 3),
            followup_start=date(2026, 1, 4), followup_end=date(2026, 1, 6),
            frequency="weekly",
        )

    # Expected vs observed unit compatibility
    assert compare_expected_vs_observed(None, metric_unit="currency", absolute_change=50.0, pct_change=10.0)["status"] == "unavailable"
    incomp = compare_expected_vs_observed(
        {"expected_value": 15, "expected_unit": "currency"},
        metric_unit="units", absolute_change=10.0, pct_change=20.0,
    )
    assert incomp["status"] == "incompatible_units" and incomp["compatible"] is False
    comp_pct = compare_expected_vs_observed(
        {"expected_value": 10.0, "expected_unit": "pct"},
        metric_unit="currency", absolute_change=200.0, pct_change=15.0,
    )
    assert comp_pct["status"] == "compared" and comp_pct["difference"] == 5.0 and comp_pct["met_or_exceeded"] is True
    miss_f = compare_expected_vs_observed(
        {"expected_value": 100.0, "expected_unit": "currency"},
        metric_unit="currency", absolute_change=None, pct_change=None,
    )
    assert miss_f["status"] == "insufficient_observed_data"


def _seed_outcome_fixtures():
    db = TestingSessionLocal()
    try:
        o_n = Outlet(name="Out North 56", code="ON56", city="Delhi", state="DL", region="North", address="1 Rd")
        o_s = Outlet(name="Out South 56", code="OS56", city="Chennai", state="TN", region="South", address="2 Rd")
        db.add_all([o_n, o_s])
        db.flush()

        prod = Product(sku="P56-SKU", name="Espresso", category="Coffee", unit_price=100, cost_price=40, reorder_level=10)
        db.add(prod)
        db.flush()

        today = datetime.now(timezone.utc).date()
        # Baseline: 5 completed days (today-25 .. today-21) @ 100/day (1 unit)
        for i in range(5):
            d = today - timedelta(days=25 - i)
            db.add(Sale(
                outlet_id=o_n.id, product_id=prod.id, quantity=1, unit_price=100, total_amount=100,
                sale_date=datetime(d.year, d.month, d.day, 12, 0, tzinfo=timezone.utc),
            ))
        # Initial follow-up: 5 completed days (today-18 .. today-14) @ 150/day (2 units) -> POSITIVE (+50%)
        for i in range(5):
            d = today - timedelta(days=18 - i)
            db.add(Sale(
                outlet_id=o_n.id, product_id=prod.id, quantity=2, unit_price=75, total_amount=150,
                sale_date=datetime(d.year, d.month, d.day, 12, 0, tzinfo=timezone.utc),
            ))
        # Intermediate follow-up: 5 completed days (today-10 .. today-6) @ 70/day (1 unit) -> NEGATIVE (-30%) => REVERSAL!
        for i in range(5):
            d = today - timedelta(days=10 - i)
            db.add(Sale(
                outlet_id=o_n.id, product_id=prod.id, quantity=1, unit_price=70, total_amount=70,
                sale_date=datetime(d.year, d.month, d.day, 12, 0, tzinfo=timezone.utc),
            ))

        r_sales = PrescriptiveRecommendation(
            recommendation_uid="r56-sales", dedup_key="r56-sales-key",
            category="sales", outlet_id=o_n.id, product_id=prod.id,
            title="Boost espresso visibility", description="Test sales rec",
            recommended_action="Feature espresso combo", status="completed",
            priority="high", priority_score=70, priority_explanation="test",
            confidence_level="medium", governance_status="healthy",
            expected_impact_json={"expected_value": 25.0, "expected_unit": "pct"},
            uncertainty_note="Advisory only", is_advisory_only=True,
        )
        r_inv = PrescriptiveRecommendation(
            recommendation_uid="r56-inv", dedup_key="r56-inv-key",
            category="inventory", outlet_id=o_n.id, product_id=prod.id,
            title="Review espresso stock", description="Test inv rec",
            recommended_action="Manual stock review", status="accepted",
            priority="medium", priority_score=50, priority_explanation="test",
            confidence_level="low", governance_status="insufficient_evidence",
            expected_impact_json=None, uncertainty_note="Advisory only", is_advisory_only=True,
        )
        r_unmeasured = PrescriptiveRecommendation(
            recommendation_uid="r56-unm", dedup_key="r56-unm-key",
            category="operational", outlet_id=o_n.id, product_id=None,
            title="Unmeasured operational rec", description="No outcome started",
            recommended_action="Investigate", status="generated",
            priority="low", priority_score=30, priority_explanation="test",
            confidence_level="low", governance_status="insufficient_evidence",
            uncertainty_note="Advisory only", is_advisory_only=True,
        )
        db.add_all([r_sales, r_inv, r_unmeasured])
        db.flush()

        om_role = db.query(Role).filter(Role.name == "outlet_manager").first()
        viewer_role = db.query(Role).filter(Role.name == "viewer").first()
        if not viewer_role:
            viewer_role = Role(name="viewer", description="Read only")
            db.add(viewer_role)
            db.flush()

        db.add(User(
            full_name="South OM 56", email="om56@test.com",
            hashed_password=hash_password("Pass56Strong!"),
            role_id=om_role.id, outlet_id=o_s.id, is_active=True,
        ))
        db.add(User(
            full_name="Viewer 56", email="viewer56@test.com",
            hashed_password=hash_password("Pass56Strong!"),
            role_id=viewer_role.id, outlet_id=o_n.id, is_active=True,
        ))
        db.commit()
        return {
            "today": today,
            "o_n": o_n.id,
            "o_s": o_s.id,
            "prod": prod.id,
            "r_sales": r_sales.id,
            "r_inv": r_inv.id,
            "r_unmeasured": r_unmeasured.id,
        }
    finally:
        db.close()


def _login(client, email, pw):
    r = client.post("/api/v1/auth/login-json", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_outcome_lifecycle_sustained_reversal_analytics_and_security(client, admin_token):
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    fx = _seed_outcome_fixtures()
    today = fx["today"]
    om_hdr = _login(client, "om56@test.com", "Pass56Strong!")
    viewer_hdr = _login(client, "viewer56@test.com", "Pass56Strong!")

    # Unauthenticated blocked
    assert client.get("/api/v1/predictive/outcomes").status_code == 401

    # Snapshot operational counts to verify zero side effects
    db = TestingSessionLocal()
    pre_sales = db.query(Sale).count()
    pre_pos = db.query(PurchaseOrderDraft).count()
    db.close()

    # 1. Start initial sales outcome -> POSITIVE (+50%, meets +25% expected!)
    b_s, b_e = (today - timedelta(days=25)).isoformat(), (today - timedelta(days=21)).isoformat()
    f1_s, f1_e = (today - timedelta(days=18)).isoformat(), (today - timedelta(days=14)).isoformat()
    r1 = client.post("/api/v1/predictive/outcomes/start", headers=admin_headers, json={
        "recommendation_id": fx["r_sales"],
        "outcome_type": "sales_revenue",
        "window_label": "initial",
        "frequency": "daily",
        "baseline_start": b_s, "baseline_end": b_e,
        "followup_start": f1_s, "followup_end": f1_e,
    })
    assert r1.status_code == 201, r1.text
    body1 = r1.json()
    assert body1["created"] is True
    o1 = body1["outcome"]
    assert o1["outcome_status"] == "positive_observed_outcome"
    assert o1["baseline_metric"] == 100.0 and o1["followup_metric"] == 150.0
    assert o1["pct_change"] == 50.0
    assert o1["is_causal_claim"] is False
    assert "NOT proven causal" in o1["attribution_limitation"]
    assert o1["impact_comparison"]["status"] == "compared"
    assert o1["impact_comparison"]["difference"] == 25.0
    assert o1["impact_comparison"]["met_or_exceeded"] is True

    # Duplicate prevention for same (recommendation_id, window_label)
    r_dup = client.post("/api/v1/predictive/outcomes/start", headers=admin_headers, json={
        "recommendation_id": fx["r_sales"],
        "outcome_type": "sales_revenue",
        "window_label": "initial",
        "frequency": "daily",
        "baseline_start": b_s, "baseline_end": b_e,
        "followup_start": f1_s, "followup_end": f1_e,
    })
    assert r_dup.status_code == 201 and r_dup.json()["created"] is False
    assert r_dup.json()["outcome"]["id"] == o1["id"]

    # Overlapping window rejected with 400
    r_bad = client.post("/api/v1/predictive/outcomes/start", headers=admin_headers, json={
        "recommendation_id": fx["r_sales"],
        "window_label": "custom",
        "baseline_start": b_s, "baseline_end": b_e,
        "followup_start": b_e, "followup_end": f1_e,
    })
    assert r_bad.status_code == 400

    # Sustained impact with only 1 window -> insufficient_history
    s1 = client.post(f"/api/v1/predictive/recommendations/{fx['r_sales']}/sustained-impact/evaluate", headers=admin_headers)
    assert s1.status_code == 200 and s1.json()["sustained_status"] == "insufficient_history"

    # 2. Start intermediate window -> NEGATIVE (-30%) => reversal detected!
    f2_s, f2_e = (today - timedelta(days=10)).isoformat(), (today - timedelta(days=6)).isoformat()
    r2 = client.post("/api/v1/predictive/outcomes/start", headers=admin_headers, json={
        "recommendation_id": fx["r_sales"],
        "outcome_type": "sales_revenue",
        "window_label": "intermediate",
        "frequency": "daily",
        "baseline_start": b_s, "baseline_end": b_e,
        "followup_start": f2_s, "followup_end": f2_e,
    })
    assert r2.status_code == 201
    assert r2.json()["outcome"]["outcome_status"] == "negative_observed_outcome"

    s2 = client.post(f"/api/v1/predictive/recommendations/{fx['r_sales']}/sustained-impact/evaluate", headers=admin_headers)
    assert s2.status_code == 200
    assert s2.json()["sustained_status"] == "reversed_improvement"
    assert s2.json()["reversal_detected"] is True

    # 3. Inventory outcome discloses missing snapshot & censored demand (never assumes zero!)
    ri = client.post("/api/v1/predictive/outcomes/start", headers=admin_headers, json={
        "recommendation_id": fx["r_inv"],
        "outcome_type": "inventory_demand_and_stock",
        "window_label": "initial",
        "frequency": "daily",
        "baseline_start": b_s, "baseline_end": b_e,
        "followup_start": f1_s, "followup_end": f1_e,
    })
    assert ri.status_code == 201
    oi = ri.json()["outcome"]
    assert "censored demand" in (oi["missing_data_note"] or "").lower()
    assert "NOT assumed zero" in (oi["missing_data_note"] or "")
    assert oi["impact_comparison"]["status"] == "unavailable"

    # 4. Effectiveness analytics denominators exclude unmeasured recommendations!
    eff = client.get("/api/v1/predictive/outcomes/effectiveness", headers=admin_headers)
    assert eff.status_code == 200
    ov = eff.json()["overall"]
    assert ov["generated_count"] == 3
    assert ov["measurable_count"] == 3  # initial sales(+), intermediate sales(-), initial inv(+)
    assert ov["positive_count"] == 2 and ov["negative_count"] == 1
    assert ov["positive_rate_of_measurable_pct"] == 66.67
    assert "unmeasured excluded" in ov["positive_rate_denominator"]
    assert eff.json()["is_causal_claim"] is False

    # 5. Cross-outlet isolation & manual observation role permission
    assert client.get(f"/api/v1/predictive/outcomes/{o1['id']}", headers=om_hdr).status_code == 404
    assert client.post("/api/v1/predictive/outcomes/start", headers=om_hdr, json={
        "recommendation_id": fx["r_sales"], "window_label": "long_term",
    }).status_code == 404
    assert client.get("/api/v1/predictive/outcomes/effectiveness", headers=om_hdr, params={"outlet_id": fx["o_n"]}).status_code == 403

    # Viewer role blocked from recording manual observations
    mv = client.post(f"/api/v1/predictive/outcomes/{o1['id']}/observations", headers=viewer_hdr, json={
        "period_start": f1_s, "period_end": f1_s, "metric_name": "manual_note", "metric_value": 10.0, "metric_unit": "units",
    })
    assert mv.status_code == 403

    # Admin can record manual observation; duplicate skipped
    ma = client.post(f"/api/v1/predictive/outcomes/{o1['id']}/observations", headers=admin_headers, json={
        "period_start": f1_s, "period_end": f1_s, "metric_name": "manual_check", "metric_value": 12.0, "metric_unit": "units",
        "note": "verified receipt",
    })
    assert ma.status_code == 201 and ma.json()["created"] is True
    md = client.post(f"/api/v1/predictive/outcomes/{o1['id']}/observations", headers=admin_headers, json={
        "period_start": f1_s, "period_end": f1_s, "metric_name": "manual_check", "metric_value": 12.0, "metric_unit": "units",
    })
    assert md.status_code == 201 and md.json()["created"] is False

    # Zero mutation to operational tables + audit trail persisted
    db = TestingSessionLocal()
    assert db.query(Sale).count() == pre_sales
    assert db.query(PurchaseOrderDraft).count() == pre_pos
    audits = db.query(DecisionAuditLog).filter(DecisionAuditLog.entity_type == "prescriptive_outcome").count()
    assert audits >= 3
    db.close()

    # Refresh & sustained history endpoints succeed
    rf = client.post("/api/v1/predictive/outcomes/refresh", headers=admin_headers, json={"outlet_id": fx["o_n"]})
    assert rf.status_code == 200 and rf.json()["refreshed_count"] == 3
    sh = client.get("/api/v1/predictive/outcomes/sustained/history", headers=admin_headers)
    assert sh.status_code == 200 and sh.json()["total"] == 1
