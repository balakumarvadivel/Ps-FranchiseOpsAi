"""
Module 7, Phase 7.3: Agent Collaboration & Delegation API
--------------------------------------------------------
Mounted under `/api/v1/orchestration` to match orchestration namespace.
Every endpoint enforces JWT auth + fail-closed `scoped_outlet_ids` + `extra="forbid"`.
"""
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, scoped_outlet_ids
from app.database import get_db
from app.models.collaboration import (
    AgentCollaboration,
    AgentCollaborationMessage,
    AgentCollaborativeFinding,
    AgentDelegation,
    AgentSharedContext,
)
from app.models.orchestration import OrchestrationConflict, OrchestrationRun
from app.models.user import User
from app.schemas.collaboration import (
    AcceptDelegationRequest,
    CreateDelegationRequest,
    PostCollaborationMessageRequest,
    RejectDelegationRequest,
    SubmitCollaborativeFindingRequest,
)
from app.services.collaboration.manager import (
    CollaborationConflictError,
    CollaborationError,
    accept_delegation,
    ensure_collaboration_for_run,
    reject_delegation,
    request_delegation,
    submit_delegation_finding,
)
from app.services.collaboration.policies import list_delegation_policies
from app.services.collaboration.protocol import ProtocolError, record_message
from app.services.realtime import broker

router = APIRouter(prefix="/api/v1/orchestration", tags=["Agent Collaboration & Delegation"])


def _load_auth_run(run_ref: str, db: Session, allowed: Optional[list[int]]) -> OrchestrationRun:
    run = db.query(OrchestrationRun).filter(OrchestrationRun.run_uid == run_ref).first()
    if run is None and run_ref.isdigit():
        run = db.query(OrchestrationRun).filter(OrchestrationRun.id == int(run_ref)).first()
    if not run:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Orchestration run not found.")
    if allowed is not None and (run.outlet_id is None or run.outlet_id not in allowed):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this orchestration run.")
    return run


def _load_auth_delegation(deleg_ref: str, db: Session, allowed: Optional[list[int]]) -> tuple[AgentDelegation, OrchestrationRun]:
    deleg = db.query(AgentDelegation).filter(AgentDelegation.delegation_uid == deleg_ref).first()
    if deleg is None and deleg_ref.isdigit():
        deleg = db.query(AgentDelegation).filter(AgentDelegation.id == int(deleg_ref)).first()
    if not deleg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Delegation not found.")
    run = db.query(OrchestrationRun).filter(OrchestrationRun.id == deleg.run_id).first()
    if allowed is not None:
        check_outlet = deleg.outlet_id if deleg.outlet_id is not None else (run.outlet_id if run else None)
        if check_outlet is None or check_outlet not in allowed:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for this delegation.")
    return deleg, run


def _ser_deleg(d: AgentDelegation, ctx_map: Optional[dict[int, AgentSharedContext]] = None) -> dict[str, Any]:
    ctx = ctx_map.get(d.context_id) if (ctx_map and d.context_id) else None
    return {
        "id": d.id,
        "delegation_uid": d.delegation_uid,
        "collaboration_id": d.collaboration_id,
        "run_id": d.run_id,
        "parent_task_id": d.parent_task_id,
        "parent_delegation_id": d.parent_delegation_id,
        "requesting_agent_key": d.requesting_agent_key,
        "target_agent_key": d.target_agent_key,
        "purpose": d.purpose,
        "requested_capability": d.requested_capability,
        "outlet_id": d.outlet_id,
        "priority": d.priority,
        "depth": d.depth,
        "max_depth": d.max_depth,
        "timeout_seconds": d.timeout_seconds,
        "max_retries": d.max_retries,
        "attempt_count": d.attempt_count,
        "status": d.status,
        "rejection_reason": d.rejection_reason,
        "error_message": d.error_message,
        "result_summary": d.result_summary_json,
        "context": {
            "context_uid": ctx.context_uid,
            "version": ctx.version,
            "schema_version": ctx.schema_version,
            "size_bytes": ctx.size_bytes,
            "owner_agent_key": ctx.owner_agent_key,
            "approved_facts": ctx.approved_facts_json,
            "evidence_refs": ctx.evidence_refs_json,
        } if ctx else None,
        "started_at": d.started_at.isoformat() if d.started_at else None,
        "completed_at": d.completed_at.isoformat() if d.completed_at else None,
        "created_at": d.created_at.isoformat() if d.created_at else None,
    }


