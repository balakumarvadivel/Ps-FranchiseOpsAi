"""
Phase 4.8.3 Intelligent Marketing Analytics (Inventory-Aware)
--------------------------------------------------------------
Deterministic marketing diagnostics using real DB records ONLY:
- Campaign ROI, spend efficiency (revenue/ad_cost), conversion rate (NULL if leads=0)
- Negative-ROI detection & ending-soon alerts
- Channel efficiency comparison & RFM-lite customer segmentation (reused)
- Inventory-aware cross-checks: flags promotions colliding with low/out-of-stock SKUs
  and identifies excess/overstock SKUs where targeted promotions may help.
Never fabricates purchases, conversions, spend, attribution, or LTV.
"""
from datetime import date, timedelta
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.intelligence import AgentFinding, AgentInvestigation
from app.models.inventory import Inventory, Product
from app.models.marketing_audit import MarketingCampaign
from app.services.ai.marketing_ai import budget_optimization_recommendation, segment_customers
from app.services.intelligence.context import record_finding


def analyze_marketing_intelligence(
    db: Session,
    *,
    outlet_id: Optional[int] = None,
    allowed_outlet_ids: Optional[list[int]] = None,
) -> dict[str, Any]:
    if allowed_outlet_ids is not None and outlet_id is not None and outlet_id not in allowed_outlet_ids:
        raise PermissionError("Not authorized to analyze marketing for this outlet.")

    q = db.query(MarketingCampaign)
    if outlet_id is not None:
        q = q.filter((MarketingCampaign.outlet_id == outlet_id) | MarketingCampaign.outlet_id.is_(None))
    elif allowed_outlet_ids is not None:
        q = q.filter(MarketingCampaign.outlet_id.in_(allowed_outlet_ids) | MarketingCampaign.outlet_id.is_(None))
    campaigns = q.all()

    today = date.today()
    inv_q = db.query(Inventory).join(Product, Product.id == Inventory.product_id)
    if outlet_id is not None:
        inv_q = inv_q.filter(Inventory.outlet_id == outlet_id)
    elif allowed_outlet_ids is not None:
        inv_q = inv_q.filter(Inventory.outlet_id.in_(allowed_outlet_ids))
    inv_rows = inv_q.all()

    oos_skus = [r.product.name for r in inv_rows if r.warehouse_status == "out_of_stock" or r.quantity <= 0]
    low_skus = [r.product.name for r in inv_rows if r.warehouse_status == "low_stock" and r.quantity > 0]
    overstock_skus = [
        {"product": r.product.name, "sku": r.product.sku, "outlet_id": r.outlet_id, "quantity": r.quantity}
        for r in inv_rows
        if r.warehouse_status == "overstock"
    ]
    total_inv = len(inv_rows)
    stock_constrained_count = len(oos_skus) + len(low_skus)
    stockout_ratio = round((stock_constrained_count / total_inv) * 100, 1) if total_inv else 0.0

    campaign_metrics: list[dict[str, Any]] = []
    negative_roi: list[dict[str, Any]] = []
    ending_soon: list[dict[str, Any]] = []
    stock_risks: list[dict[str, Any]] = []
    promotion_opportunities: list[dict[str, Any]] = []

    for c in campaigns:
        budget = float(c.budget or 0)
        ad_cost = float(c.ad_cost or 0)
        revenue = float(c.revenue_generated or 0)
        leads = int(c.leads or 0)
        conversions = int(c.conversions or 0)
        roi = c.roi_percent if ad_cost > 0 else None
        roas = round(revenue / ad_cost, 2) if ad_cost > 0 else None
        spend_util = round((ad_cost / budget) * 100, 1) if budget > 0 else None
        conv_rate = round((conversions / leads) * 100, 2) if leads > 0 else None

        entry = {
            "campaign_id": c.id,
            "name": c.name,
            "outlet_id": c.outlet_id,
            "channel": c.channel,
            "campaign_type": c.campaign_type,
            "status": c.status,
            "budget": budget,
            "ad_cost": ad_cost,
            "revenue_generated": revenue,
            "roi_percent": roi,
            "roas": roas,
            "spend_utilization_pct": spend_util,
            "leads": leads,
            "conversions": conversions,
            "conversion_rate_pct": conv_rate,
            "start_date": c.start_date.isoformat() if c.start_date else None,
            "end_date": c.end_date.isoformat() if c.end_date else None,
            "inventory_safe": True,
            "inventory_warning": None,
        }

        if c.status == "active" and roi is not None and roi < 0:
            negative_roi.append(entry)
        if c.status == "active" and c.end_date and c.end_date <= today + timedelta(days=3):
            ending_soon.append(entry)

        if c.status == "active" and (oos_skus or stockout_ratio >= 30.0):
            entry["inventory_safe"] = False
            entry["inventory_warning"] = (
                f"{len(oos_skus)} out-of-stock and {len(low_skus)} low-stock SKU(s) "
                f"({stockout_ratio}% constrained). Avoid scaling promotion spend until replenished."
            )
            stock_risks.append({
                "campaign_id": c.id,
                "campaign_name": c.name,
                "outlet_id": c.outlet_id,
                "oos_count": len(oos_skus),
                "low_stock_count": len(low_skus),
                "stockout_ratio_pct": stockout_ratio,
                "affected_skus_sample": (oos_skus + low_skus)[:5],
            })
        elif c.status == "active" and roi is not None and roi >= 25.0 and overstock_skus:
            promotion_opportunities.append({
                "campaign_id": c.id,
                "campaign_name": c.name,
                "channel": c.channel,
                "roi_percent": roi,
                "overstock_skus": overstock_skus[:5],
            })

        campaign_metrics.append(entry)

    # Channel comparison
    by_channel: dict[str, dict[str, Any]] = {}
    for cm in campaign_metrics:
        ch = cm["channel"] or "unknown"
        bucket = by_channel.setdefault(ch, {"channel": ch, "campaigns": 0, "ad_cost": 0.0, "revenue": 0.0, "rois": []})
        bucket["campaigns"] += 1
        bucket["ad_cost"] += cm["ad_cost"]
        bucket["revenue"] += cm["revenue_generated"]
        if cm["roi_percent"] is not None:
            bucket["rois"].append(cm["roi_percent"])
    channel_comparison = [
        {
            "channel": b["channel"],
            "campaigns": b["campaigns"],
            "total_ad_cost": round(b["ad_cost"], 2),
            "total_revenue": round(b["revenue"], 2),
            "avg_roi_percent": round(sum(b["rois"]) / len(b["rois"]), 2) if b["rois"] else None,
            "blended_roas": round(b["revenue"] / b["ad_cost"], 2) if b["ad_cost"] > 0 else None,
        }
        for b in by_channel.values()
    ]

    segments = segment_customers(db, outlet_id=outlet_id) if (outlet_id is not None or allowed_outlet_ids is None) else []
    budget_opt = budget_optimization_recommendation(db, allowed_outlet_ids=allowed_outlet_ids)

    data_completeness = 0.0
    if campaigns:
        complete_rows = sum(1 for cm in campaign_metrics if cm["ad_cost"] > 0)
        data_completeness = round((complete_rows / len(campaign_metrics)) * 100, 1)

    return {
        "outlet_id": outlet_id,
        "campaign_count": len(campaign_metrics),
        "active_campaign_count": sum(1 for cm in campaign_metrics if cm["status"] == "active"),
        "campaigns": campaign_metrics,
        "channel_comparison": channel_comparison,
        "negative_roi_campaigns": negative_roi,
        "ending_soon_campaigns": ending_soon,
        "inventory_context": {
            "total_skus_checked": total_inv,
            "out_of_stock_count": len(oos_skus),
            "low_stock_count": len(low_skus),
            "overstock_count": len(overstock_skus),
            "stockout_ratio_pct": stockout_ratio,
        },
        "inventory_constrained_campaigns": stock_risks,
        "promotion_opportunities": promotion_opportunities,
        "customer_segments": segments,
        "budget_optimization": budget_opt,
        "data_completeness": data_completeness,
        "analysis_method": "statistical_analysis",
    }


