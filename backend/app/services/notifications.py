"""
Idempotent Notification Persistence
-----------------------------------
Provides time-bucketed deduplication keys and atomic DB-level insertion
backed by `UNIQUE (user_id, dedup_key)` so concurrent agent runs cannot
produce duplicate notifications, existing lifecycle timestamps
(`acknowledged_at`, `resolved_at`) are never overwritten, and future
events after the deduplication window are delivered normally.
"""
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.ai import Notification

DEFAULT_DEDUP_WINDOW_SECONDS = 3600  # 1 hour


def build_dedup_key(
    user_id: int,
    event_type: str,
    outlet_id: Optional[int] = None,
    window_seconds: int = DEFAULT_DEDUP_WINDOW_SECONDS,
    at: Optional[datetime] = None,
) -> str:
    """
    Constructs a bounded deduplication key scoped to:
      (user_id, event_type, outlet_id | 'net', time_bucket)

    - Same event/user/outlet within the same window -> identical key (deduped).
    - Different outlet or user -> distinct key (isolated).
    - After the window rolls over -> new bucket (future notifications allowed).
    """
    window = max(1, int(window_seconds))
    ts = at or datetime.now(timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    bucket = int(ts.timestamp()) // window
    scope = str(outlet_id) if outlet_id is not None else "net"
    raw = f"notif:{user_id}:{event_type}:{scope}:w{bucket}"
    return raw[:160]


def create_notification_idempotent(
    db: Session,
    *,
    user_id: int,
    title: str,
    message: Optional[str] = None,
    severity: str = "medium",
    outlet_id: Optional[int] = None,
    dedup_key: Optional[str] = None,
) -> tuple[Optional[Notification], bool]:
    """
    Atomically inserts a `Notification` row when no matching
    `(user_id, dedup_key)` exists.

    Returns `(notification, created)`:
    - `(Notification, True)` when newly inserted.
    - `(None, False)` when suppressed as a duplicate (existing row and its
      lifecycle timestamps remain untouched).
    """
    values = {
        "user_id": user_id,
        "outlet_id": outlet_id,
        "severity": severity,
        "status": "unread",
        "dedup_key": dedup_key,
        "title": title,
        "message": message,
        "is_read": False,
    }

    if dedup_key is None:
        notif = Notification(**values)
        db.add(notif)
        db.flush()
        return notif, True

    dialect = db.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        stmt = (
            pg_insert(Notification)
            .values(**values)
            .on_conflict_do_nothing(constraint="uq_notifications_user_dedup_key")
            .returning(Notification.id)
        )
        new_id = db.execute(stmt).scalar_one_or_none()
        if new_id is None:
            return None, False
        notif = db.query(Notification).filter(Notification.id == new_id).one()
        return notif, True

    if dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert
        stmt = (
            sqlite_insert(Notification)
            .values(**values)
            .on_conflict_do_nothing(index_elements=["user_id", "dedup_key"])
        )
        res = db.execute(stmt)
        if res.rowcount == 0:
            return None, False
        notif = (
            db.query(Notification)
            .filter(Notification.user_id == user_id, Notification.dedup_key == dedup_key)
            .one()
        )
        return notif, True

    # Generic fallback using a SAVEPOINT so the outer transaction stays intact.
    try:
        with db.begin_nested():
            notif = Notification(**values)
            db.add(notif)
            db.flush()
        return notif, True
    except IntegrityError:
        return None, False
