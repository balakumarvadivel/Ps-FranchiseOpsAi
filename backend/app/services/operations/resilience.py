"""
Phase 4.9.3 Resilience, Retry Policy, Circuit Breaker & Safe Recovery
----------------------------------------------------------------------
Safety guarantees:
- NEVER retries non-idempotent business actions automatically.
- NEVER bypasses approval engine or action authorization.
- Bounded retries with exponential backoff + jitter.
- Persistent circuit breakers (`closed` -> `open` -> `half_open` -> `closed`).
- Reuses existing `recover_interrupted_workflows`, `recover_interrupted_syncs`,
  and `recover_interrupted_investigations`.
"""
import random
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.operations import CircuitBreakerState, RecoveryAttempt
from app.services.connector_engine import recover_interrupted_syncs
from app.services.intelligence.collaboration import recover_interrupted_investigations
from app.services.operations.telemetry import classify_failure, record_telemetry_event
from app.services.workflow_engine import recover_interrupted_workflows

RETRYABLE_FAILURE_CATEGORIES: frozenset[str] = frozenset({
    "transient",
    "timeout",
    "rate_limit",
})

NON_RETRYABLE_FAILURE_CATEGORIES: frozenset[str] = frozenset({
    "validation",
    "authorization",
    "conflict",
    "non_idempotent",
})


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def is_retry_eligible(
    *,
    failure_category: str,
    attempt_number: int,
    max_attempts: int,
    is_idempotent: bool,
) -> tuple[bool, str]:
    if not is_idempotent:
        return False, "non_idempotent_operation_blocked"
    if attempt_number >= max_attempts:
        return False, "max_attempts_exhausted"
    cat = (failure_category or "unknown").lower()
    if cat in NON_RETRYABLE_FAILURE_CATEGORIES:
        return False, f"non_retryable_category:{cat}"
    if cat not in RETRYABLE_FAILURE_CATEGORIES:
        return False, f"category_not_allowlisted:{cat}"
    return True, "eligible"


def compute_backoff_ms(
    attempt_number: int,
    *,
    base_ms: int = 250,
    cap_ms: int = 30000,
    jitter_ratio: float = 0.25,
    rng: Optional[random.Random] = None,
) -> int:
    """Bounded exponential backoff with symmetric jitter."""
    exp = min(cap_ms, int(base_ms * (2 ** max(0, int(attempt_number) - 1))))
    r = rng if rng is not None else random.SystemRandom()
    jitter = int(exp * max(0.0, min(0.5, jitter_ratio)))
    if jitter > 0:
        exp += r.randint(-jitter, jitter)
    return max(0, min(cap_ms, exp))


def get_or_create_breaker(
    db: Session,
    breaker_key: str,
    *,
    dependency_name: Optional[str] = None,
    failure_threshold: int = 3,
    recovery_timeout_seconds: int = 60,
) -> CircuitBreakerState:
    cb = db.query(CircuitBreakerState).filter(CircuitBreakerState.breaker_key == breaker_key).first()
    if not cb:
        cb = CircuitBreakerState(
            breaker_key=breaker_key[:80],
            dependency_name=(dependency_name or breaker_key)[:120],
            state="closed",
            failure_count=0,
            success_count=0,
            failure_threshold=max(1, int(failure_threshold)),
            recovery_timeout_seconds=max(5, int(recovery_timeout_seconds)),
        )
        db.add(cb)
        db.flush()
    return cb


def check_breaker_allow(db: Session, breaker_key: str) -> tuple[bool, CircuitBreakerState]:
    cb = get_or_create_breaker(db, breaker_key)
    now = datetime.now(timezone.utc)
    if cb.state == "open":
        opened = _as_utc(cb.opened_at)
        if opened and (now - opened).total_seconds() >= cb.recovery_timeout_seconds:
            cb.state = "half_open"
            db.flush()
            return True, cb
        return False, cb
    return True, cb


def record_breaker_failure(db: Session, breaker_key: str, *, error: Any = "transient") -> CircuitBreakerState:
    cb = get_or_create_breaker(db, breaker_key)
    now = datetime.now(timezone.utc)
    cb.failure_count = int(cb.failure_count or 0) + 1
    cb.last_failure_at = now
    cb.last_error_category = classify_failure(error)
    if cb.state == "half_open" or cb.failure_count >= cb.failure_threshold:
        cb.state = "open"
        cb.opened_at = now
    db.flush()
    return cb


def record_breaker_success(db: Session, breaker_key: str) -> CircuitBreakerState:
    cb = get_or_create_breaker(db, breaker_key)
    cb.success_count = int(cb.success_count or 0) + 1
    cb.last_success_at = datetime.now(timezone.utc)
    cb.failure_count = 0
    cb.state = "closed"
    cb.opened_at = None
    db.flush()
    return cb


