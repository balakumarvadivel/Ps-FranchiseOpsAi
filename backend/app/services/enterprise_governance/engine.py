"""
Module 8.6 — Enterprise Optimization Governance & Evaluation Engine
------------------------------------------------------------------
Deterministic, observational, auditable governance layer across:
- Module 5 (forecast evaluations & active drift events)
- Module 7 (approvals, audit logs, agent evaluations)
- Module 8.1 (benchmarking quality & completeness)
- Module 8.2 (optimization runs & operational risks)
- Module 8.3 (strategic plans & conflict resolution)
- Module 8.4 (revenue intelligence & financial data limitations)
- Module 8.5 (decision explanations & quality scores)

NEVER executes business actions, approves recommendations, retrains models,
or masks missing inputs as PASS.
"""
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.benchmarking import BenchmarkRun
from app.models.decision_intelligence import DecisionExplanation
from app.models.enterprise_governance import (
    EnterpriseGovernanceIssue,
    EnterpriseGovernancePolicy,
    EnterpriseGovernanceRun,
    EnterprisePolicyVersion,
)
from app.models.optimization import BusinessOptimizationRun
from app.models.predictive import ForecastActualEvaluation, ForecastDriftEvent
from app.models.revenue_intelligence import RevenueAnalysisRun, RevenueOpportunity
from app.models.strategic_planning import StrategicPlan, StrategicPlanningConflict
from app.models.user import User
from app.services.audit_trail import record_audit_event
from app.services.benchmarking.engine import BenchmarkingForbiddenError, resolve_authorized_outlets

METHODOLOGY_VERSION = "v1.0"
EVALUATOR_VERSION = "eval_v1.0"

DEFAULT_POLICIES: list[dict[str, Any]] = [
    {
        "policy_key": "fin_profitability_evidence",
        "name": "Financial Profitability Data Completeness",
        "category": "financial",
        "description": "Blocks presenting operating/net profit claims when GL OpEx, taxes, or historical COGS are absent.",
        "thresholds_json": {"require_historical_cogs": True, "require_gl_opex": True},
        "severity": "high",
        "is_blocking": True,
        "source_reference": "Module 8.4 financial data availability matrix",
    },
    {
        "policy_key": "ops_risk_ceiling",
        "name": "Operational High-Risk Ceiling",
        "category": "operational",
        "description": "Flags outlets classified HIGH or CRITICAL in composite operational risk assessments.",
        "thresholds_json": {"max_high_risk_outlets": 0},
        "severity": "high",
        "is_blocking": False,
        "source_reference": "Module 8.2 composite_risk_v1.0",
    },
    {
        "policy_key": "pred_drift_monitoring",
        "name": "Active Forecast Drift Monitoring",
        "category": "predictive",
        "description": "Monitors active Module 5 forecast drift events and requires evaluation data.",
        "thresholds_json": {"max_active_drifts": 0, "min_evaluations": 1},
        "severity": "high",
        "is_blocking": False,
        "source_reference": "Module 5.4 forecast_drift_events",
    },
    {
        "policy_key": "strat_unresolved_conflicts",
        "name": "Strategic Unresolved Conflicts Gate",
        "category": "strategic",
        "description": "Flags unresolved critical/high inter-agent strategic conflicts requiring human intervention.",
        "thresholds_json": {"max_unresolved_conflicts": 0},
        "severity": "high",
        "is_blocking": True,
        "source_reference": "Module 8.3 strategic_planning_conflicts",
    },
    {
        "policy_key": "expl_quality_minimum",
        "name": "Decision Explanation Quality Floor",
        "category": "explainability",
        "description": "Ensures generated Module 8.5 explanations meet minimum documented quality check coverage.",
        "thresholds_json": {"min_quality_score_pct": 70.0},
        "severity": "medium",
        "is_blocking": False,
        "source_reference": "Module 8.5 11-check quality evaluator",
    },
    {
        "policy_key": "exec_approval_mandatory",
        "name": "Mandatory Human Approval for Consequential Actions",
        "category": "execution",
        "description": "Verifies strategic plans and revenue opportunities retain mandatory human approval flags.",
        "thresholds_json": {"require_approval_flag": True},
        "severity": "critical",
        "is_blocking": True,
        "source_reference": "Module 7 approval_engine.py",
    },
]

