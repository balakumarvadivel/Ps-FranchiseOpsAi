"""
Module 5, Phase 5.4 — Forecast Actualization, Governance & Drift Detection
--------------------------------------------------------------------------
Strictly advisory-only:
- Evaluates previously generated sales (Phase 5.2) and inventory demand
  (Phase 5.3) forecasts ONLY against completed actual observation periods.
- Never compares incompatible frequencies, outlets, or future/open periods.
- Never treats missing inventory sales rows as confirmed zero demand.
- Never automatically replaces models, modifies inventory, or creates POs.
- Clearly distinguishes operational drift thresholds from formal statistical tests.
"""
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.core.scoping import apply_outlet_scope
from app.models.predictive import (
    ForecastActualEvaluation,
    ForecastDriftEvent,
    ForecastGovernanceDecision,
    InventoryDemandForecastPoint,
    InventoryDemandForecastRun,
    SalesForecastPoint,
    SalesForecastRun,
)
from app.services.predictive.data_extraction import extract_sales_history
from app.services.predictive.evaluation import compute_forecast_metrics

# Configurable operational thresholds (NOT hardcoded across call sites)
GOVERNANCE_THRESHOLDS: dict[str, Any] = {
    "min_evaluated_observations": 6,
    "min_evaluation_runs": 2,
    "wape_healthy_max_pct": 20.0,
    "wape_review_max_pct": 35.0,
    "degraded_consecutive_poor_windows": 2,
    "bias_ratio_warning": 0.25,
    "drift_min_recent_samples": 4,
    "drift_min_reference_samples": 4,
    "drift_wape_increase_pct_pts": 10.0,
    "drift_bias_ratio_threshold": 0.25,
}


def _period_end(start_d: date, frequency: str) -> date:
    return start_d + timedelta(days=6) if frequency == "weekly" else start_d


def _load_actual_map(
    db: Session,
    *,
    date_start: date,
    date_end: date,
    frequency: str,
    outlet_id: Optional[int],
    product_id: Optional[int],
    allowed_outlet_ids: Optional[list[int]],
    metric_kind: str,  # "sales" | "units"
) -> dict[date, float]:
    bundle = extract_sales_history(
        db,
        date_start=date_start,
        date_end=date_end,
        granularity=frequency,
        allowed_outlet_ids=allowed_outlet_ids,
        outlet_id=outlet_id,
        product_id=product_id,
    )
    out: dict[date, float] = {}
    for r in bundle.deduped_records:
        q, p, tot, d = r["quantity"], r["unit_price"], r["total_amount"], r["sale_date_utc"]
        if q is None or p is None or tot is None or q <= 0 or p < 0 or tot < 0 or d is None:
            continue
        b_key = d - timedelta(days=d.weekday()) if frequency == "weekly" else d
        val = float(tot) if metric_kind == "sales" else float(q)
        out[b_key] = out.get(b_key, 0.0) + val
    return {k: round(v, 4) for k, v in out.items()}


