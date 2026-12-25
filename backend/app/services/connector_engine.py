"""
Phase 4.7 Connector Lifecycle, Sync, Webhook & Audit Engine
------------------------------------------------------------
Reusable orchestration layer over the persistent Phase 4.7 integration models:
- Strict connector lifecycle FSM (`draft -> configured -> connected | degraded | disconnected | disabled`).
- Versioned secret-free configuration management + indirect env credential references.
- Per-connector locking for connection tests and sync runs (never overlaps).
- Incremental sync with checkpoints and deterministic conflict policies:
  `internal_wins_newer` | `external_wins` | `skip_existing`.
- Interrupted sync recovery on startup (`recover_interrupted_syncs`).
- HMAC-SHA256 inbound webhook verification, timestamp freshness, replay/idempotency
  protection, delivery attempt tracking, and safe forwarding to `dispatch_event`
  (NEVER bypasses Phase 4.3 human approvals or Phase 4.4 action validation).
- Append-only `DecisionAuditLog` recording + commit-before-broadcast WS events.
"""
import hashlib
import json
import logging
import struct
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Iterator, Optional

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.runtime import ALLOWED_EVENT_TYPES, dispatch_event
from app.models.inventory import Inventory, Product
from app.models.integrations import (
    ConnectorConfigurationVersion,
    ConnectorCredentialReference,
    ConnectorDeliveryAttempt,
    ConnectorEvent,
    ConnectorHealthCheck,
    ConnectorSyncCheckpoint,
    ConnectorSyncRun,
    IntegrationConnector,
)
from app.services.audit_trail import record_audit_event
from app.services.connector_adapters import (
    NormalizedInventory,
    NormalizedProduct,
    get_adapter,
)
from app.services.connector_security import (
    DEFAULT_WEBHOOK_TOLERANCE_SECONDS,
    MAX_WEBHOOK_PAYLOAD_BYTES,
    ConnectorSecurityError,
    compute_payload_sha256,
    is_credential_ref_present,
    reject_plaintext_secrets_in_config,
    resolve_credential_ref,
    validate_credential_ref_key,
    validate_outbound_url,
    verify_webhook_signature,
    verify_webhook_timestamp,
)
from app.services.realtime import broker

logger = logging.getLogger("franchiseops.integrations")

CONNECTOR_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"configured", "disabled"}),
    "configured": frozenset({"connected", "degraded", "disconnected", "disabled"}),
    "connected": frozenset({"connected", "degraded", "disconnected", "configured", "disabled"}),
    "degraded": frozenset({"connected", "degraded", "disconnected", "configured", "disabled"}),
    "disconnected": frozenset({"configured", "connected", "degraded", "disabled"}),
    "disabled": frozenset({"configured", "draft"}),
}

CONFLICT_POLICIES = frozenset({"internal_wins_newer", "external_wins", "skip_existing"})
ALLOWED_CREDENTIAL_SLOTS = frozenset({"api_token", "api_key", "webhook_secret", "username", "password"})
MAX_EVENT_RETRY_ATTEMPTS = 5

_sync_locks_guard = threading.Lock()
_sync_locks: dict[int, threading.Lock] = {}


class ConnectorError(RuntimeError):
    """Domain error for connector lifecycle or configuration violations."""


class ConnectorConflictError(ConnectorError):
    """State transition or concurrency conflict."""


def connector_advisory_lock_key(connector_id: int) -> int:
    """
    Computes a deterministic signed 64-bit PostgreSQL advisory lock key for a
    connector using BLAKE2b with a domain-specific namespace prefix.
    Distinct from `scheduler.py` job lock IDs (460000101–460000103).
    """
    digest = hashlib.blake2b(
        f"franchiseops:connector_sync:{int(connector_id)}".encode("utf-8"),
        digest_size=8,
    ).digest()
    return struct.unpack(">q", digest)[0]


def _get_connector_lock(connector_id: int) -> threading.Lock:
    with _sync_locks_guard:
        lk = _sync_locks.get(connector_id)
        if lk is None:
            lk = threading.Lock()
            _sync_locks[connector_id] = lk
        return lk


@contextmanager
def acquire_connector_lock(db: Session, connector_id: int) -> Iterator[bool]:
    """
    Acquires a non-blocking per-connector mutual-exclusion lock.

    - **PostgreSQL**: acquires an intra-process fast-path `threading.Lock` AND a
      cluster-wide session advisory lock (`pg_try_advisory_lock`) on a **dedicated
      AUTOCOMMIT connection** checked out from the engine. No database transaction
      is held open across long-running external HTTP calls, and `pg_advisory_unlock`
      always executes on the exact same connection that acquired the lock. If the
      connection is lost unexpectedly, PostgreSQL releases the session lock
      automatically and no stuck in-memory lock flag remains.
    - **SQLite**: uses the process-local `threading.Lock` fallback only. This
      protects concurrent threads inside one worker process and does NOT provide
      multi-worker distributed locking in production.
    """
    local_lock = _get_connector_lock(connector_id)
    if not local_lock.acquire(blocking=False):
        yield False
        return

    lock_conn = None
    pg_locked = False
    is_pg = False
    lock_key = connector_advisory_lock_key(connector_id)

    try:
        bind = db.get_bind()
        is_pg = bind.dialect.name == "postgresql"
        if is_pg:
            lock_conn = bind.connect().execution_options(isolation_level="AUTOCOMMIT")
            pg_locked = bool(
                lock_conn.execute(
                    text("SELECT pg_try_advisory_lock(:key)"),
                    {"key": lock_key},
                ).scalar()
            )
            if not pg_locked:
                yield False
                return
        yield True
    finally:
        try:
            if is_pg and pg_locked and lock_conn is not None:
                lock_conn.execute(
                    text("SELECT pg_advisory_unlock(:key)"),
                    {"key": lock_key},
                )
        except Exception:
            logger.warning(
                "Could not explicitly release PG advisory lock %d for connector %d "
                "(PostgreSQL releases session locks automatically when the connection closes).",
                lock_key,
                connector_id,
            )
            if lock_conn is not None:
                try:
                    lock_conn.invalidate()
                except Exception:
                    logger.debug("Ignoring invalidate error on already-closed PG lock connection.")
        finally:
            if lock_conn is not None:
                try:
                    lock_conn.close()
                except Exception:
                    logger.debug("Ignoring close error on already-closed PG lock connection.")
            local_lock.release()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _cred_ref_map(connector: IntegrationConnector) -> dict[str, str]:
    return {c.slot_name: c.reference_key for c in connector.credentials}


