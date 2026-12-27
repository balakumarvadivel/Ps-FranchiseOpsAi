"""
Deterministic, Evidence-Based Agent Performance Evaluation Engine.

Safety rules:
- NEVER fabricates scores for agents with no completed tasks or insufficient evidence.
- When denominator is 0, percentage metrics are strictly `None` (never 0% or 100%).
- Missing/unverified outcomes are NEVER counted as failures.
- Reuses existing tables across Phases 2–7.5 (zero duplicate metrics storage).
"""
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.runtime import AGENT_REGISTRY, ensure_agents_seeded
from app.models.agents import AgentExecution
from app.models.ai import Recommendation
from app.models.collaboration import AgentCollaborativeFinding, AgentDelegation
from app.models.governance_eval import (
    AgentEvaluationResult,
    AgentEvaluationRun,
)
from app.models.learning import (
    AgentLearningEvaluation,
    AgentLearningFeedback,
    AgentLearningOutcome,
    AgentLearningProfile,
)
from app.models.orchestration import OrchestrationConflictResolution, OrchestrationTask
from app.models.risk_autonomy import ExecutionDecision, RiskAssessment
from app.models.user import User
from app.services.governance_eval.lifecycle import (
    GovernanceError,
    POLICY_VERSION,
    log_governance_audit,
)
from app.services.realtime import broker

MIN_SUFFICIENT_SAMPLES = 3
DEGRADATION_DROP_PTS = 15.0


def _pct(num: int, den: int) -> Optional[float]:
    if den <= 0:
        return None
    return round((num / den) * 100.0, 2)


