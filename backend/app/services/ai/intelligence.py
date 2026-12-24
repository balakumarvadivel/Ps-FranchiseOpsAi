"""
Cross-Domain Franchise Intelligence Service
--------------------------------------------
Pure DB-backed analytical services connecting signals across Sales,
Inventory, Staff, Marketing, and Audit modules. Every metric and risk
traces directly to live records in the database — no fabricated outputs.
"""
from datetime import date, timedelta
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.user import Outlet
from app.models.sales import Sale
from app.models.inventory import Inventory, InventoryBatch, Product
from app.models.staff import Employee, Attendance
from app.models.marketing_audit import Audit, AuditReport, MarketingCampaign
from app.services.ai.health_score import compute_outlet_health_score, compute_outlet_health_breakdown
from app.services.ai.forecasting import linear_regression_forecast
from app.services.ai.staff_ai import compute_employee_performance

PRIORITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def _outlet_revenue(db: Session, outlet_id: int, start: date, end: date) -> float:
    return float(
        db.query(func.coalesce(func.sum(Sale.total_amount), 0))
        .filter(Sale.outlet_id == outlet_id, Sale.sale_date >= start, Sale.sale_date < end)
        .scalar() or 0
    )


def compute_inventory_demand_forecast(
    db: Session,
    allowed_outlet_ids: Optional[list[int]] = None,
    outlet_id: Optional[int] = None,
    horizon_days: int = 14,
    lookback_days: int = 30,
) -> list[dict]:
    """
    Predicts near-term SKU demand from daily sales history using linear
    regression (when >= 3 distinct sale days exist) or rolling average.
    Clearly returns forecast metrics separate from historical actuals.
    """
    inv_q = db.query(Inventory).join(Product, Product.id == Inventory.product_id)
    if allowed_outlet_ids is not None:
        inv_q = inv_q.filter(Inventory.outlet_id.in_(allowed_outlet_ids))
    if outlet_id is not None:
        inv_q = inv_q.filter(Inventory.outlet_id == outlet_id)

    since = date.today() - timedelta(days=lookback_days)
    today = date.today()

    sales_q = db.query(Sale.outlet_id, Sale.product_id, Sale.sale_date, Sale.quantity).filter(Sale.sale_date >= since)
    if allowed_outlet_ids is not None:
        sales_q = sales_q.filter(Sale.outlet_id.in_(allowed_outlet_ids))
    if outlet_id is not None:
        sales_q = sales_q.filter(Sale.outlet_id == outlet_id)

    daily_map: dict[tuple[int, int], dict[date, int]] = {}
    for row in sales_q.all():
        key = (row.outlet_id, row.product_id)
        d = row.sale_date.date() if hasattr(row.sale_date, "date") else row.sale_date
        daily_map.setdefault(key, {})
        daily_map[key][d] = daily_map[key].get(d, 0) + int(row.quantity)

    results = []
    for inv in inv_q.all():
        key = (inv.outlet_id, inv.product_id)
        day_totals = daily_map.get(key, {})
        total_sold = sum(day_totals.values())
        avg_daily = total_sold / lookback_days

        if len(day_totals) >= 3:
            # Build dense series over lookback window so quiet days count as 0
            series = [float(day_totals.get(today - timedelta(days=offset), 0)) for offset in range(lookback_days - 1, -1, -1)]
            fc = linear_regression_forecast(series, horizon_days)
            forecast_total = sum(fc["forecast"])
            confidence = fc["confidence"]
            method = "linear_regression"
        else:
            forecast_total = avg_daily * horizon_days
            confidence = 45.0 if total_sold > 0 else 30.0
            method = "rolling_average"

        predicted_daily = forecast_total / horizon_days if horizon_days else 0.0
        days_of_cover = round(inv.quantity / predicted_daily, 1) if predicted_daily > 0 else None
        safety_buffer = inv.product.reorder_level or 0
        recommended_reorder_qty = max(0, round(forecast_total + safety_buffer - inv.quantity))

        if inv.quantity <= 0:
            risk = "critical"
        elif days_of_cover is not None and days_of_cover <= 3:
            risk = "critical"
        elif days_of_cover is not None and days_of_cover <= 7:
            risk = "high"
        elif inv.quantity <= inv.product.reorder_level or (days_of_cover is not None and days_of_cover <= 14):
            risk = "medium"
        else:
            risk = "low"

        results.append({
            "inventory_id": inv.id,
            "outlet_id": inv.outlet_id,
            "outlet_name": inv.outlet.name,
            "product_id": inv.product_id,
            "product_name": inv.product.name,
            "sku": inv.product.sku,
            "current_stock": inv.quantity,
            "reorder_level": inv.product.reorder_level,
            "historical_units_sold": total_sold,
            "avg_daily_demand": round(avg_daily, 2),
            "forecast_horizon_days": horizon_days,
            "predicted_demand": round(forecast_total, 1),
            "days_of_cover": days_of_cover,
            "recommended_reorder_qty": recommended_reorder_qty,
            "stockout_risk": risk,
            "confidence": confidence,
            "method": method,
            "is_forecast": True,
        })

    results.sort(key=lambda r: (PRIORITY_ORDER.get(r["stockout_risk"], 9), -(r["recommended_reorder_qty"])))
    return results


