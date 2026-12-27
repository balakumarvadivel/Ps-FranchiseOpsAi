"""
Module 7, Phase 7.5: Risk-Aware Autonomous Execution API
--------------------------------------------------------
Mounted under `/api/v1/orchestration/autonomy`.
JWT auth + fail-closed `scoped_outlet_ids` + `extra="forbid"`.
"""
from collections import Counter
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, scoped_outlet_ids
from app.database import get_db
from app.models.intelligence import AutonomyPolicy
from app.models.risk_autonomy import (
    ExecutionDecision,
    ExecutionRiskAuditEvent,
    RiskAssessment,
)
from app.models.user import User
from app.schemas.risk_autonomy import (
    AssessRiskRequest,
    ControlSwitchRequest,
    ExecutionDecisionRequest,
    TogglePolicyRequest,
    UpsertPolicyRequest,
)
from app.services.risk_autonomy.assessment import assess_action_risk
from app.services.risk_autonomy.controls import (
    RiskConflictError,
    RiskError,
    RiskPermissionError,
    get_control_state,
    set_control_switch,
)
from app.services.risk_autonomy.decision import (
    evaluate_execution_decision,
    execute_with_risk_gate,
)
from app.services.risk_autonomy.policies import (
    create_or_update_policy,
    current_policy_version,
    is_policy_expired,
    toggle_policy,
)

router = APIRouter(prefix="/api/v1/orchestration/autonomy", tags=["Risk & Autonomous Execution"])


def _assert_outlet(outlet_id: Optional[int], allowed: Optional[list[int]]) -> None:
    if allowed is not None:
        if outlet_id is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Global scope requires admin role.")
        if outlet_id not in allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this outlet.")


def _ser_assessment(a: RiskAssessment) -> dict[str, Any]:
    return {
        "assessment_uid": a.assessment_uid,
        "action_record_id": a.action_record_id,
        "action_type": a.action_type,
        "agent_key": a.agent_key,
        "outlet_id": a.outlet_id,
        "policy_id": a.policy_id,
        "policy_version": a.policy_version,
        "risk_score": float(a.risk_score),
        "risk_level": a.risk_level,
        "estimated_cost": float(a.estimated_cost) if a.estimated_cost is not None else None,
        "evidence_confidence": float(a.evidence_confidence) if a.evidence_confidence is not None else None,
        "evidence_freshness_hours": float(a.evidence_freshness_hours) if a.evidence_freshness_hours is not None else None,
        "has_conflict": bool(a.has_conflict),
        "missing_metrics": list(a.missing_metrics_json or []),
        "learning_status": a.learning_status,
        "factor_scores": a.factor_scores_json or {},
        "reasons": list(a.reasons_json or []),
        "is_reassessment": bool(a.is_reassessment),
        "created_at": a.created_at.isoformat() if a.created_at else None,
    }


def _ser_decision(d: ExecutionDecision, db: Session) -> dict[str, Any]:
    ra = db.query(RiskAssessment).filter(RiskAssessment.id == d.risk_assessment_id).first()
    return {
        "decision_uid": d.decision_uid,
        "risk_assessment_uid": ra.assessment_uid if ra else None,
        "risk_level": ra.risk_level if ra else None,
        "risk_score": float(ra.risk_score) if ra else None,
        "action_record_id": d.action_record_id,
        "executed_action_id": d.executed_action_id,
        "action_type": d.action_type,
        "agent_key": d.agent_key,
        "outlet_id": d.outlet_id,
        "policy_id": d.policy_id,
        "policy_version": d.policy_version,
        "decision": d.decision,
        "decision_reasons": list(d.decision_reasons_json or []),
        "blocking_gates": list(d.blocking_gates_json or []),
        "checks": d.checks_json or {},
        "execution_status": d.execution_status,
        "executed_at": d.executed_at.isoformat() if d.executed_at else None,
        "created_at": d.created_at.isoformat() if d.created_at else None,
    }


def _ser_policy(p: AutonomyPolicy, db: Session) -> dict[str, Any]:
    return {
        "policy_key": p.policy_key,
        "name": p.name,
        "description": p.description,
        "outlet_id": p.outlet_id,
        "action_type": p.action_type,
        "risk_category": (p.risk_category or "").upper(),
        "autonomy_level": p.autonomy_level,
        "requires_approval": bool(p.requires_approval),
        "is_enabled": bool(p.is_enabled),
        "is_expired": is_policy_expired(p),
        "version": current_policy_version(db, p.id),
        "conditions": p.conditions_json or {},
        "limits": p.limits_json or {},
        "expires_at": p.expires_at.isoformat() if p.expires_at else None,
    }