def _compute_agent_evaluation(
    db: Session,
    *,
    agent_key: str,
    outlet_id: Optional[int],
    window_days: int,
    orchestration_run_id: Optional[int] = None,
) -> dict[str, Any]:
    since = datetime.now(timezone.utc) - timedelta(days=max(1, window_days))

    # 1. Operational metrics (AgentExecution + OrchestrationTask)
    ex_q = db.query(AgentExecution).filter(AgentExecution.agent_key == agent_key, AgentExecution.started_at >= since)
    ot_q = db.query(OrchestrationTask).filter(OrchestrationTask.assigned_agent_key == agent_key, OrchestrationTask.created_at >= since)
    if outlet_id is not None:
        ex_q = ex_q.filter(AgentExecution.outlet_id == outlet_id)
        ot_q = ot_q.filter(OrchestrationTask.outlet_id == outlet_id)
    if orchestration_run_id is not None:
        ot_q = ot_q.filter(OrchestrationTask.run_id == orchestration_run_id)
    ex_rows = ex_q.all()
    ot_rows = ot_q.all()

    done_ex = [r for r in ex_rows if r.status in ("succeeded", "failed")]
    ex_ok = sum(1 for r in done_ex if r.status == "succeeded")
    ex_fail = sum(1 for r in done_ex if r.status == "failed")
    ex_retries = sum(1 for r in ex_rows if (r.attempt or 1) > 1)
    durations = [float(r.duration_ms) for r in done_ex if r.duration_ms is not None]
    avg_latency = round(sum(durations) / len(durations), 2) if durations else None

    ot_done = [t for t in ot_rows if t.status in ("COMPLETED", "FAILED", "TIMED_OUT")]
    ot_ok = sum(1 for t in ot_done if t.status == "COMPLETED")
    ot_tmo = sum(1 for t in ot_done if t.status == "TIMED_OUT")
    total_tasks = len(done_ex) + len(ot_done)
    total_task_ok = ex_ok + ot_ok

    operational = {
        "executions_completed": len(done_ex),
        "executions_succeeded": ex_ok,
        "executions_failed": ex_fail,
        "orchestration_tasks_completed": len(ot_done),
        "task_success_rate_pct": _pct(total_task_ok, total_tasks),
        "task_failure_rate_pct": _pct(total_tasks - total_task_ok, total_tasks),
        "timeout_rate_pct": _pct(ot_tmo, len(ot_done)),
        "retry_rate_pct": _pct(ex_retries, len(ex_rows)),
        "avg_latency_ms": avg_latency,
        "source": "agent_executions + orchestration_tasks",
    }

    # 2. Decision quality (Recommendations + Phase 7.4 verified outcomes/feedback)
    rec_q = db.query(Recommendation).filter(Recommendation.source_agent == agent_key, Recommendation.created_at >= since)
    fb_q = db.query(AgentLearningFeedback).filter(AgentLearningFeedback.agent_key == agent_key, AgentLearningFeedback.created_at >= since)
    out_q = db.query(AgentLearningOutcome).filter(AgentLearningOutcome.agent_key == agent_key, AgentLearningOutcome.created_at >= since)
    if outlet_id is not None:
        rec_q = rec_q.filter(Recommendation.outlet_id == outlet_id)
        fb_q = fb_q.filter(AgentLearningFeedback.outlet_id == outlet_id)
        out_q = out_q.filter(AgentLearningOutcome.outlet_id == outlet_id)
    recs = rec_q.all()
    fbs = [f for f in fb_q.all() if f.verification_status == "VERIFIED" and not f.is_duplicate_evidence]
    outs = [o for o in out_q.all() if o.verification_status == "VERIFIED" and not o.is_duplicate_evidence]

    rec_resolved = sum(1 for r in recs if r.status in ("resolved", "in_progress"))
    rec_dismissed = sum(1 for r in recs if r.status == "dismissed")
    rec_decided = rec_resolved + rec_dismissed
    out_aligned = sum(1 for o in outs if o.outcome_alignment == "accurate")
    fb_pos = sum(1 for f in fbs if f.feedback_type == "positive")

    decision_quality = {
        "recommendations_total": len(recs),
        "recommendations_decided": rec_decided,
        "recommendation_acceptance_rate_pct": _pct(rec_resolved, rec_decided),
        "recommendation_rejection_rate_pct": _pct(rec_dismissed, rec_decided),
        "verified_feedback_count": len(fbs),
        "verified_feedback_positive_rate_pct": _pct(fb_pos, len(fbs)),
        "verified_outcomes_count": len(outs),
        "outcome_alignment_rate_pct": _pct(out_aligned, len(outs)),
        "missing_outcomes_excluded": True,
        "source": "recommendations + agent_learning_feedback + agent_learning_outcomes",
    }

    # 3. Collaboration quality (Phase 7.3 delegations + findings + Phase 7.2 resolutions)
    del_q = db.query(AgentDelegation).filter(AgentDelegation.target_agent_key == agent_key, AgentDelegation.created_at >= since)
    find_q = db.query(AgentCollaborativeFinding).filter(AgentCollaborativeFinding.originating_agent_key == agent_key, AgentCollaborativeFinding.created_at >= since)
    cr_q = db.query(OrchestrationConflictResolution).filter(OrchestrationConflictResolution.selected_agent_key == agent_key, OrchestrationConflictResolution.created_at >= since)
    if outlet_id is not None:
        del_q = del_q.filter(AgentDelegation.outlet_id == outlet_id)
        cr_q = cr_q.filter(OrchestrationConflictResolution.outlet_id == outlet_id)
    delegs = del_q.all()
    finds = find_q.all()
    cres = cr_q.all()

    del_done = [d for d in delegs if d.status in ("COMPLETED", "FAILED", "TIMED_OUT")]
    del_ok = sum(1 for d in del_done if d.status == "COMPLETED")
    dup_finds = sum(1 for f in finds if f.is_duplicate_evidence)

    collaboration = {
        "delegations_total": len(delegs),
        "delegations_completed": del_ok,
        "delegation_completion_rate_pct": _pct(del_ok, len(del_done)),
        "delegation_failure_rate_pct": _pct(len(del_done) - del_ok, len(del_done)),
        "findings_submitted": len(finds),
        "duplicate_evidence_rate_pct": _pct(dup_finds, len(finds)),
        "conflict_resolutions_selected": len(cres),
        "source": "agent_delegations + agent_collaborative_findings + orchestration_conflict_resolutions",
    }

    # 4. Governance compliance (Phase 7.5 RiskAssessment + ExecutionDecision)
    ed_q = db.query(ExecutionDecision).filter(ExecutionDecision.agent_key == agent_key, ExecutionDecision.created_at >= since)
    ra_q = db.query(RiskAssessment).filter(RiskAssessment.agent_key == agent_key, RiskAssessment.created_at >= since)
    if outlet_id is not None:
        ed_q = ed_q.filter(ExecutionDecision.outlet_id == outlet_id)
        ra_q = ra_q.filter(RiskAssessment.outlet_id == outlet_id)
    eds = ed_q.all()
    ras = ra_q.all()

    rejected_cnt = sum(1 for d in eds if d.decision == "REJECT")
    approval_cnt = sum(1 for d in eds if d.decision == "REQUIRE_HUMAN_APPROVAL")
    auto_cnt = sum(1 for d in eds if d.decision == "AUTO_EXECUTE")
    critical_cnt = sum(1 for r in ras if r.risk_level == "CRITICAL")

    governance = {
        "execution_decisions_total": len(eds),
        "auto_execute_count": auto_cnt,
        "approval_required_count": approval_cnt,
        "rejected_policy_violations": rejected_cnt,
        "critical_risk_assessments": critical_cnt,
        "compliance_rate_pct": _pct(len(eds) - rejected_cnt, len(eds)),
        "source": "execution_decisions + risk_assessments",
    }

    # 5. Learning effectiveness (Phase 7.4 Evaluations + Profiles)
    le_q = db.query(AgentLearningEvaluation).filter(AgentLearningEvaluation.agent_key == agent_key).order_by(AgentLearningEvaluation.created_at.desc(), AgentLearningEvaluation.id.desc())
    lp_q = db.query(AgentLearningProfile).filter(AgentLearningProfile.agent_key == agent_key)
    if outlet_id is not None:
        le_q = le_q.filter(AgentLearningEvaluation.outlet_id == outlet_id)
        lp_q = lp_q.filter(AgentLearningProfile.outlet_id == outlet_id)
    latest_le = le_q.first()
    profiles = lp_q.all()
    active_prof = next((p for p in profiles if p.status == "ACTIVE"), None)
    rollback_cnt = sum(1 for p in profiles if p.status == "ROLLED_BACK")

    score_delta = None
    if latest_le and latest_le.performance_score is not None and latest_le.baseline_score is not None:
        score_delta = round(float(latest_le.performance_score) - float(latest_le.baseline_score), 2)

    learning = {
        "latest_evidence_quality": latest_le.evidence_quality_status if latest_le else None,
        "latest_learning_score": float(latest_le.performance_score) if (latest_le and latest_le.performance_score is not None) else None,
        "baseline_learning_score": float(latest_le.baseline_score) if (latest_le and latest_le.baseline_score is not None) else None,
        "before_after_delta": score_delta,
        "degradation_detected": bool(latest_le.degradation_detected) if latest_le else False,
        "active_profile_version": active_prof.version if active_prof else None,
        "profile_rollbacks": rollback_cnt,
        "source": "agent_learning_evaluations + agent_learning_profiles",
    }

    # Overall composite score (ONLY when sufficient real evidence exists!)
    total_samples = total_tasks + len(fbs) + len(outs) + len(del_done) + len(eds)
    component_scores: list[float] = []
    if operational["task_success_rate_pct"] is not None:
        component_scores.append(operational["task_success_rate_pct"])
    if decision_quality["verified_feedback_positive_rate_pct"] is not None:
        component_scores.append(decision_quality["verified_feedback_positive_rate_pct"])
    if decision_quality["outcome_alignment_rate_pct"] is not None:
        component_scores.append(decision_quality["outcome_alignment_rate_pct"])
    if collaboration["delegation_completion_rate_pct"] is not None:
        component_scores.append(collaboration["delegation_completion_rate_pct"])
    if governance["compliance_rate_pct"] is not None:
        component_scores.append(governance["compliance_rate_pct"])

    findings: list[str] = []
    warnings: list[str] = []
    recs_out: list[str] = []

    if total_samples < MIN_SUFFICIENT_SAMPLES or not component_scores:
        evidence_status = "INSUFFICIENT_DATA"
        confidence_level = "NONE" if total_samples == 0 else "LOW"
        overall_score = None
        findings.append(
            f"Only {total_samples} verified/completed observation(s) in {window_days}d window "
            f"(minimum {MIN_SUFFICIENT_SAMPLES} required); overall score intentionally omitted."
        )
    else:
        evidence_status = "SUFFICIENT"
        confidence_level = "HIGH" if total_samples >= 10 else "MEDIUM"
        overall_score = round(sum(component_scores) / len(component_scores), 2)
        findings.append(f"Composite score {overall_score} computed across {len(component_scores)} populated metric dimension(s) from {total_samples} observation(s).")

    if rejected_cnt > 0:
        warnings.append(f"{rejected_cnt} rejected/policy-violating execution decision(s) detected.")
        recs_out.append("Review agent governance status and consider RESTRICTED mode if violations persist.")
    if learning["degradation_detected"]:
        warnings.append("Recent adaptive-learning degradation warning is active.")
        recs_out.append("Inspect Phase 7.4 learning evaluation and consider rolling back active profile if needed.")
    if duplicate_rate := collaboration["duplicate_evidence_rate_pct"]:
        if duplicate_rate > 25.0:
            warnings.append(f"Elevated duplicate collaborative evidence rate ({duplicate_rate}%).")

    return {
        "agent_key": agent_key,
        "sample_count_tasks": total_tasks,
        "sample_count_recommendations": len(recs),
        "sample_count_delegations": len(del_done),
        "sample_count_decisions": len(eds),
        "evidence_status": evidence_status,
        "confidence_level": confidence_level,
        "overall_score": overall_score,
        "operational": operational,
        "decision_quality": decision_quality,
        "collaboration": collaboration,
        "governance": governance,
        "learning": learning,
        "findings": findings,
        "warnings": warnings,
        "recommendations": recs_out,
    }


