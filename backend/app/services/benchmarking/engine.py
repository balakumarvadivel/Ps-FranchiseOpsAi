"""
Cross-Outlet Intelligence Engine
--------------------------------
Orchestrates real metric collection, deterministic scoring, explainable finding
detection (GAP, BEST_PRACTICE, CONFLICT, OUTLIER, DATA_QUALITY), trend
computation, and controlled reuse of Module 7 orchestration & governance
(Recommendations + DecisionAuditLog).

NEVER bypasses outlet scoping, approvals, risk controls, or executes mutations.
"""
import uuid
from datetime import date, timedelta
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.ai import Recommendation
from app.models.benchmarking import (
    BenchmarkFinding,
    BenchmarkOutletScore,
    BenchmarkProfile,
    BenchmarkRun,
)
from app.models.user import Outlet, User
from app.services.audit_trail import record_audit_event
from app.services.benchmarking.metrics import collect_outlet_metrics
from app.services.benchmarking.scoring import (
    DEFAULT_DOMAIN_WEIGHTS,
    DEFAULT_METRIC_WEIGHTS,
    METRIC_SPECS,
    METHODOLOGY_VERSION,
    UNAVAILABLE_METRICS_DISCLOSURE,
    score_outlets,
    validate_weights,
)
from app.services.orchestration.coordinator import OrchestrationCoordinator


class BenchmarkingError(ValueError):
    """Domain validation error surfaced as HTTP 400."""


class BenchmarkingForbiddenError(PermissionError):
    """Outlet-scope authorization error surfaced as HTTP 403."""


def _make_uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def resolve_authorized_outlets(
    db: Session,
    allowed_outlet_ids: Optional[list[int]],
    requested_outlet_ids: Optional[list[int]] = None,
    region: Optional[str] = None,
    include_inactive: bool = False,
) -> list[Outlet]:
    """
    Strictly enforces caller outlet scope (fail closed).
    Raises BenchmarkingForbiddenError if caller explicitly requests any
    unauthorized outlet ID.
    """
    if allowed_outlet_ids is not None:
        allowed_set = set(allowed_outlet_ids)
        if not allowed_set:
            raise BenchmarkingForbiddenError("No authorized outlets available for this account")
        if requested_outlet_ids:
            unauthorized = sorted(set(requested_outlet_ids) - allowed_set)
            if unauthorized:
                raise BenchmarkingForbiddenError(
                    "Requested outlet(s) are outside your authorized scope"
                )
    query = db.query(Outlet)
    if allowed_outlet_ids is not None:
        query = query.filter(Outlet.id.in_(allowed_outlet_ids))
    if requested_outlet_ids:
        query = query.filter(Outlet.id.in_(requested_outlet_ids))
    if region:
        query = query.filter(Outlet.region == region)
    if not include_inactive:
        query = query.filter(Outlet.status == "active")
    return query.order_by(Outlet.id).all()