def _upsert_evaluation(
    db: Session,
    *,
    forecast_type: str,
    forecast_run_id: int,
    outlet_id: Optional[int],
    product_id: Optional[int],
    frequency: str,
    model_name: Optional[str],
    model_version: Optional[str],
    possible_censored_demand: bool,
    total_points: int,
    evaluated_points: list[dict[str, Any]],
    pending_count: int,
    missing_count: int,
    base_state_override: Optional[str],
    evaluated_by: Optional[int],
) -> ForecastActualEvaluation:
    existing = db.query(ForecastActualEvaluation).filter(
        ForecastActualEvaluation.forecast_type == forecast_type,
        ForecastActualEvaluation.forecast_run_id == forecast_run_id,
    ).first()

    if base_state_override:
        state = base_state_override
    elif len(evaluated_points) == 0:
        state = "pending_actuals" if pending_count > 0 else "insufficient_data"
    elif pending_count > 0:
        state = "partially_evaluated"
    else:
        state = "evaluated"

    metrics = None
    win_start, win_end = None, None
    if evaluated_points:
        y_true = [p["actual_value"] for p in evaluated_points]
        y_pred = [p["predicted_value"] for p in evaluated_points]
        metrics = compute_forecast_metrics(y_true, y_pred)
        win_start = date.fromisoformat(evaluated_points[0]["target_period_date"])
        win_end = date.fromisoformat(evaluated_points[-1]["target_period_date"])

    now = datetime.now(timezone.utc)
    if existing:
        row = existing
    else:
        row = ForecastActualEvaluation(
            evaluation_uid=uuid.uuid4().hex,
            forecast_type=forecast_type,
            forecast_run_id=forecast_run_id,
        )
        db.add(row)

    row.outlet_id = outlet_id
    row.product_id = product_id
    row.frequency = frequency
    row.model_name = model_name
    row.model_version = model_version
    row.evaluation_state = state
    row.total_forecast_points = total_points
    row.evaluated_points_count = len(evaluated_points)
    row.pending_points_count = pending_count
    row.missing_actual_points_count = missing_count
    row.possible_censored_demand = possible_censored_demand
    row.mae = metrics["mae"] if metrics else None
    row.rmse = metrics["rmse"] if metrics else None
    row.wape_pct = metrics["wape_pct"] if metrics else None
    row.wape_unavailable_reason = metrics["wape_unavailable_reason"] if metrics else "No evaluated observations yet."
    row.accuracy_pct = metrics["accuracy_pct"] if metrics else None
    row.mape_pct = metrics["mape_pct"] if metrics else None
    row.mape_zero_actuals_skipped = metrics["mape_zero_actuals_skipped"] if metrics else 0
    row.smape_pct = metrics["smape_pct"] if metrics else None
    row.smape_zero_pairs_skipped = metrics["smape_zero_pairs_skipped"] if metrics else 0
    row.forecast_bias = metrics["forecast_bias"] if metrics else None
    row.evaluation_window_start = win_start
    row.evaluation_window_end = win_end
    row.points_detail_json = evaluated_points
    row.evaluated_by = evaluated_by
    row.evaluated_at = now
    db.flush()
    return row


def actualize_sales_forecast_run(
    db: Session,
    run: SalesForecastRun,
    *,
    as_of_date: date,
    allowed_outlet_ids: Optional[list[int]] = None,
    evaluated_by: Optional[int] = None,
) -> ForecastActualEvaluation:
    if run.status in ("insufficient_data", "failed") or not run.selected_model:
        return _upsert_evaluation(
            db,
            forecast_type="sales",
            forecast_run_id=run.id,
            outlet_id=run.outlet_id,
            product_id=None,
            frequency=run.frequency,
            model_name=run.selected_model,
            model_version=run.selected_model_version,
            possible_censored_demand=False,
            total_points=0,
            evaluated_points=[],
            pending_count=0,
            missing_count=0,
            base_state_override="insufficient_data",
            evaluated_by=evaluated_by,
        )

    pts = (
        db.query(SalesForecastPoint)
        .filter(SalesForecastPoint.forecast_run_id == run.id)
        .order_by(SalesForecastPoint.step_index.asc())
        .all()
    )
    if not pts:
        return _upsert_evaluation(
            db,
            forecast_type="sales",
            forecast_run_id=run.id,
            outlet_id=run.outlet_id,
            product_id=None,
            frequency=run.frequency,
            model_name=run.selected_model,
            model_version=run.selected_model_version,
            possible_censored_demand=False,
            total_points=0,
            evaluated_points=[],
            pending_count=0,
            missing_count=0,
            base_state_override="insufficient_data",
            evaluated_by=evaluated_by,
        )

    completed_pts = [p for p in pts if _period_end(p.target_period_date, run.frequency) < as_of_date]
    pending_count = len(pts) - len(completed_pts)

    actual_map: dict[date, float] = {}
    if completed_pts:
        actual_map = _load_actual_map(
            db,
            date_start=completed_pts[0].target_period_date,
            date_end=_period_end(completed_pts[-1].target_period_date, run.frequency),
            frequency=run.frequency,
            outlet_id=run.outlet_id,
            product_id=None,
            allowed_outlet_ids=allowed_outlet_ids,
            metric_kind="sales",
        )

    evaluated_points: list[dict[str, Any]] = []
    missing_count = 0
    for p in completed_pts:
        if p.target_period_date not in actual_map:
            missing_count += 1
            continue
        act = actual_map[p.target_period_date]
        pred = float(p.predicted_sales)
        evaluated_points.append({
            "step_index": p.step_index,
            "target_period_date": p.target_period_date.isoformat(),
            "predicted_value": round(pred, 4),
            "actual_value": round(act, 4),
            "error": round(pred - act, 4),  # + = overforecast, - = underforecast
        })

    return _upsert_evaluation(
        db,
        forecast_type="sales",
        forecast_run_id=run.id,
        outlet_id=run.outlet_id,
        product_id=None,
        frequency=run.frequency,
        model_name=run.selected_model,
        model_version=run.selected_model_version,
        possible_censored_demand=False,
        total_points=len(pts),
        evaluated_points=evaluated_points,
        pending_count=pending_count,
        missing_count=missing_count,
        base_state_override=None,
        evaluated_by=evaluated_by,
    )