def _transition_status(connector: IntegrationConnector, target: str) -> str:
    current = connector.status
    if target == current:
        return current
    allowed = CONNECTOR_TRANSITIONS.get(current, frozenset())
    if target not in allowed:
        raise ConnectorConflictError(
            f"Invalid connector status transition '{current}' -> '{target}'."
        )
    connector.status = target
    return current


def _validate_config_urls(
    provider_type: str,
    config: dict[str, Any],
    *,
    allow_insecure_http: bool = False,
    allow_private_network: bool = False,
) -> None:
    if provider_type in ("generic_rest", "pos_inventory_base", "hr_workforce_base"):
        base_url = config.get("base_url")
        if base_url:
            allowed_hosts = config.get("allowed_hosts") if isinstance(config.get("allowed_hosts"), list) else None
            validate_outbound_url(
                str(base_url),
                allowed_hosts=allowed_hosts,
                allow_insecure_http=allow_insecure_http,
                allow_private_network=allow_private_network,
            )


def _publish_after_commit(
    event_type: str,
    payload: dict[str, Any],
    *,
    outlet_id: Optional[int],
    correlation_id: str,
) -> None:
    broker.publish(
        event_type,
        payload,
        outlet_id=outlet_id,
        source="integrations",
        correlation_id=correlation_id,
    )


def register_connector(
    db: Session,
    *,
    connector_key: str,
    name: str,
    provider_type: str,
    auth_method: Optional[str] = None,
    description: Optional[str] = None,
    outlet_id: Optional[int] = None,
    config_json: Optional[dict[str, Any]] = None,
    metadata_json: Optional[dict[str, Any]] = None,
    created_by: Optional[int] = None,
    allow_insecure_http: bool = False,
    allow_private_network: bool = False,
) -> IntegrationConnector:
    try:
        adapter = get_adapter(provider_type)
    except ValueError as exc:
        raise ConnectorError(str(exc)) from exc

    existing = db.query(IntegrationConnector).filter(
        IntegrationConnector.connector_key == connector_key,
    ).first()
    if existing:
        raise ConnectorConflictError(f"Connector key '{connector_key}' already exists.")

    chosen_auth = (auth_method or adapter.auth_methods[0]).strip()
    if chosen_auth not in adapter.auth_methods:
        raise ConnectorError(
            f"Unsupported auth_method '{chosen_auth}' for '{provider_type}'. Allowed: {list(adapter.auth_methods)}"
        )

    safe_cfg = dict(config_json or {})
    try:
        reject_plaintext_secrets_in_config(safe_cfg)
        _validate_config_urls(
            provider_type, safe_cfg,
            allow_insecure_http=allow_insecure_http,
            allow_private_network=allow_private_network,
        )
    except ConnectorSecurityError as exc:
        raise ConnectorError(str(exc)) from exc

    initial_status = "configured" if safe_cfg else "draft"
    initial_health = "not_configured" if adapter.external_vendor_status == "contract_only" else "unknown"
    corr_id = uuid.uuid4().hex

    conn = IntegrationConnector(
        connector_key=connector_key,
        name=name.strip(),
        category=adapter.category,
        provider_type=provider_type,
        description=description,
        outlet_id=outlet_id,
        status=initial_status,
        health_status=initial_health,
        is_enabled=True,
        auth_method=chosen_auth,
        config_json=safe_cfg,
        config_version=1,
        capabilities_json=list(adapter.capabilities),
        metadata_json=dict(metadata_json or {}),
        created_by=created_by,
    )
    db.add(conn)
    db.flush()

    db.add(ConnectorConfigurationVersion(
        connector_id=conn.id,
        version=1,
        config_json=safe_cfg,
        changed_by=created_by,
        reason="Initial connector registration",
    ))
    record_audit_event(
        db,
        entity_type="integration_connector",
        entity_id=conn.id,
        event_name="connector.registered",
        actor_type="user" if created_by else "system",
        actor_label=f"user:{created_by}" if created_by else "system",
        actor_user_id=created_by,
        outlet_id=outlet_id,
        correlation_id=corr_id,
        from_state=None,
        to_state=initial_status,
        metadata={"connector_key": connector_key, "provider_type": provider_type, "auth_method": chosen_auth},
    )
    db.commit()
    db.refresh(conn)

    _publish_after_commit(
        "connector.registered",
        {"connector_id": conn.id, "connector_key": conn.connector_key, "provider_type": conn.provider_type, "status": conn.status},
        outlet_id=conn.outlet_id,
        correlation_id=corr_id,
    )
    return conn


