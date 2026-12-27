"""
Phase 4.9.1 Operational Telemetry Foundation
----------------------------------------------
Persists structured execution/system events with:
- Correlation IDs & parent-child event links
- Strict secret/JWT/DSN/PII redaction (reuses `redact_intelligence_data`)
- Clear distinction between `None` (disabled/unavailable) and `0` (measured zero)
"""
import re
import uuid
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.operations import OperationalTelemetryEvent
from app.services.intelligence.context import redact_intelligence_data

_EXTRA_SECRET_RE = re.compile(
    r"(postgres(?:ql)?://[^\s]+|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}|"
    r"password=[^\s&;]+|secret=[^\s&;]+)",
    re.IGNORECASE,
)


def sanitize_telemetry_text(text: Optional[str], max_len: int = 1000) -> Optional[str]:
    if not text:
        return None
    cleaned = redact_intelligence_data(str(text))
    cleaned = _EXTRA_SECRET_RE.sub("[REDACTED_CREDENTIAL]", cleaned)
    return cleaned[:max_len]


def classify_failure(exc_or_msg: Any) -> str:
    """Deterministic failure category classification for retry & monitoring policy."""
    raw = f"{type(exc_or_msg).__name__} {exc_or_msg}".lower()
    if "timeout" in raw or "timed out" in raw:
        return "timeout"
    if "rate limit" in raw or "429" in raw:
        return "rate_limit"
    if "permission" in raw or "forbidden" in raw or "401" in raw or "403" in raw or "unauthoriz" in raw:
        return "authorization"
    if "validation" in raw or "invalid" in raw or "valueerror" in raw or "422" in raw:
        return "validation"
    if "conflict" in raw or "integrity" in raw or "duplicate" in raw or "409" in raw:
        return "conflict"
    if "non_idempotent" in raw or "non-idempotent" in raw:
        return "non_idempotent"
    if "connection" in raw or "redis" in raw or "network" in raw or "unavailable" in raw or "operationalerror" in raw:
        return "transient"
    return "unknown"


def record_telemetry_event(
    db: Session,
    *,
    source_component: str,
    event_type: str,
    correlation_id: Optional[str] = None,
    parent_event_uid: Optional[str] = None,
    category: str = "execution",
    severity: str = "info",
    status: str = "recorded",
    agent_key: Optional[str] = None,
    outlet_id: Optional[int] = None,
    entity_type: Optional[str] = None,
    entity_id: Optional[int] = None,
    attempt: int = 1,
    retry_count: int = 0,
    duration_ms: Optional[float] = None,
    failure_category: Optional[str] = None,
    error_summary: Optional[str] = None,
    provider_name: Optional[str] = None,
    model_name: Optional[str] = None,
    prompt_tokens: Optional[int] = None,
    completion_tokens: Optional[int] = None,
    estimated_cost_usd: Optional[float] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> OperationalTelemetryEvent:
    """
    Persists a sanitized telemetry event. Leaves `duration_ms`, token counts,
    and cost fields as NULL when unavailable/disabled rather than inventing 0.
    """
    safe_meta = redact_intelligence_data(metadata or {})
    if isinstance(safe_meta, dict):
        # Scrub any string values containing DSNs/JWTs inside metadata
        safe_meta = {
            k: sanitize_telemetry_text(v, max_len=500) if isinstance(v, str) else v
            for k, v in safe_meta.items()
        }

    ev = OperationalTelemetryEvent(
        event_uid=uuid.uuid4().hex,
        correlation_id=correlation_id or uuid.uuid4().hex,
        parent_event_uid=parent_event_uid,
        source_component=source_component[:80],
        event_type=event_type[:80],
        category=category[:40],
        severity=severity[:20],
        status=status[:30],
        agent_key=agent_key[:60] if agent_key else None,
        outlet_id=outlet_id,
        entity_type=entity_type[:50] if entity_type else None,
        entity_id=entity_id,
        attempt=max(1, int(attempt)),
        retry_count=max(0, int(retry_count)),
        duration_ms=Decimal(str(round(float(duration_ms), 2))) if duration_ms is not None else None,
        failure_category=failure_category[:60] if failure_category else None,
        error_summary=sanitize_telemetry_text(error_summary),
        provider_name=provider_name[:60] if provider_name else None,
        model_name=model_name[:80] if model_name else None,
        prompt_tokens=int(prompt_tokens) if prompt_tokens is not None else None,
        completion_tokens=int(completion_tokens) if completion_tokens is not None else None,
        estimated_cost_usd=(
            Decimal(str(round(float(estimated_cost_usd), 6)))
            if estimated_cost_usd is not None else None
        ),
        metadata_json=safe_meta,
    )
    db.add(ev)
    db.flush()
    return ev
