"""
Module 8.4 — Revenue & Profitability Optimization Engine
--------------------------------------------------------
Integrates:
- Real `sales`, `products`, `inventory`, `payroll`, `marketing_campaigns`
- Module 8.1 `BenchmarkRun` / `BenchmarkOutletScore` (respects comparability)
- Module 8.2 `BusinessOptimizationRun` & `InventoryRiskAssessment`
- Module 8.3 `StrategicPlanningRun` linkage
- Existing Module 5 `ScenarioSimulation` (`is_simulation_only=True`)
- Append-only `record_audit_event`

Zero fabricated metrics; zero production table mutations.
"""
import uuid
from datetime import date, datetime, time as dtime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.benchmarking import BenchmarkOutletScore, BenchmarkRun
from app.models.inventory import Inventory, Product
from app.models.marketing_audit import MarketingCampaign
from app.models.optimization import BusinessOptimizationRun
from app.models.predictive import InventoryRiskAssessment, ScenarioSimulation
from app.models.revenue_intelligence import (
    RevenueAnalysisRun,
    RevenueOpportunity,
    RevenueScenarioEvaluation,
)
from app.models.sales import Sale
from app.models.staff import Employee, Payroll
from app.models.strategic_planning import StrategicPlanningRun
from app.models.user import Outlet, User
from app.services.audit_trail import record_audit_event
from app.services.benchmarking.engine import BenchmarkingForbiddenError, resolve_authorized_outlets
from app.services.revenue_intelligence.calculations import (
    METHODOLOGY_VERSION,
    TWO_PLACES,
    ZERO,
    build_data_availability_matrix,
    classify_product_mix,
    compute_coefficient_of_variation,
    compute_profitability_block,
    d_money,
    d_pct,
)


class RevenueIntelError(ValueError):
    """Domain validation error (HTTP 400)."""


class RevenueIntelForbiddenError(PermissionError):
    """Authorization/isolation error (HTTP 403)."""


def _uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _ensure_outlets(
    db: Session,
    allowed: Optional[list[int]],
    requested: Optional[list[int]] = None,
    region: Optional[str] = None,
) -> list[Outlet]:
    try:
        return resolve_authorized_outlets(
            db, allowed, requested_outlet_ids=requested, region=region, include_inactive=False
        )
    except BenchmarkingForbiddenError as exc:
        raise RevenueIntelForbiddenError(str(exc))


def ensure_analysis_run_accessible(run: RevenueAnalysisRun, allowed: Optional[list[int]]) -> None:
    if allowed is None:
        return
    routlets = set(run.outlet_ids_json or [])
    if not routlets or not routlets.issubset(set(allowed)):
        raise RevenueIntelForbiddenError("You are not authorized to access this revenue analysis run.")


