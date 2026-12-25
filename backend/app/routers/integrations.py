"""
Phase 4.7 External Integration & Connector Foundation REST API
--------------------------------------------------------------
- JWT + RBAC + outlet scoping on all management endpoints.
- Admin-only: register, update config, attach/rotate credential refs, enable/disable.
- Admin / Regional Manager: test connection, health check, manual sync, retry event.
- HMAC-SHA256 authenticated inbound webhook: `POST /api/v1/integrations/webhooks/{connector_id}/events`.
- NEVER returns plaintext secrets or environment variable values in any response.
"""
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, require_role, scoped_outlet_ids
from app.core.pagination import Pagination, paginate_with_headers
from app.core.scoping import apply_outlet_scope
from app.database import get_db
from app.models.governance import DecisionAuditLog
from app.models.integrations import (
    ConnectorConfigurationVersion,
    ConnectorEvent,
    ConnectorHealthCheck,
    ConnectorSyncRun,
    IntegrationConnector,
)
from app.models.user import Outlet, User
from app.services.connector_adapters import list_provider_metadata
from app.services.connector_engine import (
    ConnectorConflictError,
    ConnectorError,
    attach_credential_reference,
    ingest_webhook_event,
    register_connector,
    retry_failed_event,
    run_connection_test,
    run_connector_sync,
    set_connector_enabled,
    update_connector_config,
)
from app.services.connector_security import (
    MAX_WEBHOOK_PAYLOAD_BYTES,
    is_credential_ref_present,
)

router = APIRouter(prefix="/api/v1/integrations", tags=["External Integrations"])


# --- Request Schemas (strict extra="forbid") -------------------------------

class ConnectorCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connector_key: str = Field(..., min_length=2, max_length=80, pattern=r"^[a-z0-9][a-z0-9_-]{1,79}$")
    name: str = Field(..., min_length=2, max_length=160)
    provider_type: str = Field(..., min_length=2, max_length=60)
    auth_method: Optional[str] = Field(None, max_length=40)
    description: Optional[str] = Field(None, max_length=1000)
    outlet_id: Optional[int] = Field(None, ge=1)
    config_json: dict[str, Any] = Field(default_factory=dict)
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class ConnectorConfigUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(None, min_length=2, max_length=160)
    description: Optional[str] = Field(None, max_length=1000)
    auth_method: Optional[str] = Field(None, max_length=40)
    config_json: dict[str, Any] = Field(default_factory=dict)
    reason: Optional[str] = Field(None, max_length=500)


class ConnectorStatusPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_enabled: bool
    reason: Optional[str] = Field(None, max_length=500)


class CredentialRefPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slot_name: str = Field(..., min_length=2, max_length=60)
    reference_key: str = Field(..., min_length=3, max_length=81)
    provider_kind: str = Field("env", pattern="^env$")


class ConnectorSyncPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_type: str = Field("inventory", pattern="^(inventory|products|sales|employees|shifts|suppliers|purchase_orders)$")
    sync_mode: str = Field("incremental", pattern="^(incremental|full)$")
    conflict_policy: str = Field("internal_wins_newer", pattern="^(internal_wins_newer|external_wins|skip_existing)$")


# --- Serializers (NEVER leak secret values) ---------------------------------

def _cred_to_dict(c) -> dict[str, Any]:
    return {
        "id": c.id,
        "slot_name": c.slot_name,
        "provider_kind": c.provider_kind,
        "reference_key": c.reference_key,
        "present_in_env": is_credential_ref_present(c.reference_key),
        "rotation_version": c.rotation_version,
        "rotated_at": c.rotated_at.isoformat() if c.rotated_at else None,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
    }


