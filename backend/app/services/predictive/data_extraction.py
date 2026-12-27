"""
Phase 5.1 Historical Data Extraction
------------------------------------
Retrieves real, outlet-scoped historical records from existing FranchiseOps AI
tables (`sales`, `inventory`, `products`, `outlets`) with:
- UTC-normalized date boundaries (`[date_start, date_end]`)
- Explicit exact-duplicate detection (NEVER silently hides duplicates)
- Strict outlet scoping (`allowed_outlet_ids`)
- Zero raw customer PII (only `customer_id` is read internally for distinct counts)
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.core.scoping import apply_outlet_scope
from app.models.inventory import Inventory, Product
from app.models.sales import Sale
from app.models.user import Outlet


def normalize_to_utc_date(dt: Optional[datetime]) -> Optional[date]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).date()
    return dt.date()


@dataclass
class ExtractedSalesBundle:
    raw_records: list[dict[str, Any]]
    deduped_records: list[dict[str, Any]]
    duplicate_records: list[dict[str, Any]]
    source_row_count: int
    duplicate_count: int
    date_start: date
    date_end: date
    granularity: str
    outlet_id: Optional[int]
    product_id: Optional[int]
    current_inventory_snapshot: dict[str, Any]


def _sale_signature(row: dict[str, Any]) -> tuple:
    return (
        row["outlet_id"],
        row["product_id"],
        row["customer_id"],
        row["quantity"],
        round(float(row["unit_price"]), 4),
        round(float(row["total_amount"]), 4),
        round(float(row["discount"]), 4),
        row["sale_date_utc"].isoformat() if row["sale_date_utc"] else None,
    )


def get_historical_data_coverage(
    db: Session,
    *,
    allowed_outlet_ids: Optional[list[int]] = None,
    outlet_id: Optional[int] = None,
    product_id: Optional[int] = None,
) -> dict[str, Any]:
    """Reports actual historical data bounds and snapshot counts without inventing history."""
    sales_q = apply_outlet_scope(db.query(Sale), Sale, allowed_outlet_ids)
    inv_q = apply_outlet_scope(db.query(Inventory), Inventory, allowed_outlet_ids)
    outlets_q = db.query(Outlet)
    if allowed_outlet_ids is not None:
        outlets_q = outlets_q.filter(Outlet.id.in_(allowed_outlet_ids))

    if outlet_id is not None:
        sales_q = sales_q.filter(Sale.outlet_id == outlet_id)
        inv_q = inv_q.filter(Inventory.outlet_id == outlet_id)
        outlets_q = outlets_q.filter(Outlet.id == outlet_id)
    if product_id is not None:
        sales_q = sales_q.filter(Sale.product_id == product_id)
        inv_q = inv_q.filter(Inventory.product_id == product_id)

    sales_rows = sales_q.all()
    dates = sorted({d for d in (normalize_to_utc_date(s.sale_date) for s in sales_rows) if d is not None})
    min_d = dates[0] if dates else None
    max_d = dates[-1] if dates else None
    span_days = ((max_d - min_d).days + 1) if (min_d and max_d) else 0
    observed_days = len(dates)
    missing_days = max(0, span_days - observed_days)

    inv_rows = inv_q.all()
    outlets_count = outlets_q.count()
    products_count = db.query(Product).count()

    return {
        "scope": {
            "outlet_id": outlet_id,
            "product_id": product_id,
            "authorized_outlets_count": outlets_count,
        },
        "sales_history": {
            "total_records": len(sales_rows),
            "earliest_date": min_d.isoformat() if min_d else None,
            "latest_date": max_d.isoformat() if max_d else None,
            "span_calendar_days": span_days,
            "observed_active_days": observed_days,
            "missing_calendar_days": missing_days,
            "coverage_ratio": round(observed_days / span_days, 4) if span_days > 0 else 0.0,
            "distinct_products_sold": len({s.product_id for s in sales_rows}),
            "distinct_outlets_with_sales": len({s.outlet_id for s in sales_rows}),
            "sufficient_for_daily_training": observed_days >= 14,
            "sufficient_for_weekly_training": span_days >= 42,
        },
        "inventory_snapshot": {
            "total_snapshot_rows": len(inv_rows),
            "total_units_on_hand": sum(int(i.quantity or 0) for i in inv_rows),
            "currently_out_of_stock": sum(1 for i in inv_rows if int(i.quantity or 0) <= 0),
            "historical_movements_available": False,
            "note": "Inventory table stores current point-in-time stock only; historical daily stockout series requires a stock_movements ledger.",
        },
        "catalog_products_count": products_count,
        "missing_source_domains": [
            "stock_movements / daily_inventory_snapshots",
            "completed_purchase_orders / goods_receipt_notes",
            "order_items (multi-item basket grouping)",
            "sales_returns / refunds",
            "external_weather_and_holidays",
        ],
    }


def extract_sales_history(
    db: Session,
    *,
    date_start: date,
    date_end: date,
    granularity: str = "daily",
    allowed_outlet_ids: Optional[list[int]] = None,
    outlet_id: Optional[int] = None,
    product_id: Optional[int] = None,
) -> ExtractedSalesBundle:
    if date_start > date_end:
        raise ValueError("date_start must be less than or equal to date_end")
    if granularity not in ("daily", "weekly"):
        raise ValueError("granularity must be 'daily' or 'weekly'")

    start_dt = datetime.combine(date_start, time.min, tzinfo=timezone.utc)
    end_dt = datetime.combine(date_end, time.max, tzinfo=timezone.utc)

    q = apply_outlet_scope(db.query(Sale), Sale, allowed_outlet_ids)
    q = q.filter(Sale.sale_date >= start_dt, Sale.sale_date <= end_dt)
    if outlet_id is not None:
        q = q.filter(Sale.outlet_id == outlet_id)
    if product_id is not None:
        q = q.filter(Sale.product_id == product_id)

    sales_rows = q.order_by(Sale.sale_date.asc(), Sale.id.asc()).all()

    raw_records: list[dict[str, Any]] = []
    deduped_records: list[dict[str, Any]] = []
    duplicate_records: list[dict[str, Any]] = []
    seen_sigs: set[tuple] = set()

    for s in sales_rows:
        sale_d = normalize_to_utc_date(s.sale_date)
        rec = {
            "sale_id": s.id,
            "outlet_id": s.outlet_id,
            "product_id": s.product_id,
            "customer_id": s.customer_id,  # used strictly for anonymized distinct count
            "quantity": int(s.quantity) if s.quantity is not None else None,
            "unit_price": float(s.unit_price) if s.unit_price is not None else None,
            "total_amount": float(s.total_amount) if s.total_amount is not None else None,
            "discount": float(s.discount) if s.discount is not None else 0.0,
            "sale_date_utc": sale_d,
        }
        raw_records.append(rec)
        # Skip signature dedup crash on null numeric fields
        if (
            rec["quantity"] is None
            or rec["unit_price"] is None
            or rec["total_amount"] is None
            or sale_d is None
        ):
            deduped_records.append(rec)
            continue
        sig = _sale_signature(rec)
        if sig in seen_sigs:
            duplicate_records.append(rec)
        else:
            seen_sigs.add(sig)
            deduped_records.append(rec)

    # Current inventory snapshot (explicitly marked snapshot-only!)
    inv_q = apply_outlet_scope(db.query(Inventory), Inventory, allowed_outlet_ids)
    if outlet_id is not None:
        inv_q = inv_q.filter(Inventory.outlet_id == outlet_id)
    if product_id is not None:
        inv_q = inv_q.filter(Inventory.product_id == product_id)
    inv_rows = inv_q.all()
    inv_snapshot = {
        "snapshot_only_not_historical": True,
        "rows_count": len(inv_rows),
        "total_quantity": sum(int(i.quantity or 0) for i in inv_rows),
        "out_of_stock_count": sum(1 for i in inv_rows if int(i.quantity or 0) <= 0),
    }

    return ExtractedSalesBundle(
        raw_records=raw_records,
        deduped_records=deduped_records,
        duplicate_records=duplicate_records,
        source_row_count=len(raw_records),
        duplicate_count=len(duplicate_records),
        date_start=date_start,
        date_end=date_end,
        granularity=granularity,
        outlet_id=outlet_id,
        product_id=product_id,
        current_inventory_snapshot=inv_snapshot,
    )


def enumerate_period_keys(date_start: date, date_end: date, granularity: str) -> list[date]:
    if granularity == "weekly":
        cur = date_start - timedelta(days=date_start.weekday())
        end_w = date_end - timedelta(days=date_end.weekday())
        out: list[date] = []
        while cur <= end_w:
            out.append(cur)
            cur += timedelta(days=7)
        return out
    out = []
    cur = date_start
    while cur <= date_end:
        out.append(cur)
        cur += timedelta(days=1)
    return out
