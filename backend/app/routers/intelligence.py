"""
Phase 4.8 Intelligence, Collaboration, Decision & Controlled Autonomy Router
------------------------------------------------------------------------------
Every endpoint enforces JWT authentication, RBAC, and strict outlet scoping
via `scoped_outlet_ids()` / `apply_outlet_scope()`.
"""
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.core.deps import get_current_user, require_role, scoped_outlet_ids
from app.core.scoping import apply_outlet_scope
from app.database import get_db
from app.models.intelligence import (
    AgentFinding,
    AgentInvestigation,
    AutonomyPolicy,
    DecisionReport,
    InvestigationConflict,
    InvestigationEvidence,
    InvestigationTask,
    LLMCallLedger,
    RecommendationOutcome,
)
from app.models.user import User
from app.services.intelligence.autonomy import (
    ALLOWED_AUTONOMY_LEVELS,
    NEVER_AUTONOMOUS_ACTIONS,
    evaluate_autonomy_policy,
    get_emergency_switch,
    set_emergency_switch,
    simulate_action_dry_run,
)
from app.services.intelligence.collaboration import (
    COLLABORATING_AGENTS,
    cancel_investigation,
    run_collaborative_investigation,
)
from app.services.intelligence.context import InvestigationTransitionError
from app.services.intelligence.decisions import (
    compute_outcome_learning_summary,
    create_outcome_tracker,
    evaluate_recommendation_outcome,
    generate_decision_report,
)
from app.services.intelligence.marketing_intelligence import analyze_marketing_intelligence
from app.services.intelligence.outlet_intelligence import analyze_outlet_performance
from app.services.intelligence.reasoning_provider import ProviderFactory

router = APIRouter(prefix="/api/v1/intelligence", tags=["Agent Intelligence (Phase 4.8)"])


# --- Schemas ---------------------------------------------------------------

class InvestigationCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    objective: str = Field(..., min_length=5, max_length=1000)
    outlet_id: Optional[int] = Field(None, ge=1)
    participating_agents: Optional[list[str]] = None
    window_days: int = Field(30, ge=7, le=180)
    max_depth: int = Field(2, ge=0, le=5)
    max_tasks: int = Field(12, ge=1, le=30)


class CancelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Optional[str] = Field(None, max_length=500)


class OutcomeCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recommendation_id: int = Field(..., ge=1)
    metric_name: str = Field("revenue", pattern="^(revenue|stock_healthy_pct)$")
    evaluation_horizon_days: int = Field(14, ge=1, le=90)
    investigation_id: Optional[int] = Field(None, ge=1)
    decision_report_id: Optional[int] = Field(None, ge=1)
    action_record_id: Optional[int] = Field(None, ge=1)
    baseline_value: Optional[float] = None
    implemented_at: Optional[datetime] = None


class OutcomeEvaluateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    followup_value: Optional[float] = None
    external_events: list[str] = Field(default_factory=list, max_length=20)


class EmergencySwitchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_halted: bool
    reason: str = Field(..., min_length=3, max_length=500)


class AutonomyPolicyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_key: str = Field(..., min_length=3, max_length=80, pattern="^[a-z0-9_.-]+$")
    name: str = Field(..., min_length=3, max_length=160)
    description: Optional[str] = Field(None, max_length=500)
    outlet_id: Optional[int] = Field(None, ge=1)
    action_type: str = Field(..., min_length=2, max_length=80)
    autonomy_level: str = Field("approval_required", pattern="^(advisory_only|approval_required|restricted_low_risk_auto)$")
    requires_approval: bool = True
    is_enabled: bool = True
    limits_json: dict[str, Any] = Field(default_factory=dict)
    expires_at: Optional[datetime] = None


class DryRunSimulateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_type: str = Field(..., min_length=2, max_length=80)
    outlet_id: Optional[int] = Field(None, ge=1)
    payload: dict[str, Any] = Field(default_factory=dict)


# --- Serializers -----------------------------------------------------------