def compute_risk_predictions(
    db: Session,
    allowed_outlet_ids: Optional[list[int]] = None,
    outlet_id: Optional[int] = None,
    domain: Optional[str] = None,
) -> list[dict]:
    """
    Aggregates prioritized, explainable operational risks across all 5 agent
    domains using live database signals.
    """
    outlets_q = db.query(Outlet)
    if allowed_outlet_ids is not None:
        outlets_q = outlets_q.filter(Outlet.id.in_(allowed_outlet_ids))
    if outlet_id is not None:
        outlets_q = outlets_q.filter(Outlet.id == outlet_id)
    outlets = outlets_q.all()
    outlet_ids = [o.id for o in outlets]
    outlet_map = {o.id: o.name for o in outlets}
    if not outlet_ids:
        return []

    today = date.today()
    w_start = today - timedelta(days=30)
    prev_start = w_start - timedelta(days=30)
    risks: list[dict] = []

    def add(severity: str, dom: str, oid: Optional[int], title: str, reason: str, action: str):
        if domain and dom != domain:
            return
        risks.append({
            "severity": severity,
            "domain": dom,
            "outlet_id": oid,
            "outlet_name": outlet_map.get(oid, "Network-wide") if oid else "Network-wide",
            "title": title,
            "reason": reason,
            "recommended_action": action,
        })

    # 1. Sales & Outlet Health
    for o in outlets:
        health = compute_outlet_health_score(db, o.id)
        cur = _outlet_revenue(db, o.id, w_start, today + timedelta(days=1))
        prev = _outlet_revenue(db, o.id, prev_start, w_start)
        growth = round(((cur - prev) / prev) * 100, 1) if prev > 0 else 0.0

        if health < 50:
            add(
                "critical" if health < 35 else "high", "sales", o.id,
                f"Low outlet health at {o.name} ({health}/100)",
                f"Composite health score dropped to {health}/100 (30d revenue: ₹{cur:,.0f}, growth: {growth}%).",
                "Open root-cause analysis for this outlet and launch a corrective plan on its lowest sub-metrics.",
            )
        elif prev > 0 and growth < -10:
            add(
                "high" if growth < -20 else "medium", "sales", o.id,
                f"Revenue decline at {o.name} ({growth}%)",
                f"Revenue fell from ₹{prev:,.0f} to ₹{cur:,.0f} compared to the previous 30-day window.",
                "Review stockouts, staffing gaps, and local campaign activity for this location.",
            )

    # 2. Inventory risks
    low_inv = db.query(Inventory).filter(
        Inventory.outlet_id.in_(outlet_ids),
        Inventory.warehouse_status.in_(["out_of_stock", "low_stock"]),
    ).all()
    out_by_outlet: dict[int, list[str]] = {}
    low_by_outlet: dict[int, list[str]] = {}
    for row in low_inv:
        target = out_by_outlet if row.warehouse_status == "out_of_stock" else low_by_outlet
        target.setdefault(row.outlet_id, []).append(row.product.name)

    for oid, names in out_by_outlet.items():
        add(
            "critical", "inventory", oid,
            f"{len(names)} out-of-stock SKU(s) at {outlet_map[oid]}",
            f"Zero units remaining for: {', '.join(names[:4])}{'...' if len(names) > 4 else ''}.",
            "Create urgent reorder or inter-outlet stock transfer from an overstocked location.",
        )
    for oid, names in low_by_outlet.items():
        add(
            "high" if len(names) >= 3 else "medium", "inventory", oid,
            f"{len(names)} low-stock SKU(s) at {outlet_map[oid]}",
            f"Below reorder threshold: {', '.join(names[:4])}{'...' if len(names) > 4 else ''}.",
            "Review demand forecast and place supplier replenishment orders before stockout.",
        )

    soon = today + timedelta(days=7)
    expiring = db.query(InventoryBatch).join(Inventory, Inventory.id == InventoryBatch.inventory_id).filter(
        Inventory.outlet_id.in_(outlet_ids),
        InventoryBatch.expiry_date.isnot(None),
        InventoryBatch.expiry_date <= soon,
    ).all()
    if expiring:
        by_outlet: dict[int, int] = {}
        expired_by_outlet: dict[int, int] = {}
        for b in expiring:
            oid = b.inventory.outlet_id
            if b.expiry_date < today:
                expired_by_outlet[oid] = expired_by_outlet.get(oid, 0) + 1
            else:
                by_outlet[oid] = by_outlet.get(oid, 0) + 1
        for oid, cnt in expired_by_outlet.items():
            add(
                "critical", "inventory", oid,
                f"{cnt} expired batch(es) at {outlet_map[oid]}",
                f"{cnt} inventory batch(es) are past their expiry date and risk wastage or compliance violations.",
                "Quarantine expired stock immediately and update inventory counts.",
            )
        for oid, cnt in by_outlet.items():
            add(
                "high", "inventory", oid,
                f"{cnt} batch(es) expiring within 7 days at {outlet_map[oid]}",
                f"{cnt} batch(es) reach expiry on or before {soon.isoformat()}.",
                "Prioritize FIFO clearance or run a short-term markdown/promotion.",
            )

    # 3. Workforce risks
    since_30 = today - timedelta(days=30)
    for o in outlets:
        emps = db.query(Employee).filter(Employee.outlet_id == o.id, Employee.status == "active").all()
        if not emps:
            continue
        high_attrition = [e for e in emps if compute_employee_performance(db, e)["attrition_risk"] == "high"]
        if high_attrition:
            add(
                "high", "staff", o.id,
                f"Attrition risk for {len(high_attrition)} employee(s) at {o.name}",
                f"Declining attendance trend detected for {', '.join(e.full_name for e in high_attrition[:3])}.",
                "Conduct check-ins, review shift load balance, and plan backup staffing.",
            )

        emp_ids = [e.id for e in emps]
        total_att = db.query(func.count(Attendance.id)).filter(
            Attendance.employee_id.in_(emp_ids), Attendance.date >= since_30,
        ).scalar() or 0
        if total_att:
            present = db.query(func.count(Attendance.id)).filter(
                Attendance.employee_id.in_(emp_ids), Attendance.date >= since_30, Attendance.status == "present",
            ).scalar() or 0
            rate = round((present / total_att) * 100, 1)
            if rate < 75:
                add(
                    "high" if rate < 60 else "medium", "staff", o.id,
                    f"Staff attendance shortage at {o.name} ({rate}%)",
                    f"30-day attendance rate is {rate}% ({present}/{total_att} recorded shifts present).",
                    "Rebalance shifts across available staff and review pending leave requests.",
                )

    # 4. Marketing risks
    camp_q = db.query(MarketingCampaign).filter(MarketingCampaign.status == "active")
    if allowed_outlet_ids is not None:
        camp_q = camp_q.filter(MarketingCampaign.outlet_id.in_(outlet_ids) | MarketingCampaign.outlet_id.is_(None))
    else:
        camp_q = camp_q.filter(MarketingCampaign.outlet_id.in_(outlet_ids) | MarketingCampaign.outlet_id.is_(None))
    for c in camp_q.all():
        if float(c.ad_cost or 0) > 0 and c.roi_percent < 0:
            add(
                "high" if c.roi_percent < -25 else "medium", "marketing", c.outlet_id,
                f"Negative ROI campaign: {c.name} ({c.roi_percent}%)",
                f"Spent ₹{float(c.ad_cost):,.0f} on {c.channel} with ₹{float(c.revenue_generated):,.0f} attributed revenue.",
                "Pause or reallocate budget toward higher-performing channels.",
            )

    # 5. Audit & Compliance risks
    overdue = db.query(Audit).filter(
        Audit.outlet_id.in_(outlet_ids),
        Audit.status != "completed",
        Audit.scheduled_date < today,
    ).all()
    for a in overdue:
        days_late = (today - a.scheduled_date).days
        add(
            "critical" if days_late > 30 else "high", "audit", a.outlet_id,
            f"Overdue audit at {outlet_map[a.outlet_id]} ({days_late}d late)",
            f"Audit #{a.id} was scheduled for {a.scheduled_date.isoformat()} and remains {a.status}.",
            "Assign an auditor and complete the overdue compliance inspection immediately.",
        )

    unresolved_crit = (
        db.query(AuditReport, Audit)
        .join(Audit, Audit.id == AuditReport.audit_id)
        .filter(
            Audit.outlet_id.in_(outlet_ids),
            AuditReport.is_violation.is_(True),
            AuditReport.resolved.is_(False),
            AuditReport.severity.in_(["critical", "high"]),
        )
        .all()
    )
    crit_by_outlet: dict[int, int] = {}
    for rep, aud in unresolved_crit:
        crit_by_outlet[aud.outlet_id] = crit_by_outlet.get(aud.outlet_id, 0) + 1
    for oid, cnt in crit_by_outlet.items():
        add(
            "critical", "audit", oid,
            f"{cnt} unresolved high/critical violation(s) at {outlet_map[oid]}",
            f"{cnt} severe audit violation(s) remain open without recorded resolution.",
            "Verify corrective actions and close out findings with supporting evidence.",
        )

    risks.sort(key=lambda r: PRIORITY_ORDER.get(r["severity"], 9))
    return risks