def actualize_inventory_demand_run(
    db: Session,
    run: InventoryDemandForecastRun,
    *,
    as_of_date: date,
    allowed_outlet_ids: Optional[list[int]] = None,
    evaluated_by: Optional[int] = None,
) -> ForecastActualEvaluation:
    if run.status in ("insufficient_data", "failed") or not run.selected_model:
        return _upsert_evaluation(
            db,
            forecast_type="inventory_demand",
            forecast_run_id=run.id,
            outlet_id=run.outlet_id,
            product_id=run.product_id,
            frequency=run.frequency,
            model_name=run.selected_model,
            model_version=run.selected_model_version,
            possible_censored_demand=True,
            total_points=0,
            evaluated_points=[],
            pending_count=0,
            missing_count=0,
            base_state_override="insufficient_data",
            evaluated_by=evaluated_by,
        )

    pts = (
        db.query(InventoryDemandForecastPoint)
        .filter(InventoryDemandForecastPoint.demand_run_id == run.id)
        .order_by(InventoryDemandForecastPoint.step_index.asc())
        .all()
    )
    completed_pts = [p for p in pts if _period_end(p.target_period_date, run.frequency) < as_of_date]
    pending_count = len(pts) - len(completed_pts)

    actual_map: dict[date, float] = {}
    if completed_pts:
        actual_map = _load_actual_map(
            db,
            date_start=completed_pts[0].target_period_date,
            date_end=_period_end(completed_pts[-1].target_period_date, run.frequency),
            frequency=run.frequency,
            outlet_id=run.outlet_id,
            product_id=run.product_id,
            allowed_outlet_ids=allowed_outlet_ids,
            metric_kind="units",
        )

    evaluated_points: list[dict[str, Any]] = []
    missing_count = 0
    for p in completed_pts:
        # IMPORTANT: Do NOT fabricate zero demand on missing product sales rows (no stockout ledger!)
        if p.target_period_date not in actual_map:
            missing_count += 1
            continue
        act = actual_map[p.target_period_date]
        pred = float(p.predicted_demand)
        evaluated_points.append({
            "step_index": p.step_index,
            "target_period_date": p.target_period_date.isoformat(),
            "predicted_value": round(pred, 4),
            "actual_value": round(act, 4),
            "error": round(pred - act, 4),
        })

    return _upsert_evaluation(
        db,
        forecast_type="inventory_demand",
        forecast_run_id=run.id,
        outlet_id=run.outlet_id,
        product_id=run.product_id,
        frequency=run.frequency,
        model_name=run.selected_model,
        model_version=run.selected_model_version,
        possible_censored_demand=True,
        total_points=len(pts),
        evaluated_points=evaluated_points,
        pending_count=pending_count,
        missing_count=missing_count,
        base_state_override=None,
        evaluated_by=evaluated_by,
    )