def update_connector_config(
    db: Session,
    connector: IntegrationConnector,
    *,
    config_json: dict[str, Any],
    name: Optional[str] = None,
    description: Optional[str] = None,
    auth_method: Optional[str] = None,
    reason: Optional[str] = None,
    actor_user_id: Optional[int] = None,
    allow_insecure_http: bool = False,
    allow_private_network: bool = False,
) -> IntegrationConnector:
    adapter = get_adapter(connector.provider_type)
    if auth_method is not None and auth_method not in adapter.auth_methods:
        raise ConnectorError(
            f"Unsupported auth_method '{auth_method}' for '{connector.provider_type}'."
        )
    if not isinstance(config_json, dict):
        raise ConnectorError("config_json must be a JSON object.")

    try:
        reject_plaintext_secrets_in_config(config_json)
        _validate_config_urls(
            connector.provider_type, config_json,
            allow_insecure_http=allow_insecure_http,
            allow_private_network=allow_private_network,
        )
    except ConnectorSecurityError as exc:
        raise ConnectorError(str(exc)) from exc

    prev_status = connector.status
    connector.config_json = dict(config_json)
    connector.config_version = (connector.config_version or 1) + 1
    if name is not None:
        connector.name = name.strip()
    if description is not None:
        connector.description = description
    if auth_method is not None:
        connector.auth_method = auth_method
    if connector.status == "draft" and config_json:
        _transition_status(connector, "configured")

    corr_id = uuid.uuid4().hex
    db.add(ConnectorConfigurationVersion(
        connector_id=connector.id,
        version=connector.config_version,
        config_json=dict(config_json),
        changed_by=actor_user_id,
        reason=reason or "Configuration updated",
    ))
    record_audit_event(
        db,
        entity_type="integration_connector",
        entity_id=connector.id,
        event_name="connector.config_updated",
        actor_type="user" if actor_user_id else "system",
        actor_label=f"user:{actor_user_id}" if actor_user_id else "system",
        actor_user_id=actor_user_id,
        outlet_id=connector.outlet_id,
        correlation_id=corr_id,
        from_state=prev_status,
        to_state=connector.status,
        reason=reason,
        metadata={"config_version": connector.config_version, "connector_key": connector.connector_key},
    )
    db.commit()
    db.refresh(connector)

    _publish_after_commit(
        "connector.updated",
        {"connector_id": connector.id, "connector_key": connector.connector_key, "status": connector.status, "config_version": connector.config_version},
        outlet_id=connector.outlet_id,
        correlation_id=corr_id,
    )
    return connector


def attach_credential_reference(
    db: Session,
    connector: IntegrationConnector,
    *,
    slot_name: str,
    reference_key: str,
    provider_kind: str = "env",
    actor_user_id: Optional[int] = None,
) -> ConnectorCredentialReference:
    if slot_name not in ALLOWED_CREDENTIAL_SLOTS:
        raise ConnectorError(f"Unsupported credential slot '{slot_name}'. Allowed: {sorted(ALLOWED_CREDENTIAL_SLOTS)}")
    if provider_kind != "env":
        raise ConnectorError("Only 'env' credential reference provider is currently supported.")
    try:
        validated_key = validate_credential_ref_key(reference_key)
    except ConnectorSecurityError as exc:
        raise ConnectorError(str(exc)) from exc

    cred = db.query(ConnectorCredentialReference).filter(
        ConnectorCredentialReference.connector_id == connector.id,
        ConnectorCredentialReference.slot_name == slot_name,
    ).first()
    corr_id = uuid.uuid4().hex
    now = _utc_now()
    if cred:
        cred.reference_key = validated_key
        cred.rotation_version = (cred.rotation_version or 1) + 1
        cred.rotated_at = now
        event_name = "connector.credential_rotated"
    else:
        cred = ConnectorCredentialReference(
            connector_id=connector.id,
            slot_name=slot_name,
            provider_kind=provider_kind,
            reference_key=validated_key,
            rotation_version=1,
            rotated_at=now,
            created_by=actor_user_id,
        )
        db.add(cred)
        event_name = "connector.credential_attached"
    db.flush()

    record_audit_event(
        db,
        entity_type="integration_connector",
        entity_id=connector.id,
        event_name=event_name,
        actor_type="user" if actor_user_id else "system",
        actor_label=f"user:{actor_user_id}" if actor_user_id else "system",
        actor_user_id=actor_user_id,
        outlet_id=connector.outlet_id,
        correlation_id=corr_id,
        metadata={
            "slot_name": slot_name,
            "reference_key": validated_key,
            "rotation_version": cred.rotation_version,
            "present_in_env": is_credential_ref_present(validated_key),
        },
    )
    db.commit()
    db.refresh(cred)

    _publish_after_commit(
        "connector.updated",
        {"connector_id": connector.id, "connector_key": connector.connector_key, "credential_slot": slot_name},
        outlet_id=connector.outlet_id,
        correlation_id=corr_id,
    )
    return cred


