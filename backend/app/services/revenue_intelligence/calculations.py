"""
Module 8.4 — Decimal-Safe Revenue & Profitability Calculations
--------------------------------------------------------------
Pure, deterministic, zero-fabrication financial calculation helpers:
- Uses `Decimal` with `ROUND_HALF_UP` for all monetary math.
- NEVER treats revenue as profit.
- NEVER treats payroll alone as total operating expenses.
- NEVER substitutes 0 for missing cost/expense/tax/refund data.
- Distinguishes `catalog_cost_basis` (from static `products.cost_price`) from
  true historical COGS (unavailable in current schema).
"""
import math
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

METHODOLOGY_VERSION = "v1.0"
ZERO = Decimal("0.00")
TWO_PLACES = Decimal("0.01")


def d_money(val: Any) -> Decimal:
    if val is None:
        return ZERO
    return Decimal(str(val)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def d_pct(num: Decimal, den: Decimal) -> Optional[float]:
    if den is None or den == 0:
        return None
    return float(((num / den) * Decimal("100")).quantize(TWO_PLACES, rounding=ROUND_HALF_UP))


def build_data_availability_matrix() -> dict[str, dict[str, Any]]:
    """Honest, schema-grounded financial data availability matrix."""
    return {
        "gross_sales": {
            "status": "available",
            "source": "sales.total_amount + sales.discount",
            "note": "Reconstructed as recorded net total_amount plus recorded discount.",
        },
        "net_sales": {
            "status": "available",
            "source": "sales.total_amount",
            "note": "Recorded transaction net amount; refunds/returns/taxes unavailable.",
        },
        "discounts": {
            "status": "available",
            "source": "sales.discount",
            "note": "Line-level recorded discount.",
        },
        "gross_profit_catalog_basis": {
            "status": "estimated_catalog_cost_basis",
            "source": "sales.total_amount - (sales.quantity * products.cost_price)",
            "note": "Uses current static catalog products.cost_price when > 0; NOT historical COGS at time of sale.",
        },
        "historical_cogs": {
            "status": "unavailable",
            "source": None,
            "note": "No historical unit-cost snapshot exists on sales rows.",
        },
        "contribution_margin": {
            "status": "unavailable",
            "source": None,
            "note": "Variable vs fixed cost classification is absent from schema.",
        },
        "payroll_component": {
            "status": "partial_expense_component",
            "source": "payroll.net_pay",
            "note": "Represents labor payroll component ONLY; NOT total operating expenses.",
        },
        "marketing_spend_component": {
            "status": "partial_expense_component",
            "source": "marketing_campaigns.ad_cost",
            "note": "Outlet-specific campaign spend only (network-wide NULL outlet_id excluded from outlet P&L).",
        },
        "operating_expenses": {
            "status": "unavailable",
            "source": None,
            "note": "No GL expense table (rent, utilities, overhead, maintenance) exists.",
        },
        "operating_profit": {
            "status": "unavailable",
            "source": None,
            "note": "Unavailable because full operating_expenses and historical COGS are missing.",
        },
        "net_profit": {
            "status": "unavailable",
            "source": None,
            "note": "Unavailable because operating_expenses, taxes, other income/expenses, and historical COGS are missing.",
        },
        "refunds_and_returns": {
            "status": "unavailable",
            "source": None,
            "note": "No return/refund records or status column on sales.",
        },
        "cancelled_transactions": {
            "status": "unavailable",
            "source": None,
            "note": "No transaction status column exists on sales.",
        },
        "taxes": {
            "status": "unavailable",
            "source": None,
            "note": "No GST/VAT/tax columns exist on sales.",
        },
        "price_history": {
            "status": "partial",
            "source": "sales.unit_price",
            "note": "Transaction-level unit prices exist, but no catalog price-change ledger.",
        },
    }


def classify_product_mix(products: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    Pareto / ABC classification by actual net sales (NOT called profitable unless
    valid catalog cost exists — revenue rank != profit rank!).
    Also computes Herfindahl-Hirschman Index (HHI) revenue concentration.
    """
    total_rev = sum((Decimal(str(p["net_sales"])) for p in products), ZERO)
    ordered = sorted(products, key=lambda x: (-Decimal(str(x["net_sales"])), x["product_id"]))

    cum = ZERO
    hhi = 0.0
    classified: list[dict[str, Any]] = []
    for p in ordered:
        rev = Decimal(str(p["net_sales"]))
        share = float(((rev / total_rev) * Decimal("100")).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)) if total_rev > 0 else 0.0
        cum += rev
        cum_pct = float(((cum / total_rev) * Decimal("100")).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)) if total_rev > 0 else 0.0
        hhi += share * share

        if total_rev <= 0:
            abc = "UNCLASSIFIED"
        elif cum_pct <= 80.0 or (len(classified) == 0 and share > 0):
            abc = "A"
        elif cum_pct <= 95.0:
            abc = "B"
        else:
            abc = "C"

        trend = p.get("revenue_change_pct")
        if trend is not None and trend <= -15.0:
            perf_group = "declining"
        elif abc == "A":
            perf_group = "high_revenue_contributor"
        elif p.get("units_sold", 0) >= 20 and abc != "C":
            perf_group = "high_volume"
        elif abc == "C":
            perf_group = "low_volume"
        else:
            perf_group = "consistent"

        classified.append({
            **p,
            "revenue_share_pct": share,
            "cumulative_share_pct": cum_pct,
            "abc_class": abc,
            "performance_group": perf_group,
        })

    conc_level = "HIGH" if hhi >= 2500.0 else ("MODERATE" if hhi >= 1500.0 else "LOW")
    return classified, {
        "total_net_sales": float(total_rev),
        "product_count": len(classified),
        "hhi_concentration_index": round(hhi, 2),
        "concentration_level": conc_level,
        "class_counts": {k: sum(1 for x in classified if x["abc_class"] == k) for k in ("A", "B", "C", "UNCLASSIFIED")},
    }


def compute_coefficient_of_variation(values: list[float]) -> Optional[float]:
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    if mean == 0:
        return None
    var = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    return round((math.sqrt(var) / abs(mean)) * 100.0, 2)


def compute_profitability_block(
    *,
    net_sales: Decimal,
    catalog_cogs: Decimal,
    has_complete_catalog_costs: bool,
    any_cost_missing: bool,
    payroll_component: Optional[Decimal],
    marketing_spend_component: Optional[Decimal],
) -> dict[str, Any]:
    """
    Strictly honest profitability computation:
    - Computes `estimated_gross_profit_catalog_basis` ONLY when valid catalog
      cost_price > 0 exists for ALL sold units in scope.
    - NEVER computes `operating_profit`, `net_profit`, or `contribution_margin`.
    """
    if net_sales <= 0:
        gp_block: dict[str, Any] = {
            "status": "unavailable",
            "reason": "no_sales_in_period",
            "value": None,
            "margin_pct": None,
            "basis": "unavailable",
        }
    elif has_complete_catalog_costs and not any_cost_missing:
        gp = (net_sales - catalog_cogs).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)
        gp_block = {
            "status": "estimated_catalog_cost_basis",
            "value": float(gp),
            "catalog_cogs": float(catalog_cogs),
            "margin_pct": d_pct(gp, net_sales),
            "basis": "catalog_cost_basis",
            "note": "Derived from current static products.cost_price, NOT historical COGS at time of sale.",
        }
    else:
        gp_block = {
            "status": "unavailable",
            "reason": "missing_or_zero_product_cost_price",
            "value": None,
            "margin_pct": None,
            "basis": "unavailable",
        }

    return {
        "revenue_net_sales": float(net_sales),
        "gross_profit": gp_block,
        "contribution_margin": {
            "status": "unavailable",
            "value": None,
            "reason": "variable_vs_fixed_cost_classification_absent",
        },
        "known_expense_components_partial": {
            "payroll_net_pay": float(payroll_component) if payroll_component is not None else None,
            "outlet_marketing_ad_cost": float(marketing_spend_component) if marketing_spend_component is not None else None,
            "note": "Partial expense components ONLY — MUST NOT be treated as total operating expenses.",
        },
        "operating_expenses": {
            "status": "unavailable",
            "value": None,
            "reason": "gl_operating_expenses_table_absent",
        },
        "operating_profit": {
            "status": "unavailable",
            "value": None,
            "reason": "requires_historical_cogs_and_full_operating_expenses",
        },
        "net_profit": {
            "status": "unavailable",
            "value": None,
            "reason": "requires_operating_profit_taxes_and_other_income_expense",
        },
    }