def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt else None


def _ser_investigation(inv: AgentInvestigation) -> dict[str, Any]:
    return {
        "id": inv.id,
        "investigation_id": inv.investigation_id,
        "correlation_id": inv.correlation_id,
        "outlet_id": inv.outlet_id,
        "initiator_agent": inv.initiator_agent,
        "objective": inv.objective,
        "trigger_type": inv.trigger_type,
        "trigger_event_id": inv.trigger_event_id,
        "status": inv.status,
        "reasoning_mode": inv.reasoning_mode,
        "data_completeness": float(inv.data_completeness) if inv.data_completeness is not None else None,
        "execution_budget": inv.execution_budget_json or {},
        "summary": inv.summary,
        "error_message": inv.error_message,
        "max_depth": inv.max_depth,
        "max_tasks": inv.max_tasks,
        "time_window_start": _iso(inv.time_window_start),
        "time_window_end": _iso(inv.time_window_end),
        "started_at": _iso(inv.started_at),
        "completed_at": _iso(inv.completed_at),
        "created_at": _iso(inv.created_at),
    }


def _ser_task(t: InvestigationTask) -> dict[str, Any]:
    return {
        "id": t.id,
        "task_id": t.task_id,
        "parent_task_id": t.parent_task_id,
        "assigned_agent": t.assigned_agent,
        "objective": t.objective,
        "outlet_id": t.outlet_id,
        "depth": t.depth,
        "status": t.status,
        "evidence_refs": t.evidence_refs_json or [],
        "result_summary": t.result_summary,
        "error_message": t.error_message,
        "duration_ms": float(t.duration_ms or 0),
        "started_at": _iso(t.started_at),
        "completed_at": _iso(t.completed_at),
    }


def _ser_finding(f: AgentFinding) -> dict[str, Any]:
    return {
        "id": f.id,
        "finding_id": f.finding_id,
        "investigation_id": f.investigation_id,
        "task_id": f.task_id,
        "outlet_id": f.outlet_id,
        "agent_key": f.agent_key,
        "domain": f.domain,
        "finding_type": f.finding_type,
        "severity": f.severity,
        "summary": f.summary,
        "metrics": f.metrics_json or {},
        "evidence_refs": f.evidence_refs_json or [],
        "hypotheses": f.hypotheses_json or [],
        "confidence": float(f.confidence) if f.confidence is not None else None,
        "confidence_kind": f.confidence_kind,
        "data_completeness": float(f.data_completeness) if f.data_completeness is not None else None,
        "analysis_method": f.analysis_method,
        "created_at": _iso(f.created_at),
    }


def _ser_evidence(e: InvestigationEvidence) -> dict[str, Any]:
    return {
        "id": e.id,
        "evidence_id": e.evidence_id,
        "investigation_id": e.investigation_id,
        "finding_id": e.finding_id,
        "outlet_id": e.outlet_id,
        "source_table": e.source_table,
        "source_record_ids": e.source_record_ids_json or [],
        "observation_start": _iso(e.observation_start),
        "observation_end": _iso(e.observation_end),
        "measured_at": _iso(e.measured_at),
        "metric_name": e.metric_name,
        "metric_value": e.metric_value_json,
        "calculation_method": e.calculation_method,
        "producing_agent": e.producing_agent,
    }


def _ser_conflict(c: InvestigationConflict) -> dict[str, Any]:
    return {
        "id": c.id,
        "conflict_id": c.conflict_id,
        "investigation_id": c.investigation_id,
        "outlet_id": c.outlet_id,
        "conflict_type": c.conflict_type,
        "severity": c.severity,
        "agent_a": c.agent_a,
        "agent_b": c.agent_b,
        "description": c.description,
        "resolution_status": c.resolution_status,
        "resolution_rule": c.resolution_rule,
        "resolution_rationale": c.resolution_rationale,
        "blocked_action_type": c.blocked_action_type,
        "suggested_alternative": c.suggested_alternative,
        "evidence": c.evidence_json or {},
        "resolved_at": _iso(c.resolved_at),
    }