def _detect_findings(
    outlets_by_id: dict[int, Outlet],
    outlet_metrics: dict[int, dict[str, dict[str, Any]]],
    score_results: dict[int, dict[str, Any]],
    metric_stats: dict[str, dict[str, Any]],
    evidence_by_outlet: dict[int, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Generates explainable, evidence-backed cross-outlet findings."""
    findings: list[dict[str, Any]] = []
    ranked = [
        (oid, res)
        for oid, res in score_results.items()
        if res["is_comparable"] and res["rank"] is not None
    ]
    ranked.sort(key=lambda item: item[1]["rank"])

    # 1. Data quality findings for excluded / insufficient / single-scope outlets
    for oid, res in score_results.items():
        outlet = outlets_by_id[oid]
        if res["tier"] in ("INSUFFICIENT_DATA", "SINGLE_OUTLET_SCOPE"):
            findings.append({
                "finding_type": "DATA_QUALITY",
                "domain": "cross_domain",
                "severity": "info",
                "source_outlet_id": oid,
                "target_outlet_id": None,
                "metric_key": None,
                "delta_value": None,
                "observation_kind": "observed",
                "title": f"Limited benchmark comparability for {outlet.name}",
                "explanation": res["exclusion_reason"] or f"Data completeness {res['data_completeness']}% is below ranking threshold.",
                "evidence_refs_json": [{"outlet_id": oid, "data_completeness": res["data_completeness"], "missing_count": len(res["missing_metrics"])}],
            })

    # 2. Outlier findings (Tukey IQR)
    for oid, res in score_results.items():
        outlet = outlets_by_id[oid]
        for mk, flag in res["outlier_flags"].items():
            raw_val = outlet_metrics[oid][mk]["value"]
            spec = METRIC_SPECS[mk]
            findings.append({
                "finding_type": "OUTLIER",
                "domain": spec["domain"],
                "severity": "low",
                "source_outlet_id": oid,
                "target_outlet_id": None,
                "metric_key": mk,
                "delta_value": raw_val,
                "observation_kind": "calculated",
                "title": f"Statistical outlier on {spec['label']} at {outlet.name} ({flag})",
                "explanation": (
                    f"Raw observed value {raw_val} fell outside Tukey IQR fences "
                    f"{metric_stats[mk]['iqr_bounds']}. Raw value preserved; winsorized for scoring only."
                ),
                "evidence_refs_json": [{"outlet_id": oid, "metric_key": mk, "raw_value": raw_val, "iqr_bounds": metric_stats[mk]["iqr_bounds"]}],
            })

    if len(ranked) < 2:
        return findings

    leader_oid, leader_res = ranked[0]
    leader_outlet = outlets_by_id[leader_oid]

    # 3. Best-practice transfer & metric-level gap findings (top vs bottom ranked)
    for oid, res in ranked[1:]:
        target_outlet = outlets_by_id[oid]
        worst_gap = None
        for mk, spec in METRIC_SPECS.items():
            l_norm = leader_res["normalized_scores"].get(mk)
            t_norm = res["normalized_scores"].get(mk)
            l_raw = outlet_metrics[leader_oid][mk]["value"]
            t_raw = outlet_metrics[oid][mk]["value"]
            if l_norm is None or t_norm is None or l_raw is None or t_raw is None:
                continue
            norm_gap = l_norm - t_norm
            if norm_gap >= 25.0:
                sev = "high" if norm_gap >= 60.0 else "medium"
                raw_delta = round(float(l_raw) - float(t_raw), 4)
                if worst_gap is None or norm_gap > worst_gap[0]:
                    worst_gap = (norm_gap, mk, spec, l_raw, t_raw, raw_delta, sev)
        if worst_gap is not None:
            norm_gap, mk, spec, l_raw, t_raw, raw_delta, sev = worst_gap
            findings.append({
                "finding_type": "GAP",
                "domain": spec["domain"],
                "severity": sev,
                "source_outlet_id": leader_oid,
                "target_outlet_id": oid,
                "metric_key": mk,
                "delta_value": raw_delta,
                "observation_kind": "inferred",
                "title": f"{spec['label']} gap: {target_outlet.name} trails {leader_outlet.name}",
                "explanation": (
                    f"{target_outlet.name} recorded {t_raw} vs {leader_outlet.name}'s {l_raw} on {spec['label']} "
                    f"(normalized score gap: {round(norm_gap, 1)} pts). Review {leader_outlet.name}'s operating practices."
                ),
                "evidence_refs_json": [
                    {"role": "leader", "outlet_id": leader_oid, "raw_value": l_raw, "norm_score": leader_res["normalized_scores"][mk]},
                    {"role": "target", "outlet_id": oid, "raw_value": t_raw, "norm_score": res["normalized_scores"][mk]},
                ],
            })

    # 4. Best-practice summary if clear composite leader exists
    if leader_res["tier"] == "LEADER" and ranked[-1][1]["tier"] == "LAGGING":
        laggard_oid, laggard_res = ranked[-1]
        laggard_outlet = outlets_by_id[laggard_oid]
        comp_delta = round(float(leader_res["composite_score"]) - float(laggard_res["composite_score"]), 2)
        findings.append({
            "finding_type": "BEST_PRACTICE",
            "domain": "cross_domain",
            "severity": "info",
            "source_outlet_id": leader_oid,
            "target_outlet_id": laggard_oid,
            "metric_key": "composite_score",
            "delta_value": comp_delta,
            "observation_kind": "inferred",
            "title": f"Transfer practice opportunity: {leader_outlet.name} -> {laggard_outlet.name}",
            "explanation": (
                f"{leader_outlet.name} (composite {leader_res['composite_score']}, confidence {leader_res['confidence_level']}) "
                f"outperforms {laggard_outlet.name} ({laggard_res['composite_score']}) by {comp_delta} pts. "
                f"Validate business conditions before replicating practices."
            ),
            "evidence_refs_json": evidence_by_outlet.get(leader_oid, [])[:3] + evidence_by_outlet.get(laggard_oid, [])[:3],
        })

    # 5. Conflicting evidence detection (strong revenue vs weak compliance/stockouts)
    for oid, res in ranked:
        outlet = outlets_by_id[oid]
        rev_norm = res["normalized_scores"].get("revenue")
        aud_norm = res["normalized_scores"].get("audit_compliance_score")
        stk_norm = res["normalized_scores"].get("stockout_rate_pct")
        if rev_norm is not None and rev_norm >= 70.0 and aud_norm is not None and aud_norm <= 35.0:
            findings.append({
                "finding_type": "CONFLICT",
                "domain": "cross_domain",
                "severity": "high",
                "source_outlet_id": oid,
                "target_outlet_id": oid,
                "metric_key": "audit_compliance_score",
                "delta_value": round(rev_norm - aud_norm, 2),
                "observation_kind": "inferred",
                "title": f"Conflicting signal at {outlet.name}: high revenue vs weak audit compliance",
                "explanation": (
                    f"Revenue normalized score is {rev_norm} while audit compliance normalized score is {aud_norm}. "
                    f"High sales do not guarantee sustainable compliance."
                ),
                "evidence_refs_json": [
                    {"outlet_id": oid, "metric_key": "revenue", "raw_value": outlet_metrics[oid]["revenue"]["value"], "norm_score": rev_norm},
                    {"outlet_id": oid, "metric_key": "audit_compliance_score", "raw_value": outlet_metrics[oid]["audit_compliance_score"]["value"], "norm_score": aud_norm},
                ],
            })
        if rev_norm is not None and rev_norm >= 70.0 and stk_norm is not None and stk_norm <= 30.0:
            findings.append({
                "finding_type": "CONFLICT",
                "domain": "operational",
                "severity": "medium",
                "source_outlet_id": oid,
                "target_outlet_id": oid,
                "metric_key": "stockout_rate_pct",
                "delta_value": round(rev_norm - stk_norm, 2),
                "observation_kind": "inferred",
                "title": f"Conflicting signal at {outlet.name}: strong revenue with elevated stockout risk",
                "explanation": (
                    f"Revenue normalized score is {rev_norm} but stockout health normalized score is {stk_norm} "
                    f"(raw stockout rate: {outlet_metrics[oid]['stockout_rate_pct']['value']}%)."
                ),
                "evidence_refs_json": [
                    {"outlet_id": oid, "metric_key": "revenue", "raw_value": outlet_metrics[oid]["revenue"]["value"], "norm_score": rev_norm},
                    {"outlet_id": oid, "metric_key": "stockout_rate_pct", "raw_value": outlet_metrics[oid]["stockout_rate_pct"]["value"], "norm_score": stk_norm},
                ],
            })

    return findings


def execute_benchmark_run(
    db: Session,
    *,
    current_user: User,
    allowed_outlet_ids: Optional[list[int]],
    days: int = 30,
    period_start: Optional[date] = None,
    period_end: Optional[date] = None,
    requested_outlet_ids: Optional[list[int]] = None,
    region: Optional[str] = None,
    profile_id: Optional[int] = None,
    title: Optional[str] = None,
    include_inactive: Optional[bool] = None,
) -> BenchmarkRun:
    """Executes and persists a deterministic cross-outlet benchmark run."""
    end_d = period_end or date.today()
    start_d = period_start or (end_d - timedelta(days=days - 1))
    if start_d > end_d:
        raise BenchmarkingError("period_start must be on or before period_end")
    comp_days = (end_d - start_d).days + 1
    if comp_days > 366:
        raise BenchmarkingError("Benchmark period cannot exceed 366 days")

    profile: Optional[BenchmarkProfile] = None
    if profile_id is not None:
        profile = db.query(BenchmarkProfile).filter(BenchmarkProfile.id == profile_id, BenchmarkProfile.is_active.is_(True)).first()
        if not profile:
            raise BenchmarkingError("Benchmark profile not found or inactive")
    else:
        profile = db.query(BenchmarkProfile).filter(BenchmarkProfile.is_default.is_(True), BenchmarkProfile.is_active.is_(True)).first()

    dw, mw = validate_weights(
        profile.domain_weights_json if profile else DEFAULT_DOMAIN_WEIGHTS,
        profile.metric_weights_json if profile else DEFAULT_METRIC_WEIGHTS,
    )
    iqr_mult = float(profile.outlier_iqr_multiplier) if profile else 1.5
    min_comp = int(profile.min_comparable_outlets) if profile else 2
    min_compl = float(profile.min_completeness_pct) if profile else 35.0
    incl_inact = include_inactive if include_inactive is not None else (bool(profile.include_inactive) if profile else False)

    # Regional manager cannot override their region to another region
    if current_user.role.name == "regional_manager" and region and region != current_user.region:
        raise BenchmarkingForbiddenError("Regional managers cannot benchmark outside their assigned region")

    outlets = resolve_authorized_outlets(
        db,
        allowed_outlet_ids,
        requested_outlet_ids=requested_outlet_ids,
        region=region,
        include_inactive=incl_inact,
    )
    if not outlets:
        raise BenchmarkingError("No matching authorized outlets found for benchmarking")

    # Determine explicit scope label
    if len(outlets) == 1:
        scope_type = "single_outlet"
    elif requested_outlet_ids:
        scope_type = "custom"
    elif region or current_user.role.name == "regional_manager":
        scope_type = "region"
    else:
        scope_type = "network"

    eff_region = region or (current_user.region if current_user.role.name == "regional_manager" else None)

    outlets_by_id = {o.id: o for o in outlets}
    outlet_metrics: dict[int, dict[str, dict[str, Any]]] = {}
    evidence_by_outlet: dict[int, list[dict[str, Any]]] = {}
    comparable_flags: dict[int, tuple[bool, Optional[str]]] = {}

    for o in outlets:
        m_data, ev_refs = collect_outlet_metrics(db, o.id, start_d, end_d)
        outlet_metrics[o.id] = m_data
        evidence_by_outlet[o.id] = ev_refs
        if o.status != "active":
            comparable_flags[o.id] = (False, f"Outlet status is '{o.status}'")
        elif o.opened_on and (end_d - o.opened_on).days < 30:
            comparable_flags[o.id] = (False, f"New outlet opened {o.opened_on.isoformat()} (< 30 days history)")
        else:
            comparable_flags[o.id] = (True, None)

    score_results, metric_stats = score_outlets(
        outlet_metrics,
        domain_weights=dw,
        metric_weights=mw,
        outlier_iqr_multiplier=iqr_mult,
        min_comparable_outlets=min_comp,
        min_completeness_pct=min_compl,
        comparable_flags=comparable_flags,
    )

    ranked_cnt = sum(1 for r in score_results.values() if r["rank"] is not None and r["tier"] != "INSUFFICIENT_DATA")
    excluded_cnt = len(outlets) - ranked_cnt
    avg_compl = round(sum(r["data_completeness"] for r in score_results.values()) / len(outlets), 2)

    leaders = [outlets_by_id[oid].name for oid, r in score_results.items() if r["tier"] == "LEADER"]
    laggards = [outlets_by_id[oid].name for oid, r in score_results.items() if r["tier"] == "LAGGING"]

    run_title = title or f"Cross-Outlet Benchmark ({start_d.isoformat()} to {end_d.isoformat()})"
    limitations = [d["metric_key"] + ": " + d["reason"] for d in UNAVAILABLE_METRICS_DISCLOSURE]
    if len(outlets) < min_comp:
        limitations.append("Only 1 authorized comparable outlet in scope; peer normalization and ranking omitted.")

    bm_run = BenchmarkRun(
        run_uid=_make_uid("bmr"),
        profile_id=profile.id if profile else None,
        methodology_version=METHODOLOGY_VERSION,
        title=run_title,
        period_start=start_d,
        period_end=end_d,
        comparison_days=comp_days,
        scope_type=scope_type,
        region=eff_region,
        outlet_ids_json=[o.id for o in outlets],
        status="COMPLETED",
        outlet_count=len(outlets),
        ranked_count=ranked_cnt,
        excluded_count=excluded_cnt,
        data_completeness_avg=avg_compl,
        weights_snapshot_json={
            "domain_weights": dw,
            "metric_weights": mw,
            "outlier_iqr_multiplier": iqr_mult,
            "min_comparable_outlets": min_comp,
            "min_completeness_pct": min_compl,
        },
        summary_json={
            "leaders": leaders,
            "laggards": laggards,
            "metric_stats": {
                k: {
                    "valid_count": v["valid_count"],
                    "raw_min": v["raw_min"],
                    "raw_max": v["raw_max"],
                    "raw_median": v["raw_median"],
                    "iqr_bounds": v["iqr_bounds"],
                    "zero_variance": v["zero_variance"],
                    "insufficient_peers": v["insufficient_peers"],
                }
                for k, v in metric_stats.items()
            },
        },
        limitations_json=limitations,
        created_by_user_id=current_user.id,
    )
    db.add(bm_run)
    db.flush()

    for o in outlets:
        res = score_results[o.id]
        db.add(BenchmarkOutletScore(
            run_id=bm_run.id,
            outlet_id=o.id,
            outlet_name=o.name,
            outlet_code=o.code,
            region=o.region,
            rank=res["rank"],
            tier=res["tier"],
            composite_score=res["composite_score"],
            financial_score=res["financial_score"],
            operational_score=res["operational_score"],
            marketing_score=res["marketing_score"],
            data_completeness=res["data_completeness"],
            confidence_level=res["confidence_level"],
            comparability_group=f"{o.status}:{eff_region or 'all'}",
            is_comparable=res["is_comparable"],
            exclusion_reason=res["exclusion_reason"],
            metrics_json=outlet_metrics[o.id],
            normalized_scores_json=res["normalized_scores"],
            missing_metrics_json=res["missing_metrics"],
            outlier_flags_json=res["outlier_flags"],
            evidence_refs_json=evidence_by_outlet[o.id],
        ))

    findings = _detect_findings(outlets_by_id, outlet_metrics, score_results, metric_stats, evidence_by_outlet)
    for f in findings:
        db.add(BenchmarkFinding(finding_uid=_make_uid("bmf"), run_id=bm_run.id, **f))

    record_audit_event(
        db,
        entity_type="benchmark_run",
        entity_id=bm_run.id,
        event_name="benchmark.run_completed",
        actor_type="user",
        actor_label=current_user.email,
        actor_user_id=current_user.id,
        outlet_id=outlets[0].id if len(outlets) == 1 else None,
        reason=f"Completed cross-outlet benchmark '{run_title}' across {len(outlets)} outlet(s) (ranked={ranked_cnt}).",
        metadata={"run_uid": bm_run.run_uid, "scope_type": scope_type, "findings_count": len(findings)},
    )
    db.commit()
    db.refresh(bm_run)
    return bm_run


def ensure_run_accessible(
    db: Session,
    run: BenchmarkRun,
    allowed_outlet_ids: Optional[list[int]],
) -> None:
    """Fails closed (403) if any outlet in a persisted run is outside caller scope."""
    if allowed_outlet_ids is None:
        return
    allowed_set = set(allowed_outlet_ids)
    run_outlets = set(run.outlet_ids_json or [])
    if not run_outlets or not run_outlets.issubset(allowed_set):
        raise BenchmarkingForbiddenError("You are not authorized to access this benchmark run")


def route_finding_to_recommendation(
    db: Session,
    finding: BenchmarkFinding,
    run: BenchmarkRun,
    current_user: User,
) -> Recommendation:
    """Routes a cross-outlet finding through existing Recommendation + audit governance."""
    if finding.recommendation_id is not None:
        existing = db.query(Recommendation).filter(Recommendation.id == finding.recommendation_id).first()
        if existing:
            return existing

    target_oid = finding.target_outlet_id or finding.source_outlet_id
    priority = "high" if finding.severity == "high" else ("medium" if finding.severity == "medium" else "low")
    rec = Recommendation(
        outlet_id=target_oid,
        title=finding.title[:250],
        description=finding.explanation,
        priority=priority,
        category=finding.domain if finding.domain != "cross_domain" else "overall",
        status="open",
        source_agent="orchestrator",
        analysis_method="cross_outlet_benchmark_v1",
        severity=finding.severity,
        confidence=None,
        risk_class="approval_required",
        evidence_json={
            "benchmark_run_uid": run.run_uid,
            "finding_uid": finding.finding_uid,
            "finding_type": finding.finding_type,
            "metric_key": finding.metric_key,
            "observation_kind": finding.observation_kind,
            "evidence_refs": finding.evidence_refs_json,
        },
    )
    db.add(rec)
    db.flush()

    finding.recommendation_id = rec.id
    finding.status = "ROUTED_TO_RECOMMENDATION"
    record_audit_event(
        db,
        entity_type="benchmark_finding",
        entity_id=finding.id,
        event_name="benchmark.finding_routed",
        actor_type="user",
        actor_label=current_user.email,
        actor_user_id=current_user.id,
        outlet_id=target_oid,
        reason=f"Routed benchmark finding {finding.finding_uid} to Recommendation #{rec.id} (open for human review).",
        metadata={"recommendation_id": rec.id, "run_uid": run.run_uid},
    )
    db.commit()
    db.refresh(rec)
    return rec


def trigger_orchestration_for_run(
    db: Session,
    bm_run: BenchmarkRun,
    current_user: User,
) -> dict[str, Any]:
    """Reuses existing Module 7 OrchestrationCoordinator idempotently for cross-outlet follow-up."""
    if bm_run.orchestration_run_id is not None:
        from app.models.orchestration import OrchestrationRun
        existing = db.query(OrchestrationRun).filter(OrchestrationRun.id == bm_run.orchestration_run_id).first()
        if existing:
            return {
                "benchmark_run_uid": bm_run.run_uid,
                "orchestration_run_id": existing.id,
                "orchestration_run_uid": existing.run_uid,
                "orchestration_status": existing.status,
                "reused": True,
            }

    coordinator = OrchestrationCoordinator()
    objective = (
        f"Investigate cross-outlet benchmark '{bm_run.title}' ({bm_run.run_uid}): "
        f"compare leaders {bm_run.summary_json.get('leaders', [])} and lagging outlets "
        f"{bm_run.summary_json.get('laggards', [])}, detect operational conflicts, and propose evidence-backed actions."
    )
    orch_run, created = coordinator.create_run(
        db,
        title=f"Cross-Outlet Review: {bm_run.run_uid}",
        objective=objective,
        outlet_id=(bm_run.outlet_ids_json[0] if len(bm_run.outlet_ids_json or []) == 1 else None),
        network_region=bm_run.region,
        trigger_type="benchmark_review",
        priority="medium",
        idempotency_key=f"bm_orch_{bm_run.run_uid}",
        requested_by_user_id=current_user.id,
    )
    if created or orch_run.status == "PLANNED":
        executed = coordinator.execute_run(
            db,
            orch_run,
            allowed_outlet_ids=(bm_run.outlet_ids_json if current_user.role.name != "admin" else None),
            actor_user_id=current_user.id,
            actor_label=current_user.email,
        )
    else:
        executed = orch_run
    bm_run.orchestration_run_id = executed.id
    record_audit_event(
        db,
        entity_type="benchmark_run",
        entity_id=bm_run.id,
        event_name="benchmark.orchestration_triggered",
        actor_type="user",
        actor_label=current_user.email,
        actor_user_id=current_user.id,
        outlet_id=(bm_run.outlet_ids_json[0] if len(bm_run.outlet_ids_json or []) == 1 else None),
        reason=f"Triggered Module 7 orchestration run {executed.run_uid} for benchmark {bm_run.run_uid}.",
        metadata={"orchestration_run_id": executed.id, "orchestration_run_uid": executed.run_uid},
    )
    db.commit()
    return {
        "benchmark_run_uid": bm_run.run_uid,
        "orchestration_run_id": executed.id,
        "orchestration_run_uid": executed.run_uid,
        "orchestration_status": executed.status,
        "reused": not created,
    }


def compute_trends(
    db: Session,
    *,
    allowed_outlet_ids: Optional[list[int]],
    requested_outlet_ids: Optional[list[int]] = None,
    region: Optional[str] = None,
    periods: int = 4,
    bucket_days: int = 30,
) -> dict[str, Any]:
    """Computes real multi-window performance trends strictly within caller scope."""
    outlets = resolve_authorized_outlets(
        db,
        allowed_outlet_ids,
        requested_outlet_ids=requested_outlet_ids,
        region=region,
        include_inactive=False,
    )
    if not outlets:
        return {"periods": [], "series": [], "bucket_days": bucket_days}

    today = date.today()
    windows: list[tuple[date, date, str]] = []
    for i in range(periods - 1, -1, -1):
        w_end = today - timedelta(days=i * bucket_days)
        w_start = w_end - timedelta(days=bucket_days - 1)
        windows.append((w_start, w_end, f"{w_start.isoformat()}..{w_end.isoformat()}"))

    series = []
    for o in outlets:
        points = []
        for w_start, w_end, label in windows:
            m, _ = collect_outlet_metrics(db, o.id, w_start, w_end)
            points.append({
                "period": label,
                "period_start": w_start.isoformat(),
                "period_end": w_end.isoformat(),
                "revenue": m["revenue"]["value"],
                "gross_margin_pct": m["gross_margin_pct"]["value"],
                "inventory_health_pct": m["inventory_health_pct"]["value"],
                "attendance_rate_pct": m["attendance_rate_pct"]["value"],
            })
        series.append({
            "outlet_id": o.id,
            "outlet_name": o.name,
            "outlet_code": o.code,
            "region": o.region,
            "points": points,
        })

    return {
        "bucket_days": bucket_days,
        "periods": [w[2] for w in windows],
        "series": series,
    }
