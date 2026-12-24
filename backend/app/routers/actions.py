"""
Phase 4.4 Safe Action Execution Engine REST API
------------------------------------------------
All endpoints enforce JWT auth, RBAC, outlet scoping, strict Pydantic input
validation, independent approval verification, idempotency, and audit logging.
NEVER accepts caller-supplied `approved=true` or arbitrary executor strings.
"""
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, require_role, scoped_outlet_ids
from app.core.pagination import Pagination, paginate_with_headers
from app.core.scoping import apply_outlet_scope
from app.database import get_db
from app.models.actions import ActionExecution, ActionExecutionLog, ActionRecord, PurchaseOrderDraft
from app.models.ai import Recommendation
from app.models.approvals import ApprovalRequest
from app.models.user import User
from app.services.action_engine import (
    ActionConflictError,
    ActionError,
    ActionPermissionError,
    cancel_action,
    compensate_action,
    create_action_record,
    execute_action,
    submit_action,
)
from app.services.action_registry import ACTION_REGISTRY, list_registry_metadata

router = APIRouter(prefix="/api/v1/actions", tags=["Safe Action Execution Engine"])


class ActionCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_type: str = Field(..., min_length=2, max_length=60)
    title: str = Field(..., min_length=2, max_length=255)
    description: Optional[str] = Field(None, max_length=2000)
    outlet_id: Optional[int] = None
    source_recommendation_id: Optional[int] = None
    source_workflow_instance_id: Optional[int] = None
    payload: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: Optional[str] = Field(None, max_length=160)
    expires_at: Optional[datetime] = None
    auto_submit: bool = False


class ActionReasonPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Optional[str] = Field(None, max_length=500)


def _exec_to_dict(e: ActionExecution) -> dict[str, Any]:
    return {
        "id": e.id,
        "action_id": e.action_id,
        "attempt_number": e.attempt_number,
        "executor_type": e.executor_type,
        "execution_status": e.execution_status,
        "input_snapshot": e.input_snapshot_json or {},
        "result": e.result_json or {},
        "verification_result": e.verification_result_json or {},
        "error_code": e.error_code,
        "error_details": e.error_details,
        "worker_id": e.worker_id,
        "idempotency_ref": e.idempotency_ref,
        "duration_ms": float(e.duration_ms or 0),
        "started_at": e.started_at.isoformat() if e.started_at else None,
        "completed_at": e.completed_at.isoformat() if e.completed_at else None,
    }


def _log_to_dict(lg: ActionExecutionLog) -> dict[str, Any]:
    return {
        "id": lg.id,
        "action_id": lg.action_id,
        "execution_id": lg.execution_id,
        "event_name": lg.event_name,
        "actor_type": lg.actor_type,
        "actor_label": lg.actor_label,
        "message": lg.message,
        "metadata": lg.metadata_json or {},
        "created_at": lg.created_at.isoformat() if lg.created_at else None,
    }


def _action_to_dict(
    a: ActionRecord,
    *,
    deduplicated: bool = False,
    include_details: bool = False,
    approval_status: Optional[str] = None,
) -> dict[str, Any]:
    spec = ACTION_REGISTRY.get(a.action_type)
    out: dict[str, Any] = {
        "id": a.id,
        "outlet_id": a.outlet_id,
        "action_type": a.action_type,
        "title": a.title,
        "description": a.description,
        "source_recommendation_id": a.source_recommendation_id,
        "source_workflow_instance_id": a.source_workflow_instance_id,
        "source_workflow_step_execution_id": a.source_workflow_step_execution_id,
        "approval_request_id": a.approval_request_id,
        "approval_status": approval_status,
        "requester_id": a.requester_id,
        "correlation_id": a.correlation_id,
        "status": a.status,
        "risk_class": a.risk_class,
        "requires_approval": a.requires_approval,
        "reversible": bool(spec.reversible) if spec else False,
        "estimated_cost": float(a.estimated_cost) if a.estimated_cost is not None else None,
        "payload_hash": a.payload_hash,
        "manual_intervention_required": a.manual_intervention_required,
        "manual_intervention_reason": a.manual_intervention_reason,
        "version": a.version,
        "deduplicated": deduplicated,
        "approved_at": a.approved_at.isoformat() if a.approved_at else None,
        "started_at": a.started_at.isoformat() if a.started_at else None,
        "completed_at": a.completed_at.isoformat() if a.completed_at else None,
        "expires_at": a.expires_at.isoformat() if a.expires_at else None,
        "created_at": a.created_at.isoformat() if a.created_at else None,
        "updated_at": a.updated_at.isoformat() if a.updated_at else None,
    }
    if include_details:
        out["payload"] = a.payload_json or {}
        out["policy_snapshot"] = a.policy_snapshot_json or {}
        out["approval_snapshot"] = a.approval_snapshot_json or {}
        out["executions"] = [_exec_to_dict(e) for e in a.executions]
        out["logs"] = [_log_to_dict(lg) for lg in a.logs]
    return out


