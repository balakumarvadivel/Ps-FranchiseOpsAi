"""
Phase 4.3 Human Approval Engine REST API
-----------------------------------------
Authenticated, outlet-scoped, policy-driven approval endpoints with strict
self-approval blocks, sequential multi-level reviews, optimistic locking,
append-only decision history, and safe workflow resume/rejection linkage.
"""
from decimal import Decimal
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, require_role, scoped_outlet_ids
from app.core.pagination import Pagination, paginate_with_headers
from app.core.scoping import apply_outlet_scope
from app.database import get_db
from app.models.approvals import (
    ApprovalAssignment, ApprovalDecision, ApprovalPolicy, ApprovalRequest,
)
from app.models.governance import DecisionAuditLog
from app.models.user import User
from app.services.approval_engine import (
    ApprovalError,
    ApprovalPermissionError,
    ApprovalTransitionError,
    cancel_approval_request,
    check_user_can_decide,
    create_approval_request,
    decide_approval_request,
    ensure_default_policies,
    escalate_approval_request,
    reassign_approval_request,
    submit_approval_request,
    validate_policy_payload,
)
from app.services.audit_trail import record_audit_event

router = APIRouter(prefix="/api/v1/approvals", tags=["Human Approval Engine"])


class ApprovalPolicyCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=160)
    description: Optional[str] = None
    request_type: str = Field(..., min_length=2, max_length=60)
    outlet_id: Optional[int] = None
    minimum_amount: Optional[Decimal] = Field(None, ge=0)
    maximum_amount: Optional[Decimal] = Field(None, ge=0)
    risk_class: str = Field("approval_required", max_length=30)
    required_approval_levels: int = Field(1, ge=1, le=5)
    approver_roles: list[str] = Field(..., min_length=1)
    sla_hours: int = Field(48, ge=1, le=720)
    escalation_after_hours: int = Field(168, ge=1, le=2160)


class ApprovalPolicyUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=160)
    description: Optional[str] = None
    is_active: Optional[bool] = None
    sla_hours: Optional[int] = Field(None, ge=1, le=720)
    escalation_after_hours: Optional[int] = Field(None, ge=1, le=2160)
    required_approval_levels: Optional[int] = Field(None, ge=1, le=5)
    approver_roles: Optional[list[str]] = None


class ApprovalRequestCreate(BaseModel):
    title: str = Field(..., min_length=2, max_length=255)
    description: Optional[str] = None
    request_type: str = Field("default", min_length=2, max_length=60)
    recommendation_id: Optional[int] = None
    workflow_instance_id: Optional[int] = None
    outlet_id: Optional[int] = None
    risk_class: str = Field("approval_required", max_length=30)
    severity: str = Field("medium", pattern="^(low|medium|high|critical)$")
    estimated_cost: Optional[Decimal] = Field(None, ge=0)
    currency: str = Field("INR", max_length=10)
    payload_snapshot: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: Optional[str] = Field(None, max_length=160)
    auto_submit: bool = False


class ApprovalDecisionPayload(BaseModel):
    comments: Optional[str] = Field(None, max_length=2000)
    expected_version: Optional[int] = None


class ApprovalRejectPayload(BaseModel):
    comments: str = Field(..., min_length=1, max_length=2000)
    expected_version: Optional[int] = None


class ApprovalReasonPayload(BaseModel):
    reason: Optional[str] = Field(None, max_length=500)


class ApprovalReassignPayload(BaseModel):
    target_user_id: int
    reason: Optional[str] = Field(None, max_length=500)


def _policy_to_dict(p: ApprovalPolicy) -> dict[str, Any]:
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description,
        "request_type": p.request_type,
        "outlet_id": p.outlet_id,
        "minimum_amount": float(p.minimum_amount) if p.minimum_amount is not None else None,
        "maximum_amount": float(p.maximum_amount) if p.maximum_amount is not None else None,
        "risk_class": p.risk_class,
        "required_approval_levels": p.required_approval_levels,
        "approver_roles": p.approver_roles_json or [],
        "sla_hours": p.sla_hours,
        "escalation_after_hours": p.escalation_after_hours,
        "is_active": p.is_active,
        "version": p.version,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
    }


def _decision_to_dict(d: ApprovalDecision) -> dict[str, Any]:
    return {
        "id": d.id,
        "approval_request_id": d.approval_request_id,
        "approval_level": d.approval_level,
        "decision": d.decision,
        "decided_by": d.decided_by,
        "comments": d.comments,
        "previous_status": d.previous_status,
        "new_status": d.new_status,
        "decided_at": d.decided_at.isoformat() if d.decided_at else None,
    }


