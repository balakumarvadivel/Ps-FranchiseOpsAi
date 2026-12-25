"""
Phase 4.2 Reusable Workflow Engine REST API
--------------------------------------------
All endpoints enforce JWT auth, RBAC, outlet scoping, strict state-machine
validation, idempotency, safe config validation, and append-only audit logs.

Note: Human approval decisions are NOT implemented here (Phase 4.3).
Workflows paused at an `approval_required` step cannot be resumed via
`/start` or `/retry` — only cancelled until Phase 4.3 is implemented.
"""
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, require_role, scoped_outlet_ids
from app.core.pagination import Pagination, paginate_with_headers
from app.core.scoping import apply_outlet_scope
from app.database import get_db
from app.models.ai import Recommendation
from app.models.governance import DecisionAuditLog
from app.models.user import User
from app.models.workflows import (
    WorkflowDefinition, WorkflowInstance, WorkflowStep, WorkflowStepExecution,
)
from app.services.audit_trail import record_audit_event
from app.services.workflow_engine import (
    WorkflowError,
    WorkflowTransitionError,
    cancel_workflow_instance,
    create_workflow_instance,
    run_workflow_instance,
    validate_step_definitions,
)

router = APIRouter(prefix="/api/v1/workflows", tags=["Workflow Engine"])


class WorkflowStepIn(BaseModel):
    step_key: str = Field(..., min_length=1, max_length=80)
    name: str = Field(..., min_length=1, max_length=160)
    step_type: str = Field(..., min_length=1, max_length=50)
    configuration: dict[str, Any] = Field(default_factory=dict)
    sequence: int = Field(1, ge=1, le=1000)
    timeout_seconds: int = Field(30, ge=1, le=300)
    retry_limit: int = Field(1, ge=0, le=5)
    next_step_key: Optional[str] = Field(None, max_length=80)


class WorkflowDefinitionCreate(BaseModel):
    key: str = Field(..., min_length=2, max_length=80, pattern="^[a-z0-9_.-]+$")
    name: str = Field(..., min_length=2, max_length=160)
    description: Optional[str] = None
    version: int = Field(1, ge=1, le=1000)
    category: str = Field("operations", min_length=2, max_length=60)
    configuration: dict[str, Any] = Field(default_factory=dict)
    steps: list[WorkflowStepIn] = Field(..., min_length=1)


class WorkflowDefinitionStatusUpdate(BaseModel):
    is_active: bool


class WorkflowInstanceCreate(BaseModel):
    workflow_definition_id: int
    recommendation_id: Optional[int] = None
    outlet_id: Optional[int] = None
    idempotency_key: Optional[str] = Field(None, max_length=160)
    input_data: dict[str, Any] = Field(default_factory=dict)
    expires_at: Optional[datetime] = None
    auto_start: bool = False


class WorkflowCancelPayload(BaseModel):
    reason: Optional[str] = Field(None, max_length=500)


def _step_to_dict(s: WorkflowStep) -> dict[str, Any]:
    return {
        "id": s.id,
        "step_key": s.step_key,
        "name": s.name,
        "step_type": s.step_type,
        "configuration": s.configuration_json or {},
        "sequence": s.sequence,
        "timeout_seconds": s.timeout_seconds,
        "retry_limit": s.retry_limit,
        "next_step_key": s.next_step_key,
    }


def _def_to_dict(d: WorkflowDefinition, include_steps: bool = False) -> dict[str, Any]:
    out = {
        "id": d.id,
        "key": d.key,
        "name": d.name,
        "description": d.description,
        "version": d.version,
        "category": d.category,
        "configuration": d.configuration_json or {},
        "is_active": d.is_active,
        "created_by": d.created_by,
        "created_at": d.created_at.isoformat() if d.created_at else None,
        "updated_at": d.updated_at.isoformat() if d.updated_at else None,
        "step_count": len(d.steps),
    }
    if include_steps:
        out["steps"] = [_step_to_dict(s) for s in sorted(d.steps, key=lambda x: (x.sequence, x.id))]
    return out


def _step_exec_to_dict(se: WorkflowStepExecution) -> dict[str, Any]:
    return {
        "id": se.id,
        "workflow_instance_id": se.workflow_instance_id,
        "workflow_step_id": se.workflow_step_id,
        "step_key": se.step_key,
        "status": se.status,
        "attempt_number": se.attempt_number,
        "input_data": se.input_data_json or {},
        "output_data": se.output_data_json or {},
        "error_details": se.error_details,
        "started_at": se.started_at.isoformat() if se.started_at else None,
        "completed_at": se.completed_at.isoformat() if se.completed_at else None,
    }