def _ser_report(r: DecisionReport) -> dict[str, Any]:
    return {
        "id": r.id,
        "report_id": r.report_id,
        "investigation_id": r.investigation_id,
        "outlet_id": r.outlet_id,
        "correlation_id": r.correlation_id,
        "business_problem": r.business_problem,
        "supporting_evidence": r.supporting_evidence_json or [],
        "findings_by_agent": r.findings_by_agent_json or {},
        "conflicts": r.conflicts_json or [],
        "proposed_decisions": r.proposed_decisions_json or [],
        "alternatives": r.alternatives_json or [],
        "impact_scenarios": r.impact_scenarios_json or {},
        "assumptions": r.assumptions_json or [],
        "risks": r.risks_json or [],
        "uncertainty_notes": r.uncertainty_notes,
        "evidence_quality_score": float(r.evidence_quality_score) if r.evidence_quality_score is not None else None,
        "required_approvals": r.required_approvals_json or [],
        "reasoning_mode": r.reasoning_mode,
        "status": r.status,
        "created_at": _iso(r.created_at),
    }


def _ser_outcome(o: RecommendationOutcome) -> dict[str, Any]:
    return {
        "id": o.id,
        "recommendation_id": o.recommendation_id,
        "investigation_id": o.investigation_id,
        "decision_report_id": o.decision_report_id,
        "action_record_id": o.action_record_id,
        "outlet_id": o.outlet_id,
        "metric_name": o.metric_name,
        "evaluation_horizon_days": o.evaluation_horizon_days,
        "outcome_status": o.outcome_status,
        "implemented_at": _iso(o.implemented_at),
        "evaluation_due_at": _iso(o.evaluation_due_at),
        "evaluated_at": _iso(o.evaluated_at),
        "baseline_value": float(o.baseline_value) if o.baseline_value is not None else None,
        "followup_value": float(o.followup_value) if o.followup_value is not None else None,
        "observed_delta": float(o.observed_delta) if o.observed_delta is not None else None,
        "observed_delta_pct": float(o.observed_delta_pct) if o.observed_delta_pct is not None else None,
        "attribution_label": o.attribution_label,
        "confounders": o.confounders_json or {},
        "notes": o.notes,
        "rule_version": o.rule_version,
        "created_at": _iso(o.created_at),
    }


def _get_scoped_investigation(db: Session, ref: str, current_user: User) -> AgentInvestigation:
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(AgentInvestigation), AgentInvestigation, allowed)
    if ref.isdigit():
        inv = q.filter(AgentInvestigation.id == int(ref)).first()
    else:
        inv = q.filter(AgentInvestigation.investigation_id == ref).first()
    if not inv:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Investigation not found")
    return inv


# --- Endpoints -------------------------------------------------------------