def run_evaluation(
    db: Session,
    *,
    actor: User,
    scope_type: str = "system",
    agent_key: Optional[str] = None,
    outlet_id: Optional[int] = None,
    window_days: int = 30,
    orchestration_run_id: Optional[int] = None,
    idempotency_key: Optional[str] = None,
) -> tuple[AgentEvaluationRun, list[AgentEvaluationResult], bool]:
    ensure_agents_seeded(db)
    norm_idem = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    if norm_idem:
        existing = db.query(AgentEvaluationRun).filter(AgentEvaluationRun.idempotency_key == norm_idem).first()
        if existing:
            res = db.query(AgentEvaluationResult).filter(AgentEvaluationResult.eval_run_id == existing.id).all()
            return existing, res, False

    if scope_type not in ("system", "agent", "orchestration_run"):
        raise GovernanceError(f"Unsupported scope_type '{scope_type}'.")
    if scope_type == "agent":
        if not agent_key or agent_key not in AGENT_REGISTRY:
            raise GovernanceError(f"Valid registered agent_key required for agent evaluation (got '{agent_key}').")
        targets = [agent_key]
    else:
        targets = list(AGENT_REGISTRY.keys())

    # Find prior run for baseline comparison
    prev_run = (
        db.query(AgentEvaluationRun)
        .filter(
            AgentEvaluationRun.scope_type == scope_type,
            AgentEvaluationRun.agent_key == agent_key,
            AgentEvaluationRun.outlet_id == outlet_id,
        )
        .order_by(AgentEvaluationRun.created_at.desc(), AgentEvaluationRun.id.desc())
        .first()
    )

    eval_run = AgentEvaluationRun(
        eval_run_uid=uuid.uuid4().hex,
        scope_type=scope_type,
        agent_key=agent_key if scope_type == "agent" else None,
        orchestration_run_id=orchestration_run_id,
        outlet_id=outlet_id,
        window_days=max(1, min(365, int(window_days))),
        policy_version=POLICY_VERSION,
        status="COMPLETED",
        baseline_eval_run_id=prev_run.id if prev_run else None,
        idempotency_key=norm_idem,
        triggered_by_user_id=actor.id,
    )
    try:
        db.add(eval_run)
        db.flush()
    except IntegrityError:
        db.rollback()
        if norm_idem:
            existing = db.query(AgentEvaluationRun).filter(AgentEvaluationRun.idempotency_key == norm_idem).first()
            if existing:
                res = db.query(AgentEvaluationResult).filter(AgentEvaluationResult.eval_run_id == existing.id).all()
                return existing, res, False
        raise

    results: list[AgentEvaluationResult] = []
    sufficient_cnt = 0
    degraded_cnt = 0

    for a_key in targets:
        data = _compute_agent_evaluation(
            db,
            agent_key=a_key,
            outlet_id=outlet_id,
            window_days=window_days,
            orchestration_run_id=orchestration_run_id,
        )
        prev_res = (
            db.query(AgentEvaluationResult)
            .filter(
                AgentEvaluationResult.agent_key == a_key,
                AgentEvaluationResult.outlet_id == outlet_id,
                AgentEvaluationResult.overall_score.isnot(None),
            )
            .order_by(AgentEvaluationResult.created_at.desc(), AgentEvaluationResult.id.desc())
            .first()
        )
        baseline_score = float(prev_res.overall_score) if (prev_res and prev_res.overall_score is not None) else None
        degraded = bool(
            baseline_score is not None
            and data["overall_score"] is not None
            and (baseline_score - float(data["overall_score"])) >= DEGRADATION_DROP_PTS
        )
        if degraded:
            degraded_cnt += 1
            data["warnings"].append(f"Performance degraded from baseline {baseline_score} to {data['overall_score']}.")
            data["recommendations"].append("Consider placing agent in MONITORED governance state pending investigation.")
        if data["evidence_status"] == "SUFFICIENT":
            sufficient_cnt += 1

        row = AgentEvaluationResult(
            result_uid=uuid.uuid4().hex,
            eval_run_id=eval_run.id,
            agent_key=a_key,
            outlet_id=outlet_id,
            sample_count_tasks=data["sample_count_tasks"],
            sample_count_recommendations=data["sample_count_recommendations"],
            sample_count_delegations=data["sample_count_delegations"],
            sample_count_decisions=data["sample_count_decisions"],
            evidence_status=data["evidence_status"],
            confidence_level=data["confidence_level"],
            overall_score=data["overall_score"],
            baseline_score=baseline_score,
            degradation_detected=degraded,
            operational_metrics_json=data["operational"],
            decision_quality_metrics_json=data["decision_quality"],
            collaboration_metrics_json=data["collaboration"],
            governance_metrics_json=data["governance"],
            learning_metrics_json=data["learning"],
            findings_json=data["findings"],
            warnings_json=data["warnings"],
            recommendations_json=data["recommendations"],
        )
        db.add(row)
        results.append(row)

    eval_run.degradation_count = degraded_cnt
    eval_run.status = "COMPLETED" if sufficient_cnt > 0 else "INSUFFICIENT_DATA"
    eval_run.summary_json = {
        "agents_evaluated": len(targets),
        "agents_sufficient_data": sufficient_cnt,
        "agents_insufficient_data": len(targets) - sufficient_cnt,
        "degradation_count": degraded_cnt,
        "window_days": eval_run.window_days,
        "policy_version": POLICY_VERSION,
    }
    log_governance_audit(
        db,
        agent_key=agent_key or "system",
        outlet_id=outlet_id,
        event_type="evaluation.run.completed",
        actor=actor,
        from_state=None,
        to_state=eval_run.status,
        reason=f"Evaluated {len(targets)} agent(s) over {eval_run.window_days}d window.",
        metadata=eval_run.summary_json,
        mirror_entity_id=eval_run.id,
    )
    db.commit()
    db.refresh(eval_run)
    for r in results:
        db.refresh(r)
    broker.publish(
        "governance.evaluation_completed",
        {"eval_run_uid": eval_run.eval_run_uid, "status": eval_run.status, "degradation_count": degraded_cnt},
        outlet_id=outlet_id,
        source="agent_governance",
    )
    return eval_run, results, True