def _inst_to_dict(inst: WorkflowInstance, *, deduplicated: bool = False) -> dict[str, Any]:
    return {
        "id": inst.id,
        "workflow_definition_id": inst.workflow_definition_id,
        "recommendation_id": inst.recommendation_id,
        "outlet_id": inst.outlet_id,
        "correlation_id": inst.correlation_id,
        "idempotency_key": inst.idempotency_key,
        "initiated_by": inst.initiated_by,
        "status": inst.status,
        "current_step": inst.current_step,
        "input_data": inst.input_data_json or {},
        "result_data": inst.result_data_json or {},
        "error_details": inst.error_details,
        "version": inst.version,
        "deduplicated": deduplicated,
        "started_at": inst.started_at.isoformat() if inst.started_at else None,
        "paused_at": inst.paused_at.isoformat() if inst.paused_at else None,
        "completed_at": inst.completed_at.isoformat() if inst.completed_at else None,
        "expires_at": inst.expires_at.isoformat() if inst.expires_at else None,
        "created_at": inst.created_at.isoformat() if inst.created_at else None,
        "updated_at": inst.updated_at.isoformat() if inst.updated_at else None,
    }


def _get_scoped_instance_or_404(db: Session, instance_id: int, current_user: User) -> WorkflowInstance:
    inst = db.query(WorkflowInstance).filter(WorkflowInstance.id == instance_id).first()
    if not inst:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow instance not found")
    allowed = scoped_outlet_ids(current_user, db)
    if allowed is not None and inst.outlet_id is not None and inst.outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this workflow instance")
    if allowed is not None and inst.outlet_id is None and inst.initiated_by != current_user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for network-wide workflow instance")
    return inst


# --- Definitions -----------------------------------------------------------

@router.post(
    "/definitions",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_role("admin", "regional_manager"))],
)
def create_definition(
    payload: WorkflowDefinitionCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    steps_raw = [s.model_dump() for s in payload.steps]
    try:
        validate_step_definitions(steps_raw)
    except WorkflowError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))

    defn = WorkflowDefinition(
        key=payload.key,
        name=payload.name,
        description=payload.description,
        version=payload.version,
        category=payload.category,
        configuration_json=payload.configuration,
        is_active=True,
        created_by=current_user.id,
    )
    try:
        db.add(defn)
        db.flush()
        for s in sorted(payload.steps, key=lambda x: x.sequence):
            db.add(WorkflowStep(
                workflow_definition_id=defn.id,
                step_key=s.step_key.strip(),
                name=s.name,
                step_type=s.step_type,
                configuration_json=s.configuration,
                sequence=s.sequence,
                timeout_seconds=s.timeout_seconds,
                retry_limit=s.retry_limit,
                next_step_key=s.next_step_key,
            ))
        record_audit_event(
            db,
            entity_type="workflow_definition",
            entity_id=defn.id,
            event_name="workflow.definition.created",
            actor_type="user",
            actor_label=current_user.full_name,
            actor_user_id=current_user.id,
            to_state="active",
            metadata={"key": defn.key, "version": defn.version, "step_count": len(payload.steps)},
        )
        db.commit()
        db.refresh(defn)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Workflow definition '{payload.key}' version {payload.version} already exists.",
        )
    return _def_to_dict(defn, include_steps=True)


