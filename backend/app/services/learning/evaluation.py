"""
Historical Window Learning Evaluator.

Evaluates agent performance using ONLY verified, non-duplicate evidence:
- Missing/unverified outcomes are NEVER counted as successes or failures.
- Detects single-user feedback dominance (downgrades to INSUFFICIENT_EVIDENCE).
- Integrates Phase 7.3 delegation stats and Phase 7.2 human resolution signals.
- Compares current score against prior evaluation baseline to flag degradation.
"""
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.agents.runtime import AGENT_REGISTRY, ensure_agents_seeded
from app.models.collaboration import AgentDelegation
from app.models.learning import (
    AgentLearningEvaluation,
    AgentLearningFeedback,
    AgentLearningOutcome,
)
from app.models.orchestration import OrchestrationConflictResolution
from app.models.user import User
from app.services.learning.governance import (
    DEGRADATION_DROP_THRESHOLD,
    LearningError,
    MAX_SINGLE_USER_RATIO,
    MIN_CONFIDENCE_THRESHOLD,
    MIN_VERIFIED_SAMPLES,
    log_learning_audit,
)
from app.services.realtime import broker


def _compute_agent_metrics(
    db: Session,
    *,
    agent_key: str,
    outlet_id: Optional[int],
    window_days: int,
) -> dict[str, Any]:
    since = datetime.now(timezone.utc) - timedelta(days=max(1, window_days))

    fb_q = db.query(AgentLearningFeedback).filter(
        AgentLearningFeedback.agent_key == agent_key,
        AgentLearningFeedback.created_at >= since,
    )
    out_q = db.query(AgentLearningOutcome).filter(
        AgentLearningOutcome.agent_key == agent_key,
        AgentLearningOutcome.created_at >= since,
    )
    deleg_q = db.query(AgentDelegation).filter(
        AgentDelegation.target_agent_key == agent_key,
        AgentDelegation.created_at >= since,
    )
    cres_q = db.query(OrchestrationConflictResolution).filter(
        OrchestrationConflictResolution.selected_agent_key == agent_key,
        OrchestrationConflictResolution.created_at >= since,
    )

    if outlet_id is not None:
        fb_q = fb_q.filter(AgentLearningFeedback.outlet_id == outlet_id)
        out_q = out_q.filter(AgentLearningOutcome.outlet_id == outlet_id)
        deleg_q = deleg_q.filter(AgentDelegation.outlet_id == outlet_id)
        cres_q = cres_q.filter(OrchestrationConflictResolution.outlet_id == outlet_id)

    all_fb = fb_q.all()
    all_out = out_q.all()
    all_deleg = deleg_q.all()
    all_cres = cres_q.all()

    verified_fb = [f for f in all_fb if f.verification_status == "VERIFIED" and not f.is_duplicate_evidence]
    verified_out = [o for o in all_out if o.verification_status == "VERIFIED" and not o.is_duplicate_evidence]
    unverified_or_missing = (
        sum(1 for f in all_fb if f.verification_status == "UNVERIFIED")
        + sum(1 for o in all_out if o.verification_status in ("PENDING_OBSERVATION", "OBSERVED", "INSUFFICIENT_DATA"))
    )
    dup_count = (
        sum(1 for f in all_fb if f.is_duplicate_evidence)
        + sum(1 for o in all_out if o.is_duplicate_evidence)
    )

    # User dominance check on verified feedback
    dominant_ratio: Optional[float] = None
    if verified_fb:
        user_counts = Counter(f.submitted_by_user_id for f in verified_fb if f.submitted_by_user_id is not None)
        if user_counts:
            dominant_ratio = round(max(user_counts.values()) / len(verified_fb), 4)

    # Feedback score (strictly verified non-duplicate; positive=100, neutral=50, negative/correction=0)
    fb_points = []
    conf_vals = []
    for f in verified_fb:
        fb_points.append(100.0 if f.feedback_type == "positive" else (50.0 if f.feedback_type == "neutral" else 0.0))
        if f.confidence is not None:
            conf_vals.append(float(f.confidence))

    # Outcome accuracy score (strictly verified non-duplicate; pending/missing EXCLUDED!)
    out_points = []
    for o in verified_out:
        if o.outcome_alignment == "accurate":
            out_points.append(100.0)
        elif o.outcome_alignment == "partially_accurate":
            out_points.append(60.0)
        elif o.outcome_alignment == "inaccurate":
            out_points.append(0.0)

    sample_total = len(verified_fb) + len(verified_out)
    avg_conf = round(sum(conf_vals) / len(conf_vals), 2) if conf_vals else None

    score_components = fb_points + out_points
    perf_score = round(sum(score_components) / len(score_components), 2) if score_components else None

    # Delegation & conflict resolution signals (contextual metrics)
    deleg_completed = sum(1 for d in all_deleg if d.status == "COMPLETED")
    deleg_failed = sum(1 for d in all_deleg if d.status in ("FAILED", "TIMED_OUT"))
    deleg_total_done = deleg_completed + deleg_failed
    deleg_success_rate = round((deleg_completed / deleg_total_done) * 100.0, 2) if deleg_total_done else None

    accepted_cres = sum(1 for c in all_cres if c.decision_type in ("ACCEPT_AGENT_RESULT", "SELECT_PREFERRED_RESULT"))
    rejected_cres = sum(1 for c in all_cres if c.decision_type == "REJECT_AGENT_RESULT")

    skewed = bool(dominant_ratio is not None and len(verified_fb) >= MIN_VERIFIED_SAMPLES and dominant_ratio > MAX_SINGLE_USER_RATIO)
    low_conf = bool(avg_conf is not None and avg_conf < MIN_CONFIDENCE_THRESHOLD)

    if sample_total < MIN_VERIFIED_SAMPLES:
        quality_status = "INSUFFICIENT_EVIDENCE"
        reason = f"Only {sample_total} independent verified sample(s); minimum required is {MIN_VERIFIED_SAMPLES}. Operating in evaluation-only mode."
    elif skewed:
        quality_status = "EVALUATION_ONLY"
        reason = f"Single user contributed {round(dominant_ratio * 100, 1)}% of verified feedback (> {round(MAX_SINGLE_USER_RATIO * 100, 1)}% cap). Operating in evaluation-only mode."
    elif low_conf:
        quality_status = "EVALUATION_ONLY"
        reason = f"Average feedback confidence {avg_conf}% is below threshold ({MIN_CONFIDENCE_THRESHOLD}%). Operating in evaluation-only mode."
    else:
        quality_status = "SUFFICIENT"
        reason = f"Met governance criteria: {sample_total} independent verified sample(s) (feedback={len(verified_fb)}, outcomes={len(verified_out)})."

    return {
        "agent_key": agent_key,
        "outlet_id": outlet_id,
        "window_days": window_days,
        "sample_size_total": sample_total,
        "verified_feedback_count": len(verified_fb),
        "verified_outcome_count": len(verified_out),
        "unverified_or_missing_count": unverified_or_missing,
        "duplicate_evidence_count": dup_count,
        "dominant_user_ratio": dominant_ratio,
        "confidence_score": avg_conf,
        "performance_score": perf_score,
        "evidence_quality_status": quality_status,
        "explanation": reason,
        "metrics": {
            "feedback_total": len(all_fb),
            "feedback_positive": sum(1 for f in verified_fb if f.feedback_type == "positive"),
            "feedback_negative": sum(1 for f in verified_fb if f.feedback_type == "negative"),
            "feedback_neutral": sum(1 for f in verified_fb if f.feedback_type == "neutral"),
            "feedback_correction": sum(1 for f in verified_fb if f.feedback_type == "correction"),
            "outcome_total": len(all_out),
            "outcome_accurate": sum(1 for o in verified_out if o.outcome_alignment == "accurate"),
            "outcome_partial": sum(1 for o in verified_out if o.outcome_alignment == "partially_accurate"),
            "outcome_inaccurate": sum(1 for o in verified_out if o.outcome_alignment == "inaccurate"),
            "outcome_missing_excluded": sum(1 for o in all_out if o.verification_status in ("PENDING_OBSERVATION", "OBSERVED", "INSUFFICIENT_DATA")),
            "delegation_completed": deleg_completed,
            "delegation_failed": deleg_failed,
            "delegation_success_rate_pct": deleg_success_rate,
            "conflict_resolutions_accepted": accepted_cres,
            "conflict_resolutions_rejected": rejected_cres,
        },
    }


