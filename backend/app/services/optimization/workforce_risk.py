"""
Module 8.2 — Workforce Optimization, Operational Risk & Marketing Outlook
-------------------------------------------------------------------------
Fills the exact predictive gaps not already covered by Module 5 (which already
owns sales revenue & inventory demand forecasting, drift, and governance):

1. Workforce attendance rate forecasting with chronological train/test backtest
   comparing `exponential_smoothing_ses` vs `naive_last_period` baseline.
   Reuses `app.services.predictive.evaluation.compute_forecast_metrics`.
2. Demand-linked staffing capacity gap proxy (explicitly marked `estimated`).
3. Composite operational risk prediction (0..100, proportional renormalization
   over available signals — missing signals never count as zero risk!).
4. Outlet-specific marketing response outlook (strictly descriptive; explicitly
   returns `unavailable` if < 2 outlet-specific campaigns with spend exist).

Zero fabricated metrics; explicit insufficient-data states everywhere.
"""
import math
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.marketing_audit import MarketingCampaign
from app.models.operations import OperationalIncident
from app.models.predictive import (
    ForecastDriftEvent,
    InventoryRiskAssessment,
    SalesForecastPoint,
    SalesForecastRun,
)
from app.models.sales import Sale
from app.models.staff import Attendance, Employee, Payroll, Shift
from app.services.predictive.evaluation import compute_forecast_metrics

MODEL_VERSION_WORKFORCE = "workforce_ses_v1.0"
MIN_ATTENDANCE_DAYS = 7
MIN_BACKTEST_DAYS = 10
MIN_MARKETING_CAMPAIGNS = 2


def _ses_forecast(series: list[float], horizon: int, alpha: float = 0.35) -> tuple[list[float], list[float]]:
    """Simple exponential smoothing (level-only, zero leakage). Returns (fitted_in_sample, future)."""
    level = float(series[0])
    fitted = [level]
    for v in series[1:]:
        level = alpha * float(v) + (1.0 - alpha) * level
        fitted.append(level)
    return fitted, [max(0.0, min(100.0, round(level, 2)))] * horizon


def _naive_forecast(series: list[float], horizon: int) -> list[float]:
    last = max(0.0, min(100.0, float(series[-1])))
    return [round(last, 2)] * horizon


def backtest_attendance_series(
    values: list[float],
    holdout: int = 3,
    alpha: float = 0.35,
) -> dict[str, Any]:
    """
    Chronological train/test split (no future leakage). Compares SES against
    naive_last_period baseline using Module 5's `compute_forecast_metrics`.
    """
    n = len(values)
    if n < MIN_BACKTEST_DAYS or holdout < 1 or n - holdout < 5:
        return {
            "status": "insufficient_history",
            "reason": f"Requires at least {MIN_BACKTEST_DAYS} observed days for chronological backtest (got {n}).",
            "selected_model": "simple_exponential_smoothing",
            "ses_metrics": None,
            "baseline_metrics": None,
        }

    train = values[:-holdout]
    test = values[-holdout:]
    _, ses_pred = _ses_forecast(train, holdout, alpha=alpha)
    naive_pred = _naive_forecast(train, holdout)

    ses_m = compute_forecast_metrics(test, ses_pred)
    base_m = compute_forecast_metrics(test, naive_pred)

    selected = "simple_exponential_smoothing" if ses_m["mae"] <= base_m["mae"] else "naive_last_period"
    return {
        "status": "evaluated",
        "holdout_days": holdout,
        "train_days": len(train),
        "selected_model": selected,
        "ses_metrics": ses_m,
        "baseline_metrics": base_m,
        "beats_baseline": ses_m["mae"] < base_m["mae"],
    }