@router.get("/definitions")
def list_definitions(
    response: Response,
    category: Optional[str] = None,
    is_active: Optional[bool] = None,
    pagination: Pagination = Depends(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    q = db.query(WorkflowDefinition)
    if category:
        q = q.filter(WorkflowDefinition.category == category)
    if is_active is not None:
        q = q.filter(WorkflowDefinition.is_active.is_(is_active))
    rows = paginate_with_headers(q.order_by(WorkflowDefinition.created_at.desc(), WorkflowDefinition.id.desc()), pagination, response)
    return [_def_to_dict(d, include_steps=False) for d in rows]


@router.get("/definitions/{definition_id}")
def get_definition(
    definition_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    defn = db.query(WorkflowDefinition).filter(WorkflowDefinition.id == definition_id).first()
    if not defn:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow definition not found")
    return _def_to_dict(defn, include_steps=True)


@router.put("/definitions/{definition_id}/status", dependencies=[Depends(require_role("admin"))])
def toggle_definition_status(
    definition_id: int,
    payload: WorkflowDefinitionStatusUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    defn = db.query(WorkflowDefinition).filter(WorkflowDefinition.id == definition_id).first()
    if not defn:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow definition not found")
    prev = "active" if defn.is_active else "inactive"
    defn.is_active = payload.is_active
    new_st = "active" if defn.is_active else "inactive"
    record_audit_event(
        db,
        entity_type="workflow_definition",
        entity_id=defn.id,
        event_name="workflow.definition.status_changed",
        actor_type="user",
        actor_label=current_user.full_name,
        actor_user_id=current_user.id,
        from_state=prev,
        to_state=new_st,
    )
    db.commit()
    db.refresh(defn)
    return _def_to_dict(defn, include_steps=False)


# --- Instances -------------------------------------------------------------

@router.post("", status_code=status.HTTP_201_CREATED)
def create_instance(
    payload: WorkflowInstanceCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    defn = db.query(WorkflowDefinition).filter(WorkflowDefinition.id == payload.workflow_definition_id).first()
    if not defn:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow definition not found")

    allowed = scoped_outlet_ids(current_user, db)
    target_outlet = payload.outlet_id
    if payload.recommendation_id is not None:
        rec = db.query(Recommendation).filter(Recommendation.id == payload.recommendation_id).first()
        if not rec:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Recommendation not found")
        if allowed is not None and rec.outlet_id is not None and rec.outlet_id not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this recommendation")
        target_outlet = target_outlet if target_outlet is not None else rec.outlet_id

    if target_outlet is not None and allowed is not None and target_outlet not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
    if target_outlet is None and allowed is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only admins can create network-wide workflow instances")

    try:
        inst, created = create_workflow_instance(
            db,
            definition=defn,
            initiated_by=current_user.id,
            outlet_id=target_outlet,
            recommendation_id=payload.recommendation_id,
            input_data=payload.input_data,
            idempotency_key=payload.idempotency_key,
            expires_at=payload.expires_at,
        )
    except WorkflowError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))

    if created and payload.auto_start:
        try:
            inst = run_workflow_instance(db, inst.id, actor_user_id=current_user.id)
        except WorkflowTransitionError as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return _inst_to_dict(inst, deduplicated=not created)


@router.get("")
def list_instances(
    response: Response,
    status_filter: Optional[str] = Query(None, alias="status"),
    outlet_id: Optional[int] = None,
    recommendation_id: Optional[int] = None,
    definition_id: Optional[int] = None,
    pagination: Pagination = Depends(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(WorkflowInstance), WorkflowInstance, allowed)
    if outlet_id is not None:
        if allowed is not None and outlet_id not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
        q = q.filter(WorkflowInstance.outlet_id == outlet_id)
    if status_filter:
        q = q.filter(WorkflowInstance.status == status_filter)
    if recommendation_id is not None:
        q = q.filter(WorkflowInstance.recommendation_id == recommendation_id)
    if definition_id is not None:
        q = q.filter(WorkflowInstance.workflow_definition_id == definition_id)
    rows = paginate_with_headers(q.order_by(WorkflowInstance.created_at.desc(), WorkflowInstance.id.desc()), pagination, response)
    return [_inst_to_dict(r) for r in rows]


@router.get("/{instance_id}")
def get_instance(
    instance_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    inst = _get_scoped_instance_or_404(db, instance_id, current_user)
    out = _inst_to_dict(inst)
    out["step_executions"] = [_step_exec_to_dict(se) for se in inst.step_executions]
    allowed = scoped_outlet_ids(current_user, db)
    audit_rows = (
        apply_outlet_scope(db.query(DecisionAuditLog), DecisionAuditLog, allowed)
        .filter(DecisionAuditLog.entity_type == "workflow", DecisionAuditLog.entity_id == inst.id)
        .order_by(DecisionAuditLog.created_at.desc(), DecisionAuditLog.id.desc())
        .all()
    )
    out["audit_history"] = [
        {
            "id": a.id,
            "event_name": a.event_name,
            "actor_type": a.actor_type,
            "actor_label": a.actor_label,
            "from_state": a.from_state,
            "to_state": a.to_state,
            "reason": a.reason,
            "metadata": a.metadata_json or {},
            "created_at": a.created_at.isoformat() if a.created_at else None,
        }
        for a in audit_rows
    ]
    return out


@router.get("/{instance_id}/steps")
def get_instance_steps(
    instance_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    inst = _get_scoped_instance_or_404(db, instance_id, current_user)
    return [_step_exec_to_dict(se) for se in inst.step_executions]


@router.post("/{instance_id}/start")
def start_instance(
    instance_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    inst = _get_scoped_instance_or_404(db, instance_id, current_user)
    if inst.status == "paused":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Workflow is paused awaiting human approval (Phase 4.3) and cannot be started directly.",
        )
    if inst.status not in ("draft", "pending"):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot start workflow in status '{inst.status}'.",
        )
    try:
        inst = run_workflow_instance(db, inst.id, actor_user_id=current_user.id)
    except WorkflowTransitionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except WorkflowError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return _inst_to_dict(inst)


@router.post("/{instance_id}/cancel")
def cancel_instance(
    instance_id: int,
    payload: WorkflowCancelPayload = WorkflowCancelPayload(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    inst = _get_scoped_instance_or_404(db, instance_id, current_user)
    try:
        inst = cancel_workflow_instance(db, inst, actor_user_id=current_user.id, reason=payload.reason)
    except WorkflowTransitionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return _inst_to_dict(inst)


@router.post("/{instance_id}/retry", dependencies=[Depends(require_role("admin", "regional_manager"))])
def retry_instance(
    instance_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    inst = _get_scoped_instance_or_404(db, instance_id, current_user)
    if inst.status != "failed":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Only failed workflows can be retried (current status: '{inst.status}').",
        )
    try:
        inst = run_workflow_instance(db, inst.id, actor_user_id=current_user.id, resume_from_step=inst.current_step)
    except WorkflowTransitionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except WorkflowError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return _inst_to_dict(inst)