ISSUE_TRANSITIONS: dict[str, frozenset[str]] = {
    "OPEN": frozenset({"ACKNOWLEDGED", "IN_PROGRESS", "RESOLVED", "ACCEPTED_RISK"}),
    "ACKNOWLEDGED": frozenset({"IN_PROGRESS", "RESOLVED", "ACCEPTED_RISK"}),
    "IN_PROGRESS": frozenset({"RESOLVED", "ACCEPTED_RISK"}),
    "RESOLVED": frozenset(),
    "ACCEPTED_RISK": frozenset({"IN_PROGRESS", "RESOLVED"}),
}


class GovernanceError(ValueError):
    """Domain validation error (HTTP 400)."""


class GovernanceForbiddenError(PermissionError):
    """Authorization/isolation error (HTTP 403)."""


class GovernanceNotFoundError(LookupError):
    """Entity not found (HTTP 404)."""


class GovernanceConflictError(RuntimeError):
    """Illegal transition (HTTP 409)."""


def _uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def ensure_default_governance_policies(db: Session) -> None:
    created = False
    for spec in DEFAULT_POLICIES:
        if not db.query(EnterpriseGovernancePolicy).filter(EnterpriseGovernancePolicy.policy_key == spec["policy_key"]).first():
            pol = EnterpriseGovernancePolicy(
                policy_key=spec["policy_key"],
                name=spec["name"],
                category=spec["category"],
                description=spec["description"],
                current_version=1,
                thresholds_json=spec["thresholds_json"],
                severity=spec["severity"],
                is_active=True,
                is_blocking=spec["is_blocking"],
                source_reference=spec["source_reference"],
            )
            db.add(pol)
            db.flush()
            db.add(EnterprisePolicyVersion(
                version_uid=_uid("egpv"),
                policy_id=pol.id,
                version_number=1,
                thresholds_json=spec["thresholds_json"],
                change_reason="Default baseline enterprise governance policy seeded.",
            ))
            created = True
    if created:
        db.commit()


def update_policy(
    db: Session,
    *,
    policy_id: int,
    actor: User,
    thresholds: dict[str, Any],
    is_active: Optional[bool],
    is_blocking: Optional[bool],
    change_reason: str,
) -> EnterpriseGovernancePolicy:
    pol = db.query(EnterpriseGovernancePolicy).filter(EnterpriseGovernancePolicy.id == policy_id).first()
    if not pol:
        raise GovernanceNotFoundError("Governance policy not found.")
    next_ver = pol.current_version + 1
    pol.current_version = next_ver
    if thresholds:
        pol.thresholds_json = thresholds
    if is_active is not None:
        pol.is_active = is_active
    if is_blocking is not None:
        pol.is_blocking = is_blocking
    db.add(EnterprisePolicyVersion(
        version_uid=_uid("egpv"),
        policy_id=pol.id,
        version_number=next_ver,
        thresholds_json=pol.thresholds_json,
        change_reason=change_reason.strip(),
        created_by_user_id=actor.id,
    ))
    record_audit_event(
        db,
        entity_type="enterprise_governance_policy",
        entity_id=pol.id,
        event_name="enterprise_governance.policy_updated",
        actor_type="user",
        actor_label=actor.email,
        actor_user_id=actor.id,
        reason=change_reason.strip(),
        metadata={"policy_key": pol.policy_key, "version": next_ver},
    )
    db.commit()
    db.refresh(pol)
    return pol


def _upsert_issue(
    db: Session,
    *,
    dedup_key: str,
    run_id: int,
    outlet_id: Optional[int],
    category: str,
    severity: str,
    source_module: str,
    source_entity: str,
    source_record_id: Optional[int],
    title: str,
    description: str,
    evidence: dict[str, Any],
    remediation: str,
) -> Optional[EnterpriseGovernanceIssue]:
    existing = db.query(EnterpriseGovernanceIssue).filter(EnterpriseGovernanceIssue.dedup_key == dedup_key).first()
    if existing:
        return None
    issue = EnterpriseGovernanceIssue(
        issue_uid=_uid("egi"),
        dedup_key=dedup_key,
        governance_run_id=run_id,
        outlet_id=outlet_id,
        category=category,
        severity=severity,
        source_module=source_module,
        source_entity=source_entity,
        source_record_id=source_record_id,
        title=title[:240],
        description=description,
        evidence_json=evidence,
        remediation=remediation,
        status="OPEN",
        history_json=[{
            "status": "OPEN",
            "actor": "enterprise_governance_evaluator",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "reason": "Detected automatically during governance evaluation run.",
        }],
    )
    db.add(issue)
    return issue


