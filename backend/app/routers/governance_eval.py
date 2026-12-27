"""
Module 7, Phase 7.6: Agent Performance Evaluation & Governance API
------------------------------------------------------------------
Mounted under `/api/v1/orchestration/governance`.
JWT auth + fail-closed `scoped_outlet_ids` + `extra="forbid"`.
"""
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.agents.runtime import AGENT_REGISTRY, ensure_agents_seeded
from app.core.deps import get_current_user, scoped_outlet_ids
from app.database import get_db
from app.models.governance_eval import (
    AgentEvaluationResult,
    AgentEvaluationRun,
    AgentGovernanceAuditEvent,
    AgentGovernanceRequest,
    AgentGovernanceState,
)
from app.models.user import User
from app.schemas.governance_eval import (
    CreateGovernanceRequest,
    DirectGovernanceUpdateRequest,
    GovernanceDecisionRequest,
    RunAgentEvaluationRequest,
)
from app.services.governance_eval.evaluator import (
    compare_evaluation_runs,
    run_evaluation,
)
from app.services.governance_eval.lifecycle import (
    GovernanceConflictError,
    GovernanceError,
    GovernancePermissionError,
    approve_governance_request,
    ensure_governance_state,
    reject_governance_request,
    request_governance_transition,
    update_governance_status_direct,
)

router = APIRouter(prefix="/api/v1/orchestration/governance", tags=["Agent Performance & Governance"])


def _assert_outlet(outlet_id: Optional[int], allowed: Optional[list[int]]) -> None:
    if allowed is not None:
        if outlet_id is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Global governance scope requires admin role.")
        if outlet_id not in allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this outlet.")


