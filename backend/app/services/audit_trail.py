"""
Append-Only Decision Audit Trail Helper
----------------------------------------
Writes immutable entries into `decision_audit_log`. By design, this module
exposes NO update or delete functions so every significant decision and
state transition remains auditable through normal application interfaces.
"""
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.governance import DecisionAuditLog
from app.services.realtime import sanitize_payload


def record_audit_event(
    db: Session,
    *,
    entity_type: str,
    entity_id: int,
    event_name: str,
    actor_type: str = "system",
    actor_label: str = "system",
    actor_user_id: Optional[int] = None,
    outlet_id: Optional[int] = None,
    correlation_id: Optional[str] = None,
    from_state: Optional[str] = None,
    to_state: Optional[str] = None,
    reason: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> DecisionAuditLog:
    entry = DecisionAuditLog(
        correlation_id=correlation_id,
        outlet_id=outlet_id,
        actor_user_id=actor_user_id,
        actor_type=actor_type,
        actor_label=actor_label[:150],
        entity_type=entity_type[:50],
        entity_id=entity_id,
        event_name=event_name[:80],
        from_state=from_state[:40] if from_state else None,
        to_state=to_state[:40] if to_state else None,
        reason=reason,
        metadata_json=sanitize_payload(metadata) if metadata is not None else None,
    )
    db.add(entry)
    db.flush()
    return entry
