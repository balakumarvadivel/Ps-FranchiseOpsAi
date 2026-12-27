"""
Module 7, Phase 7.1: Multi-Agent Orchestration & Coordination API
-----------------------------------------------------------------
Every endpoint enforces:
- JWT authentication (`get_current_user`)
- Outlet-level authorization (`scoped_outlet_ids` — fail closed)
- Strict request validation (`extra="forbid"`)
- Zero direct operational business mutations
"""
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, scoped_outlet_ids
from app.database import get_db
from app.models.orchestration import (
    OrchestrationActionProposal,
    OrchestrationAgentExecution,
    OrchestrationConflict,
    OrchestrationConflictResolution,
    OrchestrationReanalysisRequest,
    OrchestrationResult,
    OrchestrationRun,
    OrchestrationStateTransition,
    OrchestrationTask,
    OrchestrationTaskDependency,
)
from app.models.user import Outlet, User
from app.schemas.orchestration import (
    CancelOrchestrationRunRequest,
    CreateActionProposalRequest,
    CreateOrchestrationRunRequest,
    RequestReanalysisRequest,
    ResolveConflictRequest,
)
from app.services.action_registry import list_registry_metadata
from app.services.orchestration.coordinator import (
    OrchestrationConflictError,
    OrchestrationCoordinator,
    OrchestrationError,
)
from app.services.orchestration.proposals import (
    ProposalConflictError,
    ProposalError,
    ProposalPermissionError,
    create_action_proposal,
    serialize_proposal_with_live_status,
)
from app.services.orchestration.registry import list_orchestration_agents
from app.services.orchestration.resolution import (
    ResolutionConflictError,
    ResolutionError,
    request_reanalysis,
    resolve_conflict,
)

router = APIRouter(prefix="/api/v1/orchestration", tags=["Multi-Agent Orchestration"])

_coordinator = OrchestrationCoordinator()


def _assert_outlet_allowed(
    outlet_id: Optional[int],
    allowed: Optional[list[int]],
    db: Session,
    *,
    require_for_scoped: bool = False,
) -> Optional[Outlet]:
    if outlet_id is not None:
        if allowed is not None and outlet_id not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized for this outlet.",
            )
        outlet = db.query(Outlet).filter(Outlet.id == outlet_id).first()
        if not outlet:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Outlet {outlet_id} not found.",
            )
        return outlet
    if allowed is not None:
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No outlets assigned to your account.",
            )
        if require_for_scoped:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="outlet_id is required for scoped users.",
            )
    return None


def _load_authorized_run(
    run_ref: str,
    db: Session,
    allowed: Optional[list[int]],
) -> OrchestrationRun:
    run = db.query(OrchestrationRun).filter(OrchestrationRun.run_uid == run_ref).first()
    if run is None and run_ref.isdigit():
        run = db.query(OrchestrationRun).filter(OrchestrationRun.id == int(run_ref)).first()
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Orchestration run not found.")
    if allowed is not None:
        if run.outlet_id is None or run.outlet_id not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to access this orchestration run.",
            )
    return run


def _ser_run(r: OrchestrationRun, *, include_detail: bool = False) -> dict[str, Any]:
    data = {
        "id": r.id,
        "run_uid": r.run_uid,
        "correlation_id": r.correlation_id,
        "idempotency_key": r.idempotency_key,
        "title": r.title,
        "objective": r.objective,
        "trigger_type": r.trigger_type,
        "outlet_id": r.outlet_id,
        "network_region": r.network_region,
        "status": r.status,
        "priority": r.priority,
        "max_concurrency": r.max_concurrency,
        "max_retries": r.max_retries,
        "default_timeout_seconds": r.default_timeout_seconds,
        "requires_human_review": bool(r.requires_human_review),
        "approval_required": bool(r.approval_required),
        "error_summary": r.error_summary,
        "requested_by": r.requested_by,
        "started_at": r.started_at.isoformat() if r.started_at else None,
        "completed_at": r.completed_at.isoformat() if r.completed_at else None,
        "cancelled_at": r.cancelled_at.isoformat() if r.cancelled_at else None,
        "version": r.version,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
    }
    if include_detail:
        data["execution_plan"] = r.execution_plan_json or {}
        data["aggregated_result"] = r.aggregated_result_json
    return data