def set_connector_enabled(
    db: Session,
    connector: IntegrationConnector,
    *,
    is_enabled: bool,
    actor_user_id: Optional[int] = None,
    reason: Optional[str] = None,
) -> IntegrationConnector:
    prev_status = connector.status
    connector.is_enabled = bool(is_enabled)
    if not is_enabled:
        _transition_status(connector, "disabled")
        event_name = "connector.disabled"
    else:
        if connector.status == "disabled":
            target = "configured" if connector.config_json else "draft"
            _transition_status(connector, target)
        event_name = "connector.enabled"

    corr_id = uuid.uuid4().hex
    record_audit_event(
        db,
        entity_type="integration_connector",
        entity_id=connector.id,
        event_name=event_name,
        actor_type="user" if actor_user_id else "system",
        actor_label=f"user:{actor_user_id}" if actor_user_id else "system",
        actor_user_id=actor_user_id,
        outlet_id=connector.outlet_id,
        correlation_id=corr_id,
        from_state=prev_status,
        to_state=connector.status,
        reason=reason,
    )
    db.commit()
    db.refresh(connector)

    _publish_after_commit(
        event_name,
        {"connector_id": connector.id, "connector_key": connector.connector_key, "status": connector.status, "is_enabled": connector.is_enabled},
        outlet_id=connector.outlet_id,
        correlation_id=corr_id,
    )
    return connector


def run_connection_test(
    db: Session,
    connector: IntegrationConnector,
    *,
    check_type: str = "connection_test",
    actor_user_id: Optional[int] = None,
    allow_insecure_http: bool = False,
    allow_private_network: bool = False,
) -> ConnectorHealthCheck:
    with acquire_connector_lock(db, connector.id) as acquired:
        if not acquired:
            raise ConnectorConflictError("Another health check or sync is already running for this connector.")

        adapter = get_adapter(connector.provider_type)
        cred_refs = _cred_ref_map(connector)
        corr_id = uuid.uuid4().hex
        prev_status = connector.status
        now = _utc_now()

        res = adapter.test_connection(
            config=connector.config_json or {},
            auth_method=connector.auth_method,
            cred_refs=cred_refs,
            allow_insecure_http=allow_insecure_http,
            allow_private_network=allow_private_network,
        )

        hc = ConnectorHealthCheck(
            connector_id=connector.id,
            check_type=check_type,
            success=res.success,
            status_code=res.status_code,
            duration_ms=Decimal(str(round(res.duration_ms, 2))),
            error_category=res.error_category,
            diagnostic_summary=res.diagnostic_summary,
            correlation_id=corr_id,
            checked_by=actor_user_id,
            checked_at=now,
        )
        db.add(hc)

        connector.health_status = res.health_status
        connector.last_health_check_at = now
        if connector.is_enabled:
            if res.success:
                connector.failure_count = 0
                connector.last_connected_at = now
                if connector.status in ("configured", "connected", "degraded", "disconnected"):
                    connector.status = "connected"
            else:
                connector.failure_count = (connector.failure_count or 0) + 1
                connector.last_failed_at = now
                if res.health_status == "not_configured":
                    if connector.status in ("draft", "configured"):
                        connector.status = "configured"
                    else:
                        connector.status = "disconnected"
                elif res.health_status == "degraded":
                    connector.status = "degraded"
                elif connector.status != "draft":
                    connector.status = "degraded" if connector.failure_count < 3 else "disconnected"

        record_audit_event(
            db,
            entity_type="integration_connector",
            entity_id=connector.id,
            event_name="connector.health_checked" if check_type == "health_check" else "connector.tested",
            actor_type="user" if actor_user_id else "system",
            actor_label=f"user:{actor_user_id}" if actor_user_id else "system",
            actor_user_id=actor_user_id,
            outlet_id=connector.outlet_id,
            correlation_id=corr_id,
            from_state=prev_status,
            to_state=connector.status,
            metadata={
                "success": res.success,
                "health_status": res.health_status,
                "status_code": res.status_code,
                "error_category": res.error_category,
            },
        )
        db.commit()
        db.refresh(hc)

        _publish_after_commit(
            "connector.health_updated",
            {
                "connector_id": connector.id,
                "connector_key": connector.connector_key,
                "status": connector.status,
                "health_status": connector.health_status,
                "success": res.success,
            },
            outlet_id=connector.outlet_id,
            correlation_id=corr_id,
        )
        return hc


def _upsert_product_record(
    db: Session,
    item: NormalizedProduct,
    conflict_policy: str,
) -> str:
    existing = db.query(Product).filter(Product.sku == item.sku).first()
    if not existing:
        prod = Product(
            sku=item.sku,
            name=item.name,
            category=item.category,
            unit_price=item.unit_price,
            cost_price=item.cost_price,
            reorder_level=item.reorder_level,
        )
        db.add(prod)
        db.flush()
        return "created"

    if conflict_policy == "skip_existing":
        return "skipped"
    if conflict_policy == "internal_wins_newer" and item.updated_at is not None and existing.created_at is not None:
        if _as_utc(item.updated_at) <= _as_utc(existing.created_at):
            return "skipped"

    existing.name = item.name
    existing.category = item.category
    existing.unit_price = item.unit_price
    existing.cost_price = item.cost_price
    existing.reorder_level = item.reorder_level
    db.flush()
    return "updated"