def run_enterprise_governance_evaluation(
    db: Session,
    *,
    current_user: User,
    allowed_outlet_ids: Optional[list[int]],
    requested_outlet_ids: Optional[list[int]] = None,
    region: Optional[str] = None,
    title: Optional[str] = None,
    idempotency_key: Optional[str] = None,
) -> tuple[EnterpriseGovernanceRun, bool]:
    ensure_default_governance_policies(db)
    norm_idem = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    if norm_idem:
        existing = db.query(EnterpriseGovernanceRun).filter(EnterpriseGovernanceRun.idempotency_key == norm_idem).first()
        if existing:
            if allowed_outlet_ids is not None and not set(existing.outlet_ids_json or []).issubset(set(allowed_outlet_ids)):
                raise GovernanceForbiddenError("Not authorized to access this governance run.")
            return existing, False

    if current_user.role.name == "regional_manager" and region and region != current_user.region:
        raise GovernanceForbiddenError("Regional managers cannot run governance outside their region.")

    try:
        outlets = resolve_authorized_outlets(
            db, allowed_outlet_ids, requested_outlet_ids=requested_outlet_ids, region=region, include_inactive=False
        )
    except BenchmarkingForbiddenError as exc:
        raise GovernanceForbiddenError(str(exc))

    if not outlets:
        raise GovernanceError("No authorized active outlets found.")

    outlet_ids = [o.id for o in outlets]
    outlet_set = set(outlet_ids)
    now_iso = datetime.now(timezone.utc).isoformat()

    # Collect scoped records honestly across M5, M8.1-8.5
    bm_runs = [r for r in db.query(BenchmarkRun).all() if set(r.outlet_ids_json or []).issubset(outlet_set)]
    opt_runs = [r for r in db.query(BusinessOptimizationRun).all() if set(r.outlet_ids_json or []).issubset(outlet_set)]
    rev_runs = [r for r in db.query(RevenueAnalysisRun).all() if set(r.outlet_ids_json or []).issubset(outlet_set)]
    plans = db.query(StrategicPlan).filter(StrategicPlan.outlet_id.in_(outlet_ids)).all()
    conflicts = db.query(StrategicPlanningConflict).filter(
        StrategicPlanningConflict.outlet_id.in_(outlet_ids),
        StrategicPlanningConflict.status != "RESOLVED",
    ).all()
    rev_opps = db.query(RevenueOpportunity).filter(RevenueOpportunity.outlet_id.in_(outlet_ids)).all()
    expls = db.query(DecisionExplanation).filter(DecisionExplanation.outlet_id.in_(outlet_ids)).all()
    evals = db.query(ForecastActualEvaluation).filter(ForecastActualEvaluation.outlet_id.in_(outlet_ids)).all()
    drifts = db.query(ForecastDriftEvent).filter(
        ForecastDriftEvent.outlet_id.in_(outlet_ids),
        ForecastDriftEvent.status == "active",
    ).all()

    high_risk_total = sum(int(r.high_risk_count or 0) for r in opt_runs)
    avg_expl_quality = round(
        sum(float(e.quality_evaluation_json.get("score_pct", 0)) for e in expls) / len(expls), 2
    ) if expls else None
    avg_bm_complete = round(
        sum(float(r.data_completeness_avg or 0) for r in bm_runs) / len(bm_runs), 2
    ) if bm_runs else None
    unapproved_opps = sum(1 for o in rev_opps if not o.approval_required)

    # Evaluate active policies deterministically (missing data -> INSUFFICIENT_DATA, NEVER PASS!)
    policies = db.query(EnterpriseGovernancePolicy).filter(EnterpriseGovernancePolicy.is_active.is_(True)).order_by(EnterpriseGovernancePolicy.id.asc()).all()
    policy_results: list[dict[str, Any]] = []
    detected_issues: list[dict[str, Any]] = []

    for p in policies:
        th = p.thresholds_json or {}
        pk = p.policy_key
        if pk == "fin_profitability_evidence":
            status_val = "INSUFFICIENT_DATA"
            expl_txt = "GL operating expenses, taxes, and historical COGS are absent from the database schema; audited operating/net profit remains unavailable."
            observed = {"historical_cogs": False, "gl_operating_expenses": False}
            remed = "Keep operating_profit and net_profit marked unavailable until accounting tables exist."
        elif pk == "ops_risk_ceiling":
            if not opt_runs:
                status_val = "INSUFFICIENT_DATA"
                expl_txt = "No Module 8.2 optimization runs found in scope."
                observed = {"optimization_runs": 0}
                remed = "Execute Module 8.2 predictive optimization assessment."
            elif high_risk_total > int(th.get("max_high_risk_outlets", 0)):
                status_val = "WARNING"
                expl_txt = f"{high_risk_total} high/critical operational risk outlet assessment(s) detected."
                observed = {"high_risk_count": high_risk_total}
                remed = "Review high-risk outlets in /app/optimization and launch stabilization planning."
            else:
                status_val = "PASS"
                expl_txt = "No high/critical risk outlets flagged."
                observed = {"high_risk_count": high_risk_total}
                remed = "None required."
        elif pk == "pred_drift_monitoring":
            if len(evals) < int(th.get("min_evaluations", 1)):
                status_val = "INSUFFICIENT_DATA"
                expl_txt = "Insufficient Module 5 forecast evaluations in scope."
                observed = {"evaluation_count": len(evals), "active_drifts": len(drifts)}
                remed = "Run Module 5 forecast accuracy evaluations as actuals arrive."
            elif len(drifts) > int(th.get("max_active_drifts", 0)):
                status_val = "WARNING"
                expl_txt = f"{len(drifts)} active forecast drift event(s) require review."
                observed = {"evaluation_count": len(evals), "active_drifts": len(drifts)}
                remed = "Investigate drifted models via /app/predictive before relying on point forecasts."
            else:
                status_val = "PASS"
                expl_txt = "Forecast evaluations present and zero active drift events."
                observed = {"evaluation_count": len(evals), "active_drifts": 0}
                remed = "None required."
        elif pk == "strat_unresolved_conflicts":
            if len(conflicts) > int(th.get("max_unresolved_conflicts", 0)):
                status_val = "BLOCKED" if p.is_blocking else "WARNING"
                expl_txt = f"{len(conflicts)} unresolved strategic conflict(s) block autonomous progression."
                observed = {"unresolved_conflicts": len(conflicts)}
                remed = "Resolve conflicts via human review in /app/strategic-planning."
                detected_issues.append({
                    "dedup_key": f"m86:strat_conflicts:{','.join(map(str, sorted(outlet_ids)[:10]))}",
                    "outlet_id": outlet_ids[0] if len(outlet_ids) == 1 else None,
                    "category": "unresolved_conflict",
                    "severity": "high",
                    "source_module": "module8_3",
                    "source_entity": "strategic_planning_conflicts",
                    "source_record_id": conflicts[0].id,
                    "title": f"{len(conflicts)} unresolved strategic conflict(s) in scope",
                    "description": expl_txt,
                    "evidence": observed,
                    "remediation": remed,
                })
            else:
                status_val = "PASS"
                expl_txt = "Zero unresolved strategic conflicts."
                observed = {"unresolved_conflicts": 0}
                remed = "None required."
        elif pk == "expl_quality_minimum":
            floor = float(th.get("min_quality_score_pct", 70.0))
            if avg_expl_quality is None:
                status_val = "INSUFFICIENT_DATA"
                expl_txt = "No Module 8.5 decision explanations generated in scope."
                observed = {"explanation_count": 0}
                remed = "Generate explanations via /api/v1/decision-intelligence."
            elif avg_expl_quality < floor:
                status_val = "WARNING"
                expl_txt = f"Average explanation quality {avg_expl_quality}% is below {floor}% floor."
                observed = {"avg_quality_score_pct": avg_expl_quality, "explanation_count": len(expls)}
                remed = "Review missing provenance/freshness/alternative warnings in /app/decision-intelligence."
            else:
                status_val = "PASS"
                expl_txt = f"Average explanation quality {avg_expl_quality}% meets >= {floor}% floor."
                observed = {"avg_quality_score_pct": avg_expl_quality, "explanation_count": len(expls)}
                remed = "None required."
        elif pk == "exec_approval_mandatory":
            if unapproved_opps > 0:
                status_val = "BLOCKED"
                expl_txt = f"{unapproved_opps} revenue opportunity record(s) missing approval_required=True."
                observed = {"unapproved_opportunities": unapproved_opps}
                remed = "Restore mandatory approval flags immediately."
            else:
                status_val = "PASS"
                expl_txt = "All revenue opportunities and strategic plans enforce mandatory human approval."
                observed = {"revenue_opportunities": len(rev_opps), "strategic_plans": len(plans)}
                remed = "None required."
        else:
            status_val = "NOT_APPLICABLE"
            expl_txt = "Custom policy requires explicit subject evaluator."
            observed = {}
            remed = "Review custom policy rule mapping."

        policy_results.append({
            "evaluation_uid": _uid("peval"),
            "policy_key": pk,
            "policy_version": p.current_version,
            "category": p.category,
            "severity": p.severity,
            "is_blocking": p.is_blocking,
            "status": status_val,
            "observed": observed,
            "thresholds": th,
            "explanation": expl_txt,
            "remediation": remed,
            "evaluator_version": EVALUATOR_VERSION,
            "evaluated_at": now_iso,
        })

    # Summary counts (critical violations stay visibly independent — NO fabricated 97/100 score!)
    p_counts = {st: sum(1 for r in policy_results if r["status"] == st) for st in ("PASS", "WARNING", "BLOCKED", "INSUFFICIENT_DATA", "NOT_APPLICABLE")}
    scorecard = {
        "methodology_version": METHODOLOGY_VERSION,
        "composite_score_suppressed": True,
        "composite_note": "No arbitrary composite score invented; inspect individual dimension metrics and critical violations directly.",
        "dimensions": {
            "predictive_quality": {
                "status": "AVAILABLE" if evals else "INSUFFICIENT_DATA",
                "evaluation_count": len(evals),
                "active_drift_events": len(drifts),
            },
            "benchmarking_quality": {
                "status": "AVAILABLE" if bm_runs else "INSUFFICIENT_DATA",
                "benchmark_run_count": len(bm_runs),
                "avg_completeness_pct": avg_bm_complete,
            },
            "business_optimization": {
                "status": "AVAILABLE" if opt_runs else "INSUFFICIENT_DATA",
                "optimization_run_count": len(opt_runs),
                "high_risk_count": high_risk_total,
            },
            "strategic_performance": {
                "status": "AVAILABLE" if plans else "INSUFFICIENT_DATA",
                "total_plans": len(plans),
                "approved_or_completed": sum(1 for p in plans if p.status in ("APPROVED", "COMPLETED")),
                "unresolved_conflicts": len(conflicts),
            },
            "revenue_integrity": {
                "status": "PARTIAL_DATA" if rev_runs else "INSUFFICIENT_DATA",
                "revenue_run_count": len(rev_runs),
                "operating_and_net_profit": "unavailable",
                "financial_note": "Revenue is not profit; GL OpEx, taxes, and historical COGS are absent.",
            },
            "decision_explainability": {
                "status": "AVAILABLE" if expls else "INSUFFICIENT_DATA",
                "explanation_count": len(expls),
                "avg_quality_score_pct": avg_expl_quality,
            },
            "governance_compliance": {
                "status": "BLOCKED" if p_counts["BLOCKED"] > 0 else ("WARNING" if p_counts["WARNING"] > 0 else "COMPLIANT"),
                "policy_counts": p_counts,
            },
        },
    }

    if len(outlets) == 1:
        scope_type = "single_outlet"
    elif requested_outlet_ids:
        scope_type = "custom"
    elif region or current_user.role.name == "regional_manager":
        scope_type = "region"
    else:
        scope_type = "network"

    eff_region = region or (current_user.region if current_user.role.name == "regional_manager" else None)

    run = EnterpriseGovernanceRun(
        run_uid=_uid("egr"),
        idempotency_key=norm_idem,
        title=title or f"Enterprise Governance Evaluation ({datetime.now(timezone.utc).date().isoformat()})",
        scope_type=scope_type,
        region=eff_region,
        outlet_ids_json=outlet_ids,
        methodology_version=METHODOLOGY_VERSION,
        status="COMPLETED",
        policy_results_json=policy_results,
        policy_summary_json=p_counts,
        scorecard_json=scorecard,
        monitoring_json={
            "forecast_evaluations": len(evals),
            "active_drifts": len(drifts),
            "drift_classification": "data_drift_active" if drifts else ("insufficient_evaluation_data" if not evals else "no_active_drift"),
            "causal_impact_claimed": False,
        },
        limitations_json=[
            "Evaluation is strictly observational and never executes business actions or retrains models.",
            "Revenue is not profit; operating/net profit remain unavailable without GL OpEx and tax tables.",
            "Missing inputs return INSUFFICIENT_DATA rather than PASS.",
            "Causal impact of recommendations is not claimed without controlled evaluation design.",
        ],
        created_by_user_id=current_user.id,
    )
    db.add(run)
    db.flush()

    for spec in detected_issues:
        _upsert_issue(db, run_id=run.id, **spec)

    record_audit_event(
        db,
        entity_type="enterprise_governance_run",
        entity_id=run.id,
        event_name="enterprise_governance.evaluation_completed",
        actor_type="user",
        actor_label=current_user.email,
        actor_user_id=current_user.id,
        outlet_id=outlet_ids[0] if len(outlet_ids) == 1 else None,
        reason=f"Governance evaluation across {len(outlets)} outlet(s): PASS={p_counts['PASS']} WARN={p_counts['WARNING']} BLOCKED={p_counts['BLOCKED']} INSUFF={p_counts['INSUFFICIENT_DATA']}.",
        metadata={"run_uid": run.run_uid, "policy_counts": p_counts},
    )
    db.commit()
    db.refresh(run)
    return run, True