def _assign_to_dict(a: ApprovalAssignment) -> dict[str, Any]:
    return {
        "id": a.id,
        "approval_level": a.approval_level,
        "assigned_role": a.assigned_role,
        "assigned_user_id": a.assigned_user_id,
        "status": a.status,
        "assigned_by": a.assigned_by,
        "assigned_at": a.assigned_at.isoformat() if a.assigned_at else None,
        "completed_at": a.completed_at.isoformat() if a.completed_at else None,
    }


def _req_to_dict(r: ApprovalRequest, *, deduplicated: bool = False, include_details: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": r.id,
        "request_number": r.request_number,
        "title": r.title,
        "description": r.description,
        "request_type": r.request_type,
        "recommendation_id": r.recommendation_id,
        "workflow_instance_id": r.workflow_instance_id,
        "workflow_step_execution_id": r.workflow_step_execution_id,
        "requested_by": r.requested_by,
        "outlet_id": r.outlet_id,
        "correlation_id": r.correlation_id,
        "risk_class": r.risk_class,
        "severity": r.severity,
        "estimated_cost": float(r.estimated_cost) if r.estimated_cost is not None else None,
        "currency": r.currency,
        "approval_policy_id": r.approval_policy_id,
        "policy_snapshot": r.policy_snapshot_json or {},
        "status": r.status,
        "current_approval_level": r.current_approval_level,
        "required_approval_levels": r.required_approval_levels,
        "version": r.version,
        "deduplicated": deduplicated,
        "due_at": r.due_at.isoformat() if r.due_at else None,
        "expires_at": r.expires_at.isoformat() if r.expires_at else None,
        "submitted_at": r.submitted_at.isoformat() if r.submitted_at else None,
        "escalated_at": r.escalated_at.isoformat() if r.escalated_at else None,
        "completed_at": r.completed_at.isoformat() if r.completed_at else None,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }
    if include_details:
        out["payload_snapshot"] = r.payload_snapshot_json or {}
        out["decisions"] = [_decision_to_dict(d) for d in r.decisions]
        out["assignments"] = [_assign_to_dict(a) for a in r.assignments]
    return out


def _get_scoped_request_or_404(db: Session, request_id: int, current_user: User) -> ApprovalRequest:
    req = db.query(ApprovalRequest).filter(ApprovalRequest.id == request_id).first()
    if not req:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Approval request not found")
    allowed = scoped_outlet_ids(current_user, db)
    if allowed is not None and req.outlet_id is not None and req.outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this approval request")
    if allowed is not None and req.outlet_id is None and req.requested_by != current_user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for network-wide approval request")
    return req


# --- Policies --------------------------------------------------------------

@router.get("/policies")
def list_policies(
    request_type: Optional[str] = None,
    is_active: Optional[bool] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_default_policies(db)
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(ApprovalPolicy), ApprovalPolicy, allowed)
    if request_type:
        q = q.filter(ApprovalPolicy.request_type == request_type)
    if is_active is not None:
        q = q.filter(ApprovalPolicy.is_active.is_(is_active))
    rows = q.order_by(ApprovalPolicy.request_type, ApprovalPolicy.minimum_amount).all()
    return [_policy_to_dict(p) for p in rows]


@router.post("/policies", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_role("admin"))])
def create_policy(
    payload: ApprovalPolicyCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        validate_policy_payload(
            payload.required_approval_levels, payload.approver_roles,
            payload.minimum_amount, payload.maximum_amount,
        )
    except ApprovalError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))

    p = ApprovalPolicy(
        name=payload.name,
        description=payload.description,
        request_type=payload.request_type,
        outlet_id=payload.outlet_id,
        minimum_amount=payload.minimum_amount,
        maximum_amount=payload.maximum_amount,
        risk_class=payload.risk_class,
        required_approval_levels=payload.required_approval_levels,
        approver_roles_json=payload.approver_roles,
        sla_hours=payload.sla_hours,
        escalation_after_hours=payload.escalation_after_hours,
        is_active=True,
        version=1,
        created_by=current_user.id,
    )
    db.add(p)
    db.flush()
    record_audit_event(
        db, entity_type="approval_policy", entity_id=p.id, event_name="approval.policy.created",
        actor_type="user", actor_label=current_user.full_name, actor_user_id=current_user.id,
        outlet_id=p.outlet_id, to_state="active", metadata={"name": p.name, "request_type": p.request_type},
    )
    db.commit()
    db.refresh(p)
    return _policy_to_dict(p)


