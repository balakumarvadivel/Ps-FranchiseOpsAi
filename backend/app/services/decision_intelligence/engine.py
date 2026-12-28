"""
Module 8.5 — Explainable Business Decision Intelligence Engine
----------------------------------------------------------------
Normalizes real source records across 5 existing modules without fabricating
record IDs, metrics, alternatives, or confidence values:
1. `module7_recommendation`      -> `recommendations`
2. `module8_1_benchmark_finding` -> `benchmark_findings`
3. `module8_2_optimization_run`  -> `business_optimization_runs`
4. `module8_3_strategic_plan`    -> `strategic_plans` (+ peer alternatives!)
5. `module8_4_revenue_opportunity` -> `revenue_opportunities`

Guarantees:
- Fail-closed outlet scope enforcement (`scoped_outlet_ids`) before reading
  or generating any explanation.
- Immutable historical versions (`decision_explanation_versions`) on update.
- Append-only lifecycle outcomes (`decision_explanation_outcomes`) +
  `record_audit_event`.
- Generating an explanation NEVER executes or approves any recommendation.
"""
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.ai import Recommendation
from app.models.benchmarking import BenchmarkFinding, BenchmarkRun
from app.models.decision_intelligence import (
    DecisionExplanation,
    DecisionExplanationOutcome,
    DecisionExplanationVersion,
)
from app.models.optimization import BusinessOptimizationRun
from app.models.revenue_intelligence import RevenueAnalysisRun, RevenueOpportunity
from app.models.strategic_planning import StrategicPlan, StrategicPlanningRun
from app.models.user import User
from app.services.audit_trail import record_audit_event
from app.services.decision_intelligence.evaluator import (
    CONFIDENCE_METHODOLOGY_VERSION,
    METHODOLOGY_VERSION,
    build_confidence_assessment,
    build_reasoning_chain,
    evaluate_explanation_quality,
    is_timestamp_stale,
)


class DecisionIntelError(ValueError):
    """Domain validation error (HTTP 400)."""


class DecisionIntelNotFoundError(LookupError):
    """Source or explanation record missing (HTTP 404)."""


class DecisionIntelForbiddenError(PermissionError):
    """Authorization/isolation error (HTTP 403)."""


def _uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def get_source_coverage_matrix() -> list[dict[str, Any]]:
    return [
        {"source_module": "module7_recommendation", "source_entity": "recommendations", "status": "SUPPORTED", "has_alternatives": False, "notes": "Reads title, description, priority, evidence_json, confidence, risk_class."},
        {"source_module": "module8_1_benchmark_finding", "source_entity": "benchmark_findings", "status": "SUPPORTED", "has_alternatives": False, "notes": "Reads benchmark delta, observation_kind, evidence_refs, comparability context."},
        {"source_module": "module8_2_optimization_run", "source_entity": "business_optimization_runs", "status": "PARTIALLY_SUPPORTED", "has_alternatives": False, "notes": "Synthesizes run-level risk distribution, opportunities, and limitations."},
        {"source_module": "module8_3_strategic_plan", "source_entity": "strategic_plans", "status": "SUPPORTED", "has_alternatives": True, "notes": "Full provenance, hard constraints, conflicts, and sibling candidate alternatives."},
        {"source_module": "module8_4_revenue_opportunity", "source_entity": "revenue_opportunities", "status": "SUPPORTED", "has_alternatives": False, "notes": "Decimal-safe revenue evidence, uncertainty note, and profitability unavailability disclosure."},
    ]


def _ensure_outlet_allowed(outlet_id: Optional[int], allowed: Optional[list[int]]) -> None:
    if allowed is None:
        return
    if outlet_id is None:
        raise DecisionIntelForbiddenError("Network-wide record requires admin authorization.")
    if outlet_id not in set(allowed):
        raise DecisionIntelForbiddenError("You are not authorized to access this outlet's decision explanation.")