def _hc_to_dict(hc: ConnectorHealthCheck) -> dict[str, Any]:
    return {
        "id": hc.id,
        "connector_id": hc.connector_id,
        "check_type": hc.check_type,
        "success": hc.success,
        "status_code": hc.status_code,
        "duration_ms": float(hc.duration_ms or 0),
        "error_category": hc.error_category,
        "diagnostic_summary": hc.diagnostic_summary,
        "correlation_id": hc.correlation_id,
        "checked_by": hc.checked_by,
        "checked_at": hc.checked_at.isoformat() if hc.checked_at else None,
    }


def _sync_to_dict(sr: ConnectorSyncRun) -> dict[str, Any]:
    return {
        "id": sr.id,
        "connector_id": sr.connector_id,
        "entity_type": sr.entity_type,
        "sync_mode": sr.sync_mode,
        "status": sr.status,
        "records_discovered": sr.records_discovered,
        "records_created": sr.records_created,
        "records_updated": sr.records_updated,
        "records_skipped": sr.records_skipped,
        "records_rejected": sr.records_rejected,
        "error_count": sr.error_count,
        "error_summary": sr.error_summary,
        "conflict_policy": sr.conflict_policy,
        "correlation_id": sr.correlation_id,
        "triggered_by": sr.triggered_by,
        "started_at": sr.started_at.isoformat() if sr.started_at else None,
        "completed_at": sr.completed_at.isoformat() if sr.completed_at else None,
        "duration_ms": float(sr.duration_ms or 0),
    }


def _event_to_dict(ev: ConnectorEvent, *, include_deliveries: bool = False) -> dict[str, Any]:
    out = {
        "id": ev.id,
        "connector_id": ev.connector_id,
        "outlet_id": ev.outlet_id,
        "external_event_id": ev.external_event_id,
        "idempotency_key": ev.idempotency_key,
        "event_type": ev.event_type,
        "signature_valid": ev.signature_valid,
        "timestamp_valid": ev.timestamp_valid,
        "status": ev.status,
        "payload_hash": ev.payload_hash,
        "dispatched_event_id": ev.dispatched_event_id,
        "error_reason": ev.error_reason,
        "correlation_id": ev.correlation_id,
        "attempt_count": ev.attempt_count,
        "received_at": ev.received_at.isoformat() if ev.received_at else None,
        "processed_at": ev.processed_at.isoformat() if ev.processed_at else None,
    }
    if include_deliveries:
        out["deliveries"] = [
            {
                "id": d.id,
                "attempt_number": d.attempt_number,
                "outcome": d.outcome,
                "error_details": d.error_details,
                "duration_ms": float(d.duration_ms or 0),
                "attempted_by": d.attempted_by,
                "created_at": d.created_at.isoformat() if d.created_at else None,
            }
            for d in ev.deliveries
        ]
    return out


def _connector_to_dict(conn: IntegrationConnector, *, include_details: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": conn.id,
        "connector_key": conn.connector_key,
        "name": conn.name,
        "category": conn.category,
        "provider_type": conn.provider_type,
        "description": conn.description,
        "outlet_id": conn.outlet_id,
        "status": conn.status,
        "health_status": conn.health_status,
        "is_enabled": conn.is_enabled,
        "auth_method": conn.auth_method,
        "config_json": conn.config_json or {},
        "config_version": conn.config_version,
        "capabilities": conn.capabilities_json or [],
        "metadata_json": conn.metadata_json or {},
        "failure_count": conn.failure_count,
        "last_connected_at": conn.last_connected_at.isoformat() if conn.last_connected_at else None,
        "last_failed_at": conn.last_failed_at.isoformat() if conn.last_failed_at else None,
        "last_health_check_at": conn.last_health_check_at.isoformat() if conn.last_health_check_at else None,
        "last_sync_at": conn.last_sync_at.isoformat() if conn.last_sync_at else None,
        "credentials": [_cred_to_dict(c) for c in conn.credentials],
        "created_at": conn.created_at.isoformat() if conn.created_at else None,
        "updated_at": conn.updated_at.isoformat() if conn.updated_at else None,
    }
    if include_details:
        out["recent_health_checks"] = [_hc_to_dict(hc) for hc in conn.health_checks[:15]]
        out["recent_sync_runs"] = [_sync_to_dict(sr) for sr in conn.sync_runs[:15]]
        out["checkpoints"] = [
            {
                "entity_type": cp.entity_type,
                "cursor_value": cp.cursor_value,
                "last_synced_at": cp.last_synced_at.isoformat() if cp.last_synced_at else None,
                "last_sync_run_id": cp.last_sync_run_id,
            }
            for cp in conn.checkpoints
        ]
    return out