def evaluate_governance_and_drift(
    db: Session,
    *,
    allowed_outlet_ids: Optional[list[int]] = None,
    outlet_id: Optional[int] = None,
    thresholds: Optional[dict[str, Any]] = None,
    decided_by: Optional[int] = None,
) -> dict[str, Any]:
    cfg = {**GOVERNANCE_THRESHOLDS, **(thresholds or {})}
    ev_q = apply_outlet_scope(db.query(ForecastActualEvaluation), ForecastActualEvaluation, allowed_outlet_ids)
    if outlet_id is not None:
        ev_q = ev_q.filter(ForecastActualEvaluation.outlet_id == outlet_id)
    evals = (
        ev_q.filter(
            ForecastActualEvaluation.evaluation_state.in_(["evaluated", "partially_evaluated"]),
            ForecastActualEvaluation.model_name.isnot(None),
        )
        .order_by(ForecastActualEvaluation.evaluation_window_end.asc(), ForecastActualEvaluation.id.asc())
        .all()
    )

    groups: dict[tuple, list[ForecastActualEvaluation]] = {}
    for e in evals:
        key = (e.forecast_type, e.model_name, e.outlet_id, e.product_id)
        groups.setdefault(key, []).append(e)

    decisions_created: list[ForecastGovernanceDecision] = []
    drifts_touched: list[ForecastDriftEvent] = []
    now = datetime.now(timezone.utc)

    for (f_type, m_name, o_id, p_id), grp in groups.items():
        all_pts = [pt for e in grp for pt in (e.points_detail_json or [])]
        all_pts.sort(key=lambda x: x["target_period_date"])
        obs_count = len(all_pts)
        runs_count = len(grp)

        agg = compute_forecast_metrics(
            [p["actual_value"] for p in all_pts],
            [p["predicted_value"] for p in all_pts],
        ) if all_pts else None

        prev_dec = (
            db.query(ForecastGovernanceDecision)
            .filter(
                ForecastGovernanceDecision.forecast_type == f_type,
                ForecastGovernanceDecision.model_name == m_name,
                ForecastGovernanceDecision.outlet_id == o_id,
                ForecastGovernanceDecision.product_id == p_id,
            )
            .order_by(ForecastGovernanceDecision.decided_at.desc(), ForecastGovernanceDecision.id.desc())
            .first()
        )
        status_before = prev_dec.status_after if prev_dec else None

        # Consecutive poor evaluation windows (WAPE > review max)
        poor_streak = 0
        for e in reversed(grp):
            if e.wape_pct is not None and float(e.wape_pct) > cfg["wape_review_max_pct"]:
                poor_streak += 1
            else:
                break

        if obs_count < cfg["min_evaluated_observations"] or runs_count < cfg["min_evaluation_runs"] or not agg or agg["wape_pct"] is None:
            status_after = "insufficient_evidence"
            reason = (
                f"Only {obs_count} observation(s) across {runs_count} run(s) "
                f"(minimum: {cfg['min_evaluated_observations']} observations and {cfg['min_evaluation_runs']} runs)."
            )
        elif poor_streak >= cfg["degraded_consecutive_poor_windows"]:
            status_after = "degraded"
            reason = (
                f"WAPE {agg['wape_pct']:.2f}% exceeded review threshold ({cfg['wape_review_max_pct']}%) "
                f"for {poor_streak} consecutive evaluation window(s)."
            )
        elif agg["wape_pct"] > cfg["wape_healthy_max_pct"]:
            status_after = "under_review"
            reason = (
                f"WAPE {agg['wape_pct']:.2f}% exceeds healthy threshold ({cfg['wape_healthy_max_pct']}%). "
                "Advisory review recommended."
            )
        else:
            status_after = "healthy"
            reason = f"WAPE {agg['wape_pct']:.2f}% within healthy threshold ({cfg['wape_healthy_max_pct']}%)."

        dec = ForecastGovernanceDecision(
            decision_uid=uuid.uuid4().hex,
            forecast_type=f_type,
            model_name=m_name,
            outlet_id=o_id,
            product_id=p_id,
            status_before=status_before,
            status_after=status_after,
            evaluated_observations=obs_count,
            evaluation_runs_count=runs_count,
            mae=agg["mae"] if agg else None,
            rmse=agg["rmse"] if agg else None,
            wape_pct=agg["wape_pct"] if agg else None,
            forecast_bias=agg["forecast_bias"] if agg else None,
            baseline_wape_pct=None,
            thresholds_json=cfg,
            evaluation_window_json=(
                {"start": all_pts[0]["target_period_date"], "end": all_pts[-1]["target_period_date"]}
                if all_pts else {}
            ),
            reason=reason,
            is_advisory_only=True,
            decided_by=decided_by,
        )
        db.add(dec)
        decisions_created.append(dec)

        # --- Operational Drift Detection (requires >= min recent & reference samples) ---
        min_rec = cfg["drift_min_recent_samples"]
        min_ref = cfg["drift_min_reference_samples"]
        active_conditions: dict[str, tuple[str, str, dict[str, Any]]] = {}

        if obs_count >= min_rec + min_ref:
            split_idx = obs_count - min_rec
            ref_pts = all_pts[:split_idx]
            rec_pts = all_pts[split_idx:]
            ref_m = compute_forecast_metrics([p["actual_value"] for p in ref_pts], [p["predicted_value"] for p in ref_pts])
            rec_m = compute_forecast_metrics([p["actual_value"] for p in rec_pts], [p["predicted_value"] for p in rec_pts])
            rec_mean_act = sum(abs(p["actual_value"]) for p in rec_pts) / len(rec_pts)

            if (
                rec_m["wape_pct"] is not None
                and ref_m["wape_pct"] is not None
                and rec_m["wape_pct"] >= ref_m["wape_pct"] + cfg["drift_wape_increase_pct_pts"]
            ):
                active_conditions["error_increase"] = (
                    "high",
                    f"Operational threshold drift: recent WAPE {rec_m['wape_pct']:.2f}% increased vs reference {ref_m['wape_pct']:.2f}%.",
                    {"rec": rec_m, "ref": ref_m, "rec_pts": rec_pts, "ref_pts": ref_pts},
                )

            if rec_mean_act > 0:
                bias_ratio = rec_m["forecast_bias"] / rec_mean_act
                if bias_ratio >= cfg["drift_bias_ratio_threshold"]:
                    active_conditions["persistent_overforecast"] = (
                        "medium",
                        f"Operational bias drift: persistent overforecasting (bias {rec_m['forecast_bias']:.2f}, ratio {bias_ratio:.2f}).",
                        {"rec": rec_m, "ref": ref_m, "rec_pts": rec_pts, "ref_pts": ref_pts},
                    )
                elif bias_ratio <= -cfg["drift_bias_ratio_threshold"]:
                    active_conditions["persistent_underforecast"] = (
                        "medium",
                        f"Operational bias drift: persistent underforecasting (bias {rec_m['forecast_bias']:.2f}, ratio {bias_ratio:.2f}).",
                        {"rec": rec_m, "ref": ref_m, "rec_pts": rec_pts, "ref_pts": ref_pts},
                    )

        # Upsert active drifts & recover cleared drifts
        for d_type in ("error_increase", "persistent_overforecast", "persistent_underforecast"):
            dedup_key = f"{f_type}:{m_name}:{o_id}:{p_id}:{d_type}"
            existing_drift = db.query(ForecastDriftEvent).filter(
                ForecastDriftEvent.dedup_key == dedup_key,
            ).first()
            if d_type in active_conditions:
                sev, expl, ctx = active_conditions[d_type]
                if existing_drift:
                    existing_drift.status = "active"
                    existing_drift.severity = sev
                    existing_drift.explanation = expl
                    existing_drift.recent_wape_pct = ctx["rec"]["wape_pct"]
                    existing_drift.reference_wape_pct = ctx["ref"]["wape_pct"]
                    existing_drift.recent_bias = ctx["rec"]["forecast_bias"]
                    existing_drift.recent_samples = len(ctx["rec_pts"])
                    existing_drift.reference_samples = len(ctx["ref_pts"])
                    existing_drift.recent_window_json = {"start": ctx["rec_pts"][0]["target_period_date"], "end": ctx["rec_pts"][-1]["target_period_date"]}
                    existing_drift.reference_window_json = {"start": ctx["ref_pts"][0]["target_period_date"], "end": ctx["ref_pts"][-1]["target_period_date"]}
                    existing_drift.recovered_at = None
                    drifts_touched.append(existing_drift)
                else:
                    ev = ForecastDriftEvent(
                        drift_uid=uuid.uuid4().hex,
                        dedup_key=dedup_key,
                        forecast_type=f_type,
                        model_name=m_name,
                        outlet_id=o_id,
                        product_id=p_id,
                        drift_type=d_type,
                        severity=sev,
                        status="active",
                        detection_method="operational_threshold",
                        recent_window_json={"start": ctx["rec_pts"][0]["target_period_date"], "end": ctx["rec_pts"][-1]["target_period_date"]},
                        reference_window_json={"start": ctx["ref_pts"][0]["target_period_date"], "end": ctx["ref_pts"][-1]["target_period_date"]},
                        recent_wape_pct=ctx["rec"]["wape_pct"],
                        reference_wape_pct=ctx["ref"]["wape_pct"],
                        recent_bias=ctx["rec"]["forecast_bias"],
                        recent_samples=len(ctx["rec_pts"]),
                        reference_samples=len(ctx["ref_pts"]),
                        explanation=expl,
                    )
                    db.add(ev)
                    drifts_touched.append(ev)
            elif existing_drift and existing_drift.status == "active":
                existing_drift.status = "recovered"
                existing_drift.recovered_at = now
                existing_drift.explanation = existing_drift.explanation + " [Recovered in subsequent evaluation.]"
                drifts_touched.append(existing_drift)

    db.flush()
    return {
        "governance_decisions_count": len(decisions_created),
        "drift_events_updated": len(drifts_touched),
    }