def collect_marketing_findings_for_investigation(
    db: Session,
    inv: AgentInvestigation,
    *,
    outlet_id: Optional[int] = None,
    task_id: Optional[int] = None,
    execution_id: Optional[int] = None,
    allowed_outlet_ids: Optional[list[int]] = None,
) -> tuple[list[AgentFinding], dict[str, Any]]:
    diag = analyze_marketing_intelligence(db, outlet_id=outlet_id, allowed_outlet_ids=allowed_outlet_ids)
    findings: list[AgentFinding] = []

    for neg in diag["negative_roi_campaigns"]:
        sev = "high" if (neg["roi_percent"] or 0) < -25 else "medium"
        f, _ = record_finding(
            db, inv,
            agent_key="marketing",
            domain="marketing",
            finding_type="negative_roi_campaign",
            severity=sev,
            summary=(
                f"Campaign '{neg['name']}' ({neg['channel']}) has negative ROI of {neg['roi_percent']}% "
                f"(spend ₹{neg['ad_cost']:,.0f}, attributed revenue ₹{neg['revenue_generated']:,.0f})."
            ),
            analysis_method="statistical_analysis",
            outlet_id=neg["outlet_id"] if inv.outlet_id is None else inv.outlet_id,
            task_id=task_id,
            execution_id=execution_id,
            metrics=neg,
            evidence_items=[
                {
                    "source_table": "marketing_campaigns",
                    "source_record_ids": [neg["campaign_id"]],
                    "metric_name": "campaign_roi_percent",
                    "metric_value": neg["roi_percent"],
                    "calculation_method": "((revenue_generated - ad_cost) / ad_cost) * 100",
                }
            ],
            hypotheses=[
                "Negative ROI may reflect weak channel targeting, incomplete attribution window, or stockouts during campaign run.",
            ],
            confidence=None,
            confidence_kind="none",
            data_completeness=diag["data_completeness"],
        )
        findings.append(f)

    # Emit positive promotion proposal when high-ROI campaigns are active (so conflict resolver can catch stock constraints!)
    for cm in diag["campaigns"]:
        if cm["status"] == "active" and (cm["roi_percent"] is not None and cm["roi_percent"] >= 20.0):
            f, _ = record_finding(
                db, inv,
                agent_key="marketing",
                domain="marketing",
                finding_type="promotion_expansion_candidate",
                severity="low",
                summary=(
                    f"Active campaign '{cm['name']}' ({cm['channel']}) shows {cm['roi_percent']}% ROI; "
                    f"candidate for promotion expansion subject to inventory availability check."
                ),
                analysis_method="statistical_analysis",
                outlet_id=cm["outlet_id"] if inv.outlet_id is None else inv.outlet_id,
                task_id=task_id,
                execution_id=execution_id,
                metrics={**cm, "proposed_action": "increase_promotion_spend"},
                evidence_items=[
                    {
                        "source_table": "marketing_campaigns",
                        "source_record_ids": [cm["campaign_id"]],
                        "metric_name": "campaign_roi_percent",
                        "metric_value": cm["roi_percent"],
                        "calculation_method": "((revenue_generated - ad_cost) / ad_cost) * 100",
                    }
                ],
                hypotheses=["Expanding spend may increase demand; verify stock coverage before execution."],
                confidence=None,
                confidence_kind="none",
                data_completeness=diag["data_completeness"],
            )
            findings.append(f)

    for risk in diag["inventory_constrained_campaigns"]:
        f, _ = record_finding(
            db, inv,
            agent_key="marketing",
            domain="marketing",
            finding_type="promotion_stock_constraint",
            severity="high",
            summary=(
                f"Promotion '{risk['campaign_name']}' is active while {risk['oos_count']} SKU(s) are out of stock "
                f"and {risk['low_stock_count']} are low stock ({risk['stockout_ratio_pct']}% constrained)."
            ),
            analysis_method="deterministic_rules",
            outlet_id=risk["outlet_id"] if inv.outlet_id is None else inv.outlet_id,
            task_id=task_id,
            execution_id=execution_id,
            metrics=risk,
            evidence_items=[
                {
                    "source_table": "inventory",
                    "source_record_ids": [],
                    "metric_name": "stockout_ratio_pct",
                    "metric_value": risk["stockout_ratio_pct"],
                    "calculation_method": "(out_of_stock + low_stock) / total_skus * 100",
                }
            ],
            hypotheses=["Delaying aggressive promotion until stock replenishes avoids unfulfilled demand and wasted ad spend."],
            confidence=None,
            confidence_kind="none",
            data_completeness=100.0 if diag["inventory_context"]["total_skus_checked"] > 0 else 0.0,
        )
        findings.append(f)

    if not findings:
        f, _ = record_finding(
            db, inv,
            agent_key="marketing",
            domain="marketing",
            finding_type="marketing_baseline",
            severity="info",
            summary=(
                f"Reviewed {diag['campaign_count']} campaign(s) ({diag['active_campaign_count']} active); "
                f"no negative-ROI or stock-constrained promotions detected."
            ),
            analysis_method="statistical_analysis",
            outlet_id=outlet_id,
            task_id=task_id,
            execution_id=execution_id,
            metrics={"campaign_count": diag["campaign_count"], "active_campaign_count": diag["active_campaign_count"]},
            evidence_items=[],
            hypotheses=[],
            confidence=None,
            confidence_kind="none",
            data_completeness=diag["data_completeness"],
        )
        findings.append(f)

    return findings, diag