def _adapt_source(
    db: Session,
    source_module: str,
    source_record_id: int,
    allowed_outlet_ids: Optional[list[int]],
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)

    if source_module == "module7_recommendation":
        rec = db.query(Recommendation).filter(Recommendation.id == source_record_id).first()
        if not rec:
            raise DecisionIntelNotFoundError(f"Recommendation {source_record_id} not found.")
        _ensure_outlet_allowed(rec.outlet_id, allowed_outlet_ids)
        ev_items = []
        freshness = is_timestamp_stale(rec.created_at, now)
        if rec.evidence_json:
            for k, v in (rec.evidence_json.items() if isinstance(rec.evidence_json, dict) else []):
                ev_items.append({
                    "evidence_id": f"rec_{rec.id}_{k}",
                    "category": "recommendation_evidence",
                    "metric": k,
                    "observed_value": v,
                    "baseline_value": None,
                    "unit": None,
                    "source_module": source_module,
                    "source_entity": "recommendations",
                    "source_record_id": rec.id,
                    "data_freshness": freshness,
                    "data_quality": "recorded",
                    "relevance": "Directly attached to source recommendation.",
                })
        return {
            "source_entity": "recommendations",
            "outlet_id": rec.outlet_id,
            "domain": rec.category or "operations",
            "title": rec.title,
            "category": rec.category or "general",
            "priority": rec.priority,
            "coverage_status": "SUPPORTED" if ev_items else "INSUFFICIENT_EVIDENCE",
            "summary": {
                "title": rec.title,
                "description": rec.description,
                "current_status": rec.status,
                "recommended_action": rec.recommended_action_type or "review_required",
                "expected_impact": rec.expected_impact,
                "source_agent": rec.source_agent,
                "analysis_method": rec.analysis_method,
            },
            "evidence": ev_items,
            "assumptions": ["Derived from recorded recommendation inputs; external market factors not captured."],
            "limitations": ["No alternative comparison recorded in source recommendation."],
            "source_model_confidence": float(rec.confidence) if rec.confidence is not None else None,
            "forecast_uncertainty": None,
            "alternatives": [],
            "has_conflicts": False,
            "risk": {
                "category": rec.category or "operational",
                "severity": rec.severity or rec.priority,
                "risk_class": rec.risk_class,
                "approval_required": rec.risk_class != "low_risk_auto_eligible",
            },
            "approval_requirements": {"required": rec.risk_class != "low_risk_auto_eligible", "risk_class": rec.risk_class},
            "strategic_planning_run_id": None,
        }

    if source_module == "module8_1_benchmark_finding":
        bf = db.query(BenchmarkFinding).filter(BenchmarkFinding.id == source_record_id).first()
        if not bf:
            raise DecisionIntelNotFoundError(f"BenchmarkFinding {source_record_id} not found.")
        brun = db.query(BenchmarkRun).filter(BenchmarkRun.id == bf.run_id).first()
        target_oid = bf.target_outlet_id or bf.source_outlet_id
        _ensure_outlet_allowed(target_oid, allowed_outlet_ids)
        if allowed_outlet_ids is not None and brun and not set(brun.outlet_ids_json or []).issubset(set(allowed_outlet_ids)):
            raise DecisionIntelForbiddenError("Benchmark run spans outlets outside your authorized scope.")
        freshness = is_timestamp_stale(bf.created_at, now)
        ev_items = [{
            "evidence_id": f"bmf_{bf.id}_delta",
            "category": "benchmark_comparison",
            "metric": bf.metric_key or "composite_score",
            "observed_value": float(bf.delta_value) if bf.delta_value is not None else None,
            "baseline_value": None,
            "unit": "delta",
            "source_module": source_module,
            "source_entity": "benchmark_findings",
            "source_record_id": bf.id,
            "data_freshness": freshness,
            "data_quality": bf.observation_kind,
            "relevance": bf.explanation,
        }]
        return {
            "source_entity": "benchmark_findings",
            "outlet_id": target_oid,
            "domain": bf.domain,
            "title": bf.title,
            "category": bf.finding_type.lower(),
            "priority": bf.severity,
            "coverage_status": "SUPPORTED",
            "summary": {
                "title": bf.title,
                "description": bf.explanation,
                "current_status": bf.status,
                "recommended_action": "Review peer practice comparability before adopting.",
                "observation_kind": bf.observation_kind,
            },
            "evidence": ev_items,
            "assumptions": ["Benchmark comparisons assume comparable outlet operating conditions."],
            "limitations": list(brun.limitations_json or []) if brun else ["Outlet size/format controls absent from schema."],
            "source_model_confidence": None,
            "forecast_uncertainty": None,
            "alternatives": [],
            "has_conflicts": bf.finding_type == "CONFLICT",
            "risk": {"category": "benchmark_transfer", "severity": bf.severity, "risk_class": "approval_required", "approval_required": True},
            "approval_requirements": {"required": True, "risk_class": "approval_required"},
            "strategic_planning_run_id": None,
        }

    if source_module == "module8_2_optimization_run":
        opr = db.query(BusinessOptimizationRun).filter(BusinessOptimizationRun.id == source_record_id).first()
        if not opr:
            raise DecisionIntelNotFoundError(f"BusinessOptimizationRun {source_record_id} not found.")
        if allowed_outlet_ids is not None and not set(opr.outlet_ids_json or []).issubset(set(allowed_outlet_ids)):
            raise DecisionIntelForbiddenError("Optimization run spans outlets outside your authorized scope.")
        outlet_ref = opr.outlet_ids_json[0] if len(opr.outlet_ids_json or []) == 1 else None
        freshness = is_timestamp_stale(opr.created_at, now)
        ev_items = [{
            "evidence_id": f"bopt_{opr.id}_summary",
            "category": "optimization_summary",
            "metric": "high_risk_count",
            "observed_value": opr.high_risk_count,
            "baseline_value": opr.outlet_count,
            "unit": "outlets",
            "source_module": source_module,
            "source_entity": "business_optimization_runs",
            "source_record_id": opr.id,
            "data_freshness": freshness,
            "data_quality": "calculated",
            "relevance": f"{opr.opportunity_count} advisory opportunities generated across {opr.outlet_count} outlet(s).",
        }]
        return {
            "source_entity": "business_optimization_runs",
            "outlet_id": outlet_ref,
            "domain": "optimization",
            "title": opr.title,
            "category": "predictive_optimization",
            "priority": "high" if opr.high_risk_count > 0 else "medium",
            "coverage_status": "PARTIALLY_SUPPORTED",
            "summary": {
                "title": opr.title,
                "current_status": opr.status,
                "recommended_action": "Review opportunities and validate in isolated simulations.",
                "opportunity_count": opr.opportunity_count,
                "high_risk_count": opr.high_risk_count,
            },
            "evidence": ev_items,
            "assumptions": ["Sales/inventory forecasts reuse Module 5 outputs; workforce uses SES backtest."],
            "limitations": list(opr.limitations_json or []),
            "source_model_confidence": float(opr.data_completeness_avg) if opr.data_completeness_avg is not None else None,
            "forecast_uncertainty": "Empirical ~80% residual interval for attendance; not guaranteed future bounds.",
            "alternatives": [],
            "has_conflicts": False,
            "risk": {"category": "operational", "severity": "high" if opr.high_risk_count > 0 else "medium", "risk_class": "approval_required", "approval_required": True},
            "approval_requirements": {"required": True, "risk_class": "approval_required"},
            "strategic_planning_run_id": None,
        }

    if source_module == "module8_3_strategic_plan":
        sp = db.query(StrategicPlan).filter(StrategicPlan.id == source_record_id).first()
        if not sp:
            raise DecisionIntelNotFoundError(f"StrategicPlan {source_record_id} not found.")
        spr = db.query(StrategicPlanningRun).filter(StrategicPlanningRun.id == sp.planning_run_id).first()
        _ensure_outlet_allowed(sp.outlet_id, allowed_outlet_ids)
        if allowed_outlet_ids is not None and spr and not set(spr.outlet_ids_json or []).issubset(set(allowed_outlet_ids)):
            raise DecisionIntelForbiddenError("Strategic planning run spans outlets outside your authorized scope.")
        freshness = is_timestamp_stale(sp.created_at, now)
        ev_items = [
            {
                "evidence_id": f"sp_{sp.id}_ev_{idx}",
                "category": "strategic_evidence",
                "metric": ref.split(":")[0],
                "observed_value": ref,
                "baseline_value": None,
                "unit": "reference",
                "source_module": source_module,
                "source_entity": "strategic_plans",
                "source_record_id": sp.id,
                "data_freshness": freshness,
                "data_quality": "traceable_ref",
                "relevance": "Supporting evidence reference collected from participating domain agents.",
            }
            for idx, ref in enumerate((sp.evidence_refs_json or [])[:10])
        ]
        # REAL sibling candidate alternatives from the same planning run!
        siblings = (
            db.query(StrategicPlan)
            .filter(StrategicPlan.planning_run_id == sp.planning_run_id, StrategicPlan.outlet_id == sp.outlet_id, StrategicPlan.id != sp.id)
            .order_by(StrategicPlan.rank.asc())
            .all()
        )
        alternatives = [
            {
                "plan_id": s.id,
                "plan_uid": s.plan_uid,
                "strategy_key": s.strategy_key,
                "title": s.title,
                "rank": s.rank,
                "weighted_score": float(s.weighted_score) if s.weighted_score is not None else None,
                "hard_constraints_passed": s.hard_constraints_passed,
                "constraint_violations": s.constraint_violations_json,
                "operational_risk_level": s.operational_risk_level,
            }
            for s in siblings
        ]
        has_conflicts = bool(sp.conflict_uids_json)
        return {
            "source_entity": "strategic_plans",
            "outlet_id": sp.outlet_id,
            "domain": sp.objective_type,
            "title": sp.title,
            "category": sp.strategy_key,
            "priority": "high" if sp.is_selected else "medium",
            "coverage_status": "SUPPORTED" if ev_items else "PARTIALLY_SUPPORTED",
            "summary": {
                "title": sp.title,
                "description": sp.summary,
                "current_status": sp.status,
                "recommended_action": f"{len(sp.initiatives_json or [])} sequenced initiative(s) requiring human approval.",
                "is_selected": sp.is_selected,
                "rank": sp.rank,
                "hard_constraints_passed": sp.hard_constraints_passed,
            },
            "evidence": ev_items,
            "assumptions": list(sp.assumptions_json or []) + [f"Unknown constraints: {', '.join(sp.unknown_constraints_json or ['none'])}."],
            "limitations": [sp.uncertainty_note],
            "source_model_confidence": float(sp.weighted_score) if sp.weighted_score is not None else None,
            "forecast_uncertainty": sp.uncertainty_note,
            "alternatives": alternatives,
            "has_conflicts": has_conflicts,
            "risk": {
                "category": "strategic_execution",
                "severity": sp.operational_risk_level.lower(),
                "risk_class": "approval_required",
                "approval_required": True,
                "violations": sp.constraint_violations_json,
            },
            "approval_requirements": {"required": True, "approval_request_id": sp.approval_request_id, "risk_class": "approval_required"},
            "strategic_planning_run_id": sp.planning_run_id,
        }

    if source_module == "module8_4_revenue_opportunity":
        ro = db.query(RevenueOpportunity).filter(RevenueOpportunity.id == source_record_id).first()
        if not ro:
            raise DecisionIntelNotFoundError(f"RevenueOpportunity {source_record_id} not found.")
        rrun = db.query(RevenueAnalysisRun).filter(RevenueAnalysisRun.id == ro.analysis_run_id).first()
        _ensure_outlet_allowed(ro.outlet_id, allowed_outlet_ids)
        if allowed_outlet_ids is not None and rrun and not set(rrun.outlet_ids_json or []).issubset(set(allowed_outlet_ids)):
            raise DecisionIntelForbiddenError("Revenue analysis run spans outlets outside your authorized scope.")
        freshness = is_timestamp_stale(ro.created_at, now)
        ev_items = [
            {
                "evidence_id": f"ropp_{ro.id}_{k}",
                "category": "revenue_evidence",
                "metric": k,
                "observed_value": v,
                "baseline_value": None,
                "unit": None,
                "source_module": source_module,
                "source_entity": "revenue_opportunities",
                "source_record_id": ro.id,
                "data_freshness": freshness,
                "data_quality": "recorded_decimal",
                "relevance": f"Supporting metric for category '{ro.category}'.",
            }
            for k, v in (ro.evidence_json or {}).items()
        ]
        return {
            "source_entity": "revenue_opportunities",
            "outlet_id": ro.outlet_id,
            "domain": "revenue",
            "title": ro.title,
            "category": ro.category,
            "priority": ro.priority,
            "coverage_status": "SUPPORTED" if ev_items else "INSUFFICIENT_EVIDENCE",
            "summary": {
                "title": ro.title,
                "current_status": ro.status,
                "recommended_action": "Evaluate via M8.4 simulation & M8.3 strategic planning before action.",
                "expected_impact": ro.expected_impact_json,
            },
            "evidence": ev_items,
            "assumptions": list(ro.assumptions_json or []),
            "limitations": [
                ro.uncertainty_note,
                "Operating profit, net profit, and contribution margin remain unavailable without GL OpEx and tax tables.",
            ],
            "source_model_confidence": None,
            "forecast_uncertainty": ro.uncertainty_note,
            "alternatives": [],
            "has_conflicts": False,
            "risk": {"category": "revenue", "severity": ro.risk_level.lower(), "risk_class": "approval_required", "approval_required": bool(ro.approval_required)},
            "approval_requirements": {"required": bool(ro.approval_required), "risk_class": "approval_required"},
            "strategic_planning_run_id": rrun.strategic_planning_run_id if rrun else None,
        }

    raise DecisionIntelError(f"Unsupported source_module: {source_module}")