@router.get("/providers/status")
def get_provider_status(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    ledger_q = apply_outlet_scope(db.query(LLMCallLedger), LLMCallLedger, allowed)
    sw = get_emergency_switch(db)
    return {
        **ProviderFactory.status(),
        "autonomy_mode": (settings.AUTONOMY_MODE or "advisory").lower(),
        "emergency_halted": sw.is_halted,
        "total_reasoning_calls": ledger_q.count(),
        "collaborating_agents": list(COLLABORATING_AGENTS),
    }


@router.get("/dashboard")
def get_intelligence_dashboard(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    inv_q = apply_outlet_scope(db.query(AgentInvestigation), AgentInvestigation, allowed)
    find_q = apply_outlet_scope(db.query(AgentFinding), AgentFinding, allowed)
    conf_q = apply_outlet_scope(db.query(InvestigationConflict), InvestigationConflict, allowed)
    rep_q = apply_outlet_scope(db.query(DecisionReport), DecisionReport, allowed)
    ev_q = apply_outlet_scope(db.query(InvestigationEvidence), InvestigationEvidence, allowed)

    invs = inv_q.all()
    status_counts: dict[str, int] = {}
    for i in invs:
        status_counts[i.status] = status_counts.get(i.status, 0) + 1

    findings = find_q.all()
    sev_counts: dict[str, int] = {}
    for f in findings:
        sev_counts[f.severity] = sev_counts.get(f.severity, 0) + 1

    dc_vals = [float(i.data_completeness) for i in invs if i.data_completeness is not None]
    avg_quality = round(sum(dc_vals) / len(dc_vals), 1) if dc_vals else None

    sw = get_emergency_switch(db)
    return {
        "investigations_total": len(invs),
        "investigations_active": status_counts.get("pending", 0) + status_counts.get("investigating", 0) + status_counts.get("synthesizing", 0),
        "investigations_completed": status_counts.get("completed", 0),
        "investigations_failed": status_counts.get("failed", 0),
        "findings_total": len(findings),
        "findings_by_severity": sev_counts,
        "evidence_total": ev_q.count(),
        "conflicts_total": conf_q.count(),
        "decision_reports_total": rep_q.count(),
        "avg_evidence_completeness": avg_quality,
        "outcomes_summary": compute_outcome_learning_summary(db, allowed_outlet_ids=allowed),
        "provider": ProviderFactory.status(),
        "autonomy_mode": (settings.AUTONOMY_MODE or "advisory").lower(),
        "emergency_halted": sw.is_halted,
    }


@router.get("/investigations")
def list_investigations(
    outlet_id: Optional[int] = None,
    status_filter: Optional[str] = Query(None, alias="status"),
    agent_key: Optional[str] = None,
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(AgentInvestigation), AgentInvestigation, allowed)
    if outlet_id is not None:
        if allowed is not None and outlet_id not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
        q = q.filter(AgentInvestigation.outlet_id == outlet_id)
    if status_filter:
        q = q.filter(AgentInvestigation.status == status_filter)
    if agent_key:
        q = q.filter(AgentInvestigation.initiator_agent == agent_key)
    total = q.count()
    items = q.order_by(AgentInvestigation.created_at.desc(), AgentInvestigation.id.desc()).offset(offset).limit(limit).all()
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [_ser_investigation(i) for i in items],
    }


@router.post("/investigations", status_code=status.HTTP_201_CREATED)
def trigger_investigation(
    body: InvestigationCreateIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "regional_manager", "outlet_manager")),
):
    allowed = scoped_outlet_ids(current_user, db)
    if body.outlet_id is None and allowed is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only admins can launch network-wide investigations.")
    if body.outlet_id is not None and allowed is not None and body.outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet.")
    try:
        inv = run_collaborative_investigation(
            db,
            objective=body.objective,
            outlet_id=body.outlet_id,
            initiator_agent="intelligence_orchestrator",
            trigger_type="manual",
            participating_agents=body.participating_agents,
            allowed_outlet_ids=allowed,
            window_days=body.window_days,
            max_depth=body.max_depth,
            max_tasks=body.max_tasks,
            created_by=current_user.id,
        )
    except PermissionError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    return _ser_investigation(inv)


