"""
Real Database Metric Collector for Cross-Outlet Benchmarking (Zero Fabrication)
-------------------------------------------------------------------------------
Queries ONLY verified existing SQLAlchemy models (Sale, Product, Payroll,
Inventory, Employee, Attendance, Shift, Audit, OperationalIncident,
MarketingCampaign). Missing metrics return `value=None` with an explicit `reason`.
Compatible with both PostgreSQL 18 and SQLite.
"""
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.inventory import Inventory, Product
from app.models.marketing_audit import Audit, MarketingCampaign
from app.models.operations import OperationalIncident
from app.models.sales import Sale
from app.models.staff import Attendance, Employee, Payroll, Shift


def _as_dt_bounds(period_start: date, period_end: date) -> tuple[datetime, datetime]:
    start_dt = datetime.combine(period_start, time.min, tzinfo=timezone.utc)
    end_dt = datetime.combine(period_end + timedelta(days=1), time.min, tzinfo=timezone.utc)
    return start_dt, end_dt


def _entry(
    value: Optional[float],
    kind: str,
    source: str,
    reason: Optional[str] = None,
    count: int = 0,
) -> dict[str, Any]:
    return {
        "value": round(float(value), 4) if value is not None else None,
        "availability": "available" if value is not None else "unavailable",
        "observation_kind": kind,
        "source_table": source,
        "sample_count": int(count),
        "reason": reason,
    }