def _get_scoped_action_or_404(db: Session, action_id: int, current_user: User) -> ActionRecord:
    allowed = scoped_outlet_ids(current_user, db)
    action = apply_outlet_scope(db.query(ActionRecord), ActionRecord, allowed).filter(ActionRecord.id == action_id).first()
    if not action:
        # Differentiate 404 vs 403 cleanly
        exists = db.query(ActionRecord.id).filter(ActionRecord.id == action_id).first()
        if exists:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this action")
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Action not found")
    if allowed is not None and action.outlet_id is None and action.requester_id != current_user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for network-wide action")
    return action


@router.get("/registry")
def get_action_registry(current_user: User = Depends(get_current_user)):
    return list_registry_metadata()


@router.get("/summary")
def get_actions_summary(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    allowed = scoped_outlet_ids(current_user, db)
    base_q = apply_outlet_scope(db.query(ActionRecord), ActionRecord, allowed)
    rows = base_q.with_entities(ActionRecord.status, func.count(ActionRecord.id)).group_by(ActionRecord.status).all()
    counts = {st: int(cnt) for st, cnt in rows}
    intervention = base_q.filter(ActionRecord.manual_intervention_required.is_(True)).count()
    total = sum(counts.values())
    return {
        "total": total,
        "draft": counts.get("draft", 0),
        "pending_approval": counts.get("pending_approval", 0),
        "approved": counts.get("approved", 0),
        "ready": counts.get("ready", 0) + counts.get("approved", 0),
        "executing": counts.get("executing", 0),
        "completed": counts.get("completed", 0),
        "failed": counts.get("failed", 0),
        "compensated": counts.get("compensated", 0),
        "cancelled": counts.get("cancelled", 0),
        "expired": counts.get("expired", 0),
        "requires_intervention": int(intervention),
    }


@router.get("/purchase-order-drafts")
def list_po_drafts(
    outlet_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(PurchaseOrderDraft), PurchaseOrderDraft, allowed)
    if outlet_id is not None:
        if allowed is not None and outlet_id not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
        q = q.filter(PurchaseOrderDraft.outlet_id == outlet_id)
    rows = q.order_by(PurchaseOrderDraft.created_at.desc()).limit(100).all()
    return [
        {
            "id": p.id, "po_number": p.po_number, "outlet_id": p.outlet_id,
            "supplier_id": p.supplier_id, "action_record_id": p.action_record_id,
            "status": p.status, "currency": p.currency, "total_cost": float(p.total_cost),
            "items": p.items_json or [], "external_submission_status": p.external_submission_status,
            "notes": p.notes, "created_at": p.created_at.isoformat() if p.created_at else None,
        }
        for p in rows
    ]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_action(
    payload: ActionCreatePayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    target_outlet = payload.outlet_id
    if payload.source_recommendation_id is not None:
        rec = apply_outlet_scope(db.query(Recommendation), Recommendation, allowed).filter(
            Recommendation.id == payload.source_recommendation_id,
        ).first()
        if not rec:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Source recommendation not found or unauthorized")
        target_outlet = target_outlet if target_outlet is not None else rec.outlet_id

    if target_outlet is not None and allowed is not None and target_outlet not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
    if target_outlet is None and allowed is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only admins can create network-wide actions")

    try:
        action, created = create_action_record(
            db,
            action_type=payload.action_type,
            title=payload.title,
            description=payload.description,
            payload=payload.payload,
            requester_id=current_user.id,
            outlet_id=target_outlet,
            source_recommendation_id=payload.source_recommendation_id,
            source_workflow_instance_id=payload.source_workflow_instance_id,
            idempotency_key=payload.idempotency_key,
            expires_at=payload.expires_at,
            auto_submit=payload.auto_submit,
        )
    except ActionConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except ActionError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return _action_to_dict(action, deduplicated=not created, include_details=True)


@router.get("")
def list_actions(
    response: Response,
    status_filter: Optional[str] = Query(None, alias="status"),
    action_type: Optional[str] = None,
    risk_class: Optional[str] = None,
    outlet_id: Optional[int] = None,
    pagination: Pagination = Depends(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(ActionRecord), ActionRecord, allowed)
    if outlet_id is not None:
        if allowed is not None and outlet_id not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
        q = q.filter(ActionRecord.outlet_id == outlet_id)
    if status_filter:
        q = q.filter(ActionRecord.status == status_filter)
    if action_type:
        q = q.filter(ActionRecord.action_type == action_type)
    if risk_class:
        q = q.filter(ActionRecord.risk_class == risk_class)
    rows = paginate_with_headers(q.order_by(ActionRecord.created_at.desc(), ActionRecord.id.desc()), pagination, response)

    apr_ids = [r.approval_request_id for r in rows if r.approval_request_id]
    apr_map: dict[int, str] = {}
    if apr_ids:
        apr_rows = apply_outlet_scope(db.query(ApprovalRequest), ApprovalRequest, allowed).filter(
            ApprovalRequest.id.in_(apr_ids),
        ).all()
        apr_map = {ap.id: ap.status for ap in apr_rows}

    return [_action_to_dict(r, approval_status=apr_map.get(r.approval_request_id)) for r in rows]


@router.get("/{action_id}")
def get_action(
    action_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    action = _get_scoped_action_or_404(db, action_id, current_user)
    apr_status = None
    if action.approval_request_id:
        allowed = scoped_outlet_ids(current_user, db)
        ap = apply_outlet_scope(db.query(ApprovalRequest), ApprovalRequest, allowed).filter(
            ApprovalRequest.id == action.approval_request_id,
        ).first()
        apr_status = ap.status if ap else None
    return _action_to_dict(action, include_details=True, approval_status=apr_status)


@router.get("/{action_id}/executions")
def get_action_executions(
    action_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    action = _get_scoped_action_or_404(db, action_id, current_user)
    return [_exec_to_dict(e) for e in action.executions]


@router.get("/{action_id}/logs")
def get_action_logs(
    action_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    action = _get_scoped_action_or_404(db, action_id, current_user)
    return [_log_to_dict(lg) for lg in action.logs]


@router.post("/{action_id}/submit")
def submit_action_endpoint(
    action_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _get_scoped_action_or_404(db, action_id, current_user)
    try:
        action = submit_action(db, action_id, actor_user_id=current_user.id)
    except ActionPermissionError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except ActionConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except ActionError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return _action_to_dict(action, include_details=True)


@router.post("/{action_id}/execute")
def execute_action_endpoint(
    action_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _get_scoped_action_or_404(db, action_id, current_user)
    try:
        action = execute_action(db, action_id, user=current_user, allow_retry=False)
    except ActionPermissionError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except ActionConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except ActionError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return _action_to_dict(action, include_details=True)


@router.post("/{action_id}/retry", dependencies=[Depends(require_role("admin", "regional_manager"))])
def retry_action_endpoint(
    action_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _get_scoped_action_or_404(db, action_id, current_user)
    try:
        action = execute_action(db, action_id, user=current_user, allow_retry=True)
    except ActionPermissionError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except ActionConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except ActionError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return _action_to_dict(action, include_details=True)


@router.post("/{action_id}/cancel")
def cancel_action_endpoint(
    action_id: int,
    payload: ActionReasonPayload = ActionReasonPayload(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    action = _get_scoped_action_or_404(db, action_id, current_user)
    if current_user.role.name != "admin" and action.requester_id != current_user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the requester or an admin can cancel this action.")
    try:
        action = cancel_action(db, action, user=current_user, reason=payload.reason)
    except ActionConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return _action_to_dict(action, include_details=True)


@router.post("/{action_id}/compensate", dependencies=[Depends(require_role("admin", "regional_manager"))])
def compensate_action_endpoint(
    action_id: int,
    payload: ActionReasonPayload = ActionReasonPayload(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _get_scoped_action_or_404(db, action_id, current_user)
    try:
        action = compensate_action(db, action_id, user=current_user, reason=payload.reason)
    except ActionPermissionError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except ActionConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except ActionError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return _action_to_dict(action, include_details=True)