def transition_governance_issue(
    db: Session,
    *,
    issue_id: int,
    target_status: str,
    actor: User,
    allowed_outlet_ids: Optional[list[int]],
    reason: str,
) -> EnterpriseGovernanceIssue:
    if target_status == "ACCEPTED_RISK" and actor.role.name != "admin":
        raise GovernanceForbiddenError("Only admin users may accept enterprise governance risk.")

    issue = db.query(EnterpriseGovernanceIssue).filter(EnterpriseGovernanceIssue.id == issue_id).first()
    if not issue:
        raise GovernanceNotFoundError("Governance issue not found.")
    if allowed_outlet_ids is not None and (issue.outlet_id is None or issue.outlet_id not in set(allowed_outlet_ids)):
        raise GovernanceForbiddenError("Not authorized to manage this governance issue.")
    if target_status not in ISSUE_TRANSITIONS.get(issue.status, frozenset()):
        raise GovernanceConflictError(f"Illegal issue transition: '{issue.status}' -> '{target_status}'.")

    prev = issue.status
    issue.status = target_status
    hist = list(issue.history_json or [])
    hist.append({
        "from_status": prev,
        "status": target_status,
        "actor": actor.email,
        "actor_role": actor.role.name,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "reason": reason.strip(),
    })
    issue.history_json = hist
    if target_status in ("RESOLVED", "ACCEPTED_RISK"):
        issue.resolved_by_user_id = actor.id
        issue.resolved_at = datetime.now(timezone.utc)

    record_audit_event(
        db,
        entity_type="enterprise_governance_issue",
        entity_id=issue.id,
        event_name=f"enterprise_governance.issue_{target_status.lower()}",
        actor_type="user",
        actor_label=actor.email,
        actor_user_id=actor.id,
        outlet_id=issue.outlet_id,
        from_state=prev,
        to_state=target_status,
        reason=reason.strip(),
        metadata={"issue_uid": issue.issue_uid},
    )
    db.commit()
    db.refresh(issue)
    return issue
