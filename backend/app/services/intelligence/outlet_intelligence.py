"""
Phase 4.8.2 Intelligent Outlet Performance Analytics
-----------------------------------------------------
Deterministic, statistically grounded outlet diagnostics built on live DB rows:
- Trailing window revenue, growth%, transaction counts, avg order value
- Daily sales consistency (std dev, CV) & rolling 7-day average
- OLS linear trend slope & R^2 (computed only when >= 5 active days exist)
- Robust anomaly detection (Z-score + IQR; never flags insufficient data)
- Composite health score breakdown (reuses `compute_outlet_health_breakdown`)
- Scoped peer outlet comparison (no cross-outlet leakage)
- Investigation finding + evidence writer & recommendation persistence
"""
import math
import statistics
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.ai import Recommendation
from app.models.governance import RecommendationSource
from app.models.intelligence import AgentFinding, AgentInvestigation
from app.models.sales import Sale
from app.models.user import Outlet
from app.services.ai.anomaly import iqr_anomalies, zscore_anomalies
from app.services.ai.health_score import compute_outlet_health_breakdown
from app.services.audit_trail import record_audit_event
from app.services.intelligence.context import record_finding

MIN_DAYS_FOR_ANOMALY = 5
MIN_DAYS_FOR_TREND = 5


def _ols_trend(series: list[float]) -> dict[str, Any]:
    n = len(series)
    if n < MIN_DAYS_FOR_TREND:
        return {"sufficient_data": False, "slope_per_day": None, "r_squared": None, "direction": "insufficient_data"}
    xs = list(range(n))
    mean_x = (n - 1) / 2.0
    mean_y = sum(series) / n
    ss_xx = sum((x - mean_x) ** 2 for x in xs)
    if ss_xx == 0:
        return {"sufficient_data": False, "slope_per_day": None, "r_squared": None, "direction": "flat"}
    ss_xy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, series))
    slope = ss_xy / ss_xx
    intercept = mean_y - slope * mean_x
    ss_tot = sum((y - mean_y) ** 2 for y in series)
    ss_res = sum((y - (intercept + slope * x)) ** 2 for x, y in zip(xs, series))
    r2 = 1.0 - (ss_res / ss_tot) if ss_tot > 0 else 0.0
    rel_slope = (slope / mean_y * 100) if mean_y > 0 else 0.0
    if rel_slope > 1.0:
        direction = "upward"
    elif rel_slope < -1.0:
        direction = "downward"
    else:
        direction = "stable"
    return {
        "sufficient_data": True,
        "slope_per_day": round(slope, 2),
        "r_squared": round(max(0.0, min(1.0, r2)), 4),
        "direction": direction,
    }