def compare_evaluation_runs(
    db: Session,
    *,
    run_a_uid: str,
    run_b_uid: str,
) -> dict[str, Any]:
    ra = db.query(AgentEvaluationRun).filter(AgentEvaluationRun.eval_run_uid == run_a_uid).first()
    rb = db.query(AgentEvaluationRun).filter(AgentEvaluationRun.eval_run_uid == run_b_uid).first()
    if not ra or not rb:
        raise GovernanceError("One or both evaluation run UIDs were not found.")

    res_a = {r.agent_key: r for r in db.query(AgentEvaluationResult).filter(AgentEvaluationResult.eval_run_id == ra.id).all()}
    res_b = {r.agent_key: r for r in db.query(AgentEvaluationResult).filter(AgentEvaluationResult.eval_run_id == rb.id).all()}

    deltas = []
    for k in sorted(set(res_a) | set(res_b)):
        sa = float(res_a[k].overall_score) if (k in res_a and res_a[k].overall_score is not None) else None
        sb = float(res_b[k].overall_score) if (k in res_b and res_b[k].overall_score is not None) else None
        deltas.append({
            "agent_key": k,
            "score_a": sa,
            "score_b": sb,
            "delta": round(sb - sa, 2) if (sa is not None and sb is not None) else None,
            "evidence_status_a": res_a[k].evidence_status if k in res_a else None,
            "evidence_status_b": res_b[k].evidence_status if k in res_b else None,
        })
    return {
        "run_a_uid": run_a_uid,
        "run_b_uid": run_b_uid,
        "comparisons": deltas,
    }