def forecast_workforce_for_outlet(
    db: Session,
    outlet_id: int,
    *,
    lookback_days: int = 30,
    horizon_days: int = 14,
    as_of: Optional[date] = None,
) -> dict[str, Any]:
    """Real attendance forecast + backtest + demand-linked staffing estimate."""
    end_d = as_of or date.today()
    start_d = end_d - timedelta(days=lookback_days - 1)

    active_emps = db.query(Employee).filter(Employee.outlet_id == outlet_id, Employee.status == "active").all()
    emp_ids = [e.id for e in active_emps]
    active_headcount = len(emp_ids)

    if not emp_ids:
        return {
            "outlet_id": outlet_id,
            "status": "insufficient_data",
            "reason": "No active employees found for this outlet.",
            "model_identifier": MODEL_VERSION_WORKFORCE,
            "active_headcount": 0,
            "observed_days": 0,
            "forecast_points": [],
            "backtest": None,
            "staffing_gap": {"availability": "unavailable", "reason": "no_active_employees"},
            "shift_risk": {"availability": "unavailable", "reason": "no_active_employees"},
        }

    # Daily attendance rate series (chronological)
    att_rows = (
        db.query(Attendance.date, Attendance.status, func.count(Attendance.id))
        .filter(Attendance.employee_id.in_(emp_ids), Attendance.date >= start_d, Attendance.date <= end_d)
        .group_by(Attendance.date, Attendance.status)
        .all()
    )
    daily: dict[date, dict[str, int]] = {}
    for d, st, cnt in att_rows:
        bucket = daily.setdefault(d, {"total": 0, "present": 0})
        bucket["total"] += int(cnt)
        if st == "present":
            bucket["present"] += int(cnt)

    dates_sorted = sorted(daily.keys())
    series = [round((daily[d]["present"] / daily[d]["total"]) * 100.0, 2) for d in dates_sorted if daily[d]["total"] > 0]
    dates_valid = [d for d in dates_sorted if daily[d]["total"] > 0]

    # Shift completion / missed rate
    shift_rows = (
        db.query(Shift.status, func.count(Shift.id))
        .filter(Shift.employee_id.in_(emp_ids), Shift.shift_date >= start_d, Shift.shift_date <= end_d)
        .group_by(Shift.status)
        .all()
    )
    shift_total = sum(int(c) for _, c in shift_rows)
    if shift_total > 0:
        completed = sum(int(c) for st, c in shift_rows if st == "completed")
        missed = sum(int(c) for st, c in shift_rows if st == "missed")
        shift_risk = {
            "availability": "available",
            "observation_kind": "observed",
            "shift_count": shift_total,
            "completion_rate_pct": round((completed / shift_total) * 100.0, 2),
            "missed_rate_pct": round((missed / shift_total) * 100.0, 2),
        }
    else:
        shift_risk = {"availability": "unavailable", "reason": "no_shifts_in_window"}

    # Payroll snapshot (for context only, no fabricated wage assumptions)
    pr_total = float(
        db.query(func.coalesce(func.sum(Payroll.net_pay), 0))
        .filter(Payroll.employee_id.in_(emp_ids), Payroll.month >= start_d.replace(day=1), Payroll.month <= end_d)
        .scalar()
        or 0
    )

    # Demand-linked staffing capacity gap proxy (links M5 SalesForecastRun if available)
    start_dt = datetime.combine(start_d, time.min, tzinfo=timezone.utc)
    end_dt = datetime.combine(end_d + timedelta(days=1), time.min, tzinfo=timezone.utc)
    obs_rev = float(
        db.query(func.coalesce(func.sum(Sale.total_amount), 0))
        .filter(Sale.outlet_id == outlet_id, Sale.sale_date >= start_dt, Sale.sale_date < end_dt)
        .scalar()
        or 0
    )
    latest_sf = (
        db.query(SalesForecastRun)
        .filter(SalesForecastRun.outlet_id == outlet_id, SalesForecastRun.status == "completed")
        .order_by(SalesForecastRun.created_at.desc(), SalesForecastRun.id.desc())
        .first()
    )
    if obs_rev > 0 and active_headcount > 0 and latest_sf is not None:
        sf_pts = (
            db.query(SalesForecastPoint.predicted_sales)
            .filter(SalesForecastPoint.forecast_run_id == latest_sf.id)
            .all()
        )
        if sf_pts:
            avg_pred_daily = sum(float(p[0]) for p in sf_pts) / len(sf_pts)
            obs_daily = obs_rev / max(1, lookback_days)
            rev_per_emp_day = obs_daily / active_headcount
            if rev_per_emp_day > 0:
                implied_hc = avg_pred_daily / rev_per_emp_day
                staffing_gap = {
                    "availability": "available",
                    "observation_kind": "estimated",
                    "active_headcount": active_headcount,
                    "observed_avg_daily_revenue": round(obs_daily, 2),
                    "predicted_avg_daily_revenue": round(avg_pred_daily, 2),
                    "revenue_per_employee_day": round(rev_per_emp_day, 2),
                    "implied_headcount": round(implied_hc, 2),
                    "headcount_delta": round(implied_hc - active_headcount, 2),
                    "source_sales_forecast_run_id": latest_sf.id,
                    "assumption": "Assumes constant historical revenue-per-active-employee ratio; advisory only.",
                }
            else:
                staffing_gap = {"availability": "unavailable", "reason": "zero_revenue_per_employee"}
        else:
            staffing_gap = {"availability": "unavailable", "reason": "sales_forecast_has_no_points"}
    else:
        reason = "no_completed_sales_forecast" if latest_sf is None else "insufficient_sales_history"
        staffing_gap = {"availability": "unavailable", "reason": reason}

    if len(series) < MIN_ATTENDANCE_DAYS:
        return {
            "outlet_id": outlet_id,
            "status": "insufficient_data",
            "reason": f"Only {len(series)} observed attendance day(s); requires >= {MIN_ATTENDANCE_DAYS}.",
            "model_identifier": MODEL_VERSION_WORKFORCE,
            "active_headcount": active_headcount,
            "observed_days": len(series),
            "observed_avg_attendance_pct": round(sum(series) / len(series), 2) if series else None,
            "observed_history": [{"date": d.isoformat(), "attendance_rate_pct": v} for d, v in zip(dates_valid, series)],
            "forecast_points": [],
            "backtest": None,
            "shift_risk": shift_risk,
            "staffing_gap": staffing_gap,
            "payroll_total_in_window": round(pr_total, 2) if pr_total > 0 else None,
        }

    holdout = min(5, max(2, len(series) // 5))
    bt = backtest_attendance_series(series, holdout=holdout)
    selected = bt["selected_model"]

    if selected == "simple_exponential_smoothing":
        fitted, preds = _ses_forecast(series, horizon_days)
        resids = [a - f for a, f in zip(series[1:], fitted[:-1])]
    else:
        preds = _naive_forecast(series, horizon_days)
        resids = [series[i] - series[i - 1] for i in range(1, len(series))]

    r_std = math.sqrt(sum(r * r for r in resids) / max(1, len(resids) - 1)) if resids else 0.0
    band = 1.28 * r_std  # ~80% empirical residual band

    forecast_points = []
    for step, pv in enumerate(preds, start=1):
        fd = end_d + timedelta(days=step)
        forecast_points.append({
            "date": fd.isoformat(),
            "predicted_attendance_pct": round(pv, 2),
            "lower_bound_pct": round(max(0.0, pv - band), 2),
            "upper_bound_pct": round(min(100.0, pv + band), 2),
            "observation_kind": "predicted",
        })

    return {
        "outlet_id": outlet_id,
        "status": "forecasted",
        "model_identifier": MODEL_VERSION_WORKFORCE,
        "selected_model": selected,
        "active_headcount": active_headcount,
        "observed_days": len(series),
        "observed_avg_attendance_pct": round(sum(series) / len(series), 2),
        "predicted_avg_attendance_pct": round(sum(preds) / len(preds), 2),
        "empirical_band_half_width": round(band, 2),
        "observed_history": [{"date": d.isoformat(), "attendance_rate_pct": v} for d, v in zip(dates_valid, series)],
        "forecast_points": forecast_points,
        "backtest": bt,
        "shift_risk": shift_risk,
        "staffing_gap": staffing_gap,
        "payroll_total_in_window": round(pr_total, 2) if pr_total > 0 else None,
        "uncertainty_note": "Empirical ~80% residual interval derived from historical daily attendance; not a guaranteed future bound.",
    }


def predict_marketing_outlook(
    db: Session,
    outlet_id: int,
    *,
    lookback_days: int = 90,
    as_of: Optional[date] = None,
) -> dict[str, Any]:
    """
    Strictly descriptive marketing efficiency outlook from outlet-specific
    campaigns (excludes network-wide NULL outlet_id campaigns). Returns explicit
    `unavailable` when fewer than 2 campaigns with positive spend exist.
    """
    end_d = as_of or date.today()
    start_d = end_d - timedelta(days=lookback_days - 1)
    camps = (
        db.query(MarketingCampaign)
        .filter(
            MarketingCampaign.outlet_id == outlet_id,
            MarketingCampaign.start_date <= end_d,
            (MarketingCampaign.end_date.is_(None)) | (MarketingCampaign.end_date >= start_d),
            MarketingCampaign.ad_cost > 0,
        )
        .all()
    )
    if len(camps) < MIN_MARKETING_CAMPAIGNS:
        return {
            "outlet_id": outlet_id,
            "availability": "unavailable",
            "reason": f"Requires >= {MIN_MARKETING_CAMPAIGNS} outlet-specific campaigns with positive ad spend (found {len(camps)}).",
            "campaign_count": len(camps),
            "expected_roi_pct": None,
            "roi_range_pct": None,
        }
    rois = sorted([((float(c.revenue_generated or 0) - float(c.ad_cost)) / float(c.ad_cost)) * 100.0 for c in camps])
    total_spend = sum(float(c.ad_cost) for c in camps)
    total_rev = sum(float(c.revenue_generated or 0) for c in camps)
    total_leads = sum(int(c.leads or 0) for c in camps)
    total_convs = sum(int(c.conversions or 0) for c in camps)
    return {
        "outlet_id": outlet_id,
        "availability": "available",
        "observation_kind": "descriptive_outlook",
        "campaign_count": len(camps),
        "total_ad_cost": round(total_spend, 2),
        "total_revenue_attributed": round(total_rev, 2),
        "blended_roi_pct": round(((total_rev - total_spend) / total_spend) * 100.0, 2),
        "roi_range_pct": {"min": round(rois[0], 2), "max": round(rois[-1], 2)},
        "conversion_rate_pct": round((total_convs / total_leads) * 100.0, 2) if total_leads > 0 else None,
        "uncertainty_note": "Descriptive historical range only; not a causal sales-lift model. Network-wide campaigns excluded.",
    }


def compute_operational_risk(
    db: Session,
    outlet_id: int,
    *,
    workforce: dict[str, Any],
    lookback_days: int = 30,
    as_of: Optional[date] = None,
) -> dict[str, Any]:
    """
    Transparent, composite 0..100 operational risk prediction.
    Renormalizes weights over AVAILABLE signals only (missing signals never mask risk as 0).
    """
    end_d = as_of or date.today()
    start_d = end_d - timedelta(days=lookback_days - 1)
    prev_start = start_d - timedelta(days=lookback_days)
    start_dt = datetime.combine(start_d, time.min, tzinfo=timezone.utc)
    end_dt = datetime.combine(end_d + timedelta(days=1), time.min, tzinfo=timezone.utc)
    prev_dt = datetime.combine(prev_start, time.min, tzinfo=timezone.utc)

    signals: list[dict[str, Any]] = []

    # 1. Revenue decline signal (weight 0.30) — reuses M5 SalesForecastRun
    obs_rev = float(
        db.query(func.coalesce(func.sum(Sale.total_amount), 0))
        .filter(Sale.outlet_id == outlet_id, Sale.sale_date >= start_dt, Sale.sale_date < end_dt)
        .scalar()
        or 0
    )
    latest_sf = (
        db.query(SalesForecastRun)
        .filter(SalesForecastRun.outlet_id == outlet_id, SalesForecastRun.status == "completed")
        .order_by(SalesForecastRun.created_at.desc(), SalesForecastRun.id.desc())
        .first()
    )
    if obs_rev > 0 and latest_sf is not None:
        pts = db.query(SalesForecastPoint.predicted_sales).filter(SalesForecastPoint.forecast_run_id == latest_sf.id).all()
        if pts:
            obs_daily = obs_rev / max(1, lookback_days)
            pred_daily = sum(float(p[0]) for p in pts) / len(pts)
            pct_change = ((pred_daily - obs_daily) / obs_daily) * 100.0
            # Map: >=0% -> 10, -25% -> 85, -35%+ -> 100
            r_score = max(0.0, min(100.0, 10.0 + max(0.0, -pct_change) * 3.0))
            signals.append({
                "signal": "predicted_revenue_decline",
                "weight": 0.30,
                "availability": "available",
                "risk_score": round(r_score, 2),
                "evidence": f"Predicted daily {pred_daily:.2f} vs observed {obs_daily:.2f} ({pct_change:+.1f}%)",
                "source_ref": f"sales_forecast_run:{latest_sf.id}",
            })
        else:
            signals.append({"signal": "predicted_revenue_decline", "weight": 0.30, "availability": "unavailable", "risk_score": None, "reason": "no_forecast_points"})
    else:
        signals.append({"signal": "predicted_revenue_decline", "weight": 0.30, "availability": "unavailable", "risk_score": None, "reason": "missing_sales_or_forecast"})

    # 2. Inventory stockout risk signal (weight 0.25) — reuses M5 InventoryRiskAssessment
    inv_risks = (
        db.query(InventoryRiskAssessment.stockout_risk_category, func.count(InventoryRiskAssessment.id))
        .filter(InventoryRiskAssessment.outlet_id == outlet_id)
        .group_by(InventoryRiskAssessment.stockout_risk_category)
        .all()
    )
    inv_total = sum(int(c) for _, c in inv_risks)
    if inv_total > 0:
        sev_map = {"critical": 100.0, "high": 75.0, "medium": 45.0, "low": 15.0, "unknown": 40.0}
        w_sum = sum(sev_map.get(lvl, 40.0) * int(c) for lvl, c in inv_risks)
        signals.append({
            "signal": "inventory_stockout_risk",
            "weight": 0.25,
            "availability": "available",
            "risk_score": round(w_sum / inv_total, 2),
            "evidence": f"{inv_total} SKU risk assessment(s): { {l: int(c) for l, c in inv_risks} }",
            "source_ref": "inventory_risk_assessments",
        })
    else:
        signals.append({"signal": "inventory_stockout_risk", "weight": 0.25, "availability": "unavailable", "risk_score": None, "reason": "no_inventory_risk_assessments"})

    # 3. Workforce attendance/shift shortage risk (weight 0.20)
    pred_att = workforce.get("predicted_avg_attendance_pct")
    obs_att = workforce.get("observed_avg_attendance_pct")
    att_val = pred_att if pred_att is not None else obs_att
    if att_val is not None:
        wf_risk = max(0.0, min(100.0, (100.0 - float(att_val)) * 2.5))
        signals.append({
            "signal": "workforce_shortage_risk",
            "weight": 0.20,
            "availability": "available",
            "risk_score": round(wf_risk, 2),
            "evidence": f"{'Predicted' if pred_att is not None else 'Observed'} avg attendance: {att_val:.1f}%",
            "source_ref": workforce.get("model_identifier"),
        })
    else:
        signals.append({"signal": "workforce_shortage_risk", "weight": 0.20, "availability": "unavailable", "risk_score": None, "reason": "no_attendance_data"})

    # 4. Operational incident pattern (weight 0.15)
    cur_inc = int(
        db.query(func.count(OperationalIncident.id))
        .filter(OperationalIncident.outlet_id == outlet_id, OperationalIncident.created_at >= start_dt, OperationalIncident.created_at < end_dt)
        .scalar()
        or 0
    )
    prev_inc = int(
        db.query(func.count(OperationalIncident.id))
        .filter(OperationalIncident.outlet_id == outlet_id, OperationalIncident.created_at >= prev_dt, OperationalIncident.created_at < start_dt)
        .scalar()
        or 0
    )
    inc_score = max(0.0, min(100.0, cur_inc * 20.0 + (20.0 if cur_inc > prev_inc and prev_inc > 0 else 0.0)))
    signals.append({
        "signal": "repeated_incident_pattern",
        "weight": 0.15,
        "availability": "available",
        "risk_score": round(inc_score, 2),
        "evidence": f"{cur_inc} incident(s) in current window vs {prev_inc} in prior window",
        "source_ref": "operational_incidents",
    })

    # 5. Forecast drift warning signal (weight 0.10) — reuses M5 ForecastDriftEvent
    drift_cnt = int(
        db.query(func.count(ForecastDriftEvent.id))
        .filter(ForecastDriftEvent.outlet_id == outlet_id, ForecastDriftEvent.status == "active")
        .scalar()
        or 0
    )
    signals.append({
        "signal": "open_forecast_drift",
        "weight": 0.10,
        "availability": "available",
        "risk_score": round(min(100.0, drift_cnt * 45.0), 2),
        "evidence": f"{drift_cnt} open forecast drift event(s)",
        "source_ref": "forecast_drift_events",
    })

    avail = [s for s in signals if s["availability"] == "available" and s["risk_score"] is not None]
    total_w = sum(s["weight"] for s in signals)
    avail_w = sum(s["weight"] for s in avail)
    completeness = round((avail_w / total_w) * 100.0, 2) if total_w > 0 else 0.0

    if not avail:
        return {
            "outlet_id": outlet_id,
            "composite_risk_score": None,
            "risk_level": "UNKNOWN",
            "data_completeness": 0.0,
            "signals": signals,
        }

    score = round(sum(s["risk_score"] * s["weight"] for s in avail) / avail_w, 2)
    if score >= 75.0:
        level = "CRITICAL"
    elif score >= 55.0:
        level = "HIGH"
    elif score >= 30.0:
        level = "MEDIUM"
    else:
        level = "LOW"

    return {
        "outlet_id": outlet_id,
        "composite_risk_score": score,
        "risk_level": level,
        "data_completeness": completeness,
        "signals": signals,
    }