def run_forecast_actualization_cycle(
    db: Session,
    *,
    as_of_date: Optional[date] = None,
    allowed_outlet_ids: Optional[list[int]] = None,
    outlet_id: Optional[int] = None,
    evaluated_by: Optional[int] = None,
    limit_per_type: int = 100,
) -> dict[str, Any]:
    ref_date = as_of_date or datetime.now(timezone.utc).date()

    sf_q = apply_outlet_scope(db.query(SalesForecastRun), SalesForecastRun, allowed_outlet_ids)
    if outlet_id is not None:
        sf_q = sf_q.filter(SalesForecastRun.outlet_id == outlet_id)
    sales_runs = sf_q.order_by(SalesForecastRun.id.desc()).limit(limit_per_type).all()

    idf_q = apply_outlet_scope(db.query(InventoryDemandForecastRun), InventoryDemandForecastRun, allowed_outlet_ids)
    if outlet_id is not None:
        idf_q = idf_q.filter(InventoryDemandForecastRun.outlet_id == outlet_id)
    demand_runs = idf_q.order_by(InventoryDemandForecastRun.id.desc()).limit(limit_per_type).all()

    sales_evals = [
        actualize_sales_forecast_run(db, r, as_of_date=ref_date, allowed_outlet_ids=allowed_outlet_ids, evaluated_by=evaluated_by)
        for r in sales_runs
    ]
    demand_evals = [
        actualize_inventory_demand_run(db, r, as_of_date=ref_date, allowed_outlet_ids=allowed_outlet_ids, evaluated_by=evaluated_by)
        for r in demand_runs
    ]
    gov_summary = evaluate_governance_and_drift(
        db, allowed_outlet_ids=allowed_outlet_ids, outlet_id=outlet_id, decided_by=evaluated_by,
    )
    db.commit()

    return {
        "as_of_date": ref_date.isoformat(),
        "sales_runs_processed": len(sales_evals),
        "demand_runs_processed": len(demand_evals),
        "evaluated_count": sum(1 for e in sales_evals + demand_evals if e.evaluation_state == "evaluated"),
        "partially_evaluated_count": sum(1 for e in sales_evals + demand_evals if e.evaluation_state == "partially_evaluated"),
        "pending_count": sum(1 for e in sales_evals + demand_evals if e.evaluation_state == "pending_actuals"),
        "insufficient_count": sum(1 for e in sales_evals + demand_evals if e.evaluation_state == "insufficient_data"),
        **gov_summary,
    }