def _ser_task(
    t: OrchestrationTask,
    deps_map: dict[int, list[dict[str, Any]]],
    execs_map: dict[int, list[dict[str, Any]]],
) -> dict[str, Any]:
    return {
        "id": t.id,
        "task_uid": t.task_uid,
        "run_id": t.run_id,
        "task_key": t.task_key,
        "title": t.title,
        "task_type": t.task_type,
        "assigned_agent_key": t.assigned_agent_key,
        "outlet_id": t.outlet_id,
        "priority": t.priority,
        "execution_order": t.execution_order,
        "status": t.status,
        "required_capabilities": list(t.required_capabilities_json or []),
        "timeout_seconds": t.timeout_seconds,
        "max_retries": t.max_retries,
        "attempt_count": t.attempt_count,
        "error_message": t.error_message,
        "dependencies": deps_map.get(t.id, []),
        "executions": execs_map.get(t.id, []),
        "started_at": t.started_at.isoformat() if t.started_at else None,
        "completed_at": t.completed_at.isoformat() if t.completed_at else None,
    }


def _ser_result(r: OrchestrationResult) -> dict[str, Any]:
    return {
        "id": r.id,
        "result_uid": r.result_uid,
        "run_id": r.run_id,
        "task_id": r.task_id,
        "agent_key": r.agent_key,
        "outlet_id": r.outlet_id,
        "validation_status": r.validation_status,
        "validation_errors": list(r.validation_errors_json or []),
        "result_kind": r.result_kind,
        "signal_direction": r.signal_direction,
        "severity": r.severity,
        "summary": r.summary,
        "data": r.structured_data_json or {},
        "evidence_refs": list(r.evidence_refs_json or []),
        "confidence": float(r.confidence) if r.confidence is not None else None,
        "data_timestamp": r.data_timestamp.isoformat() if r.data_timestamp else None,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


def _ser_conflict(c: OrchestrationConflict) -> dict[str, Any]:
    return {
        "id": c.id,
        "conflict_uid": c.conflict_uid,
        "run_id": c.run_id,
        "outlet_id": c.outlet_id,
        "conflict_type": c.conflict_type,
        "severity": c.severity,
        "status": c.status,
        "title": c.title,
        "description": c.description,
        "involved_agents": list(c.involved_agents_json or []),
        "involved_result_uids": list(c.involved_result_uids_json or []),
        "resolution_strategy": c.resolution_strategy,
        "resolution_explanation": c.resolution_explanation,
        "winning_result_uid": c.winning_result_uid,
        "requires_human_review": bool(c.requires_human_review),
        "resolved_at": c.resolved_at.isoformat() if c.resolved_at else None,
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


@router.get("/health")
def orchestration_health(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    agents = list_orchestration_agents(db)
    enabled_agents = sum(1 for a in agents if a["is_enabled"])

    q = db.query(OrchestrationRun.status, func.count(OrchestrationRun.id))
    if allowed is not None:
        if not allowed:
            counts = {}
        else:
            q = q.filter(OrchestrationRun.outlet_id.in_(allowed))
            counts = {st: int(cnt) for st, cnt in q.group_by(OrchestrationRun.status).all()}
    else:
        counts = {st: int(cnt) for st, cnt in q.group_by(OrchestrationRun.status).all()}

    return {
        "status": "healthy" if enabled_agents > 0 else "degraded",
        "module": "7.1_multi_agent_orchestration",
        "registered_agents_total": len(agents),
        "registered_agents_enabled": enabled_agents,
        "direct_mutations_enabled": False,
        "runs_total": sum(counts.values()),
        "runs_by_status": counts,
        "human_review_required_count": counts.get("NEEDS_HUMAN_REVIEW", 0),
    }


@router.get("/agents")
def list_registered_orchestration_agents(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    agents = list_orchestration_agents(db)
    return {"agents": agents, "total": len(agents)}


@router.post("/runs", status_code=status.HTTP_201_CREATED)
def create_orchestration_run(
    payload: CreateOrchestrationRunRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    outlet = _assert_outlet_allowed(payload.outlet_id, allowed, db, require_for_scoped=True)

    task_specs = None
    if payload.tasks is not None:
        task_specs = []
        for ts in payload.tasks:
            # Verify per-task outlet scope if explicitly set
            if ts.outlet_id is not None:
                _assert_outlet_allowed(ts.outlet_id, allowed, db, require_for_scoped=False)
            elif allowed is not None and payload.outlet_id is not None:
                pass
            task_specs.append(ts.model_dump())

    try:
        run, created = _coordinator.create_run(
            db,
            title=payload.title,
            objective=payload.objective,
            outlet_id=payload.outlet_id,
            network_region=outlet.region if outlet else None,
            trigger_type=payload.trigger_type,
            priority=payload.priority,
            idempotency_key=payload.idempotency_key,
            requested_tasks=task_specs,
            max_concurrency=payload.max_concurrency,
            max_retries=payload.max_retries,
            default_timeout_seconds=payload.default_timeout_seconds,
            requested_by_user_id=current_user.id,
            actor_label=f"user:{current_user.email}",
        )
    except OrchestrationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    # Enforce outlet authorization on idempotent replay too!
    if not created and allowed is not None:
        if run.outlet_id is None or run.outlet_id not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to access the existing idempotent orchestration run.",
            )

    if payload.execute_immediately and created and run.status == "PLANNED":
        run = _coordinator.execute_run(
            db,
            run,
            allowed_outlet_ids=allowed,
            actor_user_id=current_user.id,
            actor_label=f"user:{current_user.email}",
        )

    out = _ser_run(run, include_detail=True)
    out["idempotent_replay"] = not created
    return out


@router.get("/runs")
def list_orchestration_runs(
    status_filter: Optional[str] = Query(None, alias="status"),
    outlet_id: Optional[int] = Query(None, ge=1),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    if outlet_id is not None:
        _assert_outlet_allowed(outlet_id, allowed, db)

    q = db.query(OrchestrationRun)
    if allowed is not None:
        if not allowed:
            return {"items": [], "total": 0, "page": page, "page_size": page_size}
        q = q.filter(OrchestrationRun.outlet_id.in_(allowed))
    if outlet_id is not None:
        q = q.filter(OrchestrationRun.outlet_id == outlet_id)
    if status_filter:
        q = q.filter(OrchestrationRun.status == status_filter.upper())

    total = q.count()
    rows = (
        q.order_by(OrchestrationRun.created_at.desc(), OrchestrationRun.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return {
        "items": [_ser_run(r) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/runs/{run_id}")
def get_orchestration_run(
    run_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    run = _load_authorized_run(run_id, db, allowed)
    transitions = (
        db.query(OrchestrationStateTransition)
        .filter(OrchestrationStateTransition.run_id == run.id)
        .order_by(OrchestrationStateTransition.transitioned_at.asc(), OrchestrationStateTransition.id.asc())
        .all()
    )
    data = _ser_run(run, include_detail=True)
    data["transitions"] = [
        {
            "id": tr.id,
            "from_state": tr.from_state,
            "to_state": tr.to_state,
            "actor_type": tr.actor_type,
            "actor_label": tr.actor_label,
            "reason": tr.reason,
            "metadata": tr.metadata_json or {},
            "transitioned_at": tr.transitioned_at.isoformat() if tr.transitioned_at else None,
        }
        for tr in transitions
    ]
    return data


@router.post("/runs/{run_id}/execute")
def execute_orchestration_run(
    run_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    run = _load_authorized_run(run_id, db, allowed)
    try:
        updated = _coordinator.execute_run(
            db,
            run,
            allowed_outlet_ids=allowed,
            actor_user_id=current_user.id,
            actor_label=f"user:{current_user.email}",
        )
    except OrchestrationConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except OrchestrationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return _ser_run(updated, include_detail=True)


@router.post("/runs/{run_id}/cancel")
def cancel_orchestration_run(
    run_id: str,
    payload: CancelOrchestrationRunRequest = CancelOrchestrationRunRequest(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    run = _load_authorized_run(run_id, db, allowed)
    try:
        updated = _coordinator.cancel_run(
            db,
            run,
            actor_user_id=current_user.id,
            actor_label=f"user:{current_user.email}",
            reason=payload.reason,
        )
    except OrchestrationConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return _ser_run(updated, include_detail=True)


@router.get("/runs/{run_id}/tasks")
def list_orchestration_tasks(
    run_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    run = _load_authorized_run(run_id, db, allowed)
    tasks = (
        db.query(OrchestrationTask)
        .filter(OrchestrationTask.run_id == run.id)
        .order_by(OrchestrationTask.execution_order.asc(), OrchestrationTask.priority.desc(), OrchestrationTask.id.asc())
        .all()
    )
    id_to_key = {t.id: t.task_key for t in tasks}
    deps_map: dict[int, list[dict[str, Any]]] = {}
    for d in db.query(OrchestrationTaskDependency).filter(OrchestrationTaskDependency.run_id == run.id).all():
        deps_map.setdefault(d.task_id, []).append({
            "depends_on_task_id": d.depends_on_task_id,
            "depends_on_task_key": id_to_key.get(d.depends_on_task_id),
            "dependency_type": d.dependency_type,
        })
    execs_map: dict[int, list[dict[str, Any]]] = {}
    for e in (
        db.query(OrchestrationAgentExecution)
        .filter(OrchestrationAgentExecution.run_id == run.id)
        .order_by(OrchestrationAgentExecution.attempt.asc())
        .all()
    ):
        execs_map.setdefault(e.task_id, []).append({
            "execution_uid": e.execution_uid,
            "attempt": e.attempt,
            "status": e.status,
            "duration_ms": float(e.duration_ms) if e.duration_ms is not None else None,
            "error_message": e.error_message,
            "started_at": e.started_at.isoformat() if e.started_at else None,
            "finished_at": e.finished_at.isoformat() if e.finished_at else None,
        })
    return {
        "run_uid": run.run_uid,
        "waves": (run.execution_plan_json or {}).get("waves", []),
        "tasks": [_ser_task(t, deps_map, execs_map) for t in tasks],
    }


@router.get("/runs/{run_id}/results")
def list_orchestration_results(
    run_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    run = _load_authorized_run(run_id, db, allowed)
    rows = (
        db.query(OrchestrationResult)
        .filter(OrchestrationResult.run_id == run.id)
        .order_by(OrchestrationResult.id.asc())
        .all()
    )
    return {
        "run_uid": run.run_uid,
        "results": [_ser_result(r) for r in rows],
        "aggregated_result": run.aggregated_result_json,
    }


@router.get("/runs/{run_id}/conflicts")
def list_orchestration_conflicts(
    run_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    run = _load_authorized_run(run_id, db, allowed)
    rows = (
        db.query(OrchestrationConflict)
        .filter(OrchestrationConflict.run_id == run.id)
        .order_by(OrchestrationConflict.created_at.asc(), OrchestrationConflict.id.asc())
        .all()
    )
    return {
        "run_uid": run.run_uid,
        "requires_human_review": bool(run.requires_human_review),
        "conflicts": [_ser_conflict(c) for c in rows],
    }


def _load_authorized_conflict(
    run: OrchestrationRun,
    conflict_ref: str,
    db: Session,
) -> OrchestrationConflict:
    conflict = db.query(OrchestrationConflict).filter(
        OrchestrationConflict.conflict_uid == conflict_ref,
        OrchestrationConflict.run_id == run.id,
    ).first()
    if conflict is None and conflict_ref.isdigit():
        conflict = db.query(OrchestrationConflict).filter(
            OrchestrationConflict.id == int(conflict_ref),
            OrchestrationConflict.run_id == run.id,
        ).first()
    if conflict is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conflict not found in this run.")
    return conflict


def _ser_resolution(res: OrchestrationConflictResolution) -> dict[str, Any]:
    return {
        "id": res.id,
        "resolution_uid": res.resolution_uid,
        "conflict_id": res.conflict_id,
        "run_id": res.run_id,
        "outlet_id": res.outlet_id,
        "reviewer_user_id": res.reviewer_user_id,
        "reviewer_email": res.reviewer_email,
        "decision_type": res.decision_type,
        "selected_result_uid": res.selected_result_uid,
        "selected_agent_key": res.selected_agent_key,
        "reason": res.reason,
        "supporting_evidence": list(res.supporting_evidence_json or []),
        "previous_conflict_status": res.previous_conflict_status,
        "resulting_conflict_status": res.resulting_conflict_status,
        "created_at": res.created_at.isoformat() if res.created_at else None,
    }


def _ser_reanalysis(req: OrchestrationReanalysisRequest, new_run_uid: Optional[str] = None) -> dict[str, Any]:
    return {
        "id": req.id,
        "request_uid": req.request_uid,
        "original_run_id": req.original_run_id,
        "conflict_id": req.conflict_id,
        "new_run_id": req.new_run_id,
        "new_run_uid": new_run_uid,
        "outlet_id": req.outlet_id,
        "requested_by_user_id": req.requested_by_user_id,
        "requested_by_email": req.requested_by_email,
        "reason": req.reason,
        "reconsideration_notes": req.reconsideration_notes,
        "evidence_focus": list(req.evidence_focus_json or []),
        "reanalysis_depth": req.reanalysis_depth,
        "attempt_number": req.attempt_number,
        "status": req.status,
        "created_at": req.created_at.isoformat() if req.created_at else None,
    }


@router.get("/action-types")
def list_proposable_action_types(
    current_user: User = Depends(get_current_user),
):
    """Returns real registered Safe Action types for the Human Review Center."""
    return {"action_types": list_registry_metadata()}


@router.get("/runs/{run_id}/conflicts/{conflict_id}/resolution")
def get_conflict_resolution(
    run_id: str,
    conflict_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    run = _load_authorized_run(run_id, db, allowed)
    conflict = _load_authorized_conflict(run, conflict_id, db)
    resolutions = (
        db.query(OrchestrationConflictResolution)
        .filter(OrchestrationConflictResolution.conflict_id == conflict.id)
        .order_by(OrchestrationConflictResolution.created_at.desc(), OrchestrationConflictResolution.id.desc())
        .all()
    )
    reanalyses = (
        db.query(OrchestrationReanalysisRequest)
        .filter(OrchestrationReanalysisRequest.conflict_id == conflict.id)
        .order_by(OrchestrationReanalysisRequest.attempt_number.asc())
        .all()
    )
    new_run_ids = [r.new_run_id for r in reanalyses if r.new_run_id]
    run_uid_map = {
        r.id: r.run_uid
        for r in db.query(OrchestrationRun.id, OrchestrationRun.run_uid).filter(OrchestrationRun.id.in_(new_run_ids)).all()
    } if new_run_ids else {}

    return {
        "conflict": _ser_conflict(conflict),
        "latest_resolution": _ser_resolution(resolutions[0]) if resolutions else None,
        "resolutions": [_ser_resolution(r) for r in resolutions],
        "reanalysis_requests": [_ser_reanalysis(r, run_uid_map.get(r.new_run_id)) for r in reanalyses],
    }


@router.post("/runs/{run_id}/conflicts/{conflict_id}/resolve")
def resolve_orchestration_conflict(
    run_id: str,
    conflict_id: str,
    payload: ResolveConflictRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    run = _load_authorized_run(run_id, db, allowed)
    conflict = _load_authorized_conflict(run, conflict_id, db)
    try:
        resolution, updated_conflict, created = resolve_conflict(
            db,
            run=run,
            conflict_id=conflict.id,
            reviewer=current_user,
            decision_type=payload.decision_type,
            reason=payload.reason,
            selected_result_uid=payload.selected_result_uid,
            supporting_evidence=payload.supporting_evidence,
            idempotency_key=payload.idempotency_key,
        )
    except ResolutionConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ResolutionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    db.refresh(run)
    return {
        "resolution": _ser_resolution(resolution),
        "conflict": _ser_conflict(updated_conflict),
        "run_status": run.status,
        "requires_human_review": bool(run.requires_human_review),
        "idempotent_replay": not created,
        "actions_executed": False,
    }


@router.post("/runs/{run_id}/conflicts/{conflict_id}/reanalyze", status_code=status.HTTP_201_CREATED)
def reanalyze_orchestration_conflict(
    run_id: str,
    conflict_id: str,
    payload: RequestReanalysisRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    run = _load_authorized_run(run_id, db, allowed)
    conflict = _load_authorized_conflict(run, conflict_id, db)
    try:
        re_req, new_run, created = request_reanalysis(
            db,
            run=run,
            conflict_id=conflict.id,
            reviewer=current_user,
            reason=payload.reason,
            reconsideration_notes=payload.reconsideration_notes,
            evidence_focus=payload.evidence_focus,
            execute_immediately=payload.execute_immediately,
            allowed_outlet_ids=allowed,
            idempotency_key=payload.idempotency_key,
        )
    except ResolutionConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ResolutionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    return {
        "reanalysis_request": _ser_reanalysis(re_req, new_run.run_uid if new_run else None),
        "new_run": _ser_run(new_run, include_detail=True) if new_run else None,
        "idempotent_replay": not created,
    }


@router.get("/runs/{run_id}/resolutions")
def list_run_resolutions(
    run_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    run = _load_authorized_run(run_id, db, allowed)
    resolutions = (
        db.query(OrchestrationConflictResolution)
        .filter(OrchestrationConflictResolution.run_id == run.id)
        .order_by(OrchestrationConflictResolution.created_at.desc(), OrchestrationConflictResolution.id.desc())
        .all()
    )
    return {
        "run_uid": run.run_uid,
        "resolutions": [_ser_resolution(r) for r in resolutions],
        "total": len(resolutions),
    }


@router.post("/runs/{run_id}/proposals", status_code=status.HTTP_201_CREATED)
def create_orchestration_action_proposal(
    run_id: str,
    payload: CreateActionProposalRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    run = _load_authorized_run(run_id, db, allowed)
    try:
        proposal, created = create_action_proposal(
            db,
            run=run,
            creator=current_user,
            source_result_uid=payload.source_result_uid,
            action_type=payload.action_type,
            payload=payload.payload,
            business_justification=payload.business_justification,
            evidence_refs=payload.evidence_refs,
            title=payload.title,
            conflict_uid=payload.conflict_uid,
            resolution_uid=payload.resolution_uid,
            idempotency_key=payload.idempotency_key,
        )
    except ProposalPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except ProposalConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ProposalError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    data = serialize_proposal_with_live_status(db, proposal)
    data["idempotent_replay"] = not created
    return data


@router.get("/runs/{run_id}/proposals")
def list_run_action_proposals(
    run_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    run = _load_authorized_run(run_id, db, allowed)
    rows = (
        db.query(OrchestrationActionProposal)
        .filter(OrchestrationActionProposal.run_id == run.id)
        .order_by(OrchestrationActionProposal.created_at.desc(), OrchestrationActionProposal.id.desc())
        .all()
    )
    return {
        "run_uid": run.run_uid,
        "proposals": [serialize_proposal_with_live_status(db, p) for p in rows],
        "total": len(rows),
    }


@router.get("/proposals/{proposal_id}")
def get_orchestration_action_proposal(
    proposal_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    prop = db.query(OrchestrationActionProposal).filter(
        OrchestrationActionProposal.proposal_uid == proposal_id
    ).first()
    if prop is None and proposal_id.isdigit():
        prop = db.query(OrchestrationActionProposal).filter(
            OrchestrationActionProposal.id == int(proposal_id)
        ).first()
    if prop is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Action proposal not found.")
    if allowed is not None:
        if prop.outlet_id is None or prop.outlet_id not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Not authorized to access this action proposal.",
            )
    return serialize_proposal_with_live_status(db, prop)
