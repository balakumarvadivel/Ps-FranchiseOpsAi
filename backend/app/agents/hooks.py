"""
Safe business-event emitter for routers.
Keeps domain mutations resilient: if event dispatch fails unexpectedly,
the primary business write remains committed and the error is logged.
"""
import logging
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.agents.runtime import dispatch_event

logger = logging.getLogger("franchiseops.hooks")


def emit_business_event(
    db: Session,
    event_type: str,
    source: str,
    outlet_id: Optional[int] = None,
    payload: Optional[dict[str, Any]] = None,
    severity: str = "medium",
    dedup_key: Optional[str] = None,
) -> None:
    try:
        dispatch_event(
            db,
            event_type=event_type,
            source=source,
            outlet_id=outlet_id,
            payload=payload or {},
            severity=severity,
            dedup_key=dedup_key,
        )
    except Exception:
        logger.exception("Failed to dispatch business event %s (outlet_id=%s)", event_type, outlet_id)