def _get_scoped_connector(db: Session, connector_id: int, current_user: User) -> IntegrationConnector:
    allowed = scoped_outlet_ids(current_user, db)
    conn = apply_outlet_scope(db.query(IntegrationConnector), IntegrationConnector, allowed).filter(
        IntegrationConnector.id == connector_id,
    ).first()
    if not conn:
        exists = db.query(IntegrationConnector.id).filter(IntegrationConnector.id == connector_id).first()
        if exists:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this connector")
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector not found")
    return conn


# --- Endpoints --------------------------------------------------------------

@router.get("/registry")
def get_provider_registry(current_user: User = Depends(get_current_user)):
    return list_provider_metadata()


@router.get("/summary")
def get_integrations_summary(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    conn_q = apply_outlet_scope(db.query(IntegrationConnector), IntegrationConnector, allowed)
    status_rows = conn_q.with_entities(IntegrationConnector.status, func.count(IntegrationConnector.id)).group_by(IntegrationConnector.status).all()
    counts = {st: int(cnt) for st, cnt in status_rows}
    health_rows = conn_q.with_entities(IntegrationConnector.health_status, func.count(IntegrationConnector.id)).group_by(IntegrationConnector.health_status).all()
    health_counts = {hs: int(cnt) for hs, cnt in health_rows}

    evt_q = apply_outlet_scope(db.query(ConnectorEvent), ConnectorEvent, allowed)
    evt_rows = evt_q.with_entities(ConnectorEvent.status, func.count(ConnectorEvent.id)).group_by(ConnectorEvent.status).all()
    evt_counts = {st: int(cnt) for st, cnt in evt_rows}

    conn_ids = [r[0] for r in conn_q.with_entities(IntegrationConnector.id).all()]
    running_syncs = 0
    failed_syncs = 0
    if conn_ids:
        running_syncs = db.query(ConnectorSyncRun).filter(
            ConnectorSyncRun.connector_id.in_(conn_ids),
            ConnectorSyncRun.status == "running",
        ).count()
        failed_syncs = db.query(ConnectorSyncRun).filter(
            ConnectorSyncRun.connector_id.in_(conn_ids),
            ConnectorSyncRun.status == "failed",
        ).count()

    return {
        "total_connectors": sum(counts.values()),
        "connected": counts.get("connected", 0),
        "configured": counts.get("configured", 0),
        "degraded": counts.get("degraded", 0),
        "disconnected": counts.get("disconnected", 0),
        "disabled": counts.get("disabled", 0),
        "draft": counts.get("draft", 0),
        "health": health_counts,
        "running_syncs": int(running_syncs),
        "failed_syncs": int(failed_syncs),
        "events_total": sum(evt_counts.values()),
        "events_processed": evt_counts.get("processed", 0),
        "events_failed": evt_counts.get("failed", 0),
        "events_rejected": evt_counts.get("rejected", 0),
        "events_duplicate": evt_counts.get("duplicate", 0),
    }


@router.get("/connectors")
def list_connectors(
    response: Response,
    status_filter: Optional[str] = Query(None, alias="status"),
    category: Optional[str] = None,
    provider_type: Optional[str] = None,
    outlet_id: Optional[int] = None,
    pagination: Pagination = Depends(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(IntegrationConnector), IntegrationConnector, allowed)
    if outlet_id is not None:
        if allowed is not None and outlet_id not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
        q = q.filter(IntegrationConnector.outlet_id == outlet_id)
    if status_filter:
        q = q.filter(IntegrationConnector.status == status_filter)
    if category:
        q = q.filter(IntegrationConnector.category == category)
    if provider_type:
        q = q.filter(IntegrationConnector.provider_type == provider_type)
    rows = paginate_with_headers(q.order_by(IntegrationConnector.id.desc()), pagination, response)
    return [_connector_to_dict(c) for c in rows]


@router.post(
    "/connectors",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_role("admin"))],
)
def create_connector(
    payload: ConnectorCreatePayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if payload.outlet_id is not None:
        outlet = db.query(Outlet).filter(Outlet.id == payload.outlet_id).first()
        if not outlet:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Outlet not found")
    try:
        conn = register_connector(
            db,
            connector_key=payload.connector_key,
            name=payload.name,
            provider_type=payload.provider_type,
            auth_method=payload.auth_method,
            description=payload.description,
            outlet_id=payload.outlet_id,
            config_json=payload.config_json,
            metadata_json=payload.metadata_json,
            created_by=current_user.id,
        )
    except ConnectorConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except ConnectorError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return _connector_to_dict(conn, include_details=True)


@router.get("/connectors/{connector_id}")
def get_connector(
    connector_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conn = _get_scoped_connector(db, connector_id, current_user)
    return _connector_to_dict(conn, include_details=True)


@router.put(
    "/connectors/{connector_id}/config",
    dependencies=[Depends(require_role("admin"))],
)
def update_connector_config_endpoint(
    connector_id: int,
    payload: ConnectorConfigUpdatePayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conn = _get_scoped_connector(db, connector_id, current_user)
    try:
        conn = update_connector_config(
            db,
            conn,
            config_json=payload.config_json,
            name=payload.name,
            description=payload.description,
            auth_method=payload.auth_method,
            reason=payload.reason,
            actor_user_id=current_user.id,
        )
    except ConnectorConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except ConnectorError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return _connector_to_dict(conn, include_details=True)


@router.put(
    "/connectors/{connector_id}/status",
    dependencies=[Depends(require_role("admin"))],
)
def update_connector_status_endpoint(
    connector_id: int,
    payload: ConnectorStatusPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conn = _get_scoped_connector(db, connector_id, current_user)
    try:
        conn = set_connector_enabled(
            db,
            conn,
            is_enabled=payload.is_enabled,
            actor_user_id=current_user.id,
            reason=payload.reason,
        )
    except ConnectorConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return _connector_to_dict(conn, include_details=True)


@router.get("/connectors/{connector_id}/config-versions")
def get_config_versions(
    connector_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conn = _get_scoped_connector(db, connector_id, current_user)
    rows = db.query(ConnectorConfigurationVersion).filter(
        ConnectorConfigurationVersion.connector_id == conn.id,
    ).order_by(ConnectorConfigurationVersion.version.desc()).limit(50).all()
    return [
        {
            "id": v.id,
            "version": v.version,
            "config_json": v.config_json or {},
            "changed_by": v.changed_by,
            "reason": v.reason,
            "created_at": v.created_at.isoformat() if v.created_at else None,
        }
        for v in rows
    ]


@router.post(
    "/connectors/{connector_id}/credentials",
    dependencies=[Depends(require_role("admin"))],
)
def attach_credential_endpoint(
    connector_id: int,
    payload: CredentialRefPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conn = _get_scoped_connector(db, connector_id, current_user)
    try:
        cred = attach_credential_reference(
            db,
            conn,
            slot_name=payload.slot_name,
            reference_key=payload.reference_key,
            provider_kind=payload.provider_kind,
            actor_user_id=current_user.id,
        )
    except ConnectorError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return _cred_to_dict(cred)


@router.post(
    "/connectors/{connector_id}/test",
    dependencies=[Depends(require_role("admin", "regional_manager"))],
)
def test_connector_endpoint(
    connector_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conn = _get_scoped_connector(db, connector_id, current_user)
    try:
        hc = run_connection_test(db, conn, check_type="connection_test", actor_user_id=current_user.id)
    except ConnectorConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return _hc_to_dict(hc)


@router.post(
    "/connectors/{connector_id}/health-check",
    dependencies=[Depends(require_role("admin", "regional_manager"))],
)
def health_check_connector_endpoint(
    connector_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conn = _get_scoped_connector(db, connector_id, current_user)
    try:
        hc = run_connection_test(db, conn, check_type="health_check", actor_user_id=current_user.id)
    except ConnectorConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return _hc_to_dict(hc)


@router.get("/connectors/{connector_id}/health-checks")
def list_health_checks(
    connector_id: int,
    limit: int = Query(30, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conn = _get_scoped_connector(db, connector_id, current_user)
    rows = db.query(ConnectorHealthCheck).filter(
        ConnectorHealthCheck.connector_id == conn.id,
    ).order_by(ConnectorHealthCheck.id.desc()).limit(limit).all()
    return [_hc_to_dict(hc) for hc in rows]


@router.post(
    "/connectors/{connector_id}/sync",
    dependencies=[Depends(require_role("admin", "regional_manager"))],
)
def trigger_connector_sync(
    connector_id: int,
    payload: ConnectorSyncPayload = ConnectorSyncPayload(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conn = _get_scoped_connector(db, connector_id, current_user)
    try:
        run = run_connector_sync(
            db,
            conn,
            entity_type=payload.entity_type,
            sync_mode=payload.sync_mode,
            conflict_policy=payload.conflict_policy,
            actor_user_id=current_user.id,
        )
    except ConnectorConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except ConnectorError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    return _sync_to_dict(run)


@router.get("/connectors/{connector_id}/sync-runs")
def list_sync_runs(
    connector_id: int,
    limit: int = Query(30, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conn = _get_scoped_connector(db, connector_id, current_user)
    rows = db.query(ConnectorSyncRun).filter(
        ConnectorSyncRun.connector_id == conn.id,
    ).order_by(ConnectorSyncRun.id.desc()).limit(limit).all()
    return [_sync_to_dict(sr) for sr in rows]


@router.get("/connectors/{connector_id}/events")
def list_connector_events(
    connector_id: int,
    limit: int = Query(30, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conn = _get_scoped_connector(db, connector_id, current_user)
    allowed = scoped_outlet_ids(current_user, db)
    rows = apply_outlet_scope(db.query(ConnectorEvent), ConnectorEvent, allowed).filter(
        ConnectorEvent.connector_id == conn.id,
    ).order_by(ConnectorEvent.id.desc()).limit(limit).all()
    return [_event_to_dict(ev, include_deliveries=True) for ev in rows]


@router.get("/connectors/{connector_id}/audit")
def list_connector_audit(
    connector_id: int,
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    conn = _get_scoped_connector(db, connector_id, current_user)
    allowed = scoped_outlet_ids(current_user, db)
    rows = apply_outlet_scope(db.query(DecisionAuditLog), DecisionAuditLog, allowed).filter(
        DecisionAuditLog.entity_type == "integration_connector",
        DecisionAuditLog.entity_id == conn.id,
    ).order_by(DecisionAuditLog.id.desc()).limit(limit).all()
    return [
        {
            "id": a.id,
            "event_name": a.event_name,
            "actor_type": a.actor_type,
            "actor_label": a.actor_label,
            "from_state": a.from_state,
            "to_state": a.to_state,
            "reason": a.reason,
            "correlation_id": a.correlation_id,
            "metadata": a.metadata_json or {},
            "created_at": a.created_at.isoformat() if a.created_at else None,
        }
        for a in rows
    ]


@router.get("/events")
def list_all_events(
    response: Response,
    status_filter: Optional[str] = Query(None, alias="status"),
    connector_id: Optional[int] = None,
    event_type: Optional[str] = None,
    pagination: Pagination = Depends(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    q = apply_outlet_scope(db.query(ConnectorEvent), ConnectorEvent, allowed)
    if status_filter:
        q = q.filter(ConnectorEvent.status == status_filter)
    if connector_id is not None:
        q = q.filter(ConnectorEvent.connector_id == connector_id)
    if event_type:
        q = q.filter(ConnectorEvent.event_type == event_type)
    rows = paginate_with_headers(q.order_by(ConnectorEvent.id.desc()), pagination, response)
    return [_event_to_dict(ev, include_deliveries=True) for ev in rows]


@router.post(
    "/events/{event_id}/retry",
    dependencies=[Depends(require_role("admin", "regional_manager"))],
)
def retry_connector_event_endpoint(
    event_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    ev = apply_outlet_scope(db.query(ConnectorEvent), ConnectorEvent, allowed).filter(
        ConnectorEvent.id == event_id,
    ).first()
    if not ev:
        exists = db.query(ConnectorEvent.id).filter(ConnectorEvent.id == event_id).first()
        if exists:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this event")
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector event not found")
    try:
        ev = retry_failed_event(db, ev, actor_user_id=current_user.id)
    except ConnectorConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    return _event_to_dict(ev, include_deliveries=True)


@router.post("/webhooks/{connector_id}/events")
async def receive_webhook(
    connector_id: int,
    request: Request,
    db: Session = Depends(get_db),
    x_franchiseops_signature: Optional[str] = Header(None, alias="X-FranchiseOps-Signature"),
    x_franchiseops_timestamp: Optional[str] = Header(None, alias="X-FranchiseOps-Timestamp"),
    x_franchiseops_event_id: Optional[str] = Header(None, alias="X-FranchiseOps-Event-Id"),
    x_idempotency_key: Optional[str] = Header(None, alias="X-Idempotency-Key"),
):
    """
    HMAC-SHA256 authenticated inbound webhook receiver (not JWT-authenticated).
    Enforces bounded streaming byte size limit, timestamp freshness, constant-time
    HMAC validation, and replay/idempotency uniqueness before dispatching allowlisted events.
    """
    conn = db.query(IntegrationConnector).filter(
        IntegrationConnector.id == connector_id,
    ).first()
    if not conn:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Webhook connector not found")
    if conn.auth_method != "hmac_sha256_env":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Connector is not configured for HMAC-SHA256 inbound webhooks.",
        )

    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_WEBHOOK_PAYLOAD_BYTES:
                raise HTTPException(
                    status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    f"Payload exceeds maximum allowed size of {MAX_WEBHOOK_PAYLOAD_BYTES} bytes",
                )
        except ValueError:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid Content-Length header")

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_WEBHOOK_PAYLOAD_BYTES:
            raise HTTPException(
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                f"Payload exceeds maximum allowed size of {MAX_WEBHOOK_PAYLOAD_BYTES} bytes",
            )
        chunks.append(chunk)
    raw_body = b"".join(chunks)

    try:
        ev, outcome = ingest_webhook_event(
            db,
            conn,
            raw_body=raw_body,
            signature_header=x_franchiseops_signature,
            timestamp_header=x_franchiseops_timestamp,
            external_event_id=x_franchiseops_event_id,
            idempotency_header=x_idempotency_key,
        )
    except ConnectorConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    except ConnectorError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))

    if outcome == "rejected":
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            ev.error_reason or "Webhook verification failed",
        )

    return {
        "status": outcome,
        "connector_event_id": ev.id,
        "event_type": ev.event_type,
        "dispatched_event_id": ev.dispatched_event_id,
        "duplicate": outcome == "duplicate",
    }