def run_revenue_analysis(
    db: Session,
    *,
    current_user: User,
    allowed_outlet_ids: Optional[list[int]],
    comparison_days: int = 30,
    requested_outlet_ids: Optional[list[int]] = None,
    region: Optional[str] = None,
    title: Optional[str] = None,
    idempotency_key: Optional[str] = None,
) -> tuple[RevenueAnalysisRun, bool]:
    norm_idem = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    if norm_idem:
        existing = db.query(RevenueAnalysisRun).filter(RevenueAnalysisRun.idempotency_key == norm_idem).first()
        if existing:
            ensure_analysis_run_accessible(existing, allowed_outlet_ids)
            return existing, False

    if current_user.role.name == "regional_manager" and region and region != current_user.region:
        raise RevenueIntelForbiddenError("Regional managers cannot analyze outlets outside their region.")

    outlets = _ensure_outlets(db, allowed_outlet_ids, requested=requested_outlet_ids, region=region)
    if not outlets:
        raise RevenueIntelError("No authorized active outlets found.")

    outlet_ids = [o.id for o in outlets]
    outlet_id_set = set(outlet_ids)
    outlet_map = {o.id: o for o in outlets}

    period_end = date.today()
    period_start = period_end - timedelta(days=comparison_days - 1)
    prev_start = period_start - timedelta(days=comparison_days)
    start_dt = datetime.combine(period_start, dtime.min, tzinfo=timezone.utc)
    end_dt = datetime.combine(period_end + timedelta(days=1), dtime.min, tzinfo=timezone.utc)
    prev_dt = datetime.combine(prev_start, dtime.min, tzinfo=timezone.utc)

    # Batch-load sales (current + prior) and products — avoids N+1 and double-counting
    cur_sales = (
        db.query(Sale)
        .filter(Sale.outlet_id.in_(outlet_ids), Sale.sale_date >= start_dt, Sale.sale_date < end_dt)
        .all()
    )
    prev_sales = (
        db.query(Sale)
        .filter(Sale.outlet_id.in_(outlet_ids), Sale.sale_date >= prev_dt, Sale.sale_date < start_dt)
        .all()
    )
    prod_ids = {s.product_id for s in cur_sales} | {s.product_id for s in prev_sales}
    products = {p.id: p for p in db.query(Product).filter(Product.id.in_(prod_ids)).all()} if prod_ids else {}

    # Inventory snapshot + M5 stockout risk
    inv_map: dict[tuple[int, int], int] = {}
    for inv in db.query(Inventory).filter(Inventory.outlet_id.in_(outlet_ids)).all():
        inv_map[(inv.outlet_id, inv.product_id)] = int(inv.quantity)
    m5_risk_map: dict[tuple[int, int], str] = {}
    for rr in db.query(InventoryRiskAssessment).filter(InventoryRiskAssessment.outlet_id.in_(outlet_ids)).all():
        m5_risk_map[(rr.outlet_id, rr.product_id)] = rr.stockout_risk_category

    # Latest authorized M8.1 / M8.2 / M8.3 runs (strictly within caller scope!)
    bm_run: Optional[BenchmarkRun] = None
    bm_scores: dict[int, BenchmarkOutletScore] = {}
    for br in db.query(BenchmarkRun).order_by(BenchmarkRun.created_at.desc(), BenchmarkRun.id.desc()).limit(10).all():
        bset = set(br.outlet_ids_json or [])
        if allowed_outlet_ids is not None and not bset.issubset(set(allowed_outlet_ids)):
            continue
        if bset & outlet_id_set:
            bm_run = br
            for sc in db.query(BenchmarkOutletScore).filter(BenchmarkOutletScore.run_id == br.id).all():
                if sc.outlet_id in outlet_id_set:
                    bm_scores[sc.outlet_id] = sc
            break

    opt_run: Optional[BusinessOptimizationRun] = None
    for opr in db.query(BusinessOptimizationRun).order_by(BusinessOptimizationRun.created_at.desc(), BusinessOptimizationRun.id.desc()).limit(10).all():
        oset = set(opr.outlet_ids_json or [])
        if allowed_outlet_ids is not None and not oset.issubset(set(allowed_outlet_ids)):
            continue
        if oset & outlet_id_set:
            opt_run = opr
            break

    sp_run: Optional[StrategicPlanningRun] = None
    for spr in db.query(StrategicPlanningRun).order_by(StrategicPlanningRun.created_at.desc(), StrategicPlanningRun.id.desc()).limit(10).all():
        sset = set(spr.outlet_ids_json or [])
        if allowed_outlet_ids is not None and not sset.issubset(set(allowed_outlet_ids)):
            continue
        if sset & outlet_id_set:
            sp_run = spr
            break

    # Aggregate decimal-safe totals
    net_total = ZERO
    disc_total = ZERO
    gross_total = ZERO
    catalog_cogs_total = ZERO
    units_total = 0
    any_cost_missing = False

    outlet_cur: dict[int, dict[str, Any]] = {
        oid: {"net": ZERO, "gross": ZERO, "disc": ZERO, "cogs": ZERO, "units": 0, "txns": 0, "cost_missing": False, "daily": {}}
        for oid in outlet_ids
    }
    outlet_prev: dict[int, Decimal] = {oid: ZERO for oid in outlet_ids}
    prod_cur: dict[int, dict[str, Any]] = {}
    prod_prev: dict[int, Decimal] = {}
    daily_totals: dict[str, Decimal] = {}

    for s in cur_sales:
        net = d_money(s.total_amount)
        disc = d_money(s.discount)
        gross = net + disc
        qty = int(s.quantity or 0)
        prod = products.get(s.product_id)
        cost_ok = prod is not None and prod.cost_price is not None and Decimal(str(prod.cost_price)) > 0
        cogs = (d_money(prod.cost_price) * qty).quantize(TWO_PLACES, rounding=ROUND_HALF_UP) if cost_ok else ZERO

        net_total += net
        disc_total += disc
        gross_total += gross
        units_total += qty
        if cost_ok:
            catalog_cogs_total += cogs
        else:
            any_cost_missing = True

        day_key = (s.sale_date.date().isoformat() if s.sale_date else period_end.isoformat())
        daily_totals[day_key] = daily_totals.get(day_key, ZERO) + net

        ob = outlet_cur[s.outlet_id]
        ob["net"] += net
        ob["gross"] += gross
        ob["disc"] += disc
        ob["units"] += qty
        ob["txns"] += 1
        if cost_ok:
            ob["cogs"] += cogs
        else:
            ob["cost_missing"] = True
        ob["daily"][day_key] = ob["daily"].get(day_key, ZERO) + net

        pb = prod_cur.setdefault(s.product_id, {
            "product_id": s.product_id,
            "sku": prod.sku if prod else str(s.product_id),
            "name": prod.name if prod else f"Product {s.product_id}",
            "category": prod.category if prod else "unknown",
            "net_sales": ZERO,
            "gross_sales": ZERO,
            "discounts": ZERO,
            "units_sold": 0,
            "catalog_cogs": ZERO,
            "cost_missing": False,
        })
        pb["net_sales"] += net
        pb["gross_sales"] += gross
        pb["discounts"] += disc
        pb["units_sold"] += qty
        if cost_ok:
            pb["catalog_cogs"] += cogs
        else:
            pb["cost_missing"] = True

    for s in prev_sales:
        amt = d_money(s.total_amount)
        outlet_prev[s.outlet_id] = outlet_prev.get(s.outlet_id, ZERO) + amt
        prod_prev[s.product_id] = prod_prev.get(s.product_id, ZERO) + amt

    # Partial expense components (NEVER treated as total OpEx!)
    emp_ids = [e.id for e in db.query(Employee).filter(Employee.outlet_id.in_(outlet_ids)).all()]
    payroll_sum = None
    if emp_ids:
        pr_val = (
            db.query(func.coalesce(func.sum(Payroll.net_pay), 0))
            .filter(Payroll.employee_id.in_(emp_ids), Payroll.month >= period_start.replace(day=1), Payroll.month <= period_end)
            .scalar()
        )
        if pr_val is not None and Decimal(str(pr_val)) > 0:
            payroll_sum = d_money(pr_val)

    mkt_val = (
        db.query(func.coalesce(func.sum(MarketingCampaign.ad_cost), 0))
        .filter(
            MarketingCampaign.outlet_id.in_(outlet_ids),
            MarketingCampaign.start_date <= period_end,
            (MarketingCampaign.end_date.is_(None)) | (MarketingCampaign.end_date >= period_start),
        )
        .scalar()
    )
    mkt_sum = d_money(mkt_val) if mkt_val is not None and Decimal(str(mkt_val)) > 0 else None

    # Build outlet metrics
    outlet_metrics: list[dict[str, Any]] = []
    for oid in outlet_ids:
        o = outlet_map[oid]
        ob = outlet_cur[oid]
        prev_rev = outlet_prev[oid]
        change_pct = d_pct(ob["net"] - prev_rev, prev_rev) if prev_rev > 0 else None
        atv = float((ob["net"] / ob["txns"]).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)) if ob["txns"] > 0 else None
        vol = compute_coefficient_of_variation([float(v) for v in ob["daily"].values()])
        bms = bm_scores.get(oid)
        gp_val = None
        gm_pct = None
        if ob["net"] > 0 and not ob["cost_missing"]:
            gp_d = (ob["net"] - ob["cogs"]).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            gp_val = float(gp_d)
            gm_pct = d_pct(gp_d, ob["net"])
        outlet_metrics.append({
            "outlet_id": oid,
            "outlet_name": o.name,
            "outlet_code": o.code,
            "region": o.region,
            "gross_sales": float(ob["gross"]),
            "net_sales": float(ob["net"]),
            "discounts": float(ob["disc"]),
            "transactions": ob["txns"],
            "units_sold": ob["units"],
            "average_transaction_value": atv,
            "previous_net_sales": float(prev_rev),
            "revenue_change_pct": change_pct,
            "revenue_volatility_cv_pct": vol,
            "gross_profit_catalog_basis": gp_val,
            "gross_margin_pct_catalog_basis": gm_pct,
            "margin_basis": "catalog_cost_basis" if gp_val is not None else "unavailable",
            "benchmark_tier": bms.tier if bms else None,
            "benchmark_is_comparable": bool(bms.is_comparable) if bms else None,
        })
    outlet_metrics.sort(key=lambda x: (-x["net_sales"], x["outlet_id"]))

    # Build product mix + ABC / Pareto
    raw_products: list[dict[str, Any]] = []
    for pid, pb in prod_cur.items():
        prev_p = prod_prev.get(pid, ZERO)
        chg = d_pct(pb["net_sales"] - prev_p, prev_p) if prev_p > 0 else None
        gp_p = None
        gm_p = None
        if pb["net_sales"] > 0 and not pb["cost_missing"]:
            gp_d = (pb["net_sales"] - pb["catalog_cogs"]).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
            gp_p = float(gp_d)
            gm_p = d_pct(gp_d, pb["net_sales"])
        raw_products.append({
            "product_id": pid,
            "sku": pb["sku"],
            "name": pb["name"],
            "category": pb["category"],
            "net_sales": float(pb["net_sales"]),
            "gross_sales": float(pb["gross_sales"]),
            "discounts": float(pb["discounts"]),
            "units_sold": pb["units_sold"],
            "previous_net_sales": float(prev_p),
            "revenue_change_pct": chg,
            "gross_profit_catalog_basis": gp_p,
            "gross_margin_pct_catalog_basis": gm_p,
            "margin_basis": "catalog_cost_basis" if gp_p is not None else "unavailable",
        })
    product_mix, mix_summary = classify_product_mix(raw_products)

    prev_total = sum(outlet_prev.values(), ZERO)
    profitability = compute_profitability_block(
        net_sales=net_total,
        catalog_cogs=catalog_cogs_total,
        has_complete_catalog_costs=len(cur_sales) > 0,
        any_cost_missing=any_cost_missing,
        payroll_component=payroll_sum,
        marketing_spend_component=mkt_sum,
    )

    if len(outlets) == 1:
        scope_type = "single_outlet"
    elif requested_outlet_ids:
        scope_type = "custom"
    elif region or current_user.role.name == "regional_manager":
        scope_type = "region"
    else:
        scope_type = "network"

    eff_region = region or (current_user.region if current_user.role.name == "regional_manager" else None)
    trends = {
        "daily": [{"date": d, "net_sales": float(v)} for d, v in sorted(daily_totals.items())],
        "previous_period_net_sales": float(prev_total),
        "revenue_change_pct": d_pct(net_total - prev_total, prev_total) if prev_total > 0 else None,
        "seasonality_status": "insufficient_history" if comparison_days < 90 else "descriptive_only",
    }

    run = RevenueAnalysisRun(
        run_uid=_uid("rev"),
        idempotency_key=norm_idem,
        title=title or f"Revenue & Profitability Analysis ({period_start.isoformat()}..{period_end.isoformat()})",
        scope_type=scope_type,
        region=eff_region,
        outlet_ids_json=outlet_ids,
        period_start=period_start,
        period_end=period_end,
        comparison_days=comparison_days,
        methodology_version=METHODOLOGY_VERSION,
        status="COMPLETED",
        data_availability_json=build_data_availability_matrix(),
        summary_json={
            "gross_sales": float(gross_total),
            "net_sales": float(net_total),
            "discounts": float(disc_total),
            "transactions": len(cur_sales),
            "units_sold": units_total,
            "average_transaction_value": float((net_total / len(cur_sales)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)) if cur_sales else None,
            "revenue_change_pct": trends["revenue_change_pct"],
            "outlet_count": len(outlets),
            "product_mix_summary": mix_summary,
        },
        outlet_metrics_json=outlet_metrics,
        product_mix_json=product_mix,
        trends_json=trends,
        profitability_json=profitability,
        limitations_json=[
            "Revenue is NEVER treated as profit; operating_profit and net_profit are explicitly unavailable without GL operating expenses and taxes.",
            "Gross profit/margin uses current static products.cost_price (catalog_cost_basis), NOT historical COGS at time of sale.",
            "Payroll and marketing ad_cost are partial expense components only, NOT total operating expenses.",
            "Refunds, returns, cancelled transactions, and taxes are absent from the sales schema.",
            "All opportunities and scenario evaluations are strictly advisory and simulation-only.",
        ],
        benchmark_run_id=bm_run.id if bm_run else None,
        optimization_run_id=opt_run.id if opt_run else None,
        strategic_planning_run_id=sp_run.id if sp_run else None,
        created_by_user_id=current_user.id,
    )
    db.add(run)
    db.flush()

    # Detect explainable revenue opportunities
    expires = datetime.now(timezone.utc) + timedelta(days=14)
    opp_specs: list[dict[str, Any]] = []

    for om in outlet_metrics:
        if om["revenue_change_pct"] is not None and om["revenue_change_pct"] <= -10.0:
            opp_specs.append({
                "outlet_id": om["outlet_id"],
                "product_id": None,
                "category": "revenue_recovery",
                "priority": "high" if om["revenue_change_pct"] <= -25.0 else "medium",
                "priority_score": min(92.0, 55.0 + abs(om["revenue_change_pct"])),
                "title": f"Investigate {om['revenue_change_pct']}% revenue decline at {om['outlet_name']}",
                "evidence": {"current_net_sales": om["net_sales"], "previous_net_sales": om["previous_net_sales"]},
                "supporting": {"revenue_change_pct": om["revenue_change_pct"], "benchmark_tier": om["benchmark_tier"]},
                "expected": {"kind": "qualitative", "note": "Recovery target only; no guaranteed revenue uplift claimed."},
                "assumptions": ["Both windows share comparable operating days."],
                "uncertainty": "Refunds/returns and external demand shocks are absent from the schema.",
                "confidence": "MEDIUM" if om["transactions"] >= 10 else "LOW",
            })

    if mix_summary["concentration_level"] == "HIGH" and product_mix:
        top = product_mix[0]
        opp_specs.append({
            "outlet_id": outlet_ids[0] if len(outlet_ids) == 1 else None,
            "product_id": top["product_id"],
            "category": "concentration_risk",
            "priority": "medium",
            "priority_score": 62.0,
            "title": f"High revenue concentration: {top['name']} drives {top['revenue_share_pct']}% of sales",
            "evidence": {"hhi": mix_summary["hhi_concentration_index"], "top_product_share_pct": top["revenue_share_pct"]},
            "supporting": {"abc_class": top["abc_class"], "product_count": mix_summary["product_count"]},
            "expected": {"kind": "qualitative", "note": "Diversifying product mix reduces single-SKU disruption risk."},
            "assumptions": ["Assumes current period product mix reflects ongoing demand."],
            "uncertainty": "No causal elasticity data exists for cross-sell bundling.",
            "confidence": "MEDIUM",
        })

    for pm in product_mix:
        if pm["performance_group"] == "declining":
            opp_specs.append({
                "outlet_id": outlet_ids[0] if len(outlet_ids) == 1 else None,
                "product_id": pm["product_id"],
                "category": "declining_product",
                "priority": "medium",
                "priority_score": 58.0,
                "title": f"Review declining product {pm['name']} ({pm['revenue_change_pct']}%)",
                "evidence": {"current_net_sales": pm["net_sales"], "previous_net_sales": pm["previous_net_sales"]},
                "supporting": {"abc_class": pm["abc_class"], "units_sold": pm["units_sold"]},
                "expected": {"kind": "qualitative", "note": "Targeted assortment/stock review via Module 8.3 strategy."},
                "assumptions": ["Stockouts were not recorded separately; low sales may reflect unavailability."],
                "uncertainty": "True unmet demand cannot be observed from sales alone.",
                "confidence": "LOW",
            })

    # Inventory availability constraint on top-selling products
    for oid in outlet_ids:
        for pm in product_mix[:5]:
            qty_on_hand = inv_map.get((oid, pm["product_id"]))
            rk = m5_risk_map.get((oid, pm["product_id"]))
            if (qty_on_hand is not None and qty_on_hand <= 5) or rk in ("critical", "high"):
                opp_specs.append({
                    "outlet_id": oid,
                    "product_id": pm["product_id"],
                    "category": "inventory_availability",
                    "priority": "high",
                    "priority_score": 78.0,
                    "title": f"Protect top-selling SKU {pm['name']} from stockout at {outlet_map[oid].name}",
                    "evidence": {"on_hand_qty": qty_on_hand, "m5_stockout_risk": rk},
                    "supporting": {"product_share_pct": pm["revenue_share_pct"]},
                    "expected": {"kind": "qualitative", "note": "Prevents lost revenue on high-share SKU; requires approved PO draft."},
                    "assumptions": ["Supplier lead times unavailable in schema."],
                    "uncertainty": "Unit procurement invoices absent; benefits not guaranteed.",
                    "confidence": "MEDIUM",
                })

    for spec in opp_specs[:25]:
        dkey = f"m84:{run.run_uid}:{spec['category']}:{spec['outlet_id']}:{spec['product_id']}"
        db.add(RevenueOpportunity(
            opportunity_uid=_uid("ropp"),
            dedup_key=dkey,
            analysis_run_id=run.id,
            outlet_id=spec["outlet_id"],
            product_id=spec["product_id"],
            category=spec["category"],
            priority=spec["priority"],
            priority_score=spec["priority_score"],
            title=spec["title"][:240],
            evidence_json=spec["evidence"],
            supporting_metrics_json=spec["supporting"],
            expected_impact_json=spec["expected"],
            assumptions_json=spec["assumptions"],
            uncertainty_note=spec["uncertainty"],
            confidence_level=spec["confidence"],
            resource_requirements_json={"approval_required": True},
            execution_complexity="MEDIUM",
            risk_level="LOW" if spec["priority"] != "high" else "MEDIUM",
            horizon_days=30,
            expires_at=expires,
            approval_required=True,
            status="OPEN",
        ))

    record_audit_event(
        db,
        entity_type="revenue_analysis_run",
        entity_id=run.id,
        event_name="revenue_intelligence.run_completed",
        actor_type="user",
        actor_label=current_user.email,
        actor_user_id=current_user.id,
        outlet_id=outlet_ids[0] if len(outlet_ids) == 1 else None,
        reason=f"Completed revenue analysis across {len(outlets)} outlet(s), {len(cur_sales)} txns, net_sales={float(net_total)}.",
        metadata={"run_uid": run.run_uid, "opportunities": len(opp_specs[:25])},
    )
    db.commit()
    db.refresh(run)
    return run, True


