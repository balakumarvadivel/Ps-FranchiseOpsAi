from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, scoped_outlet_ids
from app.database import get_db
from app.models.user import User, Outlet
from app.models.sales import Sale
from app.models.inventory import Product, Inventory
from app.models.staff import Employee, Attendance
from app.models.marketing_audit import Audit, MarketingCampaign
from app.services.ai.health_score import compute_outlet_health_score, compute_outlet_health_breakdown
from app.services.ai.forecasting import linear_regression_forecast, evaluate_forecast_backtest
from app.services.ai.anomaly import zscore_anomalies
from app.services.ai.recommender import recommend_for_outlet, recommend_audit
from app.services.ai.nlg_summary import generate_executive_summary
from app.services.ai.intelligence import (
    compute_inventory_demand_forecast,
    compute_risk_predictions,
    compute_root_cause_analysis,
)

router = APIRouter(prefix="/api/v1/ai", tags=["AI Insights"])


@router.get("/outlets/{outlet_id}/health-score")
def outlet_health_score(outlet_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    outlet = db.query(Outlet).filter(Outlet.id == outlet_id).first()
    if not outlet:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Outlet not found")
    allowed = scoped_outlet_ids(current_user, db)
    if allowed is not None and outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
    return compute_outlet_health_breakdown(db, outlet_id)


@router.get("/forecast/revenue")
def forecast_revenue(
    outlet_id: int | None = None,
    range: str = Query("30D", pattern="^(7D|30D|90D)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """AI feature: Revenue Forecasting. Builds a daily history then projects forward."""
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id and allowed is not None and outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")

    history_days = {"7D": 30, "30D": 90, "90D": 180}[range]
    periods_ahead = {"7D": 7, "30D": 30, "90D": 90}[range]
    since = date.today() - timedelta(days=history_days)

    query = db.query(
        func.date_trunc("day", Sale.sale_date).label("day"),
        func.sum(Sale.total_amount).label("revenue"),
    ).filter(Sale.sale_date >= since)

    if allowed is not None:
        query = query.filter(Sale.outlet_id.in_(allowed))
    if outlet_id:
        query = query.filter(Sale.outlet_id == outlet_id)

    rows = query.group_by("day").order_by("day").all()
    history = [float(r.revenue) for r in rows]

    if not history:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not enough sales history to forecast")

    result = linear_regression_forecast(history, periods_ahead)
    result["range"] = range
    result["history_points"] = len(history)
    result["is_forecast"] = True
    result["backtest"] = evaluate_forecast_backtest(history, holdout=min(7, max(1, len(history) // 5)))
    return result


@router.get("/forecast/inventory-demand")
def forecast_inventory_demand(
    outlet_id: int | None = None,
    horizon_days: int = Query(14, ge=7, le=90),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """AI feature: Product-level inventory demand forecast & reorder recommendation."""
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id and allowed is not None and outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
    return compute_inventory_demand_forecast(
        db, allowed_outlet_ids=allowed, outlet_id=outlet_id, horizon_days=horizon_days
    )


@router.get("/risk-predictions")
def risk_predictions(
    outlet_id: int | None = None,
    domain: str | None = Query(None, pattern="^(sales|inventory|staff|marketing|audit)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """AI feature: Unified cross-domain risk register prioritized by severity."""
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id and allowed is not None and outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
    return compute_risk_predictions(db, allowed_outlet_ids=allowed, outlet_id=outlet_id, domain=domain)


@router.get("/root-cause/{outlet_id}")
def root_cause_analysis(
    outlet_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """AI feature: Cross-agent root-cause analysis connecting signals to corrective actions."""
    outlet = db.query(Outlet).filter(Outlet.id == outlet_id).first()
    if not outlet:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Outlet not found")
    allowed = scoped_outlet_ids(current_user, db)
    if allowed is not None and outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
    return compute_root_cause_analysis(db, outlet_id)


@router.get("/anomalies/sales")
def sales_anomalies(
    outlet_id: int | None = None,
    days: int = Query(60, ge=14, le=365),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    AI feature: Anomaly Detection. Flags days whose revenue is a statistical
    outlier (z-score > 2) versus the outlet's/network's recent daily revenue —
    useful for catching data-entry errors, fraud, or genuinely unusual days.
    """
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id and allowed is not None and outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")

    since = date.today() - timedelta(days=days)
    query = db.query(
        func.date_trunc("day", Sale.sale_date).label("day"),
        func.sum(Sale.total_amount).label("revenue"),
    ).filter(Sale.sale_date >= since)

    if allowed is not None:
        query = query.filter(Sale.outlet_id.in_(allowed))
    if outlet_id:
        query = query.filter(Sale.outlet_id == outlet_id)

    rows = query.group_by("day").order_by("day").all()
    if len(rows) < 5:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not enough daily history to detect anomalies (need 5+ days)")

    values = [float(r.revenue) for r in rows]
    flags = zscore_anomalies(values, threshold=2.0)

    anomalies = [
        {"date": rows[i].day.strftime("%Y-%m-%d"), "revenue": values[i]}
        for i in range(len(rows)) if flags[i]
    ]
    return {"days_analyzed": len(rows), "anomaly_count": len(anomalies), "anomalies": anomalies}


@router.get("/trend/profit")
def profit_trend(
    outlet_id: int | None = None,
    months: int = Query(12, ge=1, le=36),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Monthly revenue, cost, and profit — powers the Profit Trend chart."""
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id and allowed is not None and outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")

    since = date.today() - timedelta(days=months * 31)
    query = (
        db.query(
            func.date_trunc("month", Sale.sale_date).label("month"),
            func.sum(Sale.total_amount).label("revenue"),
            func.sum(Sale.quantity * Product.cost_price).label("cost"),
        )
        .join(Product, Product.id == Sale.product_id)
        .filter(Sale.sale_date >= since)
    )
    if allowed is not None:
        query = query.filter(Sale.outlet_id.in_(allowed))
    if outlet_id:
        query = query.filter(Sale.outlet_id == outlet_id)

    rows = query.group_by("month").order_by("month").all()
    return [
        {
            "label": r.month.strftime("%b %Y"),
            "revenue": float(r.revenue or 0),
            "cost": float(r.cost or 0),
            "profit": float(r.revenue or 0) - float(r.cost or 0),
        }
        for r in rows
    ]


@router.get("/recommendations")
def generate_recommendations(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """
    Business Recommendation Engine: pulls health scores + growth + overdue
    audits across all outlets in scope and returns prioritized recommendations.
    """
    allowed = scoped_outlet_ids(current_user, db)
    outlets_q = db.query(Outlet)
    if allowed is not None:
        outlets_q = outlets_q.filter(Outlet.id.in_(allowed))
    outlets = outlets_q.all()

    recs = []
    today = date.today()
    for outlet in outlets:
        health = compute_outlet_health_score(db, outlet.id)

        window_start = today - timedelta(days=30)
        prev_start = window_start - timedelta(days=30)
        current = db.query(func.coalesce(func.sum(Sale.total_amount), 0)).filter(
            Sale.outlet_id == outlet.id, Sale.sale_date >= window_start).scalar()
        previous = db.query(func.coalesce(func.sum(Sale.total_amount), 0)).filter(
            Sale.outlet_id == outlet.id, Sale.sale_date >= prev_start, Sale.sale_date < window_start).scalar()
        current, previous = float(current), float(previous)
        growth = round(((current - previous) / previous) * 100, 2) if previous else 0.0

        recs.extend(recommend_for_outlet(outlet.name, outlet.id, health, growth))

        overdue_audit = db.query(Audit).filter(
            Audit.outlet_id == outlet.id, Audit.status != "completed",
            Audit.scheduled_date < today,
        ).order_by(Audit.scheduled_date).first()
        if overdue_audit:
            days_overdue = (today - overdue_audit.scheduled_date).days
            recs.append(recommend_audit(outlet.name, outlet.id, days_overdue))

    priority_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    recs.sort(key=lambda r: priority_rank.get(r.priority, 9))
    return recs


@router.get("/executive-summary")
def executive_summary(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Franchise Intelligence Engine: cross-domain roll-up + NLG summary."""
    allowed = scoped_outlet_ids(current_user, db)
    outlets_q = db.query(Outlet)
    if allowed is not None:
        outlets_q = outlets_q.filter(Outlet.id.in_(allowed))
    outlets = outlets_q.all()
    if not outlets:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No outlets in scope")

    today = date.today()
    window_start = today - timedelta(days=30)
    prev_start = window_start - timedelta(days=30)

    outlet_ids = [o.id for o in outlets]
    current_rev = db.query(func.coalesce(func.sum(Sale.total_amount), 0)).filter(
        Sale.outlet_id.in_(outlet_ids), Sale.sale_date >= window_start).scalar()
    prev_rev = db.query(func.coalesce(func.sum(Sale.total_amount), 0)).filter(
        Sale.outlet_id.in_(outlet_ids), Sale.sale_date >= prev_start, Sale.sale_date < window_start).scalar()
    current_rev, prev_rev = float(current_rev), float(prev_rev)
    revenue_growth = round(((current_rev - prev_rev) / prev_rev) * 100, 2) if prev_rev else 0.0

    scored = [(o, compute_outlet_health_score(db, o.id)) for o in outlets]
    scored.sort(key=lambda pair: pair[1], reverse=True)
    best_outlet, best_health = scored[0]
    worst_outlet, worst_health = scored[-1]

    # Real growth % for the top-performing outlet (not its health score)
    best_cur = float(db.query(func.coalesce(func.sum(Sale.total_amount), 0)).filter(
        Sale.outlet_id == best_outlet.id, Sale.sale_date >= window_start).scalar() or 0)
    best_prev = float(db.query(func.coalesce(func.sum(Sale.total_amount), 0)).filter(
        Sale.outlet_id == best_outlet.id, Sale.sale_date >= prev_start, Sale.sale_date < window_start).scalar() or 0)
    best_growth = round(((best_cur - best_prev) / best_prev) * 100, 1) if best_prev else 0.0

    # Real profit margin % across the scoped network in the last 30 days
    cost_total = float(
        db.query(func.coalesce(func.sum(Sale.quantity * Product.cost_price), 0))
        .join(Product, Product.id == Sale.product_id)
        .filter(Sale.outlet_id.in_(outlet_ids), Sale.sale_date >= window_start)
        .scalar() or 0
    )
    profit_margin_pct = round(((current_rev - cost_total) / current_rev) * 100, 1) if current_rev > 0 else 0.0

    # Cross-domain summary metrics
    inventory_issues = db.query(func.count(Inventory.id)).filter(
        Inventory.outlet_id.in_(outlet_ids),
        Inventory.warehouse_status.in_(["low_stock", "out_of_stock"]),
    ).scalar() or 0

    emp_ids = [e.id for e in db.query(Employee.id).filter(Employee.outlet_id.in_(outlet_ids), Employee.status == "active").all()]
    avg_attendance = None
    if emp_ids:
        att_total = db.query(func.count(Attendance.id)).filter(
            Attendance.employee_id.in_(emp_ids), Attendance.date >= window_start,
        ).scalar() or 0
        if att_total:
            att_present = db.query(func.count(Attendance.id)).filter(
                Attendance.employee_id.in_(emp_ids), Attendance.date >= window_start, Attendance.status == "present",
            ).scalar() or 0
            avg_attendance = round((att_present / att_total) * 100, 1)

    avg_compliance = db.query(func.avg(Audit.compliance_score)).filter(
        Audit.outlet_id.in_(outlet_ids), Audit.status == "completed", Audit.compliance_score.isnot(None),
    ).scalar()
    avg_compliance = round(float(avg_compliance), 1) if avg_compliance is not None else None

    active_campaigns = db.query(func.count(MarketingCampaign.id)).filter(
        MarketingCampaign.status == "active",
        MarketingCampaign.outlet_id.in_(outlet_ids) | MarketingCampaign.outlet_id.is_(None),
    ).scalar() or 0

    critical_count = sum(1 for _, h in scored if h < 50)
    overall_health = round(sum(h for _, h in scored) / len(scored), 1)

    summary_text = generate_executive_summary(
        total_revenue=current_rev,
        revenue_growth_percent=revenue_growth,
        overall_health_score=overall_health,
        best_outlet_name=best_outlet.name,
        best_outlet_growth=best_growth,
        worst_outlet_name=worst_outlet.name,
        worst_outlet_health=worst_health,
        profit_margin_percent=profit_margin_pct,
        critical_outlet_count=critical_count,
    )

    return {
        "summary": summary_text,
        "total_revenue": current_rev,
        "revenue_growth_percent": revenue_growth,
        "profit_margin_percent": profit_margin_pct,
        "overall_health_score": overall_health,
        "best_outlet": {"id": best_outlet.id, "name": best_outlet.name, "health_score": best_health, "growth_percent": best_growth},
        "worst_outlet": {"id": worst_outlet.id, "name": worst_outlet.name, "health_score": worst_health},
        "critical_outlet_count": critical_count,
        "inventory_issues_count": int(inventory_issues),
        "avg_attendance_rate": avg_attendance,
        "avg_compliance_score": avg_compliance,
        "active_campaigns_count": int(active_campaigns),
    }
