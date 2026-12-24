"""
Read-Only Decision Audit Trail API
-----------------------------------
Strictly append-only through the application: exposes GET only (no
PUT/PATCH/DELETE endpoints). All queries enforce JWT + outlet scoping.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, scoped_outlet_ids
from app.core.pagination import Pagination, paginate_with_headers
from app.core.scoping import apply_outlet_scope
from app.database import get_db
from app.models.governance import DecisionAuditLog
from app.models.user import User

router = APIRouter(prefix="/api/v1/audit-trail", tags=["Decision Audit Trail"])


def _entry_to_dict(e: DecisionAuditLog) -> dict:
    return {
        "id": e.id,
        "correlation_id": e.correlation_id,
        "outlet_id": e.outlet_id,
        "actor_user_id": e.actor_user_id,
        "actor_type": e.actor_type,
        "actor_label": e.actor_label,
        "entity_type": e.entity_type,
        "entity_id": e.entity_id,
        "event_name": e.event_name,
        "from_state": e.from_state,
        "to_state": e.to_state,
        "reason": e.reason,
        "metadata": e.metadata_json or {},
        "created_at": e.created_at.isoformat() if e.created_at else None,
    }


@router.get("")
def list_audit_trail(
    response: Response,
    correlation_id: Optional[str] = None,
    entity_type: Optional[str] = None,
    entity_id: Optional[int] = None,
    outlet_id: Optional[int] = None,
    event_name: Optional[str] = None,
    pagination: Pagination = Depends(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    allowed = scoped_outlet_ids(current_user, db)
    query = apply_outlet_scope(db.query(DecisionAuditLog), DecisionAuditLog, allowed)
    if outlet_id is not None:
        if allowed is not None and outlet_id not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized for this outlet")
        query = query.filter(DecisionAuditLog.outlet_id == outlet_id)
    if correlation_id:
        query = query.filter(DecisionAuditLog.correlation_id == correlation_id)
    if entity_type:
        query = query.filter(DecisionAuditLog.entity_type == entity_type)
    if entity_id is not None:
        query = query.filter(DecisionAuditLog.entity_id == entity_id)
    if event_name:
        query = query.filter(DecisionAuditLog.event_name == event_name)
    rows = paginate_with_headers(query.order_by(DecisionAuditLog.created_at.desc(), DecisionAuditLog.id.desc()), pagination, response)
    return [_entry_to_dict(r) for r in rows]