@router.get("/investigations/{investigation_ref}")
def get_investigation_detail(
    investigation_ref: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    inv = _get_scoped_investigation(db, investigation_ref, current_user)
    allowed = scoped_outlet_ids(current_user, db)
    tasks = apply_outlet_scope(
        db.query(InvestigationTask).filter(InvestigationTask.investigation_id == inv.id),
        InvestigationTask, allowed,
    ).order_by(InvestigationTask.id.asc()).all()
    findings = apply_outlet_scope(
        db.query(AgentFinding).filter(AgentFinding.investigation_id == inv.id),
        AgentFinding, allowed,
    ).order_by(AgentFinding.id.asc()).all()
    evidence = apply_outlet_scope(
        db.query(InvestigationEvidence).filter(InvestigationEvidence.investigation_id == inv.id),
        InvestigationEvidence, allowed,
    ).order_by(InvestigationEvidence.id.asc()).all()
    conflicts = apply_outlet_scope(
        db.query(InvestigationConflict).filter(InvestigationConflict.investigation_id == inv.id),
        InvestigationConflict, allowed,
    ).order_by(InvestigationConflict.id.asc()).all()
    reports = apply_outlet_scope(
        db.query(DecisionReport).filter(DecisionReport.investigation_id == inv.id),
        DecisionReport, allowed,
    ).order_by(DecisionReport.created_at.desc()).all()

    return {
        **_ser_investigation(inv),
        "tasks": [_ser_task(t) for t in tasks],
        "findings": [_ser_finding(f) for f in findings],
        "evidence": [_ser_evidence(e) for e in evidence],
        "conflicts": [_ser_conflict(c) for c in conflicts],
        "decision_reports": [_ser_report(r) for r in reports],
    }


@router.get("/investigations/{investigation_ref}/findings")
def get_investigation_findings(
    investigation_ref: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    inv = _get_scoped_investigation(db, investigation_ref, current_user)
    allowed = scoped_outlet_ids(current_user, db)
    rows = apply_outlet_scope(
        db.query(AgentFinding).filter(AgentFinding.investigation_id == inv.id),
        AgentFinding, allowed,
    ).order_by(AgentFinding.id.asc()).all()
    return [_ser_finding(f) for f in rows]


@router.get("/investigations/{investigation_ref}/evidence")
def get_investigation_evidence(
    investigation_ref: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    inv = _get_scoped_investigation(db, investigation_ref, current_user)
    allowed = scoped_outlet_ids(current_user, db)
    rows = apply_outlet_scope(
        db.query(InvestigationEvidence).filter(InvestigationEvidence.investigation_id == inv.id),
        InvestigationEvidence, allowed,
    ).order_by(InvestigationEvidence.id.asc()).all()
    return [_ser_evidence(e) for e in rows]


@router.get("/investigations/{investigation_ref}/conflicts")
def get_investigation_conflicts(
    investigation_ref: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    inv = _get_scoped_investigation(db, investigation_ref, current_user)
    allowed = scoped_outlet_ids(current_user, db)
    rows = apply_outlet_scope(
        db.query(InvestigationConflict).filter(InvestigationConflict.investigation_id == inv.id),
        InvestigationConflict, allowed,
    ).order_by(InvestigationConflict.id.asc()).all()
    return [_ser_conflict(c) for c in rows]


@router.post("/investigations/{investigation_ref}/cancel")
def cancel_investigation_endpoint(
    investigation_ref: str,
    body: CancelIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "regional_manager")),
):
    inv = _get_scoped_investigation(db, investigation_ref, current_user)
    try:
        updated = cancel_investigation(db, inv, actor_user_id=current_user.id, reason=body.reason or "")
    except InvestigationTransitionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return _ser_investigation(updated)


@router.get("/outlets/{outlet_id}/analysis")
def get_outlet_intelligence_analysis(
    outlet_id: int,
    window_days: int = Query(30, ge=7, le=180),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    try:
        return analyze_outlet_performance(db, outlet_id, window_days=window_days, allowed_outlet_ids=allowed)
    except PermissionError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@router.get("/marketing/analysis")
def get_marketing_intelligence_analysis(
    outlet_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    try:
        return analyze_marketing_intelligence(db, outlet_id=outlet_id, allowed_outlet_ids=allowed)
    except PermissionError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc


@router.post("/investigations/{investigation_ref}/decision-report", status_code=status.HTTP_201_CREATED)
def create_decision_report_endpoint(
    investigation_ref: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "regional_manager", "outlet_manager")),
):
    inv = _get_scoped_investigation(db, investigation_ref, current_user)
    report = generate_decision_report(db, inv, created_by=current_user.id)
    return _ser_report(report)


@router.get("/decision-reports")
def list_decision_reports(
    outlet_id: Optional[int] = None,
    limit: int = Query(25, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(DecisionReport), DecisionReport, allowed)
    if outlet_id is not None:
        if allowed is not None and outlet_id not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
        q = q.filter(DecisionReport.outlet_id == outlet_id)
    rows = q.order_by(DecisionReport.created_at.desc()).limit(limit).all()
    return [_ser_report(r) for r in rows]


@router.get("/decision-reports/{report_ref}")
def get_decision_report_detail(
    report_ref: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(DecisionReport), DecisionReport, allowed)
    r = q.filter(DecisionReport.id == int(report_ref)).first() if report_ref.isdigit() else q.filter(DecisionReport.report_id == report_ref).first()
    if not r:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Decision report not found")
    return _ser_report(r)


@router.get("/outcomes")
def list_outcomes(
    outlet_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(RecommendationOutcome), RecommendationOutcome, allowed)
    if outlet_id is not None:
        if allowed is not None and outlet_id not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
        q = q.filter(RecommendationOutcome.outlet_id == outlet_id)
    rows = q.order_by(RecommendationOutcome.created_at.desc()).limit(100).all()
    return {
        "learning_summary": compute_outcome_learning_summary(db, allowed_outlet_ids=allowed),
        "items": [_ser_outcome(o) for o in rows],
    }


@router.post("/outcomes", status_code=status.HTTP_201_CREATED)
def create_outcome_endpoint(
    body: OutcomeCreateIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "regional_manager", "outlet_manager")),
):
    from app.models.actions import ActionRecord
    from app.models.ai import Recommendation

    allowed = scoped_outlet_ids(current_user, db)
    rec = apply_outlet_scope(
        db.query(Recommendation).filter(Recommendation.id == body.recommendation_id),
        Recommendation, allowed,
    ).first()
    if not rec:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Recommendation not found or not authorized")
    if body.investigation_id is not None:
        inv_ok = apply_outlet_scope(
            db.query(AgentInvestigation).filter(AgentInvestigation.id == body.investigation_id),
            AgentInvestigation, allowed,
        ).first()
        if not inv_ok:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Investigation not found or not authorized")
    if body.decision_report_id is not None:
        rep_ok = apply_outlet_scope(
            db.query(DecisionReport).filter(DecisionReport.id == body.decision_report_id),
            DecisionReport, allowed,
        ).first()
        if not rep_ok:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Decision report not found or not authorized")
    if body.action_record_id is not None:
        act_ok = apply_outlet_scope(
            db.query(ActionRecord).filter(ActionRecord.id == body.action_record_id),
            ActionRecord, allowed,
        ).first()
        if not act_ok:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Action record not found or not authorized")
    outcome = create_outcome_tracker(
        db,
        recommendation_id=body.recommendation_id,
        metric_name=body.metric_name,
        evaluation_horizon_days=body.evaluation_horizon_days,
        investigation_id=body.investigation_id,
        decision_report_id=body.decision_report_id,
        action_record_id=body.action_record_id,
        baseline_value=body.baseline_value,
        implemented_at=body.implemented_at,
    )
    return _ser_outcome(outcome)


@router.post("/outcomes/{outcome_id}/evaluate")
def evaluate_outcome_endpoint(
    outcome_id: int,
    body: OutcomeEvaluateIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "regional_manager", "outlet_manager")),
):
    allowed = scoped_outlet_ids(current_user, db)
    outcome = apply_outlet_scope(
        db.query(RecommendationOutcome).filter(RecommendationOutcome.id == outcome_id),
        RecommendationOutcome, allowed,
    ).first()
    if not outcome:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Outcome tracker not found or not authorized")
    updated = evaluate_recommendation_outcome(
        db, outcome, followup_value=body.followup_value, external_events=body.external_events,
    )
    return _ser_outcome(updated)


