"""
Agent Control Center, Workflows, Integrations & Real-Time WebSocket API
------------------------------------------------------------------------
All REST endpoints enforce JWT + RBAC + outlet/region scoping.
The WebSocket endpoint (`/api/v1/ws/live?token=<jwt>`) authenticates the
caller before accepting and filters outbound events by `scoped_outlet_ids`.
"""
import asyncio
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.agents.runtime import (
    AGENT_REGISTRY, ALLOWED_EVENT_TYPES, ensure_agents_seeded, run_agent, dispatch_event,
)
from app.core.deps import get_current_user, require_role, scoped_outlet_ids
from app.core.security import decode_access_token
from app.database import SessionLocal, get_db
from app.models.user import User
from app.models.agents import (
    AgentRecord, AgentEvent, AgentExecution, AgentMessage, AgentCorrelation,
    ActionWorkflow, IntegrationSource,
)
from app.services.realtime import broker, MAX_INBOUND_MESSAGE_BYTES

router = APIRouter(prefix="/api/v1", tags=["Agentic Platform & Real-Time"])


class AgentTogglePayload(BaseModel):
    is_enabled: bool


class AgentConfigPayload(BaseModel):
    schedule_minutes: Optional[int] = Field(None, ge=1, le=1440)
    timeout_seconds: Optional[int] = Field(None, ge=1, le=300)
    max_retries: Optional[int] = Field(None, ge=0, le=5)


class AgentRunPayload(BaseModel):
    outlet_id: Optional[int] = None


class EventDispatchPayload(BaseModel):
    event_type: str = Field(..., min_length=3, max_length=80)
    outlet_id: Optional[int] = None
    severity: str = Field("medium", pattern="^(low|medium|high|critical)$")
    payload: dict = Field(default_factory=dict)


class WorkflowDecisionPayload(BaseModel):
    decision: str = Field(..., pattern="^(approved|rejected|in_progress|resolved)$")
    notes: Optional[str] = None


class CorrelationStatusPayload(BaseModel):
    status: str = Field(..., pattern="^(open|resolved|dismissed)$")


def _agent_to_dict(a: AgentRecord) -> dict:
    return {
        "id": a.id,
        "key": a.key,
        "name": a.name,
        "responsibility": a.responsibility,
        "analysis_method": a.analysis_method,
        "capabilities": a.capabilities_json or [],
        "schedule_minutes": a.schedule_minutes,
        "timeout_seconds": a.timeout_seconds,
        "max_retries": a.max_retries,
        "config": a.config_json or {},
        "is_enabled": a.is_enabled,
        "status": "disabled" if not a.is_enabled else a.status,
        "health": a.health,
        "current_task": a.current_task,
        "last_run_at": a.last_run_at.isoformat() if a.last_run_at else None,
        "next_run_at": a.next_run_at.isoformat() if a.next_run_at else None,
        "last_error": a.last_error,
        "total_runs": a.total_runs,
        "successful_runs": a.successful_runs,
        "failed_runs": a.failed_runs,
        "alerts_generated": a.alerts_generated,
        "recommendations_generated": a.recommendations_generated,
        "avg_duration_ms": a.avg_duration_ms,
    }


def _exec_to_dict(e: AgentExecution) -> dict:
    return {
        "id": e.id,
        "agent_key": e.agent_key,
        "trigger_type": e.trigger_type,
        "correlation_id": e.correlation_id,
        "outlet_id": e.outlet_id,
        "status": e.status,
        "attempt": e.attempt,
        "started_at": e.started_at.isoformat() if e.started_at else None,
        "finished_at": e.finished_at.isoformat() if e.finished_at else None,
        "duration_ms": float(e.duration_ms or 0),
        "summary": e.summary,
        "analysis_method": e.analysis_method,
        "alerts_created": e.alerts_created,
        "recommendations_created": e.recommendations_created,
        "messages_sent": e.messages_sent,
        "error_message": e.error_message,
        "logs": e.logs_json or [],
    }


def _workflow_to_dict(w: ActionWorkflow) -> dict:
    return {
        "id": w.id,
        "correlation_id": w.correlation_id,
        "source_agent": w.source_agent,
        "outlet_id": w.outlet_id,
        "action_type": w.action_type,
        "title": w.title,
        "description": w.description,
        "evidence": w.evidence_json or {},
        "priority": w.priority,
        "requires_approval": w.requires_approval,
        "status": w.status,
        "assigned_role": w.assigned_role,
        "due_date": w.due_date.isoformat() if w.due_date else None,
        "decided_by": w.decided_by,
        "decided_at": w.decided_at.isoformat() if w.decided_at else None,
        "decision_notes": w.decision_notes,
        "created_at": w.created_at.isoformat() if w.created_at else None,
    }