def collect_outlet_metrics(
    db: Session,
    outlet_id: int,
    period_start: date,
    period_end: date,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """
    Collects all 14 real metrics for one outlet over [period_start, period_end].
    Returns (metrics_dict, evidence_refs).
    """
    start_dt, end_dt = _as_dt_bounds(period_start, period_end)
    evidence: list[dict[str, Any]] = []
    metrics: dict[str, dict[str, Any]] = {}

    # 1. Sales / Financial (Sale + Product COGS)
    sales_row = (
        db.query(
            func.count(Sale.id),
            func.coalesce(func.sum(Sale.total_amount), 0),
            func.coalesce(func.sum(Sale.discount), 0),
            func.coalesce(func.sum(Sale.quantity), 0),
            func.coalesce(func.sum(Sale.quantity * Sale.unit_price), 0),
            func.coalesce(func.sum(Sale.quantity * Product.cost_price), 0),
        )
        .join(Product, Product.id == Sale.product_id)
        .filter(Sale.outlet_id == outlet_id, Sale.sale_date >= start_dt, Sale.sale_date < end_dt)
        .one()
    )
    sales_cnt = int(sales_row[0] or 0)
    total_rev = float(sales_row[1] or 0)
    total_disc = float(sales_row[2] or 0)
    sold_qty = float(sales_row[3] or 0)
    gross_list = float(sales_row[4] or 0)
    total_cogs = float(sales_row[5] or 0)

    if sales_cnt > 0:
        metrics["revenue"] = _entry(total_rev, "observed", "sales", count=sales_cnt)
        if total_rev > 0:
            gm_pct = ((total_rev - total_cogs) / total_rev) * 100.0
            metrics["gross_margin_pct"] = _entry(gm_pct, "calculated", "sales+products", count=sales_cnt)
        else:
            metrics["gross_margin_pct"] = _entry(None, "calculated", "sales+products", reason="zero_revenue")
        if gross_list > 0:
            disc_pct = (total_disc / gross_list) * 100.0
            metrics["discount_rate_pct"] = _entry(disc_pct, "calculated", "sales", count=sales_cnt)
        else:
            metrics["discount_rate_pct"] = _entry(None, "calculated", "sales", reason="zero_gross_sales")
        evidence.append({
            "source_table": "sales",
            "outlet_id": outlet_id,
            "record_count": sales_cnt,
            "period": f"{period_start.isoformat()}..{period_end.isoformat()}",
            "revenue": round(total_rev, 2),
        })
    else:
        metrics["revenue"] = _entry(None, "observed", "sales", reason="no_sales_in_period")
        metrics["gross_margin_pct"] = _entry(None, "calculated", "sales+products", reason="no_sales_in_period")
        metrics["discount_rate_pct"] = _entry(None, "calculated", "sales", reason="no_sales_in_period")

    # 2. Payroll Cost Ratio (real Payroll expense vs revenue)
    emp_ids = [r[0] for r in db.query(Employee.id).filter(Employee.outlet_id == outlet_id).all()]
    if emp_ids:
        pr_row = (
            db.query(func.count(Payroll.id), func.coalesce(func.sum(Payroll.net_pay), 0))
            .filter(Payroll.employee_id.in_(emp_ids), Payroll.month >= period_start.replace(day=1), Payroll.month <= period_end)
            .one()
        )
        pr_cnt = int(pr_row[0] or 0)
        pr_total = float(pr_row[1] or 0)
        if pr_cnt > 0 and total_rev > 0:
            metrics["payroll_cost_ratio_pct"] = _entry((pr_total / total_rev) * 100.0, "calculated", "payroll+sales", count=pr_cnt)
            evidence.append({"source_table": "payroll", "outlet_id": outlet_id, "record_count": pr_cnt, "net_pay_total": round(pr_total, 2)})
        else:
            reason = "no_payroll_in_period" if pr_cnt == 0 else "zero_revenue"
            metrics["payroll_cost_ratio_pct"] = _entry(None, "calculated", "payroll+sales", reason=reason)
    else:
        metrics["payroll_cost_ratio_pct"] = _entry(None, "calculated", "payroll+sales", reason="no_employees")

    # 3. Inventory Health, Stockout Rate, Turnover
    inv_rows = db.query(Inventory.warehouse_status, Inventory.quantity).filter(Inventory.outlet_id == outlet_id).all()
    inv_cnt = len(inv_rows)
    if inv_cnt > 0:
        in_stock = sum(1 for st, _ in inv_rows if st == "in_stock")
        out_stock = sum(1 for st, _ in inv_rows if st == "out_of_stock")
        cur_qty = sum(int(q or 0) for _, q in inv_rows)
        metrics["inventory_health_pct"] = _entry((in_stock / inv_cnt) * 100.0, "observed", "inventory", count=inv_cnt)
        metrics["stockout_rate_pct"] = _entry((out_stock / inv_cnt) * 100.0, "observed", "inventory", count=inv_cnt)
        if cur_qty > 0 and sales_cnt > 0:
            metrics["inventory_turnover"] = _entry(sold_qty / cur_qty, "calculated", "sales+inventory", count=inv_cnt)
        else:
            reason = "zero_current_stock" if cur_qty == 0 else "no_sales_in_period"
            metrics["inventory_turnover"] = _entry(None, "calculated", "sales+inventory", reason=reason)
        evidence.append({"source_table": "inventory", "outlet_id": outlet_id, "record_count": inv_cnt, "in_stock": in_stock, "out_of_stock": out_stock})
    else:
        metrics["inventory_health_pct"] = _entry(None, "observed", "inventory", reason="no_inventory_rows")
        metrics["stockout_rate_pct"] = _entry(None, "observed", "inventory", reason="no_inventory_rows")
        metrics["inventory_turnover"] = _entry(None, "calculated", "sales+inventory", reason="no_inventory_rows")

    # 4. Workforce Attendance & Shift Completion
    if emp_ids:
        att_rows = (
            db.query(Attendance.status, func.count(Attendance.id))
            .filter(Attendance.employee_id.in_(emp_ids), Attendance.date >= period_start, Attendance.date <= period_end)
            .group_by(Attendance.status)
            .all()
        )
        att_total = sum(int(c) for _, c in att_rows)
        if att_total > 0:
            present = sum(int(c) for st, c in att_rows if st == "present")
            metrics["attendance_rate_pct"] = _entry((present / att_total) * 100.0, "observed", "attendance", count=att_total)
            evidence.append({"source_table": "attendance", "outlet_id": outlet_id, "record_count": att_total, "present": present})
        else:
            metrics["attendance_rate_pct"] = _entry(None, "observed", "attendance", reason="no_attendance_in_period")

        shift_rows = (
            db.query(Shift.status, func.count(Shift.id))
            .filter(Shift.employee_id.in_(emp_ids), Shift.shift_date >= period_start, Shift.shift_date <= period_end)
            .group_by(Shift.status)
            .all()
        )
        shift_total = sum(int(c) for _, c in shift_rows)
        if shift_total > 0:
            completed = sum(int(c) for st, c in shift_rows if st == "completed")
            metrics["shift_completion_pct"] = _entry((completed / shift_total) * 100.0, "observed", "shifts", count=shift_total)
            evidence.append({"source_table": "shifts", "outlet_id": outlet_id, "record_count": shift_total, "completed": completed})
        else:
            metrics["shift_completion_pct"] = _entry(None, "observed", "shifts", reason="no_shifts_in_period")
    else:
        metrics["attendance_rate_pct"] = _entry(None, "observed", "attendance", reason="no_employees")
        metrics["shift_completion_pct"] = _entry(None, "observed", "shifts", reason="no_employees")

    # 5. Audit Compliance Score
    audit_row = (
        db.query(func.count(Audit.id), func.avg(Audit.compliance_score))
        .filter(
            Audit.outlet_id == outlet_id,
            Audit.status == "completed",
            Audit.compliance_score.isnot(None),
        )
        .one()
    )
    aud_cnt = int(audit_row[0] or 0)
    if aud_cnt > 0 and audit_row[1] is not None:
        metrics["audit_compliance_score"] = _entry(float(audit_row[1]), "observed", "audits", count=aud_cnt)
        evidence.append({"source_table": "audits", "outlet_id": outlet_id, "record_count": aud_cnt})
    else:
        metrics["audit_compliance_score"] = _entry(None, "observed", "audits", reason="no_completed_audits")

    # 6. Operational Incidents in period
    inc_cnt = int(
        db.query(func.count(OperationalIncident.id))
        .filter(
            OperationalIncident.outlet_id == outlet_id,
            OperationalIncident.created_at >= start_dt,
            OperationalIncident.created_at < end_dt,
        )
        .scalar()
        or 0
    )
    # Operational incidents are observed event counts (0 means zero recorded incidents for this outlet)
    metrics["incident_count"] = _entry(float(inc_cnt), "observed", "operational_incidents", count=inc_cnt)

    # 7. Marketing Effectiveness (outlet-specific campaigns ONLY; exclude network-wide NULL outlet_id)
    camp_rows = (
        db.query(MarketingCampaign)
        .filter(
            MarketingCampaign.outlet_id == outlet_id,
            MarketingCampaign.start_date <= period_end,
            (MarketingCampaign.end_date.is_(None)) | (MarketingCampaign.end_date >= period_start),
        )
        .all()
    )
    if camp_rows:
        ad_cost = sum(float(c.ad_cost or 0) for c in camp_rows)
        rev_gen = sum(float(c.revenue_generated or 0) for c in camp_rows)
        leads = sum(int(c.leads or 0) for c in camp_rows)
        convs = sum(int(c.conversions or 0) for c in camp_rows)
        metrics["campaign_roi_pct"] = (
            _entry(((rev_gen - ad_cost) / ad_cost) * 100.0, "calculated", "marketing_campaigns", count=len(camp_rows))
            if ad_cost > 0
            else _entry(None, "calculated", "marketing_campaigns", reason="zero_ad_cost")
        )
        metrics["conversion_rate_pct"] = (
            _entry((convs / leads) * 100.0, "calculated", "marketing_campaigns", count=len(camp_rows))
            if leads > 0
            else _entry(None, "calculated", "marketing_campaigns", reason="zero_leads")
        )
        metrics["cost_per_conversion"] = (
            _entry(ad_cost / convs, "calculated", "marketing_campaigns", count=len(camp_rows))
            if convs > 0
            else _entry(None, "calculated", "marketing_campaigns", reason="zero_conversions")
        )
        evidence.append({"source_table": "marketing_campaigns", "outlet_id": outlet_id, "record_count": len(camp_rows), "ad_cost": round(ad_cost, 2), "conversions": convs})
    else:
        metrics["campaign_roi_pct"] = _entry(None, "calculated", "marketing_campaigns", reason="no_outlet_campaigns")
        metrics["conversion_rate_pct"] = _entry(None, "calculated", "marketing_campaigns", reason="no_outlet_campaigns")
        metrics["cost_per_conversion"] = _entry(None, "calculated", "marketing_campaigns", reason="no_outlet_campaigns")

    return metrics, evidence