def _upsert_inventory_record(
    db: Session,
    connector: IntegrationConnector,
    item: NormalizedInventory,
    conflict_policy: str,
) -> str:
    if connector.outlet_id is None:
        raise ValueError("Inventory sync requires a connector scoped to an outlet_id.")
    product = db.query(Product).filter(Product.sku == item.sku).first()
    if not product:
        raise ValueError(f"Unknown product SKU '{item.sku}'. Sync products first.")

    existing = db.query(Inventory).filter(
        Inventory.outlet_id == connector.outlet_id,
        Inventory.product_id == product.id,
    ).first()
    derived_status = item.warehouse_status or (
        "out_of_stock" if item.quantity == 0
        else ("low_stock" if item.quantity <= (product.reorder_level or 20) else "in_stock")
    )
    if not existing:
        inv = Inventory(
            outlet_id=connector.outlet_id,
            product_id=product.id,
            quantity=item.quantity,
            warehouse_status=derived_status,
            last_restocked=_utc_now(),
        )
        db.add(inv)
        db.flush()
        return "created"

    if conflict_policy == "skip_existing":
        return "skipped"
    if conflict_policy == "internal_wins_newer" and existing.updated_at is not None:
        ext_ts = _as_utc(item.updated_at)
        int_ts = _as_utc(existing.updated_at)
        if ext_ts is None or ext_ts <= int_ts:
            return "skipped"

    existing.quantity = item.quantity
    existing.warehouse_status = derived_status
    db.flush()
    return "updated"


def run_connector_sync(
    db: Session,
    connector: IntegrationConnector,
    *,
    entity_type: str = "inventory",
    sync_mode: str = "incremental",
    conflict_policy: str = "internal_wins_newer",
    actor_user_id: Optional[int] = None,
    allow_insecure_http: bool = False,
    allow_private_network: bool = False,
) -> ConnectorSyncRun:
    if not connector.is_enabled:
        raise ConnectorConflictError("Cannot sync a disabled connector.")
    if sync_mode not in ("incremental", "full"):
        raise ConnectorError("sync_mode must be 'incremental' or 'full'.")
    if conflict_policy not in CONFLICT_POLICIES:
        raise ConnectorError(f"Unsupported conflict_policy '{conflict_policy}'. Allowed: {sorted(CONFLICT_POLICIES)}")

    corr_id = uuid.uuid4().hex
    with acquire_connector_lock(db, connector.id) as acquired:
        if not acquired:
            skipped = ConnectorSyncRun(
                connector_id=connector.id,
                entity_type=entity_type,
                sync_mode=sync_mode,
                status="skipped_locked",
                conflict_policy=conflict_policy,
                correlation_id=corr_id,
                triggered_by=actor_user_id,
                completed_at=_utc_now(),
                duration_ms=Decimal("0"),
                error_summary="Skipped because another sync/check holds the connector lock.",
            )
            db.add(skipped)
            db.commit()
            db.refresh(skipped)
            return skipped

        t0 = time.perf_counter()
        run: Optional[ConnectorSyncRun] = None
        try:
            adapter = get_adapter(connector.provider_type)
            cp = db.query(ConnectorSyncCheckpoint).filter(
                ConnectorSyncCheckpoint.connector_id == connector.id,
                ConnectorSyncCheckpoint.entity_type == entity_type,
            ).first()
            cursor = cp.cursor_value if (cp and sync_mode == "incremental") else None

            run = ConnectorSyncRun(
                connector_id=connector.id,
                entity_type=entity_type,
                sync_mode=sync_mode,
                status="running",
                conflict_policy=conflict_policy,
                correlation_id=corr_id,
                triggered_by=actor_user_id,
            )
            db.add(run)
            db.commit()
            db.refresh(run)

            _publish_after_commit(
                "connector.sync_started",
                {"connector_id": connector.id, "sync_run_id": run.id, "entity_type": entity_type, "sync_mode": sync_mode},
                outlet_id=connector.outlet_id,
                correlation_id=corr_id,
            )

            fetched = adapter.fetch_records(
                entity_type=entity_type,
                config=connector.config_json or {},
                auth_method=connector.auth_method,
                cred_refs=_cred_ref_map(connector),
                cursor=cursor,
                allow_insecure_http=allow_insecure_http,
                allow_private_network=allow_private_network,
            )

            if not fetched.success:
                run.status = "failed"
                run.error_count = 1
                run.error_summary = fetched.error_summary or fetched.error_category or "Sync fetch failed."
                connector.failure_count = (connector.failure_count or 0) + 1
                connector.last_failed_at = _utc_now()
                if connector.status != "draft":
                    connector.status = "degraded"
                connector.health_status = "unhealthy"
            else:
                run.records_discovered = len(fetched.records)
                errors: list[str] = []
                for raw in fetched.records:
                    try:
                        if entity_type == "products":
                            parsed = NormalizedProduct.model_validate(raw)
                            outcome = _upsert_product_record(db, parsed, conflict_policy)
                        elif entity_type == "inventory":
                            parsed_inv = NormalizedInventory.model_validate(raw)
                            outcome = _upsert_inventory_record(db, connector, parsed_inv, conflict_policy)
                        else:
                            # Validated passthrough count for contract entities without mutating unknown tables
                            outcome = "skipped"
                        if outcome == "created":
                            run.records_created += 1
                        elif outcome == "updated":
                            run.records_updated += 1
                        else:
                            run.records_skipped += 1
                    except (ValidationError, ValueError) as exc:
                        run.records_rejected += 1
                        run.error_count += 1
                        if len(errors) < 5:
                            errors.append(str(exc)[:200])

                now = _utc_now()
                if run.error_count > 0 and (run.records_created + run.records_updated + run.records_skipped) > 0:
                    run.status = "partially_completed"
                    run.error_summary = "; ".join(errors)
                elif run.error_count > 0:
                    run.status = "failed"
                    run.error_summary = "; ".join(errors)
                else:
                    run.status = "completed"
                    connector.failure_count = 0
                    connector.health_status = "healthy"
                    if connector.status in ("configured", "connected", "degraded", "disconnected"):
                        connector.status = "connected"
                    connector.last_connected_at = now

                connector.last_sync_at = now
                # Advance incremental cursor ONLY when all records in the page succeeded
                # (`completed`), preventing silent data loss of rejected/failed items.
                if cp is None:
                    cp = ConnectorSyncCheckpoint(
                        connector_id=connector.id,
                        entity_type=entity_type,
                        cursor_value=fetched.next_cursor if run.status == "completed" else None,
                        last_synced_at=now if run.status == "completed" else None,
                        last_sync_run_id=run.id,
                    )
                    db.add(cp)
                else:
                    if run.status == "completed" and fetched.next_cursor is not None:
                        cp.cursor_value = fetched.next_cursor
                    if run.status == "completed":
                        cp.last_synced_at = now
                    cp.last_sync_run_id = run.id

            run.completed_at = _utc_now()
            run.duration_ms = Decimal(str(round((time.perf_counter() - t0) * 1000, 2)))

            record_audit_event(
                db,
                entity_type="integration_connector",
                entity_id=connector.id,
                event_name=f"connector.sync_{run.status}",
                actor_type="user" if actor_user_id else "system",
                actor_label=f"user:{actor_user_id}" if actor_user_id else "system",
                actor_user_id=actor_user_id,
                outlet_id=connector.outlet_id,
                correlation_id=corr_id,
                metadata={
                    "sync_run_id": run.id,
                    "entity_type": entity_type,
                    "discovered": run.records_discovered,
                    "created": run.records_created,
                    "updated": run.records_updated,
                    "skipped": run.records_skipped,
                    "rejected": run.records_rejected,
                },
            )
            db.commit()
            db.refresh(run)

            _publish_after_commit(
                f"connector.sync_{run.status}",
                {
                    "connector_id": connector.id,
                    "sync_run_id": run.id,
                    "entity_type": entity_type,
                    "status": run.status,
                    "records_created": run.records_created,
                    "records_updated": run.records_updated,
                    "records_rejected": run.records_rejected,
                },
                outlet_id=connector.outlet_id,
                correlation_id=corr_id,
            )
            return run
        except BaseException as exc:
            # Ensure partial DB writes are rolled back and the run never stays stuck
            # in 'running' state after an exception or cancellation.
            db.rollback()
            if run is not None and run.id is not None:
                try:
                    failed_run = db.query(ConnectorSyncRun).filter(ConnectorSyncRun.id == run.id).first()
                    if failed_run is not None and failed_run.status == "running":
                        failed_run.status = "failed"
                        failed_run.error_count = (failed_run.error_count or 0) + 1
                        failed_run.error_summary = f"Sync aborted due to unexpected error: {type(exc).__name__}"
                        failed_run.completed_at = _utc_now()
                        failed_run.duration_ms = Decimal(str(round((time.perf_counter() - t0) * 1000, 2)))
                        db.commit()
                except Exception:
                    db.rollback()
                    logger.exception("Failed to mark aborted sync run %s as failed", run.id)
            raise