def compute_root_cause_analysis(db: Session, outlet_id: int) -> dict:
    """
    Connects an outlet's composite health score breakdown to concrete supporting
    evidence from each module, ranking probable root causes and actions.
    """
    outlet = db.query(Outlet).filter(Outlet.id == outlet_id).first()
    if not outlet:
        return {}

    breakdown = compute_outlet_health_breakdown(db, outlet_id)
    today = date.today()
    w_start = today - timedelta(days=30)
    prev_start = w_start - timedelta(days=30)
    causes: list[dict] = []

    # Sales signal
    cur_rev = _outlet_revenue(db, outlet_id, w_start, today + timedelta(days=1))
    prev_rev = _outlet_revenue(db, outlet_id, prev_start, w_start)
    growth = round(((cur_rev - prev_rev) / prev_rev) * 100, 1) if prev_rev > 0 else 0.0
    if breakdown["sales_performance"] < 60:
        causes.append({
            "domain": "sales",
            "metric": "Sales Performance",
            "score": breakdown["sales_performance"],
            "severity": "critical" if breakdown["sales_performance"] < 40 else "high",
            "evidence": f"30-day revenue ₹{cur_rev:,.0f} vs ₹{prev_rev:,.0f} prior period ({growth}%).",
            "action": "Investigate traffic drivers, review top-selling SKU availability, and run a local promotion.",
        })

    # Inventory signal
    inv_rows = db.query(Inventory).filter(Inventory.outlet_id == outlet_id).all()
    oos = [r.product.name for r in inv_rows if r.warehouse_status == "out_of_stock"]
    low = [r.product.name for r in inv_rows if r.warehouse_status == "low_stock"]
    if breakdown["inventory_availability"] < 75 or oos:
        causes.append({
            "domain": "inventory",
            "metric": "Inventory Availability",
            "score": breakdown["inventory_availability"],
            "severity": "critical" if oos else "medium",
            "evidence": f"{len(oos)} out-of-stock ({', '.join(oos[:3]) or 'none'}) and {len(low)} low-stock SKU(s).",
            "action": "Prioritize replenishment or stock transfers for out-of-stock items to stop lost sales.",
        })

    # Staff signal
    emps = db.query(Employee).filter(Employee.outlet_id == outlet_id, Employee.status == "active").all()
    low_att_emps = []
    for e in emps:
        perf = compute_employee_performance(db, e)
        if perf["attendance_rate"] < 80 or perf["attrition_risk"] == "high":
            low_att_emps.append(f"{e.full_name} ({perf['attendance_rate']}%)")
    if breakdown["staff_productivity"] < 75 or low_att_emps:
        causes.append({
            "domain": "staff",
            "metric": "Staff Productivity",
            "score": breakdown["staff_productivity"],
            "severity": "high" if breakdown["staff_productivity"] < 60 else "medium",
            "evidence": f"{len(low_att_emps)} employee(s) below 80% attendance or at attrition risk: {', '.join(low_att_emps[:3]) or 'see attendance logs'}.",
            "action": "Review shift scheduling during peak hours and address absenteeism with outlet leadership.",
        })

    # Audit signal
    open_violations = (
        db.query(AuditReport)
        .join(Audit, Audit.id == AuditReport.audit_id)
        .filter(Audit.outlet_id == outlet_id, AuditReport.is_violation.is_(True), AuditReport.resolved.is_(False))
        .all()
    )
    overdue_audits = db.query(Audit).filter(
        Audit.outlet_id == outlet_id, Audit.status != "completed", Audit.scheduled_date < today,
    ).count()
    if breakdown["audit_compliance"] < 75 or open_violations or overdue_audits:
        causes.append({
            "domain": "audit",
            "metric": "Audit Compliance",
            "score": breakdown["audit_compliance"],
            "severity": "critical" if breakdown["audit_compliance"] < 55 or overdue_audits > 0 else "medium",
            "evidence": f"Avg compliance {breakdown['audit_compliance']}/100, {len(open_violations)} unresolved violation(s), {overdue_audits} overdue audit(s).",
            "action": "Resolve open violations with verified evidence and complete overdue audits.",
        })

    # Profit margin signal
    if breakdown["profit_margin"] < 50:
        causes.append({
            "domain": "finance",
            "metric": "Profit Margin",
            "score": breakdown["profit_margin"],
            "severity": "high" if breakdown["profit_margin"] < 35 else "medium",
            "evidence": f"Normalized profit margin score is {breakdown['profit_margin']}/100 over the last 30 days.",
            "action": "Audit discounting practices, supplier cost drift, and product mix toward higher-margin SKUs.",
        })

    # Sort weakest sub-metric / highest severity first
    causes.sort(key=lambda c: (PRIORITY_ORDER.get(c["severity"], 9), c["score"]))

    return {
        "outlet_id": outlet_id,
        "outlet_name": outlet.name,
        "health_breakdown": breakdown,
        "causes": causes,
        "primary_driver": causes[0]["metric"] if causes else "None — outlet performing well",
    }