def get_agent_learning_metrics(
    db: Session,
    *,
    agent_key: str,
    outlet_id: Optional[int] = None,
    window_days: int = 30,
) -> dict[str, Any]:
    ensure_agents_seeded(db)
    if agent_key not in AGENT_REGISTRY:
        raise LearningError(f"Unknown agent_key '{agent_key}'.")
    return _compute_agent_metrics(db, agent_key=agent_key, outlet_id=outlet_id, window_days=window_days)


def run_learning_evaluation(
    db: Session,
    *,
    evaluator: User,
    agent_key: str,
    outlet_id: Optional[int] = None,
    window_days: int = 30,
) -> AgentLearningEvaluation:
    ensure_agents_seeded(db)
    if agent_key not in AGENT_REGISTRY:
        raise LearningError(f"Unknown agent_key '{agent_key}'.")

    data = _compute_agent_metrics(db, agent_key=agent_key, outlet_id=outlet_id, window_days=window_days)

    prev_eval = (
        db.query(AgentLearningEvaluation)
        .filter(
            AgentLearningEvaluation.agent_key == agent_key,
            AgentLearningEvaluation.outlet_id == outlet_id,
            AgentLearningEvaluation.performance_score.isnot(None),
        )
        .order_by(AgentLearningEvaluation.created_at.desc(), AgentLearningEvaluation.id.desc())
        .first()
    )
    baseline = float(prev_eval.performance_score) if prev_eval and prev_eval.performance_score is not None else None
    degraded = bool(
        baseline is not None
        and data["performance_score"] is not None
        and (baseline - float(data["performance_score"])) >= DEGRADATION_DROP_THRESHOLD
    )

    ev = AgentLearningEvaluation(
        evaluation_uid=uuid.uuid4().hex,
        agent_key=agent_key,
        outlet_id=outlet_id,
        window_days=max(1, min(365, int(window_days))),
        sample_size_total=data["sample_size_total"],
        verified_feedback_count=data["verified_feedback_count"],
        verified_outcome_count=data["verified_outcome_count"],
        unverified_or_missing_count=data["unverified_or_missing_count"],
        duplicate_evidence_count=data["duplicate_evidence_count"],
        evidence_quality_status=data["evidence_quality_status"],
        confidence_score=data["confidence_score"],
        performance_score=data["performance_score"],
        baseline_score=baseline,
        degradation_detected=degraded,
        dominant_user_ratio=data["dominant_user_ratio"],
        metrics_json=data["metrics"],
        explanation=data["explanation"] + (
            f" Degradation detected: {baseline} -> {data['performance_score']}." if degraded else ""
        ),
        evaluated_by_user_id=evaluator.id,
    )
    db.add(ev)
    db.flush()

    log_learning_audit(
        db,
        agent_key=agent_key,
        outlet_id=outlet_id,
        entity_type="evaluation",
        entity_uid=ev.evaluation_uid,
        event_type="learning.evaluation.completed",
        actor=evaluator,
        from_state=None,
        to_state=ev.evidence_quality_status,
        reason=ev.explanation,
        metadata={"performance_score": data["performance_score"], "degradation_detected": degraded},
        mirror_entity_id=ev.id,
    )
    db.commit()
    db.refresh(ev)

    broker.publish(
        "learning.evaluation_completed",
        {
            "evaluation_uid": ev.evaluation_uid,
            "agent_key": agent_key,
            "evidence_quality_status": ev.evidence_quality_status,
            "performance_score": float(ev.performance_score) if ev.performance_score is not None else None,
            "degradation_detected": degraded,
        },
        outlet_id=outlet_id,
        source="adaptive_learning",
    )
    if degraded:
        broker.publish(
            "learning.degradation_detected",
            {"evaluation_uid": ev.evaluation_uid, "agent_key": agent_key, "baseline": baseline, "current": float(ev.performance_score)},
            outlet_id=outlet_id,
            source="adaptive_learning",
        )
    return ev