def recover_interrupted_syncs(db: Session) -> int:
    """
    Marks any sync runs left in 'running' state after a crash/restart as failed.
    Each recovery update is re-checked and committed *while holding that
    connector's lock* so:
    - The PostgreSQL advisory lock is never released before commit completes.
    - Another worker cannot acquire the connector lock before recovery commits.
    - A commit failure on one connector rolls back only that connector and never
      corrupts or rolls back earlier committed recoveries.
    - Connectors whose lock is actively held by a live worker are skipped.
    """
    candidates = (
        db.query(ConnectorSyncRun.id, ConnectorSyncRun.connector_id)
        .filter(ConnectorSyncRun.status == "running")
        .order_by(ConnectorSyncRun.id.asc())
        .all()
    )
    if not candidates:
        return 0
    now = _utc_now()
    recovered = 0
    for run_id, connector_id in candidates:
        with acquire_connector_lock(db, connector_id) as acquired:
            if not acquired:
                # Active worker still holds this connector's advisory/local lock.
                continue
            try:
                run = (
                    db.query(ConnectorSyncRun)
                    .filter(
                        ConnectorSyncRun.id == run_id,
                        ConnectorSyncRun.status == "running",
                    )
                    .first()
                )
                if run is None:
                    continue
                run.status = "failed"
                run.error_count = (run.error_count or 0) + 1
                run.error_summary = "Recovered after server restart while sync was in progress."
                run.completed_at = now
                record_audit_event(
                    db,
                    entity_type="integration_connector",
                    entity_id=run.connector_id,
                    event_name="connector.sync_recovered_failed",
                    actor_type="system",
                    actor_label="scheduler_recovery",
                    correlation_id=run.correlation_id,
                    metadata={"sync_run_id": run.id},
                )
                db.commit()
                recovered += 1
            except Exception:
                db.rollback()
                logger.exception(
                    "Failed to recover interrupted sync run %s for connector %s",
                    run_id,
                    connector_id,
                )
    return recovered