def _ser_msg(m: AgentCollaborationMessage) -> dict[str, Any]:
    return {
        "message_uid": m.message_uid,
        "collaboration_id": m.collaboration_id,
        "delegation_id": m.delegation_id,
        "correlation_id": m.correlation_id,
        "sender_agent_key": m.sender_agent_key,
        "receiver_agent_key": m.receiver_agent_key,
        "message_type": m.message_type,
        "schema_version": m.schema_version,
        "payload": m.payload_json or {},
        "size_bytes": m.size_bytes,
        "outlet_id": m.outlet_id,
        "created_at": m.created_at.isoformat() if m.created_at else None,
    }


def _ser_finding(f: AgentCollaborativeFinding) -> dict[str, Any]:
    return {
        "finding_uid": f.finding_uid,
        "delegation_id": f.delegation_id,
        "originating_agent_key": f.originating_agent_key,
        "outlet_id": f.outlet_id,
        "finding_type": f.finding_type,
        "signal_direction": f.signal_direction,
        "severity": f.severity,
        "summary": f.summary,
        "evidence_refs": list(f.evidence_refs_json or []),
        "evidence_fingerprint": f.evidence_fingerprint,
        "is_duplicate_evidence": bool(f.is_duplicate_evidence),
        "corroboration_independent": bool(f.corroboration_independent),
        "confidence": float(f.confidence) if f.confidence is not None else None,
        "validation_status": f.validation_status,
        "validation_errors": list(f.validation_errors_json or []),
        "data_timestamp": f.data_timestamp.isoformat() if f.data_timestamp else None,
        "created_at": f.created_at.isoformat() if f.created_at else None,
    }