def generate_or_update_explanation(
    db: Session,
    *,
    current_user: User,
    allowed_outlet_ids: Optional[list[int]],
    source_module: str,
    source_record_id: int,
    force_new_version: bool = False,
    change_reason: Optional[str] = None,
) -> tuple[DecisionExplanation, bool]:
    adapted = _adapt_source(db, source_module, source_record_id, allowed_outlet_ids)
    existing = (
        db.query(DecisionExplanation)
        .filter(
            DecisionExplanation.source_module == source_module,
            DecisionExplanation.source_entity == adapted["source_entity"],
            DecisionExplanation.source_record_id == source_record_id,
        )
        .first()
    )
    if existing and not force_new_version:
        return existing, False

    confidence = build_confidence_assessment(
        source_model_confidence=adapted["source_model_confidence"],
        evidence_items=adapted["evidence"],
        assumptions=adapted["assumptions"],
        limitations=adapted["limitations"],
        forecast_uncertainty=adapted["forecast_uncertainty"],
        has_conflicts=adapted["has_conflicts"],
    )
    chain = build_reasoning_chain(
        observed_condition=adapted["title"],
        supporting_evidence_summary=f"{len(adapted['evidence'])} traceable evidence item(s) from {source_module}.",
        pattern_or_deviation=f"Category='{adapted['category']}', priority='{adapted['priority']}'.",
        objective=f"Address {adapted['domain']} decision transparently.",
        constraints_and_assumptions="; ".join(adapted["assumptions"]) or "No explicit assumptions recorded.",
        decision_logic=f"Deterministic adapter normalized source record {adapted['source_entity']}:{source_record_id}.",
        recommendation=adapted["summary"].get("recommended_action", "Human review required."),
        expected_outcome="Strictly advisory; outcomes depend on human approval and verified execution.",
        risks_and_limitations="; ".join(adapted["limitations"]) or "None recorded.",
    )
    quality = evaluate_explanation_quality(
        evidence_items=adapted["evidence"],
        assumptions=adapted["assumptions"],
        limitations=adapted["limitations"],
        confidence=confidence,
        alternatives=adapted["alternatives"],
        risk=adapted["risk"],
        reasoning_chain=chain,
        methodology_version=METHODOLOGY_VERSION,
        has_conflicts=adapted["has_conflicts"],
    )

    expl_status = (
        "INSUFFICIENT_EVIDENCE" if adapted["coverage_status"] == "INSUFFICIENT_EVIDENCE"
        else ("NEEDS_REVIEW" if adapted["has_conflicts"] or quality["warnings"] else "ACTIVE")
    )

    if existing is None:
        expl = DecisionExplanation(
            explanation_uid=_uid("dex"),
            source_module=source_module,
            source_entity=adapted["source_entity"],
            source_record_id=source_record_id,
            outlet_id=adapted["outlet_id"],
            domain=adapted["domain"],
            title=adapted["title"][:255],
            category=adapted["category"][:60],
            priority=adapted["priority"][:20],
            status=expl_status,
            coverage_status=adapted["coverage_status"],
            current_version=1,
            methodology_version=METHODOLOGY_VERSION,
            confidence_methodology_version=CONFIDENCE_METHODOLOGY_VERSION,
            decision_summary_json=adapted["summary"],
            evidence_json=adapted["evidence"],
            reasoning_chain_json=chain,
            assumptions_json=adapted["assumptions"],
            limitations_json=adapted["limitations"],
            confidence_json=confidence,
            alternatives_json=adapted["alternatives"],
            risk_json=adapted["risk"],
            quality_evaluation_json=quality,
            approval_requirements_json=adapted["approval_requirements"],
            strategic_planning_run_id=adapted["strategic_planning_run_id"],
            created_by_user_id=current_user.id,
        )
        db.add(expl)
        db.flush()
        ver_num = 1
        reason = change_reason or "Initial explanation generated from real source evidence."
        created = True
    else:
        ver_num = existing.current_version + 1
        existing.current_version = ver_num
        existing.title = adapted["title"][:255]
        existing.status = expl_status
        existing.coverage_status = adapted["coverage_status"]
        existing.decision_summary_json = adapted["summary"]
        existing.evidence_json = adapted["evidence"]
        existing.reasoning_chain_json = chain
        existing.assumptions_json = adapted["assumptions"]
        existing.limitations_json = adapted["limitations"]
        existing.confidence_json = confidence
        existing.alternatives_json = adapted["alternatives"]
        existing.risk_json = adapted["risk"]
        existing.quality_evaluation_json = quality
        existing.approval_requirements_json = adapted["approval_requirements"]
        expl = existing
        reason = change_reason or f"Refreshed explanation to version {ver_num}."
        created = False

    db.add(DecisionExplanationVersion(
        version_uid=_uid("dexv"),
        explanation_id=expl.id,
        version_number=ver_num,
        methodology_version=METHODOLOGY_VERSION,
        snapshot_json={
            "decision_summary": adapted["summary"],
            "evidence": adapted["evidence"],
            "reasoning_chain": chain,
            "assumptions": adapted["assumptions"],
            "limitations": adapted["limitations"],
            "confidence": confidence,
            "alternatives": adapted["alternatives"],
            "risk": adapted["risk"],
            "quality_evaluation": quality,
        },
        change_reason=reason,
        created_by_user_id=current_user.id,
    ))
    record_audit_event(
        db,
        entity_type="decision_explanation",
        entity_id=expl.id,
        event_name="decision_intelligence.explanation_generated" if created else "decision_intelligence.explanation_versioned",
        actor_type="user",
        actor_label=current_user.email,
        actor_user_id=current_user.id,
        outlet_id=expl.outlet_id,
        reason=reason,
        metadata={"explanation_uid": expl.explanation_uid, "version": ver_num, "source_module": source_module},
    )
    db.commit()
    db.refresh(expl)
    return expl, created