@router.get("/status")
def get_autonomy_status(
    outlet_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id is not None:
        _assert_outlet(outlet_id, allowed)

    ra_q = db.query(RiskAssessment)
    ed_q = db.query(ExecutionDecision)
    if allowed is not None:
        ra_q = ra_q.filter(RiskAssessment.outlet_id.in_(allowed))
        ed_q = ed_q.filter(ExecutionDecision.outlet_id.in_(allowed))
    if outlet_id is not None:
        ra_q = ra_q.filter(RiskAssessment.outlet_id == outlet_id)
        ed_q = ed_q.filter(ExecutionDecision.outlet_id == outlet_id)

    assessments = ra_q.all()
    decisions = ed_q.all()
    risk_dist = Counter(a.risk_level for a in assessments)
    dec_dist = Counter(d.decision for d in decisions)
    exec_dist = Counter(d.execution_status for d in decisions)

    return {
        "controls": get_control_state(db),
        "risk_distribution": {k: risk_dist.get(k, 0) for k in ("LOW", "MEDIUM", "HIGH", "CRITICAL")},
        "decision_distribution": {
            k: dec_dist.get(k, 0) for k in ("AUTO_EXECUTE", "REQUIRE_HUMAN_APPROVAL", "REJECT")
        },
        "execution_metrics": {
            "executed": exec_dist.get("EXECUTED", 0),
            "failed": exec_dist.get("FAILED", 0),
            "blocked": exec_dist.get("BLOCKED", 0),
            "pending_approval": exec_dist.get("PENDING_APPROVAL", 0),
            "rejected": exec_dist.get("REJECTED", 0),
            "total_decisions": len(decisions),
        },
    }


@router.post("/assess", status_code=status.HTTP_201_CREATED)
def assess_risk_endpoint(
    payload: AssessRiskRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_outlet(payload.outlet_id, allowed)
    ra = assess_action_risk(
        db,
        actor=current_user,
        action_type=payload.action_type,
        payload=payload.payload,
        outlet_id=payload.outlet_id,
        agent_key=payload.agent_key,
        evidence_confidence=payload.evidence_confidence,
        evidence_freshness_hours=payload.evidence_freshness_hours,
        evidence_refs=payload.evidence_refs,
        has_conflict=payload.has_conflict,
    )
    return _ser_assessment(ra)


@router.post("/decide", status_code=status.HTTP_201_CREATED)
def decide_endpoint(
    payload: ExecutionDecisionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_outlet(payload.outlet_id, allowed)
    ed = evaluate_execution_decision(
        db,
        actor=current_user,
        action_type=payload.action_type,
        payload=payload.payload,
        outlet_id=payload.outlet_id,
        agent_key=payload.agent_key,
        evidence_confidence=payload.evidence_confidence,
        evidence_freshness_hours=payload.evidence_freshness_hours,
        evidence_refs=payload.evidence_refs,
        has_conflict=payload.has_conflict,
        idempotency_key=payload.idempotency_key,
    )
    return _ser_decision(ed, db)


@router.post("/execute")
def execute_gated_endpoint(
    payload: ExecutionDecisionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    _assert_outlet(payload.outlet_id, allowed)
    try:
        res = execute_with_risk_gate(
            db,
            actor=current_user,
            action_type=payload.action_type,
            title=payload.title,
            payload=payload.payload,
            outlet_id=payload.outlet_id,
            agent_key=payload.agent_key,
            evidence_confidence=payload.evidence_confidence,
            evidence_freshness_hours=payload.evidence_freshness_hours,
            evidence_refs=payload.evidence_refs,
            has_conflict=payload.has_conflict,
            idempotency_key=payload.idempotency_key,
        )
    except RiskConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return {
        "decision": _ser_decision(res["decision"], db),
        "action_record_id": res["action_record"].id if res["action_record"] else None,
        "action_status": res["action_record"].status if res["action_record"] else None,
        "executed": res["executed"],
        "idempotent_replay": res["idempotent_replay"],
    }


@router.get("/decisions")
def list_decisions(
    outlet_id: Optional[int] = Query(None, ge=1),
    decision: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id is not None:
        _assert_outlet(outlet_id, allowed)
    q = db.query(ExecutionDecision)
    if allowed is not None:
        q = q.filter(ExecutionDecision.outlet_id.in_(allowed))
    if outlet_id is not None:
        q = q.filter(ExecutionDecision.outlet_id == outlet_id)
    if decision:
        q = q.filter(ExecutionDecision.decision == decision.upper())
    rows = q.order_by(ExecutionDecision.created_at.desc(), ExecutionDecision.id.desc()).limit(100).all()
    return {"items": [_ser_decision(r, db) for r in rows], "total": len(rows)}


@router.get("/assessments")
def list_assessments(
    outlet_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id is not None:
        _assert_outlet(outlet_id, allowed)
    q = db.query(RiskAssessment)
    if allowed is not None:
        q = q.filter(RiskAssessment.outlet_id.in_(allowed))
    if outlet_id is not None:
        q = q.filter(RiskAssessment.outlet_id == outlet_id)
    rows = q.order_by(RiskAssessment.created_at.desc(), RiskAssessment.id.desc()).limit(100).all()
    return {"items": [_ser_assessment(r) for r in rows], "total": len(rows)}


@router.get("/policies")
def list_policies(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = db.query(AutonomyPolicy)
    if allowed is not None:
        q = q.filter((AutonomyPolicy.outlet_id.in_(allowed)) | AutonomyPolicy.outlet_id.is_(None))
    rows = q.order_by(AutonomyPolicy.id.desc()).all()
    return {"items": [_ser_policy(p, db) for p in rows], "total": len(rows)}


@router.post("/policies", status_code=status.HTTP_201_CREATED)
def upsert_policy_endpoint(
    payload: UpsertPolicyRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        pol, _ = create_or_update_policy(
            db,
            actor=current_user,
            policy_key=payload.policy_key,
            name=payload.name,
            action_type=payload.action_type,
            risk_category=payload.risk_category,
            autonomy_level=payload.autonomy_level,
            requires_approval=payload.requires_approval,
            is_enabled=payload.is_enabled,
            outlet_id=payload.outlet_id,
            description=payload.description,
            conditions=payload.conditions,
            limits=payload.limits,
            expires_at=payload.expires_at,
            change_reason=payload.change_reason,
        )
    except RiskPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except RiskError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return _ser_policy(pol, db)


@router.post("/policies/{policy_key}/toggle")
def toggle_policy_endpoint(
    policy_key: str,
    payload: TogglePolicyRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        pol, _ = toggle_policy(
            db,
            policy_key=policy_key,
            is_enabled=payload.is_enabled,
            reason=payload.reason,
            actor=current_user,
        )
    except RiskPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except RiskError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return _ser_policy(pol, db)


@router.post("/controls/emergency-stop")
def emergency_stop_endpoint(
    payload: ControlSwitchRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return set_control_switch(db, switch_key="global", active=payload.active, reason=payload.reason, actor=current_user)
    except RiskPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except RiskError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("/controls/approval-only")
def approval_only_endpoint(
    payload: ControlSwitchRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return set_control_switch(db, switch_key="approval_only", active=payload.active, reason=payload.reason, actor=current_user)
    except RiskPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except RiskError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("/controls/resume")
def resume_autonomy_endpoint(
    payload: ControlSwitchRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        set_control_switch(db, switch_key="global", active=False, reason=payload.reason, actor=current_user)
        return set_control_switch(db, switch_key="approval_only", active=False, reason=payload.reason, actor=current_user)
    except RiskPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except RiskError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get("/audit")
def list_autonomy_audit(
    outlet_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id is not None:
        _assert_outlet(outlet_id, allowed)
    q = db.query(ExecutionRiskAuditEvent)
    if allowed is not None:
        q = q.filter(ExecutionRiskAuditEvent.outlet_id.in_(allowed))
    if outlet_id is not None:
        q = q.filter(ExecutionRiskAuditEvent.outlet_id == outlet_id)
    rows = q.order_by(ExecutionRiskAuditEvent.created_at.desc(), ExecutionRiskAuditEvent.id.desc()).limit(100).all()
    return {
        "items": [
            {
                "event_uid": e.event_uid,
                "event_type": e.event_type,
                "entity_type": e.entity_type,
                "entity_uid": e.entity_uid,
                "action_type": e.action_type,
                "agent_key": e.agent_key,
                "outlet_id": e.outlet_id,
                "from_state": e.from_state,
                "to_state": e.to_state,
                "actor_email": e.actor_email,
                "reason": e.reason,
                "created_at": e.created_at.isoformat() if e.created_at else None,
            }
            for e in rows
        ],
        "total": len(rows),
    }