def _dispatch_connector_event(db: Session, ev: ConnectorEvent, connector: IntegrationConnector) -> tuple[bool, Optional[str], Optional[str]]:
    """
    Safely forwards an authenticated, allowlisted external event to the existing
    Phase 2 agent `dispatch_event` pipeline. NEVER executes approvals or actions.
    """
    allowed_cfg = (connector.config_json or {}).get("allowed_event_types")
    if isinstance(allowed_cfg, list) and allowed_cfg and ev.event_type not in allowed_cfg:
        return False, None, f"Event type '{ev.event_type}' is not allowlisted on this connector."
    if ev.event_type not in ALLOWED_EVENT_TYPES:
        return False, None, f"Event type '{ev.event_type}' is not supported by agent event dispatcher."

    res = dispatch_event(
        db,
        event_type=ev.event_type,
        source=f"connector:{connector.connector_key}",
        outlet_id=ev.outlet_id,
        payload=ev.payload_json or {},
        severity=str((ev.payload_json or {}).get("severity") or "medium"),
        dedup_key=f"conn:{connector.id}:{ev.idempotency_key}",
        correlation_id=ev.correlation_id,
        run_orchestrator=False,
    )
    return True, res.get("event_id"), None


def ingest_webhook_event(
    db: Session,
    connector: IntegrationConnector,
    *,
    raw_body: bytes,
    signature_header: Optional[str],
    timestamp_header: Optional[str],
    external_event_id: Optional[str] = None,
    idempotency_header: Optional[str] = None,
) -> tuple[ConnectorEvent, str]:
    """
    Verifies and persists an inbound webhook event, returning `(event, outcome)`
    where `outcome` is one of: `processed | duplicate | rejected | failed`.
    """
    t0 = time.perf_counter()
    corr_id = uuid.uuid4().hex

    if not connector.is_enabled:
        raise ConnectorConflictError("Connector is disabled and not accepting webhooks.")
    if len(raw_body) > MAX_WEBHOOK_PAYLOAD_BYTES:
        raise ConnectorError(f"Webhook payload exceeds maximum size ({MAX_WEBHOOK_PAYLOAD_BYTES} bytes).")

    payload_hash = compute_payload_sha256(raw_body)
    tolerance = int((connector.config_json or {}).get("timestamp_tolerance_seconds") or DEFAULT_WEBHOOK_TOLERANCE_SECONDS)
    cred_refs = _cred_ref_map(connector)
    secret = resolve_credential_ref(cred_refs.get("webhook_secret"))

    ts_ok, ts_err = verify_webhook_timestamp(timestamp_header, tolerance_seconds=tolerance)
    sig_ok, sig_err = verify_webhook_signature(secret, timestamp_header, signature_header, raw_body)

    try:
        parsed_body = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        parsed_body = {}
        parse_err = "Invalid JSON webhook body."
    else:
        parse_err = None if isinstance(parsed_body, dict) else "Webhook JSON body must be an object."

    event_type = str(parsed_body.get("event_type") or "unknown") if isinstance(parsed_body, dict) else "unknown"
    body_event_id = (
        str(parsed_body.get("event_id")).strip()[:120]
        if isinstance(parsed_body, dict) and parsed_body.get("event_id")
        else None
    )
    ext_id = body_event_id or (external_event_id[:120] if external_event_id else None)
    # Bind deduplication strictly to the HMAC-signed body (body event_id or
    # SHA-256 of exact raw bytes). Never allow an unsigned X-Idempotency-Key
    # header to bypass replay protection for an already-accepted signed payload.
    idem_key = (body_event_id or f"sha256:{payload_hash}")[:160]
    event_payload = parsed_body.get("payload") if (isinstance(parsed_body, dict) and isinstance(parsed_body.get("payload"), dict)) else (parsed_body if isinstance(parsed_body, dict) else {})

    # Deduplication check before rejecting/processing valid replays
    if sig_ok and ts_ok and not parse_err:
        existing = db.query(ConnectorEvent).filter(
            ConnectorEvent.connector_id == connector.id,
            ConnectorEvent.idempotency_key == idem_key,
        ).first()
        if existing:
            db.add(ConnectorDeliveryAttempt(
                connector_event_id=existing.id,
                attempt_number=(existing.attempt_count or 1) + 1,
                outcome="duplicate",
                duration_ms=Decimal(str(round((time.perf_counter() - t0) * 1000, 2))),
            ))
            existing.attempt_count = (existing.attempt_count or 1) + 1
            db.commit()
            db.refresh(existing)
            return existing, "duplicate"

    # Reject invalid signature, expired timestamp, or malformed payload
    rejection_reason = ts_err or sig_err or parse_err
    if rejection_reason:
        # Use unique key per rejected attempt so repeated bad probes remain auditable
        rej_key = f"rejected:{uuid.uuid4().hex}"
        ev = ConnectorEvent(
            connector_id=connector.id,
            outlet_id=connector.outlet_id,
            external_event_id=ext_id,
            idempotency_key=rej_key,
            event_type=event_type[:80],
            signature_valid=sig_ok,
            timestamp_valid=ts_ok,
            status="rejected",
            payload_hash=payload_hash,
            payload_json={} if not sig_ok else event_payload,
            error_reason=rejection_reason,
            correlation_id=corr_id,
            attempt_count=1,
            processed_at=_utc_now(),
        )
        db.add(ev)
        db.flush()
        db.add(ConnectorDeliveryAttempt(
            connector_event_id=ev.id,
            attempt_number=1,
            outcome="rejected",
            error_details=rejection_reason,
            duration_ms=Decimal(str(round((time.perf_counter() - t0) * 1000, 2))),
        ))
        record_audit_event(
            db,
            entity_type="connector_event",
            entity_id=ev.id,
            event_name="connector.webhook_rejected",
            actor_type="external",
            actor_label=f"connector:{connector.connector_key}",
            outlet_id=connector.outlet_id,
            correlation_id=corr_id,
            reason=rejection_reason,
            metadata={"connector_id": connector.id, "signature_valid": sig_ok, "timestamp_valid": ts_ok},
        )
        db.commit()
        db.refresh(ev)
        return ev, "rejected"

    ev = ConnectorEvent(
        connector_id=connector.id,
        outlet_id=connector.outlet_id,
        external_event_id=ext_id,
        idempotency_key=idem_key,
        event_type=event_type[:80],
        signature_valid=True,
        timestamp_valid=True,
        status="received",
        payload_hash=payload_hash,
        payload_json=event_payload,
        correlation_id=corr_id,
        attempt_count=1,
    )
    db.add(ev)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.query(ConnectorEvent).filter(
            ConnectorEvent.connector_id == connector.id,
            ConnectorEvent.idempotency_key == idem_key,
        ).first()
        if existing:
            db.add(ConnectorDeliveryAttempt(
                connector_event_id=existing.id,
                attempt_number=(existing.attempt_count or 1) + 1,
                outcome="duplicate",
                duration_ms=Decimal(str(round((time.perf_counter() - t0) * 1000, 2))),
            ))
            existing.attempt_count = (existing.attempt_count or 1) + 1
            db.commit()
            db.refresh(existing)
            return existing, "duplicate"
        raise
    db.refresh(ev)

    ok, dispatched_id, disp_err = _dispatch_connector_event(db, ev, connector)
    ev.dispatched_event_id = dispatched_id
    ev.status = "processed" if ok else "failed"
    ev.error_reason = disp_err
    ev.processed_at = _utc_now()
    db.add(ConnectorDeliveryAttempt(
        connector_event_id=ev.id,
        attempt_number=1,
        outcome="succeeded" if ok else "failed",
        error_details=disp_err,
        duration_ms=Decimal(str(round((time.perf_counter() - t0) * 1000, 2))),
    ))
    record_audit_event(
        db,
        entity_type="connector_event",
        entity_id=ev.id,
        event_name="connector.webhook_processed" if ok else "connector.webhook_failed",
        actor_type="external",
        actor_label=f"connector:{connector.connector_key}",
        outlet_id=connector.outlet_id,
        correlation_id=corr_id,
        reason=disp_err,
        metadata={"event_type": ev.event_type, "dispatched_event_id": dispatched_id},
    )
    db.commit()
    db.refresh(ev)

    _publish_after_commit(
        "connector.event_received",
        {"connector_id": connector.id, "connector_event_id": ev.id, "event_type": ev.event_type, "status": ev.status},
        outlet_id=ev.outlet_id,
        correlation_id=corr_id,
    )
    return ev, ev.status