def analyze_outlet_performance(
    db: Session,
    outlet_id: int,
    *,
    window_days: int = 30,
    allowed_outlet_ids: Optional[list[int]] = None,
) -> dict[str, Any]:
    if allowed_outlet_ids is not None and outlet_id not in allowed_outlet_ids:
        raise PermissionError("Not authorized to analyze this outlet.")
    outlet = db.query(Outlet).filter(Outlet.id == outlet_id).first()
    if not outlet:
        raise ValueError(f"Outlet #{outlet_id} not found.")

    window_days = max(7, min(180, int(window_days)))
    today = date.today()
    cur_start = today - timedelta(days=window_days)
    prev_start = cur_start - timedelta(days=window_days)

    cur_rows = (
        db.query(Sale.id, Sale.sale_date, Sale.total_amount, Sale.quantity)
        .filter(Sale.outlet_id == outlet_id, Sale.sale_date >= cur_start)
        .all()
    )
    prev_rev = float(
        db.query(func.coalesce(func.sum(Sale.total_amount), 0))
        .filter(Sale.outlet_id == outlet_id, Sale.sale_date >= prev_start, Sale.sale_date < cur_start)
        .scalar() or 0
    )

    daily_map: dict[date, float] = {}
    sale_ids: list[int] = []
    cur_rev = 0.0
    total_units = 0
    for r in cur_rows:
        d = r.sale_date.date() if hasattr(r.sale_date, "date") else r.sale_date
        amt = float(r.total_amount or 0)
        daily_map[d] = daily_map.get(d, 0.0) + amt
        cur_rev += amt
        total_units += int(r.quantity or 0)
        sale_ids.append(r.id)

    tx_count = len(cur_rows)
    aov = round(cur_rev / tx_count, 2) if tx_count > 0 else None
    growth_pct = round(((cur_rev - prev_rev) / prev_rev) * 100, 2) if prev_rev > 0 else None

    # Dense daily series only across observed period
    active_days = len(daily_map)
    series_dates = [cur_start + timedelta(days=i) for i in range(window_days + 1)]
    daily_series = [round(daily_map.get(d, 0.0), 2) for d in series_dates]
    active_values = [daily_map[d] for d in sorted(daily_map)]

    rolling_7d = []
    for i in range(len(daily_series)):
        chunk = daily_series[max(0, i - 6): i + 1]
        rolling_7d.append({
            "date": series_dates[i].isoformat(),
            "revenue": daily_series[i],
            "rolling_7d_avg": round(sum(chunk) / len(chunk), 2),
        })

    if active_days >= 2:
        mean_daily = statistics.mean(active_values)
        stdev_daily = statistics.pstdev(active_values)
        cv = round((stdev_daily / mean_daily) * 100, 1) if mean_daily > 0 else None
    else:
        mean_daily = active_values[0] if active_values else 0.0
        stdev_daily = None
        cv = None

    trend = _ols_trend(active_values)

    anomalies: list[dict[str, Any]] = []
    if active_days >= MIN_DAYS_FOR_ANOMALY:
        sorted_dates = sorted(daily_map)
        z_flags = zscore_anomalies(active_values, threshold=2.0)
        iqr_flags = iqr_anomalies(active_values)
        mean_a = statistics.mean(active_values)
        std_a = statistics.pstdev(active_values) or 1e-9
        for d, val, zf, iqrf in zip(sorted_dates, active_values, z_flags, iqr_flags):
            if zf or iqrf:
                z = round((val - mean_a) / std_a, 2)
                anomalies.append({
                    "date": d.isoformat(),
                    "revenue": round(val, 2),
                    "z_score": z,
                    "methods": [m for m, flag in (("zscore", zf), ("iqr", iqrf)) if flag],
                    "direction": "spike" if val > mean_a else "drop",
                })

    health_breakdown = compute_outlet_health_breakdown(db, outlet_id)
    health_overall = float(health_breakdown["overall"])
    data_completeness = round(min(100.0, (active_days / window_days) * 100.0), 1) if window_days else 0.0

    # Peer comparison strictly within caller's authorized scope
    peer_q = db.query(Outlet)
    if allowed_outlet_ids is not None:
        peer_q = peer_q.filter(Outlet.id.in_(allowed_outlet_ids))
    peers = peer_q.all()
    peer_revs = []
    for p in peers:
        pr = float(
            db.query(func.coalesce(func.sum(Sale.total_amount), 0))
            .filter(Sale.outlet_id == p.id, Sale.sale_date >= cur_start)
            .scalar() or 0
        )
        peer_revs.append((p.id, pr))
    peer_avg_rev = round(sum(r for _, r in peer_revs) / len(peer_revs), 2) if peer_revs else None
    rev_vs_peer_pct = (
        round(((cur_rev - peer_avg_rev) / peer_avg_rev) * 100, 1)
        if peer_avg_rev and peer_avg_rev > 0 else None
    )

    risk_indicators: list[str] = []
    if health_overall < 50:
        risk_indicators.append("low_health_score")
    if growth_pct is not None and growth_pct < -10:
        risk_indicators.append("revenue_decline")
    if trend["direction"] == "downward":
        risk_indicators.append("negative_revenue_trend")
    if any(a["direction"] == "drop" for a in anomalies):
        risk_indicators.append("revenue_drop_anomaly")
    if cv is not None and cv > 60:
        risk_indicators.append("high_sales_volatility")
    if active_days < MIN_DAYS_FOR_ANOMALY:
        risk_indicators.append("insufficient_history")

    return {
        "outlet_id": outlet.id,
        "outlet_name": outlet.name,
        "region": outlet.region,
        "window_days": window_days,
        "revenue_current": round(cur_rev, 2),
        "revenue_previous": round(prev_rev, 2),
        "growth_percent": growth_pct,
        "transaction_count": tx_count,
        "total_units_sold": total_units,
        "average_order_value": aov,
        "active_sale_days": active_days,
        "mean_daily_revenue": round(mean_daily, 2),
        "stdev_daily_revenue": round(stdev_daily, 2) if stdev_daily is not None else None,
        "sales_volatility_cv_pct": cv,
        "trend": trend,
        "anomalies": anomalies,
        "anomaly_detection_eligible": active_days >= MIN_DAYS_FOR_ANOMALY,
        "daily_trend": rolling_7d[-30:],
        "health_breakdown": health_breakdown,
        "peer_comparison": {
            "peer_count": len(peer_revs),
            "peer_avg_revenue": peer_avg_rev,
            "variance_vs_peer_pct": rev_vs_peer_pct,
        },
        "risk_indicators": risk_indicators,
        "data_completeness": data_completeness,
        "source_sale_ids_sample": sale_ids[:30],
        "analysis_method": "statistical_analysis",
    }