def reset_breaker(db: Session, breaker_key: str) -> CircuitBreakerState:
    cb = get_or_create_breaker(db, breaker_key)
    cb.state = "closed"
    cb.failure_count = 0
    cb.opened_at = None
    db.commit()
    db.refresh(cb)
    return cb


def record_recovery_attempt(
    db: Session,
    *,
    operation_type: str,
    entity_type: str,
    entity_id: int,
    outlet_id: Optional[int] = None,
    correlation_id: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    attempt_number: int = 1,
    max_attempts: int = 3,
    is_idempotent: bool = True,
    failure_category: Optional[str] = None,
    error_summary: Optional[str] = None,
    succeeded: Optional[bool] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> tuple[RecoveryAttempt, bool]:
    """
    Idempotently records a recovery attempt and applies retry/dead-letter rules.
    Returns `(attempt_row, created_flag)`.
    """
    if idempotency_key:
        existing = db.query(RecoveryAttempt).filter(RecoveryAttempt.idempotency_key == idempotency_key).first()
        if existing:
            return existing, False

    corr = correlation_id or uuid.uuid4().hex
    now = datetime.now(timezone.utc)
    backoff = 0
    if succeeded is True:
        status_val = "succeeded"
        completed_at = now
    elif not is_idempotent:
        status_val = "skipped_non_idempotent"
        completed_at = now
    else:
        cat = failure_category or "unknown"
        eligible, _ = is_retry_eligible(
            failure_category=cat,
            attempt_number=attempt_number,
            max_attempts=max_attempts,
            is_idempotent=is_idempotent,
        )
        if eligible:
            status_val = "retry_scheduled"
            backoff = compute_backoff_ms(attempt_number)
            completed_at = None
        else:
            status_val = "dead_lettered"
            completed_at = now

    row = RecoveryAttempt(
        attempt_uid=uuid.uuid4().hex,
        operation_type=operation_type[:80],
        entity_type=entity_type[:50],
        entity_id=entity_id,
        outlet_id=outlet_id,
        correlation_id=corr,
        idempotency_key=idempotency_key,
        attempt_number=max(1, int(attempt_number)),
        max_attempts=max(1, int(max_attempts)),
        backoff_ms=backoff,
        failure_category=failure_category,
        status=status_val,
        error_summary=(error_summary or "")[:500] if error_summary else None,
        metadata_json=metadata or {},
        completed_at=completed_at,
    )
    try:
        db.add(row)
        db.flush()
    except IntegrityError:
        db.rollback()
        if idempotency_key:
            existing = db.query(RecoveryAttempt).filter(RecoveryAttempt.idempotency_key == idempotency_key).first()
            if existing:
                return existing, False
        raise

    record_telemetry_event(
        db,
        source_component="resilience_engine",
        event_type=f"recovery.{status_val}",
        correlation_id=corr,
        category="recovery",
        severity="warning" if status_val in ("retry_scheduled", "skipped_non_idempotent") else (
            "error" if status_val == "dead_lettered" else "info"
        ),
        status=status_val,
        outlet_id=outlet_id,
        entity_type=entity_type,
        entity_id=entity_id,
        attempt=attempt_number,
        retry_count=max(0, attempt_number - 1),
        failure_category=failure_category,
        error_summary=error_summary,
    )
    return row, True


def run_safe_recovery_cycle(db: Session, *, correlation_id: Optional[str] = None) -> dict[str, Any]:
    """
    Safely runs idempotent recovery for interrupted investigations, workflows,
    and connector syncs. NEVER executes or replays non-idempotent business actions.
    """
    corr = correlation_id or uuid.uuid4().hex
    inv_recovered = recover_interrupted_investigations(db)
    wf_recovered = recover_interrupted_workflows(db)
    sync_recovered = recover_interrupted_syncs(db)
    if isinstance(wf_recovered, list):
        wf_count = len(wf_recovered)
    else:
        wf_count = int(wf_recovered or 0)
    if isinstance(sync_recovered, list):
        sync_count = len(sync_recovered)
    else:
        sync_count = int(sync_recovered or 0)

    total = int(inv_recovered or 0) + wf_count + sync_count
    if total > 0:
        record_recovery_attempt(
            db,
            operation_type="safe_interrupted_recovery_cycle",
            entity_type="system",
            entity_id=0,
            correlation_id=corr,
            is_idempotent=True,
            succeeded=True,
            metadata={
                "investigations_recovered": int(inv_recovered or 0),
                "workflows_recovered": wf_count,
                "connector_syncs_recovered": sync_count,
            },
        )
        db.commit()
    return {
        "correlation_id": corr,
        "investigations_recovered": int(inv_recovered or 0),
        "workflows_recovered": wf_count,
        "connector_syncs_recovered": sync_count,
        "non_idempotent_actions_replayed": 0,
    }