def retry_failed_event(
    db: Session,
    ev: ConnectorEvent,
    *,
    actor_user_id: Optional[int] = None,
) -> ConnectorEvent:
    if ev.status != "failed":
        raise ConnectorConflictError(f"Only 'failed' connector events can be retried (current: '{ev.status}').")
    if not ev.signature_valid or not ev.timestamp_valid:
        raise ConnectorConflictError("Rejected/unverified webhook events cannot be replayed.")
    if (ev.attempt_count or 1) >= MAX_EVENT_RETRY_ATTEMPTS:
        raise ConnectorConflictError(
            f"Event reached maximum retry attempts ({MAX_EVENT_RETRY_ATTEMPTS})."
        )

    connector = db.query(IntegrationConnector).filter(IntegrationConnector.id == ev.connector_id).first()
    if not connector or not connector.is_enabled:
        raise ConnectorConflictError("Parent connector is missing or disabled.")

    t0 = time.perf_counter()
    ev.attempt_count = (ev.attempt_count or 1) + 1
    ok, dispatched_id, disp_err = _dispatch_connector_event(db, ev, connector)
    ev.dispatched_event_id = dispatched_id
    ev.status = "processed" if ok else "failed"
    ev.error_reason = disp_err
    ev.processed_at = _utc_now()
    db.add(ConnectorDeliveryAttempt(
        connector_event_id=ev.id,
        attempt_number=ev.attempt_count,
        outcome="succeeded" if ok else "failed",
        error_details=disp_err,
        duration_ms=Decimal(str(round((time.perf_counter() - t0) * 1000, 2))),
        attempted_by=actor_user_id,
    ))
    record_audit_event(
        db,
        entity_type="connector_event",
        entity_id=ev.id,
        event_name="connector.event_retried",
        actor_type="user" if actor_user_id else "system",
        actor_label=f"user:{actor_user_id}" if actor_user_id else "system",
        actor_user_id=actor_user_id,
        outlet_id=ev.outlet_id,
        correlation_id=ev.correlation_id,
        metadata={"attempt_number": ev.attempt_count, "outcome": ev.status},
    )
    db.commit()
    db.refresh(ev)

    _publish_after_commit(
        "connector.event_retried",
        {"connector_id": connector.id, "connector_event_id": ev.id, "status": ev.status},
        outlet_id=ev.outlet_id,
        correlation_id=ev.correlation_id,
    )
    return ev