def collect_outlet_findings_for_investigation(
    db: Session,
    inv: AgentInvestigation,
    outlet_id: int,
    *,
    task_id: Optional[int] = None,
    execution_id: Optional[int] = None,
    window_days: int = 30,
    allowed_outlet_ids: Optional[list[int]] = None,
    create_recommendation: bool = False,
) -> tuple[list[AgentFinding], dict[str, Any]]:
    diag = analyze_outlet_performance(
        db, outlet_id, window_days=window_days, allowed_outlet_ids=allowed_outlet_ids,
    )
    findings: list[AgentFinding] = []
    health = float(diag["health_breakdown"]["overall"])
    growth = diag["growth_percent"]
    anomalies = diag["anomalies"]

    if health < 50 or (growth is not None and growth < -10) or diag["trend"]["direction"] == "downward":
        sev = "critical" if health < 35 else "high" if (health < 50 or (growth is not None and growth < -20)) else "medium"
        summary = (
            f"{diag['outlet_name']} health {health}/100, revenue ₹{diag['revenue_current']:,.0f}"
            f"{f' ({growth}% vs prior {window_days}d)' if growth is not None else ' (no prior period baseline)'}, "
            f"trend={diag['trend']['direction']}, volatility CV={diag['sales_volatility_cv_pct']}%."
        )
        hypotheses = [
            "Revenue decline may be associated with stockouts, reduced staffing coverage, or underperforming promotions — verify via cross-agent investigation.",
        ]
        if diag["data_completeness"] < 40:
            hypotheses.append("Data completeness is low; confirm POS feed coverage before drawing conclusions.")

        conf = None
        conf_kind = "none"
        if diag["trend"]["sufficient_data"] and diag["trend"]["r_squared"] is not None:
            conf = round(diag["trend"]["r_squared"] * 100.0, 2)
            conf_kind = "statistical"

        finding, _ = record_finding(
            db, inv,
            agent_key="outlet_performance",
            domain="sales",
            finding_type="outlet_performance_deterioration",
            severity=sev,
            summary=summary,
            analysis_method="statistical_analysis",
            outlet_id=outlet_id,
            task_id=task_id,
            execution_id=execution_id,
            metrics={
                "revenue_current": diag["revenue_current"],
                "revenue_previous": diag["revenue_previous"],
                "growth_percent": growth,
                "health_score": health,
                "trend_direction": diag["trend"]["direction"],
                "trend_slope_per_day": diag["trend"]["slope_per_day"],
                "sales_volatility_cv_pct": diag["sales_volatility_cv_pct"],
                "transaction_count": diag["transaction_count"],
                "average_order_value": diag["average_order_value"],
            },
            evidence_items=[
                {
                    "source_table": "sales",
                    "source_record_ids": diag["source_sale_ids_sample"],
                    "metric_name": f"revenue_{window_days}d",
                    "metric_value": diag["revenue_current"],
                    "calculation_method": "sum(sales.total_amount)",
                },
                {
                    "source_table": "outlets",
                    "source_record_ids": [outlet_id],
                    "metric_name": "composite_health_score",
                    "metric_value": diag["health_breakdown"],
                    "calculation_method": "weighted_5_factor_health_score",
                },
            ],
            hypotheses=hypotheses,
            confidence=conf,
            confidence_kind=conf_kind,
            data_completeness=diag["data_completeness"],
        )
        findings.append(finding)

        if create_recommendation:
            existing = (
                db.query(Recommendation)
                .filter(
                    Recommendation.outlet_id == outlet_id,
                    Recommendation.source_agent == "outlet_performance",
                    Recommendation.status.in_(["open", "proposed", "accepted", "in_progress"]),
                    Recommendation.correlation_id == inv.correlation_id,
                )
                .first()
            )
            if not existing:
                now = datetime.now(timezone.utc)
                rec = Recommendation(
                    outlet_id=outlet_id,
                    title=f"Performance recovery review for {diag['outlet_name']}",
                    description=(
                        f"Problem: {summary}\n"
                        f"Evidence: {diag['transaction_count']} sale(s) over {diag['active_sale_days']} active day(s); "
                        f"health breakdown {diag['health_breakdown']}.\n"
                        f"Assumptions: Based solely on recorded POS/sales history; excludes unrecorded offline events.\n"
                        f"Next step: Coordinate inventory, workforce, and marketing review before executing interventions."
                    ),
                    priority=sev,
                    severity=sev,
                    category="finance",
                    status="open",
                    source_agent="outlet_performance",
                    source_execution_id=execution_id,
                    correlation_id=inv.correlation_id,
                    analysis_method="statistical_analysis",
                    confidence=finding.confidence,
                    expected_impact="Stabilizes revenue variance and addresses primary health-score drag (non-guaranteed).",
                    risk_class="approval_required",
                    recommended_action_type="outlet_recovery_plan",
                    evidence_json={
                        "investigation_id": inv.investigation_id,
                        "finding_id": finding.finding_id,
                        "metrics": finding.metrics_json,
                        "data_completeness": diag["data_completeness"],
                    },
                    review_at=now + timedelta(days=3),
                    expires_at=now + timedelta(days=7),
                )
                db.add(rec)
                db.flush()
                db.add(RecommendationSource(
                    recommendation_id=rec.id,
                    agent_key="outlet_performance",
                    execution_id=execution_id,
                    evidence_json={"finding_id": finding.finding_id},
                ))
                record_audit_event(
                    db,
                    entity_type="recommendation",
                    entity_id=rec.id,
                    event_name="recommendation.created",
                    actor_type="agent",
                    actor_label="outlet_performance",
                    outlet_id=outlet_id,
                    correlation_id=inv.correlation_id,
                    from_state=None,
                    to_state="open",
                    metadata={"investigation_id": inv.investigation_id, "finding_id": finding.finding_id},
                )

    if anomalies:
        drop_count = sum(1 for a in anomalies if a["direction"] == "drop")
        sev = "high" if drop_count >= 2 else "medium"
        af, _ = record_finding(
            db, inv,
            agent_key="outlet_performance",
            domain="sales",
            finding_type="sales_anomaly_detected",
            severity=sev,
            summary=(
                f"Detected {len(anomalies)} daily revenue anomaly day(s) ({drop_count} drop(s)) "
                f"at {diag['outlet_name']} across {diag['active_sale_days']} active day(s) using Z-score + IQR."
            ),
            analysis_method="statistical_analysis",
            outlet_id=outlet_id,
            task_id=task_id,
            execution_id=execution_id,
            metrics={"anomaly_count": len(anomalies), "drop_count": drop_count, "anomalies": anomalies[:10]},
            evidence_items=[
                {
                    "source_table": "sales",
                    "source_record_ids": diag["source_sale_ids_sample"],
                    "metric_name": "daily_revenue_anomalies",
                    "metric_value": anomalies[:10],
                    "calculation_method": "zscore_2.0_and_iqr_1.5",
                }
            ],
            hypotheses=[
                "Sudden revenue drops may coincide with stockouts, staffing gaps, or POS reporting delays.",
            ],
            confidence=None,
            confidence_kind="none",
            data_completeness=diag["data_completeness"],
        )
        findings.append(af)

    if not findings:
        info_f, _ = record_finding(
            db, inv,
            agent_key="outlet_performance",
            domain="sales",
            finding_type="outlet_performance_baseline",
            severity="info",
            summary=(
                f"{diag['outlet_name']} shows no confirmed deterioration "
                f"(health {health}/100, {diag['active_sale_days']} active day(s), "
                f"anomaly_eligible={diag['anomaly_detection_eligible']})."
            ),
            analysis_method="statistical_analysis",
            outlet_id=outlet_id,
            task_id=task_id,
            execution_id=execution_id,
            metrics={"health_score": health, "revenue_current": diag["revenue_current"], "active_sale_days": diag["active_sale_days"]},
            evidence_items=[
                {
                    "source_table": "sales",
                    "source_record_ids": diag["source_sale_ids_sample"],
                    "metric_name": f"revenue_{window_days}d",
                    "metric_value": diag["revenue_current"],
                    "calculation_method": "sum(sales.total_amount)",
                }
            ],
            hypotheses=[],
            confidence=None,
            confidence_kind="none",
            data_completeness=diag["data_completeness"],
        )
        findings.append(info_f)

    return findings, diag