def record_explanation_outcome(
    db: Session,
    *,
    explanation_id: int,
    actor: User,
    allowed_outlet_ids: Optional[list[int]],
    decision_status: str,
    reason: Optional[str] = None,
    approval_request_id: Optional[int] = None,
    execution_ref: Optional[str] = None,
    outcome_metrics: Optional[dict[str, Any]] = None,
    idempotency_key: Optional[str] = None,
) -> tuple[DecisionExplanationOutcome, bool]:
    norm_idem = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    if norm_idem:
        existing = db.query(DecisionExplanationOutcome).filter(DecisionExplanationOutcome.idempotency_key == norm_idem).first()
        if existing:
            return existing, False

    expl = db.query(DecisionExplanation).filter(DecisionExplanation.id == explanation_id).first()
    if not expl:
        raise DecisionIntelNotFoundError("Decision explanation not found.")
    _ensure_outlet_allowed(expl.outlet_id, allowed_outlet_ids)

    outcome = DecisionExplanationOutcome(
        outcome_uid=_uid("dexo"),
        explanation_id=expl.id,
        explanation_version=expl.current_version,
        decision_status=decision_status,
        previous_status=expl.status,
        actor_user_id=actor.id,
        actor_role=actor.role.name,
        actor_email=actor.email,
        reason=reason,
        approval_request_id=approval_request_id,
        execution_ref=execution_ref,
        outcome_metrics_json=outcome_metrics or {},
        idempotency_key=norm_idem,
    )
    db.add(outcome)
    db.flush()

    record_audit_event(
        db,
        entity_type="decision_explanation",
        entity_id=expl.id,
        event_name=f"decision_intelligence.outcome_{decision_status}",
        actor_type="user",
        actor_label=actor.email,
        actor_user_id=actor.id,
        outlet_id=expl.outlet_id,
        reason=reason or f"Recorded outcome '{decision_status}' for explanation v{expl.current_version}.",
        metadata={"outcome_uid": outcome.outcome_uid, "approval_request_id": approval_request_id},
    )
    db.commit()
    db.refresh(outcome)
    return outcome, True