def summarize_forecast_performance(
    db: Session,
    *,
    allowed_outlet_ids: Optional[list[int]] = None,
    outlet_id: Optional[int] = None,
    product_id: Optional[int] = None,
    forecast_type: Optional[str] = None,
) -> dict[str, Any]:
    q = apply_outlet_scope(db.query(ForecastActualEvaluation), ForecastActualEvaluation, allowed_outlet_ids)
    if outlet_id is not None:
        q = q.filter(ForecastActualEvaluation.outlet_id == outlet_id)
    if product_id is not None:
        q = q.filter(ForecastActualEvaluation.product_id == product_id)
    if forecast_type:
        q = q.filter(ForecastActualEvaluation.forecast_type == forecast_type)
    evals = q.order_by(ForecastActualEvaluation.evaluated_at.desc(), ForecastActualEvaluation.id.desc()).all()

    total_runs = len(evals)
    evaluated_runs = [e for e in evals if e.evaluation_state in ("evaluated", "partially_evaluated")]
    pending_runs = [e for e in evals if e.evaluation_state == "pending_actuals"]
    all_pts = [pt for e in evaluated_runs for pt in (e.points_detail_json or [])]
    overall = compute_forecast_metrics(
        [p["actual_value"] for p in all_pts],
        [p["predicted_value"] for p in all_pts],
    ) if all_pts else None

    # Latest governance status per (forecast_type, model_name, outlet_id, product_id)
    gq = apply_outlet_scope(db.query(ForecastGovernanceDecision), ForecastGovernanceDecision, allowed_outlet_ids)
    if outlet_id is not None:
        gq = gq.filter(ForecastGovernanceDecision.outlet_id == outlet_id)
    if product_id is not None:
        gq = gq.filter(ForecastGovernanceDecision.product_id == product_id)
    gov_rows = gq.order_by(ForecastGovernanceDecision.decided_at.desc(), ForecastGovernanceDecision.id.desc()).all()
    latest_gov: dict[tuple, ForecastGovernanceDecision] = {}
    for g in gov_rows:
        k = (g.forecast_type, g.model_name)
        if k not in latest_gov:
            latest_gov[k] = g

    # Per-model summary
    by_model: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for e in evaluated_runs:
        if not e.model_name:
            continue
        by_model.setdefault((e.forecast_type, e.model_name), []).extend(e.points_detail_json or [])

    model_rows = []
    for (ft, mn), pts in sorted(by_model.items()):
        m = compute_forecast_metrics([p["actual_value"] for p in pts], [p["predicted_value"] for p in pts])
        gov = latest_gov.get((ft, mn))
        model_rows.append({
            "forecast_type": ft,
            "model_name": mn,
            "evaluation_count": m["sample_count"],
            "mae": m["mae"],
            "rmse": m["rmse"],
            "wape_pct": m["wape_pct"],
            "accuracy_pct": m["accuracy_pct"],
            "mape_pct": m["mape_pct"],
            "smape_pct": m["smape_pct"],
            "forecast_bias": m["forecast_bias"],
            "governance_status": gov.status_after if gov else "insufficient_evidence",
        })

    sample_counts = {r["evaluation_count"] for r in model_rows}
    status_counts = {"healthy": 0, "under_review": 0, "degraded": 0, "insufficient_evidence": 0}
    for g in latest_gov.values():
        if g.status_after in status_counts:
            status_counts[g.status_after] += 1

    return {
        "total_forecast_runs": total_runs,
        "evaluated_forecasts": len(evaluated_runs),
        "pending_actuals": len(pending_runs),
        "evaluated_observations": len(all_pts),
        "overall_metrics": overall,
        "governance_counts": status_counts,
        "models": model_rows,
        "sample_size_mismatch_warning": len(sample_counts) > 1,
        "trend_points": sorted(all_pts, key=lambda x: x["target_period_date"])[-40:],
    }
