"""
Phase 5.1 Predictive Feature Catalog
------------------------------------
Defines every implemented (`available` / `partial`) feature grounded in actual
FranchiseOps AI tables AND honestly documents `unavailable` features whose
historical source tables do not yet exist.
"""
from typing import Any

from sqlalchemy.orm import Session

from app.models.predictive import PredictiveFeatureDefinition

FEATURE_CATALOG: list[dict[str, Any]] = [
    # --- Sales Core (available) ---
    {
        "feature_key": "sales_total",
        "name": "Net Sales Total",
        "feature_group": "sales",
        "source_tables_json": ["sales"],
        "aggregation_level": "daily|weekly",
        "value_type": "numeric",
        "availability_status": "available",
        "is_leakage_safe": True,
        "requires_future_source": None,
        "formula_summary": "SUM(sales.total_amount)",
        "description": "Net revenue per period (target candidate for future forecasting models).",
    },
    {
        "feature_key": "gross_sales_amount",
        "name": "Gross Sales Amount",
        "feature_group": "sales",
        "source_tables_json": ["sales"],
        "aggregation_level": "daily|weekly",
        "value_type": "numeric",
        "availability_status": "available",
        "is_leakage_safe": True,
        "requires_future_source": None,
        "formula_summary": "SUM(sales.quantity * sales.unit_price)",
        "description": "Pre-discount gross revenue per period.",
    },
    {
        "feature_key": "discount_total",
        "name": "Discount Total",
        "feature_group": "sales",
        "source_tables_json": ["sales"],
        "aggregation_level": "daily|weekly",
        "value_type": "numeric",
        "availability_status": "available",
        "is_leakage_safe": True,
        "requires_future_source": None,
        "formula_summary": "SUM(COALESCE(sales.discount, 0))",
        "description": "Total discount amount applied during the period.",
    },
    {
        "feature_key": "units_sold",
        "name": "Units Sold / Sales-Implied Consumption",
        "feature_group": "sales",
        "source_tables_json": ["sales"],
        "aggregation_level": "daily|weekly",
        "value_type": "integer",
        "availability_status": "available",
        "is_leakage_safe": True,
        "requires_future_source": None,
        "formula_summary": "SUM(sales.quantity)",
        "description": "Total units sold in period; also serves as sales-implied inventory consumption.",
    },
    {
        "feature_key": "transaction_count",
        "name": "Transaction Count (Sale Lines)",
        "feature_group": "sales",
        "source_tables_json": ["sales"],
        "aggregation_level": "daily|weekly",
        "value_type": "integer",
        "availability_status": "available",
        "is_leakage_safe": True,
        "requires_future_source": None,
        "formula_summary": "COUNT(sales.id)",
        "description": "Number of sales records in the period (no separate order_items table exists).",
    },
    {
        "feature_key": "avg_order_value",
        "name": "Average Order Value (Per Sale Line)",
        "feature_group": "sales",
        "source_tables_json": ["sales"],
        "aggregation_level": "daily|weekly",
        "value_type": "numeric",
        "availability_status": "available",
        "is_leakage_safe": True,
        "requires_future_source": None,
        "formula_summary": "sales_total / transaction_count (NULL when count = 0)",
        "description": "Mean net sale value per line item; NULL on zero-transaction periods.",
    },
    {
        "feature_key": "unique_customer_count",
        "name": "Unique Customer Count (Anonymized)",
        "feature_group": "customer_aggregate",
        "source_tables_json": ["sales"],
        "aggregation_level": "daily|weekly",
        "value_type": "integer",
        "availability_status": "available",
        "is_leakage_safe": True,
        "requires_future_source": None,
        "formula_summary": "COUNT(DISTINCT sales.customer_id WHERE customer_id IS NOT NULL)",
        "description": "Anonymized distinct customer count per period. Raw customer PII is never copied.",
    },
    # --- Calendar / Seasonal (available) ---
    {
        "feature_key": "day_of_week",
        "name": "Day of Week",
        "feature_group": "calendar",
        "source_tables_json": ["calendar"],
        "aggregation_level": "daily",
        "value_type": "integer",
        "availability_status": "available",
        "is_leakage_safe": True,
        "requires_future_source": None,
        "formula_summary": "period_date.weekday() (0=Mon..6=Sun)",
        "description": "Numeric weekday indicator for daily seasonality (NULL for weekly granularity).",
    },
    {
        "feature_key": "week_of_year",
        "name": "ISO Week of Year",
        "feature_group": "calendar",
        "source_tables_json": ["calendar"],
        "aggregation_level": "daily|weekly",
        "value_type": "integer",
        "availability_status": "available",
        "is_leakage_safe": True,
        "requires_future_source": None,
        "formula_summary": "period_date.isocalendar().week (1..53)",
        "description": "ISO week number capturing annual seasonality.",
    },
    {
        "feature_key": "month",
        "name": "Calendar Month",
        "feature_group": "calendar",
        "source_tables_json": ["calendar"],
        "aggregation_level": "daily|weekly",
        "value_type": "integer",
        "availability_status": "available",
        "is_leakage_safe": True,
        "requires_future_source": None,
        "formula_summary": "period_date.month (1..12)",
        "description": "Month-of-year indicator.",
    },
    {
        "feature_key": "is_weekend",
        "name": "Weekend Indicator",
        "feature_group": "calendar",
        "source_tables_json": ["calendar"],
        "aggregation_level": "daily",
        "value_type": "integer",
        "availability_status": "available",
        "is_leakage_safe": True,
        "requires_future_source": None,
        "formula_summary": "1 if day_of_week >= 5 else 0",
        "description": "Binary weekend flag for daily granularity (NULL for weekly).",
    },
    # --- Strictly Lagged / Leakage-Safe Rolling Features (available) ---
    {
        "feature_key": "prev_period_sales",
        "name": "Previous Period Sales (Lag 1)",
        "feature_group": "lag_trend",
        "source_tables_json": ["sales"],
        "aggregation_level": "daily|weekly",
        "value_type": "numeric",
        "availability_status": "available",
        "is_leakage_safe": True,
        "requires_future_source": None,
        "formula_summary": "sales_total[t - 1] (NULL for t = 0)",
        "description": "Strictly lagged prior-period net sales to prevent target leakage.",
    },
    {
        "feature_key": "sales_lag_7",
        "name": "Sales Lag 7 Periods",
        "feature_group": "lag_trend",
        "source_tables_json": ["sales"],
        "aggregation_level": "daily",
        "value_type": "numeric",
        "availability_status": "available",
        "is_leakage_safe": True,
        "requires_future_source": None,
        "formula_summary": "sales_total[t - 7] (NULL when t < 7 or weekly)",
        "description": "Same-weekday net sales from 7 days prior.",
    },
    {
        "feature_key": "rolling_avg_7",
        "name": "Trailing 7-Period Rolling Avg (Lagged)",
        "feature_group": "lag_trend",
        "source_tables_json": ["sales"],
        "aggregation_level": "daily|weekly",
        "value_type": "numeric",
        "availability_status": "available",
        "is_leakage_safe": True,
        "requires_future_source": None,
        "formula_summary": "MEAN(sales_total[max(0, t-7) : t]) excluding current period t",
        "description": "Strictly historical trailing mean using only observations strictly before period t.",
    },
    {
        "feature_key": "prev_period_growth_pct",
        "name": "Lagged Sales Growth Rate (%)",
        "feature_group": "lag_trend",
        "source_tables_json": ["sales"],
        "aggregation_level": "daily|weekly",
        "value_type": "numeric",
        "availability_status": "available",
        "is_leakage_safe": True,
        "requires_future_source": None,
        "formula_summary": "((sales[t-1] - sales[t-2]) / sales[t-2]) * 100 (NULL if missing or lag2=0)",
        "description": "Prior-period percent growth using only lagged values (no current-target leakage).",
    },
    # --- Partial snapshot feature (explicitly flagged non-historical) ---
    {
        "feature_key": "current_stock_snapshot",
        "name": "Current Inventory Stock Snapshot",
        "feature_group": "inventory",
        "source_tables_json": ["inventory", "products"],
        "aggregation_level": "snapshot",
        "value_type": "integer",
        "availability_status": "partial",
        "is_leakage_safe": False,
        "requires_future_source": "stock_movements / daily_inventory_snapshots table for historical alignment",
        "formula_summary": "SUM(inventory.quantity) as of extraction timestamp",
        "description": "Current point-in-time stock level only; excluded from historical lag features to avoid look-ahead leakage.",
    },
    # --- Honestly Documented Unavailable Features ---
    {
        "feature_key": "historical_stock_availability",
        "name": "Historical Stock Availability",
        "feature_group": "inventory",
        "source_tables_json": [],
        "aggregation_level": "daily",
        "value_type": "numeric",
        "availability_status": "unavailable",
        "is_leakage_safe": True,
        "requires_future_source": "stock_movements or daily_inventory_snapshots ledger",
        "formula_summary": "Not implemented — historical daily stock balance is not persisted",
        "description": "Requires a time-stamped stock movement or daily snapshot table.",
    },
    {
        "feature_key": "historical_stockout_frequency",
        "name": "Historical Stockout Frequency",
        "feature_group": "inventory",
        "source_tables_json": [],
        "aggregation_level": "daily|weekly",
        "value_type": "numeric",
        "availability_status": "unavailable",
        "is_leakage_safe": True,
        "requires_future_source": "stock_movements or daily_inventory_snapshots ledger",
        "formula_summary": "Not implemented — only current warehouse_status is stored",
        "description": "Requires historical stockout event logging per outlet/product/day.",
    },
    {
        "feature_key": "supplier_lead_time_days",
        "name": "Supplier Delivery Lead Time",
        "feature_group": "supply_chain",
        "source_tables_json": [],
        "aggregation_level": "product|supplier",
        "value_type": "numeric",
        "availability_status": "unavailable",
        "is_leakage_safe": True,
        "requires_future_source": "completed_purchase_orders / goods_receipt_notes table",
        "formula_summary": "Not implemented — only purchase_order_drafts exist",
        "description": "Requires supplier order submission and goods receipt timestamps.",
    },
    {
        "feature_key": "order_basket_size",
        "name": "Multi-Item Order Basket Size",
        "feature_group": "customer_aggregate",
        "source_tables_json": [],
        "aggregation_level": "daily|weekly",
        "value_type": "numeric",
        "availability_status": "unavailable",
        "is_leakage_safe": True,
        "requires_future_source": "orders + order_items relational tables",
        "formula_summary": "Not implemented — sales rows have no shared order_id",
        "description": "Each Sale record represents one line item rather than a grouped basket.",
    },
    {
        "feature_key": "return_rate",
        "name": "Sales Return / Refund Rate",
        "feature_group": "sales",
        "source_tables_json": [],
        "aggregation_level": "daily|weekly",
        "value_type": "numeric",
        "availability_status": "unavailable",
        "is_leakage_safe": True,
        "requires_future_source": "sales_returns / refunds table",
        "formula_summary": "Not implemented — no returns/refunds ledger exists",
        "description": "Requires explicit refund/return transaction records.",
    },
    {
        "feature_key": "external_weather_and_holiday_flags",
        "name": "External Weather & Local Holiday Indicators",
        "feature_group": "external",
        "source_tables_json": [],
        "aggregation_level": "daily",
        "value_type": "categorical",
        "availability_status": "unavailable",
        "is_leakage_safe": True,
        "requires_future_source": "regional holiday calendar & optional weather connector",
        "formula_summary": "Not implemented — no external calendar/weather source configured",
        "description": "No external paid APIs or internet feeds are used in Phase 5.1.",
    },
]

AVAILABLE_DAILY_FEATURE_KEYS: list[str] = [
    f["feature_key"] for f in FEATURE_CATALOG if f["availability_status"] == "available"
]

AVAILABLE_WEEKLY_FEATURE_KEYS: list[str] = [
    f["feature_key"]
    for f in FEATURE_CATALOG
    if f["availability_status"] == "available" and "weekly" in f["aggregation_level"]
]


def ensure_feature_definitions_seeded(db: Session) -> list[PredictiveFeatureDefinition]:
    """Idempotently inserts or keeps feature catalog definitions synchronized."""
    existing = {
        row.feature_key: row
        for row in db.query(PredictiveFeatureDefinition).all()
    }
    created = False
    for spec in FEATURE_CATALOG:
        if spec["feature_key"] not in existing:
            db.add(PredictiveFeatureDefinition(**spec))
            created = True
    if created:
        db.commit()
    return (
        db.query(PredictiveFeatureDefinition)
        .order_by(PredictiveFeatureDefinition.feature_group.asc(), PredictiveFeatureDefinition.feature_key.asc())
        .all()
    )