def _ser_eval_run(r: AgentEvaluationRun) -> dict[str, Any]:
    return {
        "eval_run_uid": r.eval_run_uid,
        "scope_type": r.scope_type,
        "agent_key": r.agent_key,
        "orchestration_run_id": r.orchestration_run_id,
        "outlet_id": r.outlet_id,
        "window_days": r.window_days,
        "policy_version": r.policy_version,
        "status": r.status,
        "degradation_count": r.degradation_count,
        "summary": r.summary_json or {},
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def _ser_eval_result(res: AgentEvaluationResult) -> dict[str, Any]:
    return {
        "result_uid": res.result_uid,
        "agent_key": res.agent_key,
        "outlet_id": res.outlet_id,
        "sample_count_tasks": res.sample_count_tasks,
        "sample_count_recommendations": res.sample_count_recommendations,
        "sample_count_delegations": res.sample_count_delegations,
        "sample_count_decisions": res.sample_count_decisions,
        "evidence_status": res.evidence_status,
        "confidence_level": res.confidence_level,
        "overall_score": float(res.overall_score) if res.overall_score is not None else None,
        "baseline_score": float(res.baseline_score) if res.baseline_score is not None else None,
        "degradation_detected": bool(res.degradation_detected),
        "operational": res.operational_metrics_json or {},
        "decision_quality": res.decision_quality_metrics_json or {},
        "collaboration": res.collaboration_metrics_json or {},
        "governance": res.governance_metrics_json or {},
        "learning": res.learning_metrics_json or {},
        "findings": list(res.findings_json or []),
        "warnings": list(res.warnings_json or []),
        "recommendations": list(res.recommendations_json or []),
        "created_at": res.created_at.isoformat() if res.created_at else None,
    }


def _ser_state(st: AgentGovernanceState) -> dict[str, Any]:
    return {
        "agent_key": st.agent_key,
        "lifecycle_status": st.lifecycle_status,
        "restrictions": st.restrictions_json or {},
        "reason": st.reason,
        "policy_version": st.policy_version,
        "version": st.version,
        "updated_by_email": st.updated_by_email,
        "updated_at": st.updated_at.isoformat() if st.updated_at else None,
    }


def _ser_req(rq: AgentGovernanceRequest) -> dict[str, Any]:
    return {
        "request_uid": rq.request_uid,
        "agent_key": rq.agent_key,
        "outlet_id": rq.outlet_id,
        "current_status": rq.current_status,
        "requested_status": rq.requested_status,
        "restrictions": rq.restrictions_json or {},
        "reason": rq.reason,
        "status": rq.status,
        "requested_by_email": rq.requested_by_email,
        "decided_by_email": rq.decided_by_email,
        "decision_reason": rq.decision_reason,
        "decided_at": rq.decided_at.isoformat() if rq.decided_at else None,
        "created_at": rq.created_at.isoformat() if rq.created_at else None,
    }


@router.get("/overview")
def get_governance_overview(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_agents_seeded(db)
    agents = []
    for key in AGENT_REGISTRY:
        st = ensure_governance_state(db, key)
        latest_res = (
            db.query(AgentEvaluationResult)
            .filter(AgentEvaluationResult.agent_key == key)
            .order_by(AgentEvaluationResult.created_at.desc(), AgentEvaluationResult.id.desc())
            .first()
        )
        agents.append({
            "agent_key": key,
            "name": AGENT_REGISTRY[key].name,
            "lifecycle_status": st.lifecycle_status,
            "restrictions": st.restrictions_json or {},
            "latest_evidence_status": latest_res.evidence_status if latest_res else "INSUFFICIENT_DATA",
            "latest_overall_score": float(latest_res.overall_score) if (latest_res and latest_res.overall_score is not None) else None,
            "latest_confidence": latest_res.confidence_level if latest_res else "NONE",
            "degradation_detected": bool(latest_res.degradation_detected) if latest_res else False,
            "learning_delta": (latest_res.learning_metrics_json or {}).get("before_after_delta") if latest_res else None,
        })
    pending_reqs = db.query(AgentGovernanceRequest).filter(AgentGovernanceRequest.status == "PENDING_APPROVAL").count()
    eval_runs_cnt = db.query(AgentEvaluationRun).count()
    return {
        "agents": agents,
        "total_agents": len(agents),
        "evaluated_with_data": sum(1 for a in agents if a["latest_evidence_status"] == "SUFFICIENT"),
        "pending_governance_requests": pending_reqs,
        "total_evaluation_runs": eval_runs_cnt,
    }


@router.post("/evaluations", status_code=status.HTTP_201_CREATED)
def trigger_evaluation(
    payload: RunAgentEvaluationRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    if payload.outlet_id is not None or allowed is not None:
        _assert_outlet(payload.outlet_id, allowed)
    try:
        eval_run, results, created = run_evaluation(
            db,
            actor=current_user,
            scope_type=payload.scope_type,
            agent_key=payload.agent_key,
            outlet_id=payload.outlet_id,
            window_days=payload.window_days,
            orchestration_run_id=payload.orchestration_run_id,
            idempotency_key=payload.idempotency_key,
        )
    except GovernanceError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return {
        "evaluation": _ser_eval_run(eval_run),
        "results": [_ser_eval_result(r) for r in results],
        "idempotent_replay": not created,
    }


@router.get("/evaluations")
def list_evaluation_runs(
    outlet_id: Optional[int] = Query(None, ge=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id is not None:
        _assert_outlet(outlet_id, allowed)
    q = db.query(AgentEvaluationRun)
    if allowed is not None:
        q = q.filter(AgentEvaluationRun.outlet_id.in_(allowed))
    if outlet_id is not None:
        q = q.filter(AgentEvaluationRun.outlet_id == outlet_id)
    rows = q.order_by(AgentEvaluationRun.created_at.desc(), AgentEvaluationRun.id.desc()).limit(50).all()
    return {"items": [_ser_eval_run(r) for r in rows], "total": len(rows)}


@router.get("/evaluations/compare")
def compare_evaluations(
    run_a: str = Query(..., min_length=1),
    run_b: str = Query(..., min_length=1),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return compare_evaluation_runs(db, run_a_uid=run_a, run_b_uid=run_b)
    except GovernanceError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.get("/evaluations/{eval_run_uid}")
def get_evaluation_detail(
    eval_run_uid: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    ev = db.query(AgentEvaluationRun).filter(AgentEvaluationRun.eval_run_uid == eval_run_uid).first()
    if not ev:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evaluation run not found.")
    if allowed is not None and (ev.outlet_id is None or ev.outlet_id not in allowed):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this evaluation run.")
    rows = db.query(AgentEvaluationResult).filter(AgentEvaluationResult.eval_run_id == ev.id).all()
    return {"evaluation": _ser_eval_run(ev), "results": [_ser_eval_result(r) for r in rows]}


@router.get("/states")
def list_governance_states(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_agents_seeded(db)
    return {"items": [_ser_state(ensure_governance_state(db, k)) for k in AGENT_REGISTRY]}


@router.post("/states/{agent_key}")
def update_state_direct_endpoint(
    agent_key: str,
    payload: DirectGovernanceUpdateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        st, cancelled = update_governance_status_direct(
            db,
            agent_key=agent_key,
            target_status=payload.target_status,
            reason=payload.reason,
            actor=current_user,
            restrictions=payload.restrictions,
        )
    except GovernancePermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except GovernanceConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except GovernanceError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    data = _ser_state(st)
    data["cancelled_queued_tasks"] = cancelled
    return data


@router.get("/requests")
def list_governance_requests(
    status_filter: Optional[str] = Query(None, alias="status"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = db.query(AgentGovernanceRequest)
    if allowed is not None:
        q = q.filter(AgentGovernanceRequest.outlet_id.in_(allowed))
    if status_filter:
        q = q.filter(AgentGovernanceRequest.status == status_filter.upper())
    rows = q.order_by(AgentGovernanceRequest.created_at.desc(), AgentGovernanceRequest.id.desc()).limit(100).all()
    return {"items": [_ser_req(r) for r in rows], "total": len(rows)}


@router.post("/requests", status_code=status.HTTP_201_CREATED)
def create_governance_request_endpoint(
    payload: CreateGovernanceRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    if allowed is not None:
        _assert_outlet(payload.outlet_id, allowed)
    try:
        rq = request_governance_transition(
            db,
            agent_key=payload.agent_key,
            requested_status=payload.requested_status,
            reason=payload.reason,
            requester=current_user,
            outlet_id=payload.outlet_id,
            restrictions=payload.restrictions,
            evidence_refs=payload.evidence_refs,
        )
    except GovernancePermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except GovernanceConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except GovernanceError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return _ser_req(rq)


@router.post("/requests/{request_uid}/approve")
def approve_request_endpoint(
    request_uid: str,
    payload: GovernanceDecisionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        rq, st, cancelled = approve_governance_request(
            db, request_uid=request_uid, approver=current_user, reason=payload.reason,
        )
    except GovernancePermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except GovernanceConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except GovernanceError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return {"request": _ser_req(rq), "state": _ser_state(st), "cancelled_queued_tasks": cancelled}


@router.post("/requests/{request_uid}/reject")
def reject_request_endpoint(
    request_uid: str,
    payload: GovernanceDecisionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        rq = reject_governance_request(db, request_uid=request_uid, reviewer=current_user, reason=payload.reason)
    except GovernancePermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except GovernanceConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except GovernanceError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return _ser_req(rq)


@router.get("/audit")
def list_governance_audit(
    agent_key: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = db.query(AgentGovernanceAuditEvent)
    if allowed is not None:
        q = q.filter(AgentGovernanceAuditEvent.outlet_id.in_(allowed))
    if agent_key:
        q = q.filter(AgentGovernanceAuditEvent.agent_key == agent_key)
    rows = q.order_by(AgentGovernanceAuditEvent.created_at.desc(), AgentGovernanceAuditEvent.id.desc()).limit(100).all()
    return {
        "items": [
            {
                "event_uid": e.event_uid,
                "agent_key": e.agent_key,
                "outlet_id": e.outlet_id,
                "event_type": e.event_type,
                "from_state": e.from_state,
                "to_state": e.to_state,
                "policy_version": e.policy_version,
                "actor_email": e.actor_email,
                "reason": e.reason,
                "created_at": e.created_at.isoformat() if e.created_at else None,
            }
            for e in rows
        ],
        "total": len(rows),
    }