@router.get("/autonomy/status")
def get_autonomy_status(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    sw = get_emergency_switch(db)
    policies = apply_outlet_scope(db.query(AutonomyPolicy), AutonomyPolicy, allowed).order_by(AutonomyPolicy.id.asc()).all()
    return {
        "autonomy_mode": (settings.AUTONOMY_MODE or "advisory").lower(),
        "default_mode": "advisory",
        "emergency_halted": sw.is_halted,
        "emergency_reason": sw.reason,
        "never_autonomous_actions": sorted(NEVER_AUTONOMOUS_ACTIONS),
        "allowed_levels": sorted(ALLOWED_AUTONOMY_LEVELS),
        "policies": [
            {
                "id": p.id,
                "policy_key": p.policy_key,
                "name": p.name,
                "outlet_id": p.outlet_id,
                "action_type": p.action_type,
                "risk_category": p.risk_category,
                "autonomy_level": p.autonomy_level,
                "requires_approval": p.requires_approval,
                "is_enabled": p.is_enabled,
                "limits": p.limits_json or {},
                "expires_at": _iso(p.expires_at),
            }
            for p in policies
        ],
    }


@router.post("/autonomy/emergency-switch")
def toggle_emergency_switch(
    body: EmergencySwitchIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    sw = set_emergency_switch(db, is_halted=body.is_halted, reason=body.reason, user=current_user)
    return {"switch_key": sw.switch_key, "is_halted": sw.is_halted, "reason": sw.reason}


@router.post("/autonomy/policies", status_code=status.HTTP_201_CREATED)
def upsert_autonomy_policy(
    body: AutonomyPolicyIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    if body.autonomy_level == "restricted_low_risk_auto" and body.action_type in NEVER_AUTONOMOUS_ACTIONS:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            f"Action '{body.action_type}' is strictly prohibited from autonomous execution.",
        )
    allowed = scoped_outlet_ids(current_user, db)
    existing = apply_outlet_scope(
        db.query(AutonomyPolicy).filter(AutonomyPolicy.policy_key == body.policy_key),
        AutonomyPolicy, allowed,
    ).first()
    from app.services.action_registry import ACTION_REGISTRY
    spec = ACTION_REGISTRY.get(body.action_type)
    server_risk = spec.risk_class if spec else "critical"
    enforced_approval = True if (body.action_type in NEVER_AUTONOMOUS_ACTIONS or server_risk in ("high", "critical") or (spec and spec.requires_approval)) else body.requires_approval

    if existing:
        existing.name = body.name
        existing.description = body.description
        existing.outlet_id = body.outlet_id
        existing.action_type = body.action_type
        existing.risk_category = server_risk
        existing.autonomy_level = "approval_required" if enforced_approval and body.autonomy_level == "restricted_low_risk_auto" else body.autonomy_level
        existing.requires_approval = enforced_approval
        existing.is_enabled = body.is_enabled
        existing.limits_json = body.limits_json
        existing.expires_at = body.expires_at
        pol = existing
    else:
        pol = AutonomyPolicy(
            policy_key=body.policy_key,
            name=body.name,
            description=body.description,
            outlet_id=body.outlet_id,
            action_type=body.action_type,
            risk_category=server_risk,
            autonomy_level="approval_required" if enforced_approval and body.autonomy_level == "restricted_low_risk_auto" else body.autonomy_level,
            requires_approval=enforced_approval,
            is_enabled=body.is_enabled,
            limits_json=body.limits_json,
            expires_at=body.expires_at,
            created_by=current_user.id,
        )
        db.add(pol)
    db.commit()
    db.refresh(pol)
    return {
        "id": pol.id,
        "policy_key": pol.policy_key,
        "action_type": pol.action_type,
        "risk_category": pol.risk_category,
        "autonomy_level": pol.autonomy_level,
        "requires_approval": pol.requires_approval,
        "is_enabled": pol.is_enabled,
    }


@router.post("/autonomy/simulate")
def simulate_action(
    body: DryRunSimulateIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    return simulate_action_dry_run(
        db,
        action_type=body.action_type,
        outlet_id=body.outlet_id,
        payload=body.payload,
        allowed_outlet_ids=allowed,
    )