@router.get("/agents")
def list_agents(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_agents_seeded(db)
    order = list(AGENT_REGISTRY.keys())
    rows = db.query(AgentRecord).all()
    rows.sort(key=lambda r: order.index(r.key) if r.key in order else 99)
    return [_agent_to_dict(r) for r in rows]


@router.post("/agents/run-all", dependencies=[Depends(require_role("admin"))])
def run_all_agents(payload: AgentRunPayload = AgentRunPayload(), db: Session = Depends(get_db)):
    ensure_agents_seeded(db)
    import uuid
    corr_id = uuid.uuid4().hex
    results = []
    for key in ("outlet_performance", "inventory", "workforce", "marketing", "audit",
                "intelligence_orchestrator", "notification_action"):
        ex = run_agent(db, key, trigger_type="manual", outlet_id=payload.outlet_id, correlation_id=corr_id)
        results.append(_exec_to_dict(ex))
    return {"correlation_id": corr_id, "executions": results}


@router.post("/agents/{agent_key}/run", dependencies=[Depends(require_role("admin", "regional_manager"))])
def trigger_agent_run(
    agent_key: str,
    payload: AgentRunPayload = AgentRunPayload(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if agent_key not in AGENT_REGISTRY:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown agent '{agent_key}'")
    allowed = scoped_outlet_ids(current_user, db)
    if payload.outlet_id is not None and allowed is not None and payload.outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
    target_outlet = payload.outlet_id
    if target_outlet is None and allowed is not None:
        if not allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "No outlets assigned to your account")
        # Regional managers run against their region's outlets one-by-one if no outlet specified
        results = [run_agent(db, agent_key, trigger_type="manual", outlet_id=oid) for oid in allowed]
        return _exec_to_dict(results[-1])
    ex = run_agent(db, agent_key, trigger_type="manual", outlet_id=target_outlet)
    return _exec_to_dict(ex)


@router.post("/agents/{agent_key}/retry", dependencies=[Depends(require_role("admin", "regional_manager"))])
def retry_agent(
    agent_key: str,
    payload: AgentRunPayload = AgentRunPayload(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if agent_key not in AGENT_REGISTRY:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown agent '{agent_key}'")
    allowed = scoped_outlet_ids(current_user, db)
    if payload.outlet_id is not None and allowed is not None and payload.outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
    if payload.outlet_id is None and allowed is not None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "outlet_id is required for regional managers")
    ex = run_agent(db, agent_key, trigger_type="retry", outlet_id=payload.outlet_id)
    return _exec_to_dict(ex)


@router.put("/agents/{agent_key}/toggle", dependencies=[Depends(require_role("admin"))])
def toggle_agent(agent_key: str, payload: AgentTogglePayload, db: Session = Depends(get_db)):
    ensure_agents_seeded(db)
    rec = db.query(AgentRecord).filter(AgentRecord.key == agent_key).first()
    if not rec:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown agent '{agent_key}'")
    rec.is_enabled = payload.is_enabled
    rec.status = "idle" if payload.is_enabled else "disabled"
    db.commit()
    db.refresh(rec)
    broker.publish(
        "agent.toggled",
        {"agent_key": rec.key, "is_enabled": rec.is_enabled, "status": rec.status},
        source="admin",
    )
    return _agent_to_dict(rec)


@router.put("/agents/{agent_key}/config", dependencies=[Depends(require_role("admin"))])
def update_agent_config(agent_key: str, payload: AgentConfigPayload, db: Session = Depends(get_db)):
    ensure_agents_seeded(db)
    rec = db.query(AgentRecord).filter(AgentRecord.key == agent_key).first()
    if not rec:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown agent '{agent_key}'")
    for field, val in payload.model_dump(exclude_unset=True).items():
        if val is not None:
            setattr(rec, field, val)
    db.commit()
    db.refresh(rec)
    return _agent_to_dict(rec)


@router.get("/agents/events")
def list_events(
    event_type: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = db.query(AgentEvent)
    if allowed is not None:
        q = q.filter(AgentEvent.outlet_id.in_(allowed) | AgentEvent.outlet_id.is_(None))
    if event_type:
        q = q.filter(AgentEvent.event_type == event_type)
    rows = q.order_by(AgentEvent.created_at.desc()).limit(limit).all()
    return [
        {
            "id": e.id,
            "event_id": e.event_id,
            "event_type": e.event_type,
            "source": e.source,
            "outlet_id": e.outlet_id,
            "correlation_id": e.correlation_id,
            "depth": e.depth,
            "severity": e.severity,
            "payload": e.payload_json or {},
            "status": e.status,
            "created_at": e.created_at.isoformat() if e.created_at else None,
        }
        for e in rows
    ]


@router.post("/agents/events/dispatch", dependencies=[Depends(require_role("admin", "regional_manager"))])
def manual_dispatch_event(
    payload: EventDispatchPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if payload.event_type not in ALLOWED_EVENT_TYPES:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Unsupported event_type '{payload.event_type}'. Allowed: {sorted(ALLOWED_EVENT_TYPES)}",
        )
    allowed = scoped_outlet_ids(current_user, db)
    if payload.outlet_id is not None and allowed is not None and payload.outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
    if payload.outlet_id is None and allowed is not None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only admins can dispatch network-wide events")
    return dispatch_event(
        db,
        event_type=payload.event_type,
        source=f"user:{current_user.id}",
        outlet_id=payload.outlet_id,
        payload=payload.payload,
        severity=payload.severity,
    )


@router.get("/agents/executions")
def list_executions(
    agent_key: Optional[str] = None,
    status_filter: Optional[str] = Query(None, alias="status"),
    correlation_id: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_agents_seeded(db)
    allowed = scoped_outlet_ids(current_user, db)
    q = db.query(AgentExecution)
    if allowed is not None:
        q = q.filter(AgentExecution.outlet_id.in_(allowed) | AgentExecution.outlet_id.is_(None))
    if agent_key:
        q = q.filter(AgentExecution.agent_key == agent_key)
    if status_filter:
        q = q.filter(AgentExecution.status == status_filter)
    if correlation_id:
        q = q.filter(AgentExecution.correlation_id == correlation_id)
    rows = q.order_by(AgentExecution.started_at.desc()).limit(limit).all()
    return [_exec_to_dict(r) for r in rows]


@router.get("/agents/messages")
def list_messages(
    correlation_id: Optional[str] = None,
    outlet_id: Optional[int] = None,
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = db.query(AgentMessage)
    if allowed is not None:
        q = q.filter(AgentMessage.outlet_id.in_(allowed) | AgentMessage.outlet_id.is_(None))
    if outlet_id is not None:
        if allowed is not None and outlet_id not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
        q = q.filter(AgentMessage.outlet_id == outlet_id)
    if correlation_id:
        q = q.filter(AgentMessage.correlation_id == correlation_id)
    rows = q.order_by(AgentMessage.created_at.desc()).limit(limit).all()
    return [
        {
            "id": m.id,
            "event_id": m.event_id,
            "correlation_id": m.correlation_id,
            "source_agent": m.source_agent,
            "target_agent": m.target_agent,
            "outlet_id": m.outlet_id,
            "event_type": m.event_type,
            "severity": m.severity,
            "analysis_method": m.analysis_method,
            "evidence": m.evidence_json or {},
            "recommended_next_step": m.recommended_next_step,
            "created_at": m.created_at.isoformat() if m.created_at else None,
        }
        for m in rows
    ]


@router.get("/agents/correlations")
def list_correlations(
    status_filter: Optional[str] = Query(None, alias="status"),
    outlet_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = db.query(AgentCorrelation)
    if allowed is not None:
        q = q.filter(AgentCorrelation.outlet_id.in_(allowed) | AgentCorrelation.outlet_id.is_(None))
    if outlet_id is not None:
        if allowed is not None and outlet_id not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
        q = q.filter(AgentCorrelation.outlet_id == outlet_id)
    if status_filter:
        q = q.filter(AgentCorrelation.status == status_filter)
    rows = q.order_by(AgentCorrelation.created_at.desc()).limit(100).all()
    return [
        {
            "id": c.id,
            "correlation_id": c.correlation_id,
            "outlet_id": c.outlet_id,
            "title": c.title,
            "severity": c.severity,
            "signals": c.signals_json or [],
            "explanation": c.explanation,
            "recommended_action": c.recommended_action,
            "analysis_method": c.analysis_method,
            "status": c.status,
            "created_at": c.created_at.isoformat() if c.created_at else None,
            "resolved_at": c.resolved_at.isoformat() if c.resolved_at else None,
        }
        for c in rows
    ]


@router.put("/agents/correlations/{corr_id}/status")
def update_correlation_status(
    corr_id: int,
    payload: CorrelationStatusPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    corr = db.query(AgentCorrelation).filter(AgentCorrelation.id == corr_id).first()
    if not corr:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Correlation not found")
    allowed = scoped_outlet_ids(current_user, db)
    if allowed is not None and corr.outlet_id is not None and corr.outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this correlation")
    corr.status = payload.status
    if payload.status == "resolved":
        corr.resolved_at = datetime.now(timezone.utc)
    db.commit()
    broker.publish(
        "correlation.updated",
        {"id": corr.id, "status": corr.status},
        outlet_id=corr.outlet_id, source=f"user:{current_user.id}", correlation_id=corr.correlation_id,
    )
    return {"id": corr.id, "status": corr.status}


@router.get("/agents/workflows")
def list_workflows(
    status_filter: Optional[str] = Query(None, alias="status"),
    outlet_id: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = db.query(ActionWorkflow)
    if allowed is not None:
        q = q.filter(ActionWorkflow.outlet_id.in_(allowed) | ActionWorkflow.outlet_id.is_(None))
    if outlet_id is not None:
        if allowed is not None and outlet_id not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
        q = q.filter(ActionWorkflow.outlet_id == outlet_id)
    if status_filter:
        q = q.filter(ActionWorkflow.status == status_filter)
    rows = q.order_by(ActionWorkflow.created_at.desc()).limit(100).all()
    return [_workflow_to_dict(w) for w in rows]


@router.put("/agents/workflows/{workflow_id}/decision",
            dependencies=[Depends(require_role("admin", "regional_manager", "outlet_manager"))])
def decide_workflow(
    workflow_id: int,
    payload: WorkflowDecisionPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    wf = db.query(ActionWorkflow).filter(ActionWorkflow.id == workflow_id).first()
    if not wf:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Action workflow not found")
    allowed = scoped_outlet_ids(current_user, db)
    if allowed is not None and wf.outlet_id is not None and wf.outlet_id not in allowed:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this workflow")

    # Enforce strict state-machine transitions (blocks bypassing approval via 'resolved')
    allowed_legacy_transitions = {
        "pending_approval": {"approved", "rejected"},
        "escalated": {"approved", "rejected"},
        "approved": {"in_progress", "resolved"},
        "in_progress": {"resolved"},
        "rejected": set(),
        "resolved": set(),
    }
    if payload.decision not in allowed_legacy_transitions.get(wf.status, set()):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Invalid workflow transition: '{wf.status}' -> '{payload.decision}'.",
        )

    # Full role hierarchy: outlet_manager cannot approve regional/admin; regional_manager cannot approve admin
    if payload.decision in ("approved", "rejected"):
        if current_user.role.name == "outlet_manager" and wf.assigned_role in ("admin", "regional_manager"):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires {wf.assigned_role} authorization to approve/reject")
        if current_user.role.name == "regional_manager" and wf.assigned_role == "admin":
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Requires admin authorization to approve/reject")

    prev_status = wf.status
    wf.status = payload.decision
    wf.decided_by = current_user.id
    wf.decided_at = datetime.now(timezone.utc)
    if payload.notes is not None:
        wf.decision_notes = payload.notes
    from app.services.audit_trail import record_audit_event
    record_audit_event(
        db,
        entity_type="action_workflow",
        entity_id=wf.id,
        event_name="action_workflow.decided",
        actor_type="user",
        actor_label=current_user.full_name,
        actor_user_id=current_user.id,
        outlet_id=wf.outlet_id,
        correlation_id=wf.correlation_id,
        from_state=prev_status,
        to_state=payload.decision,
        reason=payload.notes,
    )
    db.commit()
    db.refresh(wf)

    broker.publish(
        "workflow.updated",
        {"id": wf.id, "title": wf.title, "status": wf.status, "decided_by": current_user.full_name},
        outlet_id=wf.outlet_id, source=f"user:{current_user.id}", correlation_id=wf.correlation_id,
    )
    return _workflow_to_dict(wf)


@router.get("/agents/integrations")
def list_integrations(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_agents_seeded(db)
    rows = db.query(IntegrationSource).order_by(IntegrationSource.name).all()
    return [
        {
            "key": r.key,
            "name": r.name,
            "category": r.category,
            "status": r.status,
            "last_sync_at": r.last_sync_at.isoformat() if r.last_sync_at else None,
            "config_hint": r.config_hint,
        }
        for r in rows
    ]


@router.get("/agents/realtime/status")
def realtime_status(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    allowed = scoped_outlet_ids(current_user, db)
    info = broker.status()
    info["recent_events"] = broker.recent_events(
        allowed_outlet_ids=allowed, user_id=current_user.id, limit=25,
    )
    return info


@router.websocket("/ws/live")
async def websocket_live(websocket: WebSocket, token: Optional[str] = Query(None)):
    """
    Authenticated WebSocket stream.
    Rejects missing/invalid tokens with close code 4401 before streaming any data.
    """
    if not token:
        await websocket.close(code=4401)
        return
    payload = decode_access_token(token)
    if not payload or "user_id" not in payload:
        await websocket.close(code=4401)
        return

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.id == payload["user_id"], User.is_active.is_(True)).first()
        if not user:
            await websocket.close(code=4401)
            return
        user_id = user.id
        role_name = user.role.name
        allowed = scoped_outlet_ids(user, db)
    finally:
        db.close()

    allowed_conn, reason = broker.can_accept(user_id)
    if not allowed_conn:
        await websocket.close(code=4429)
        return

    await websocket.accept()
    loop = asyncio.get_running_loop()
    sub = broker.register(user_id=user_id, role=role_name, allowed_outlet_ids=allowed, loop=loop)

    send_task = None
    recv_task = None
    try:
        await websocket.send_json({
            "event_type": "system.connected",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "payload": {
                "client_id": sub.client_id,
                "user_id": user_id,
                "role": role_name,
                "active_connections": broker.active_count(),
            },
        })

        async def sender():
            while True:
                try:
                    msg = await asyncio.wait_for(sub.queue.get(), timeout=25.0)
                    await websocket.send_json(msg)
                except asyncio.TimeoutError:
                    await websocket.send_json({
                        "event_type": "system.heartbeat",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "payload": {"active_connections": broker.active_count()},
                    })

        async def receiver():
            import json
            import time as _time
            inbound_window: list[float] = []
            while True:
                data = await websocket.receive_text()
                now_ts = _time.monotonic()
                inbound_window = [t for t in inbound_window if now_ts - t < 10.0]
                if len(inbound_window) >= 30:
                    await websocket.send_json({
                        "event_type": "system.error",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "payload": {"message": "Inbound message rate limit exceeded"},
                    })
                    continue
                inbound_window.append(now_ts)
                if len(data.encode("utf-8")) > MAX_INBOUND_MESSAGE_BYTES:
                    await websocket.send_json({
                        "event_type": "system.error",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "payload": {"message": "Inbound message exceeds size limit"},
                    })
                    continue
                stripped = data.strip()
                if stripped.lower() == "ping":
                    await websocket.send_json({
                        "event_type": "system.pong",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "payload": {},
                    })
                    continue
                try:
                    parsed = json.loads(stripped)
                    if isinstance(parsed, dict) and parsed.get("type") == "ping":
                        await websocket.send_json({
                            "event_type": "system.pong",
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                            "payload": {},
                        })
                    else:
                        await websocket.send_json({
                            "event_type": "system.error",
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                            "payload": {"message": "Unsupported client message"},
                        })
                except json.JSONDecodeError:
                    await websocket.send_json({
                        "event_type": "system.error",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "payload": {"message": "Invalid message format"},
                    })

        send_task = asyncio.create_task(sender())
        recv_task = asyncio.create_task(receiver())
        done, pending = await asyncio.wait([send_task, recv_task], return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        for task in done:
            exc = task.exception()
            if exc and not isinstance(exc, (WebSocketDisconnect, asyncio.CancelledError)):
                raise exc
    except (WebSocketDisconnect, asyncio.CancelledError):
        pass
    finally:
        broker.unregister(sub.client_id)
        pending_tasks = [t for t in (send_task, recv_task) if t is not None and not t.done()]
        for t in pending_tasks:
            t.cancel()
        if pending_tasks:
            import anyio
            with anyio.CancelScope(shield=True):
                await asyncio.gather(*pending_tasks, return_exceptions=True)
