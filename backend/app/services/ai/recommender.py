"""
Business Recommendation Engine
-------------------------------
Transparent rule-based recommendation generator. Each rule inspects a slice
of outlet/inventory/staff/marketing/audit data and emits a structured
recommendation with priority, risk classification, supporting evidence, and
human-readable expected impact.

Honesty guarantee: `confidence` is left `None` unless derived from an actual
statistical calculation — no hardcoded confidence percentages are fabricated.
"""
from dataclasses import dataclass, field
from typing import Any, List, Optional


@dataclass
class Recommendation:
    title: str
    description: str
    priority: str          # critical | high | medium | low
    category: str          # inventory | marketing | staff | audit | finance
    impact: str            # short human-readable expected impact
    confidence: Optional[float] = None  # NULL unless statistically derived
    outlet_id: Optional[int] = None
    analysis_method: str = "deterministic_rules"
    risk_class: str = "approval_required"
    recommended_action_type: Optional[str] = None
    estimated_cost: Optional[float] = None
    evidence: dict[str, Any] = field(default_factory=dict)


def _priority_from_score(score: float) -> str:
    if score >= 80:
        return "critical"
    if score >= 60:
        return "high"
    if score >= 35:
        return "medium"
    return "low"


def recommend_for_outlet(outlet_name: str, outlet_id: int, health_score: float, growth_percent: float) -> List[Recommendation]:
    recs = []
    if health_score < 50:
        urgency = (50 - health_score) * 2
        recs.append(Recommendation(
            title=f"Prioritize recovery plan for {outlet_name}",
            description=f"Health score is {health_score}/100, below the critical threshold. "
                         f"Focus on the lowest sub-metrics (see health breakdown) first.",
            priority=_priority_from_score(60 + urgency),
            category="finance",
            impact="Addresses declining outlet health metrics",
            confidence=None,
            outlet_id=outlet_id,
            analysis_method="composite_scoring",
            risk_class="approval_required",
            recommended_action_type="outlet_recovery_plan",
            evidence={"health_score": health_score, "threshold": 50, "growth_percent": growth_percent},
        ))
    if growth_percent < -5:
        recs.append(Recommendation(
            title=f"Launch a win-back campaign for {outlet_name}",
            description=f"Revenue declined {abs(growth_percent)}% versus the previous period.",
            priority="high" if growth_percent < -10 else "medium",
            category="marketing",
            impact="Targets revenue decline with focused regional promotion",
            confidence=None,
            outlet_id=outlet_id,
            analysis_method="deterministic_rules",
            risk_class="approval_required",
            recommended_action_type="campaign_adjustment",
            evidence={"growth_percent": growth_percent, "threshold": -5},
        ))
    return recs


def recommend_for_inventory(outlet_name: str, outlet_id: int, product_name: str,
                              quantity: int, reorder_level: int, avg_daily_sales: float) -> Optional[Recommendation]:
    if quantity <= reorder_level:
        days_left = round(quantity / avg_daily_sales, 1) if avg_daily_sales > 0 else None
        urgency_score = 90 if quantity == 0 else 70 if quantity < reorder_level / 2 else 50
        return Recommendation(
            title=f"Reorder {product_name} at {outlet_name}",
            description=(
                f"Current stock ({quantity}) is at or below the reorder level ({reorder_level})."
                + (f" Estimated {days_left} days of stock remaining." if days_left else "")
            ),
            priority=_priority_from_score(urgency_score),
            category="inventory",
            impact="Prevents stockouts on an active-selling product",
            confidence=None,
            outlet_id=outlet_id,
            analysis_method="deterministic_rules",
            risk_class="approval_required",
            recommended_action_type="purchase_order",
            evidence={
                "quantity": quantity,
                "reorder_level": reorder_level,
                "avg_daily_sales": round(avg_daily_sales, 2),
                "estimated_days_left": days_left,
            },
        )
    return None


def recommend_stock_transfer(from_outlet: str, to_outlet: str, product_name: str,
                               surplus_qty: int, shortage_qty: int) -> Recommendation:
    transfer_qty = min(surplus_qty, shortage_qty)
    return Recommendation(
        title=f"Transfer {transfer_qty} units of {product_name}: {from_outlet} → {to_outlet}",
        description=f"{from_outlet} is overstocked while {to_outlet} is running low on the same SKU.",
        priority="medium",
        category="inventory",
        impact="Balances inventory across outlets without new purchasing",
        confidence=None,
        analysis_method="deterministic_rules",
        risk_class="approval_required",
        recommended_action_type="stock_transfer",
        evidence={"surplus_qty": surplus_qty, "shortage_qty": shortage_qty, "transfer_qty": transfer_qty},
    )


def recommend_audit(outlet_name: str, outlet_id: int, days_overdue: int) -> Recommendation:
    return Recommendation(
        title=f"Schedule overdue audit for {outlet_name}",
        description=f"This outlet's audit is {days_overdue} days overdue.",
        priority="critical" if days_overdue > 30 else "high",
        category="audit",
        impact="Addresses overdue compliance review exposure",
        confidence=None,
        outlet_id=outlet_id,
        analysis_method="deterministic_rules",
        risk_class="approval_required",
        recommended_action_type="audit_corrective_action",
        evidence={"days_overdue": days_overdue},
    )


def recommend_campaign(best_channel: str, region: str, expected_roi: float) -> Recommendation:
    return Recommendation(
        title=f"Launch a {best_channel} campaign in {region}",
        description=f"Historical {best_channel} campaigns in similar regions returned ~{expected_roi}% ROI.",
        priority="medium",
        category="marketing",
        impact=f"Historical reference ROI of ~{expected_roi}% (not guaranteed)",
        confidence=None,
        analysis_method="statistical_analysis",
        risk_class="approval_required",
        recommended_action_type="campaign_adjustment",
        evidence={"best_channel": best_channel, "region": region, "historical_roi_percent": expected_roi},
    )