@router.get("/collaboration/policies")
def get_delegation_policies(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    policies = list_delegation_policies(db)
    return {"policies": policies, "total": len(policies)}


@router.post("/runs/{run_id}/delegations", status_code=status.HTTP_201_CREATED)
def create_delegation(
    run_id: str,
    payload: CreateDelegationRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    run = _load_auth_run(run_id, db, allowed)
    if payload.outlet_id is not None and allowed is not None and payload.outlet_id not in allowed:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not authorized for requested outlet_id.")
    try:
        deleg, created = request_delegation(
            db,
            run=run,
            requester_user=current_user,
            requesting_agent_key=payload.requesting_agent_key,
            target_agent_key=payload.target_agent_key,
            purpose=payload.purpose,
            requested_capability=payload.requested_capability,
            parent_task_id=payload.parent_task_id,
            parent_delegation_uid=payload.parent_delegation_uid,
            outlet_id=payload.outlet_id,
            priority=payload.priority,
            timeout_seconds=payload.timeout_seconds,
            max_retries=payload.max_retries,
            shared_context_facts=payload.shared_context_facts,
            evidence_refs=payload.evidence_refs,
            recommendation_refs=payload.recommendation_refs,
            inputs=payload.inputs,
            idempotency_key=payload.idempotency_key,
        )
    except CollaborationConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except CollaborationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    ctx_map = {}
    if deleg.context_id:
        ctx = db.query(AgentSharedContext).filter(AgentSharedContext.id == deleg.context_id).first()
        if ctx:
            ctx_map[ctx.id] = ctx
    out = _ser_deleg(deleg, ctx_map)
    out["idempotent_replay"] = not created
    return out


@router.get("/runs/{run_id}/delegations")
def list_run_delegations(
    run_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    run = _load_auth_run(run_id, db, allowed)
    rows = (
        db.query(AgentDelegation)
        .filter(AgentDelegation.run_id == run.id)
        .order_by(AgentDelegation.depth.asc(), AgentDelegation.created_at.asc())
        .all()
    )
    ctx_ids = [r.context_id for r in rows if r.context_id]
    ctx_map = {
        c.id: c
        for c in db.query(AgentSharedContext).filter(AgentSharedContext.id.in_(ctx_ids)).all()
    } if ctx_ids else {}
    return {"run_uid": run.run_uid, "delegations": [_ser_deleg(r, ctx_map) for r in rows], "total": len(rows)}


@router.get("/delegations/{delegation_id}")
def get_delegation_detail(
    delegation_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    deleg, _ = _load_auth_delegation(delegation_id, db, allowed)
    ctx_map = {}
    if deleg.context_id:
        ctx = db.query(AgentSharedContext).filter(AgentSharedContext.id == deleg.context_id).first()
        if ctx:
            ctx_map[ctx.id] = ctx
    return _ser_deleg(deleg, ctx_map)


@router.post("/delegations/{delegation_id}/accept")
def accept_delegation_endpoint(
    delegation_id: str,
    payload: AcceptDelegationRequest = AcceptDelegationRequest(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    deleg, run = _load_auth_delegation(delegation_id, db, allowed)
    try:
        updated = accept_delegation(
            db, delegation=deleg, run=run, actor_user=current_user,
            execute_now=payload.execute_now, allowed_outlet_ids=allowed,
        )
    except CollaborationConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except CollaborationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return _ser_deleg(updated)


@router.post("/delegations/{delegation_id}/reject")
def reject_delegation_endpoint(
    delegation_id: str,
    payload: RejectDelegationRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    deleg, run = _load_auth_delegation(delegation_id, db, allowed)
    try:
        updated = reject_delegation(
            db, delegation=deleg, run=run, actor_user=current_user, reason=payload.reason,
        )
    except CollaborationConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except CollaborationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return _ser_deleg(updated)


@router.post("/delegations/{delegation_id}/messages", status_code=status.HTTP_201_CREATED)
def post_delegation_message(
    delegation_id: str,
    payload: PostCollaborationMessageRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    deleg, run = _load_auth_delegation(delegation_id, db, allowed)
    try:
        msg, created = record_message(
            db,
            delegation=deleg,
            correlation_id=run.correlation_id,
            sender_agent_key=payload.sender_agent_key,
            receiver_agent_key=payload.receiver_agent_key,
            message_type=payload.message_type,
            payload=payload.payload,
            idempotency_key=payload.idempotency_key,
        )
    except ProtocolError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    db.commit()
    db.refresh(msg)
    if created:
        broker.publish(
            "delegation.progress",
            {
                "run_uid": run.run_uid,
                "delegation_uid": deleg.delegation_uid,
                "message_uid": msg.message_uid,
                "message_type": msg.message_type,
            },
            outlet_id=deleg.outlet_id, source="collaboration_manager", correlation_id=run.correlation_id,
        )
    out = _ser_msg(msg)
    out["idempotent_replay"] = not created
    return out


@router.get("/delegations/{delegation_id}/messages")
def list_delegation_messages(
    delegation_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    deleg, _ = _load_auth_delegation(delegation_id, db, allowed)
    rows = (
        db.query(AgentCollaborationMessage)
        .filter(AgentCollaborationMessage.delegation_id == deleg.id)
        .order_by(AgentCollaborationMessage.created_at.asc(), AgentCollaborationMessage.id.asc())
        .all()
    )
    return {"delegation_uid": deleg.delegation_uid, "messages": [_ser_msg(m) for m in rows], "total": len(rows)}


@router.post("/delegations/{delegation_id}/findings", status_code=status.HTTP_201_CREATED)
def submit_finding_endpoint(
    delegation_id: str,
    payload: SubmitCollaborativeFindingRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    deleg, run = _load_auth_delegation(delegation_id, db, allowed)
    try:
        finding = submit_delegation_finding(
            db,
            delegation=deleg,
            run=run,
            actor_user=current_user,
            originating_agent_key=payload.originating_agent_key,
            finding_type=payload.finding_type,
            signal_direction=payload.signal_direction,
            severity=payload.severity,
            summary=payload.summary,
            evidence_refs=payload.evidence_refs,
            confidence=payload.confidence,
            structured_data=payload.structured_data,
        )
    except CollaborationConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except CollaborationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return _ser_finding(finding)


@router.get("/runs/{run_id}/collaboration")
def get_run_collaboration_summary(
    run_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    run = _load_auth_run(run_id, db, allowed)
    collab = db.query(AgentCollaboration).filter(AgentCollaboration.run_id == run.id).first()
    if not collab:
        return {
            "run_uid": run.run_uid,
            "collaboration": None,
            "delegations": [],
            "messages": [],
            "contexts": [],
            "findings": [],
            "conflicts": [],
        }

    delegations = (
        db.query(AgentDelegation)
        .filter(AgentDelegation.collaboration_id == collab.id)
        .order_by(AgentDelegation.depth.asc(), AgentDelegation.created_at.asc())
        .all()
    )
    contexts = (
        db.query(AgentSharedContext)
        .filter(AgentSharedContext.collaboration_id == collab.id)
        .order_by(AgentSharedContext.version.asc())
        .all()
    )
    ctx_map = {c.id: c for c in contexts}
    messages = (
        db.query(AgentCollaborationMessage)
        .filter(AgentCollaborationMessage.collaboration_id == collab.id)
        .order_by(AgentCollaborationMessage.created_at.asc(), AgentCollaborationMessage.id.asc())
        .all()
    )
    findings = (
        db.query(AgentCollaborativeFinding)
        .filter(AgentCollaborativeFinding.collaboration_id == collab.id)
        .order_by(AgentCollaborativeFinding.created_at.asc(), AgentCollaborativeFinding.id.asc())
        .all()
    )
    conflicts = (
        db.query(OrchestrationConflict)
        .filter(OrchestrationConflict.run_id == run.id)
        .order_by(OrchestrationConflict.created_at.asc())
        .all()
    )
    return {
        "run_uid": run.run_uid,
        "collaboration": {
            "collaboration_uid": collab.collaboration_uid,
            "status": collab.status,
            "objective": collab.objective,
            "participating_agents": list(collab.participating_agents_json or []),
            "missing_information": list(collab.missing_information_json or []),
            "duplicate_evidence_count": collab.duplicate_evidence_count,
            "requires_human_review": bool(collab.requires_human_review),
            "summary": collab.summary_json or {},
        },
        "delegations": [_ser_deleg(d, ctx_map) for d in delegations],
        "messages": [_ser_msg(m) for m in messages],
        "contexts": [
            {
                "context_uid": c.context_uid,
                "version": c.version,
                "schema_version": c.schema_version,
                "owner_agent_key": c.owner_agent_key,
                "size_bytes": c.size_bytes,
                "is_sanitized": bool(c.is_sanitized),
                "approved_facts": c.approved_facts_json or {},
                "evidence_refs": list(c.evidence_refs_json or []),
                "created_at": c.created_at.isoformat() if c.created_at else None,
            }
            for c in contexts
        ],
        "findings": [_ser_finding(f) for f in findings],
        "conflicts": [
            {
                "conflict_uid": c.conflict_uid,
                "conflict_type": c.conflict_type,
                "status": c.status,
                "title": c.title,
                "requires_human_review": bool(c.requires_human_review),
                "involved_agents": list(c.involved_agents_json or []),
            }
            for c in conflicts
        ],
    }