@router.put("/policies/{policy_id}", dependencies=[Depends(require_role("admin"))])
def update_policy(
    policy_id: int,
    payload: ApprovalPolicyUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    p = apply_outlet_scope(db.query(ApprovalPolicy), ApprovalPolicy, allowed).filter(ApprovalPolicy.id == policy_id).first()
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Approval policy not found")
    data = payload.model_dump(exclude_unset=True)
    new_levels = data.get("required_approval_levels", p.required_approval_levels)
    new_roles = data.get("approver_roles", p.approver_roles_json)
    try:
        validate_policy_payload(new_levels, new_roles, p.minimum_amount, p.maximum_amount)
    except ApprovalError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))

    for k, v in data.items():
        if k == "approver_roles":
            p.approver_roles_json = v
        elif v is not None:
            setattr(p, k, v)
    p.version += 1
    record_audit_event(
        db, entity_type="approval_policy", entity_id=p.id, event_name="approval.policy.updated",
        actor_type="user", actor_label=current_user.full_name, actor_user_id=current_user.id,
        outlet_id=p.outlet_id, metadata={"version": p.version},
    )
    db.commit()
    db.refresh(p)
    return _policy_to_dict(p)


# --- Requests --------------------------------------------------------------

@router.post("", status_code=status.HTTP_201_CREATED)
def create_request(
    payload: ApprovalRequestCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    if payload.outlet_id is not None and allowed is not None and payload.outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
    if payload.outlet_id is None and allowed is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only admins can create network-wide approval requests")

    try:
        req, created = create_approval_request(
            db,
            title=payload.title,
            description=payload.description,
            request_type=payload.request_type,
            requested_by=current_user.id,
            outlet_id=payload.outlet_id,
            recommendation_id=payload.recommendation_id,
            workflow_instance_id=payload.workflow_instance_id,
            risk_class=payload.risk_class,
            severity=payload.severity,
            estimated_cost=payload.estimated_cost,
            currency=payload.currency,
            payload_snapshot=payload.payload_snapshot,
            idempotency_key=payload.idempotency_key,
            auto_submit=payload.auto_submit,
        )
    except ApprovalError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return _req_to_dict(req, deduplicated=not created, include_details=True)


@router.get("/inbox")
def get_inbox(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(ApprovalRequest), ApprovalRequest, allowed).filter(
        ApprovalRequest.status.in_(["pending", "partially_approved", "escalated"]),
    )
    rows = q.order_by(ApprovalRequest.due_at.asc(), ApprovalRequest.created_at.desc()).all()
    actionable = []
    for r in rows:
        can_decide, _ = check_user_can_decide(db, current_user, r)
        if can_decide:
            actionable.append(_req_to_dict(r, include_details=False))
    return actionable


@router.get("")
def list_requests(
    response: Response,
    status_filter: Optional[str] = Query(None, alias="status"),
    request_type: Optional[str] = None,
    outlet_id: Optional[int] = None,
    workflow_instance_id: Optional[int] = None,
    pagination: Pagination = Depends(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(ApprovalRequest), ApprovalRequest, allowed)
    if outlet_id is not None:
        if allowed is not None and outlet_id not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
        q = q.filter(ApprovalRequest.outlet_id == outlet_id)
    if status_filter:
        q = q.filter(ApprovalRequest.status == status_filter)
    if request_type:
        q = q.filter(ApprovalRequest.request_type == request_type)
    if workflow_instance_id is not None:
        q = q.filter(ApprovalRequest.workflow_instance_id == workflow_instance_id)
    rows = paginate_with_headers(
        q.order_by(ApprovalRequest.created_at.desc(), ApprovalRequest.id.desc()), pagination, response,
    )
    return [_req_to_dict(r) for r in rows]


@router.get("/{request_id}")
def get_request(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    req = _get_scoped_request_or_404(db, request_id, current_user)
    out = _req_to_dict(req, include_details=True)
    allowed = scoped_outlet_ids(current_user, db)
    audit_rows = (
        apply_outlet_scope(db.query(DecisionAuditLog), DecisionAuditLog, allowed)
        .filter(DecisionAuditLog.entity_type == "approval", DecisionAuditLog.entity_id == req.id)
        .order_by(DecisionAuditLog.created_at.desc(), DecisionAuditLog.id.desc())
        .all()
    )
    out["audit_history"] = [
        {
            "id": a.id, "event_name": a.event_name, "actor_type": a.actor_type,
            "actor_label": a.actor_label, "from_state": a.from_state, "to_state": a.to_state,
            "reason": a.reason, "metadata": a.metadata_json or {},
            "created_at": a.created_at.isoformat() if a.created_at else None,
        }
        for a in audit_rows
    ]
    can_decide, why_not = check_user_can_decide(db, current_user, req)
    out["can_decide"] = can_decide
    out["cannot_decide_reason"] = None if can_decide else why_not
    return out


@router.get("/{request_id}/history")
def get_request_history(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    req = _get_scoped_request_or_404(db, request_id, current_user)
    allowed = scoped_outlet_ids(current_user, db)
    audit_rows = (
        apply_outlet_scope(db.query(DecisionAuditLog), DecisionAuditLog, allowed)
        .filter(DecisionAuditLog.entity_type == "approval", DecisionAuditLog.entity_id == req.id)
        .order_by(DecisionAuditLog.created_at.asc(), DecisionAuditLog.id.asc())
        .all()
    )
    return {
        "decisions": [_decision_to_dict(d) for d in req.decisions],
        "assignments": [_assign_to_dict(a) for a in req.assignments],
        "audit_history": [
            {
                "id": a.id, "event_name": a.event_name, "actor_label": a.actor_label,
                "from_state": a.from_state, "to_state": a.to_state, "reason": a.reason,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in audit_rows
        ],
    }


@router.post("/{request_id}/submit")
def submit_request(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _get_scoped_request_or_404(db, request_id, current_user)
    try:
        req = submit_approval_request(db, request_id, actor_user_id=current_user.id)
    except ApprovalTransitionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except ApprovalError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return _req_to_dict(req, include_details=True)


@router.post("/{request_id}/approve")
def approve_request(
    request_id: int,
    payload: ApprovalDecisionPayload = ApprovalDecisionPayload(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _get_scoped_request_or_404(db, request_id, current_user)
    try:
        req = decide_approval_request(
            db, request_id, user=current_user, decision="approved",
            comments=payload.comments, expected_version=payload.expected_version,
        )
    except ApprovalPermissionError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except ApprovalTransitionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except ApprovalError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return _req_to_dict(req, include_details=True)


@router.post("/{request_id}/reject")
def reject_request(
    request_id: int,
    payload: ApprovalRejectPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _get_scoped_request_or_404(db, request_id, current_user)
    try:
        req = decide_approval_request(
            db, request_id, user=current_user, decision="rejected",
            comments=payload.comments, expected_version=payload.expected_version,
        )
    except ApprovalPermissionError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except ApprovalTransitionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except ApprovalError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return _req_to_dict(req, include_details=True)


@router.post("/{request_id}/cancel")
def cancel_request(
    request_id: int,
    payload: ApprovalReasonPayload = ApprovalReasonPayload(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    req = _get_scoped_request_or_404(db, request_id, current_user)
    if current_user.role.name != "admin" and req.requested_by != current_user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the requester or an admin can cancel this request.")
    try:
        req = cancel_approval_request(db, req, user=current_user, reason=payload.reason)
    except ApprovalTransitionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return _req_to_dict(req, include_details=True)


@router.post("/{request_id}/escalate", dependencies=[Depends(require_role("admin", "regional_manager"))])
def escalate_request(
    request_id: int,
    payload: ApprovalReasonPayload = ApprovalReasonPayload(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    req = _get_scoped_request_or_404(db, request_id, current_user)
    try:
        req = escalate_approval_request(db, req, actor_user_id=current_user.id, reason=payload.reason)
    except ApprovalTransitionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return _req_to_dict(req, include_details=True)


@router.post("/{request_id}/reassign", dependencies=[Depends(require_role("admin", "regional_manager"))])
def reassign_request(
    request_id: int,
    payload: ApprovalReassignPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    req = _get_scoped_request_or_404(db, request_id, current_user)
    try:
        req = reassign_approval_request(
            db, req, target_user_id=payload.target_user_id, actor=current_user, reason=payload.reason,
        )
    except ApprovalPermissionError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc))
    except ApprovalTransitionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except ApprovalError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return _req_to_dict(req, include_details=True)
