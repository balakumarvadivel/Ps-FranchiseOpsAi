"""
Phase 5.1 Predictive Feature Engineering
----------------------------------------
Builds chronologically ordered, anonymized, strictly leakage-safe feature rows
from an `ExtractedSalesBundle`.

Guarantees:
- ZERO raw customer PII (names, phones, emails, customer_ids) emitted in rows.
- Every lag & rolling feature (`prev_period_sales`, `sales_lag_7`, `rolling_avg_7`,
  `prev_period_growth_pct`) uses STRICTLY past periods (`< t`), NEVER current `t`.
- Zero-transaction periods preserve `avg_order_value = None` rather than inventing 0.
- `current_stock_snapshot` is NOT injected into historical time-series rows.
"""
from datetime import date, timedelta
from typing import Any

from app.services.predictive.data_extraction import (
    ExtractedSalesBundle,
    enumerate_period_keys,
)


def _period_bucket(d: date, granularity: str) -> date:
    if granularity == "weekly":
        return d - timedelta(days=d.weekday())
    return d


def build_feature_matrix(
    bundle: ExtractedSalesBundle,
    *,
    requested_features: list[str] | None = None,
) -> dict[str, Any]:
    """
    Aggregates deduplicated sales records onto a continuous calendar grid
    and computes leakage-safe calendar, lag, and rolling features.
    """
    buckets: dict[date, dict[str, Any]] = {}
    for rec in bundle.deduped_records:
        d = rec["sale_date_utc"]
        if d is None:
            continue
        # Guard against invalid negative rows polluting aggregates? Keep them visible in
        # data_quality issues; skip only NULL required values for arithmetic.
        if rec["quantity"] is None or rec["unit_price"] is None or rec["total_amount"] is None:
            continue
        b_key = _period_bucket(d, bundle.granularity)
        b = buckets.setdefault(
            b_key,
            {
                "sales_total": 0.0,
                "gross_sales_amount": 0.0,
                "discount_total": 0.0,
                "units_sold": 0,
                "transaction_count": 0,
                "customer_ids": set(),
            },
        )
        b["sales_total"] += float(rec["total_amount"])
        b["gross_sales_amount"] += float(rec["quantity"]) * float(rec["unit_price"])
        b["discount_total"] += float(rec["discount"] or 0.0)
        b["units_sold"] += int(rec["quantity"])
        b["transaction_count"] += 1
        if rec["customer_id"] is not None:
            b["customer_ids"].add(rec["customer_id"])

    all_periods = enumerate_period_keys(bundle.date_start, bundle.date_end, bundle.granularity)
    rows: list[dict[str, Any]] = []
    sales_history: list[float] = []
    missing_period_count = 0

    for idx, p_date in enumerate(all_periods):
        b = buckets.get(p_date)
        has_obs = b is not None
        if not has_obs:
            missing_period_count += 1

        sales_total = round(b["sales_total"], 2) if has_obs else 0.0
        gross_total = round(b["gross_sales_amount"], 2) if has_obs else 0.0
        discount_total = round(b["discount_total"], 2) if has_obs else 0.0
        units_sold = int(b["units_sold"]) if has_obs else 0
        tx_count = int(b["transaction_count"]) if has_obs else 0
        avg_ov = round(sales_total / tx_count, 2) if tx_count > 0 else None
        unique_cust = len(b["customer_ids"]) if has_obs else 0

        # Strictly past-only lag & rolling features (indices strictly < idx!)
        prev_sales = round(sales_history[idx - 1], 2) if idx >= 1 else None
        lag_7 = (
            round(sales_history[idx - 7], 2)
            if (bundle.granularity == "daily" and idx >= 7)
            else None
        )
        if idx >= 1:
            window_slice = sales_history[max(0, idx - 7):idx]
            rolling_7 = round(sum(window_slice) / len(window_slice), 2)
        else:
            rolling_7 = None

        if idx >= 2 and sales_history[idx - 2] > 0:
            prev_growth_pct = round(
                ((sales_history[idx - 1] - sales_history[idx - 2]) / sales_history[idx - 2]) * 100.0,
                2,
            )
        else:
            prev_growth_pct = None

        iso_week = p_date.isocalendar().week
        is_daily = bundle.granularity == "daily"

        full_row: dict[str, Any] = {
            "period_date": p_date.isoformat(),
            "has_sales_observation": has_obs,
            "sales_total": sales_total,
            "gross_sales_amount": gross_total,
            "discount_total": discount_total,
            "units_sold": units_sold,
            "transaction_count": tx_count,
            "avg_order_value": avg_ov,
            "unique_customer_count": unique_cust,
            "day_of_week": p_date.weekday() if is_daily else None,
            "week_of_year": int(iso_week),
            "month": p_date.month,
            "is_weekend": (1 if p_date.weekday() >= 5 else 0) if is_daily else None,
            "prev_period_sales": prev_sales,
            "sales_lag_7": lag_7,
            "rolling_avg_7": rolling_7,
            "prev_period_growth_pct": prev_growth_pct,
        }

        if requested_features:
            filtered = {"period_date": full_row["period_date"], "has_sales_observation": has_obs}
            for fk in requested_features:
                if fk in full_row:
                    filtered[fk] = full_row[fk]
            rows.append(filtered)
        else:
            rows.append(full_row)

        sales_history.append(sales_total)

    total_periods = len(all_periods)
    observed_periods = total_periods - missing_period_count
    coverage_ratio = round(observed_periods / total_periods, 4) if total_periods > 0 else 0.0

    emitted_keys = [k for k in (rows[0].keys() if rows else []) if k not in ("period_date", "has_sales_observation")]

    return {
        "rows": rows,
        "feature_keys": emitted_keys,
        "row_count": len(rows),
        "observed_period_count": observed_periods,
        "missing_date_count": missing_period_count,
        "coverage_ratio": coverage_ratio,
    }