def run_revenue_scenario(
    db: Session,
    *,
    current_user: User,
    allowed_outlet_ids: Optional[list[int]],
    outlet_id: int,
    product_id: Optional[int],
    scenario_type: str,
    scenario_name: str,
    inputs: dict[str, Any],
    idempotency_key: Optional[str] = None,
) -> tuple[RevenueScenarioEvaluation, bool]:
    """
    Strictly simulation-only revenue/margin scenario evaluation.
    NEVER mutates sales, products, inventory, employees, payroll, or campaigns.
    """
    norm_idem = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    if norm_idem:
        existing = db.query(RevenueScenarioEvaluation).filter(RevenueScenarioEvaluation.idempotency_key == norm_idem).first()
        if existing:
            if allowed_outlet_ids is not None and existing.outlet_id not in set(allowed_outlet_ids):
                raise RevenueIntelForbiddenError("Not authorized for this scenario.")
            return existing, False

    outlets = _ensure_outlets(db, allowed_outlet_ids, requested=[outlet_id])
    if not outlets:
        raise RevenueIntelError("Outlet not found or inactive.")

    start_dt = datetime.combine(date.today() - timedelta(days=29), dtime.min, tzinfo=timezone.utc)
    q = db.query(Sale).filter(Sale.outlet_id == outlet_id, Sale.sale_date >= start_dt)
    if product_id is not None:
        q = q.filter(Sale.product_id == product_id)
    sales = q.all()

    base_rev = sum((d_money(s.total_amount) for s in sales), ZERO)
    base_units = sum(int(s.quantity or 0) for s in sales)
    prod_ids = {s.product_id for s in sales}
    prods = {p.id: p for p in db.query(Product).filter(Product.id.in_(prod_ids)).all()} if prod_ids else {}
    cost_complete = len(sales) > 0 and all(
        prods.get(s.product_id) is not None and prods[s.product_id].cost_price is not None and Decimal(str(prods[s.product_id].cost_price)) > 0
        for s in sales
    )
    base_cogs = sum((d_money(prods[s.product_id].cost_price) * int(s.quantity or 0) for s in sales), ZERO) if cost_complete else ZERO
    margin_basis = "catalog_cost_basis" if cost_complete else "unavailable"

    price_delta_pct = Decimal(str(inputs.get("price_change_pct", 0)))
    vol_delta_pct = Decimal(str(inputs.get("volume_change_pct", 0)))
    if abs(price_delta_pct) > Decimal("50") or abs(vol_delta_pct) > Decimal("100"):
        raise RevenueIntelError("Simulation inputs out of safe bounds (price +-50%, volume +-100%).")

    price_mult = Decimal("1") + (price_delta_pct / Decimal("100"))
    vol_mult = Decimal("1") + (vol_delta_pct / Decimal("100"))

    if scenario_type == "price_change":
        sim_rev = (base_rev * price_mult * vol_mult).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        sim_cogs = (base_cogs * vol_mult).quantize(TWO_PLACES, rounding=ROUND_HALF_UP) if cost_complete else ZERO
        assumptions = {"price_change_pct": float(price_delta_pct), "volume_change_pct": float(vol_delta_pct), "elasticity_claimed": False}
    elif scenario_type == "volume_change":
        sim_rev = (base_rev * vol_mult).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        sim_cogs = (base_cogs * vol_mult).quantize(TWO_PLACES, rounding=ROUND_HALF_UP) if cost_complete else ZERO
        assumptions = {"volume_change_pct": float(vol_delta_pct), "unit_price_constant": True}
    elif scenario_type == "product_mix":
        uplift = Decimal(str(inputs.get("mix_revenue_shift_pct", 5)))
        if abs(uplift) > Decimal("50"):
            raise RevenueIntelError("mix_revenue_shift_pct must be within [-50, 50].")
        sim_rev = (base_rev * (Decimal("1") + uplift / Decimal("100"))).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        sim_cogs = base_cogs
        assumptions = {"mix_revenue_shift_pct": float(uplift), "cost_assumed_constant": True}
    elif scenario_type == "recovery_target":
        target = Decimal(str(inputs.get("recovery_target_pct", 10)))
        if not (Decimal("0") <= target <= Decimal("100")):
            raise RevenueIntelError("recovery_target_pct must be within [0, 100].")
        sim_rev = (base_rev * (Decimal("1") + target / Decimal("100"))).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        sim_cogs = (base_cogs * (Decimal("1") + target / Decimal("100"))).quantize(TWO_PLACES, rounding=ROUND_HALF_UP) if cost_complete else ZERO
        assumptions = {"recovery_target_pct": float(target), "guaranteed": False}
    else:
        adj_pct = Decimal(str(inputs.get("adjustment_pct", 5)))
        if abs(adj_pct) > Decimal("100"):
            raise RevenueIntelError("adjustment_pct must be within [-100, 100].")
        mult = Decimal("1") + (adj_pct / Decimal("100"))
        sim_rev = (base_rev * mult).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        sim_cogs = (base_cogs * mult).quantize(TWO_PLACES, rounding=ROUND_HALF_UP) if cost_complete else ZERO
        assumptions = {"adjustment_pct": float(adj_pct), "scenario_type": scenario_type}

    base_gp = float((base_rev - base_cogs).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)) if cost_complete else None
    sim_gp = float((sim_rev - sim_cogs).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)) if cost_complete else None
    base_gm = d_pct(base_rev - base_cogs, base_rev) if (cost_complete and base_rev > 0) else None
    sim_gm = d_pct(sim_rev - sim_cogs, sim_rev) if (cost_complete and sim_rev > 0) else None

    # Sensitivity grid (explicitly illustrative, no elasticity claimed!)
    sensitivity = [
        {
            "volume_shock_pct": shock,
            "projected_net_sales": float((sim_rev * (Decimal("1") + Decimal(str(shock)) / Decimal("100"))).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)),
        }
        for shock in (-10, 0, 10)
    ]

    # Mirror summary into existing M5 ScenarioSimulation table for cross-module visibility
    linked = ScenarioSimulation(
        simulation_uid=_uid("sim"),
        scenario_type=scenario_type[:40],
        scenario_name=scenario_name[:60],
        outlet_id=outlet_id,
        product_id=product_id,
        baseline_ref_type="revenue_baseline",
        baseline_ref_id=outlet_id,
        assumptions_json=assumptions,
        changed_inputs_json=inputs,
        baseline_metrics_json={"net_sales": float(base_rev), "units_sold": base_units, "gross_profit_catalog_basis": base_gp},
        scenario_metrics_json={"net_sales": float(sim_rev), "gross_profit_catalog_basis": sim_gp, "revenue_delta": float(sim_rev - base_rev)},
        points_comparison_json=sensitivity,
        uncertainty_note="Simulation only. No elasticity or causal impact claimed. Margin uses static catalog cost_price when complete.",
        is_simulation_only=True,
        created_by=current_user.id,
    )
    db.add(linked)
    db.flush()

    ev = RevenueScenarioEvaluation(
        scenario_uid=_uid("rsc"),
        idempotency_key=norm_idem,
        outlet_id=outlet_id,
        product_id=product_id,
        scenario_type=scenario_type,
        scenario_name=scenario_name[:120],
        scenario_version="v1.0",
        baseline_metrics_json={
            "net_sales": float(base_rev),
            "units_sold": base_units,
            "gross_profit_catalog_basis": base_gp,
            "gross_margin_pct_catalog_basis": base_gm,
        },
        assumptions_json=assumptions,
        simulated_metrics_json={
            "net_sales": float(sim_rev),
            "revenue_delta": float(sim_rev - base_rev),
            "gross_profit_catalog_basis": sim_gp,
            "gross_margin_pct_catalog_basis": sim_gm,
        },
        sensitivity_json=sensitivity,
        margin_basis=margin_basis,
        uncertainty_note="Simulation only — zero production records modified. Margin uses catalog_cost_basis only; operating/net profit unavailable.",
        is_simulation_only=True,
        linked_scenario_simulation_id=linked.id,
        created_by_user_id=current_user.id,
    )
    db.add(ev)
    db.flush()

    record_audit_event(
        db,
        entity_type="revenue_scenario_evaluation",
        entity_id=ev.id,
        event_name="revenue_intelligence.scenario_simulated",
        actor_type="user",
        actor_label=current_user.email,
        actor_user_id=current_user.id,
        outlet_id=outlet_id,
        reason=f"Simulated '{scenario_type}' scenario '{scenario_name}' (simulation_only=True).",
        metadata={"scenario_uid": ev.scenario_uid, "margin_basis": margin_basis},
    )
    db.commit()
    db.refresh(ev)
    return ev, True
