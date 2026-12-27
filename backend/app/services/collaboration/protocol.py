"""
Structured Agent Communication Protocol (schema v1.0).

Enforces:
- Allowlisted message types (9 types).
- Sender/receiver authorization strictly matching the delegation pair.
- Payload size cap (`MAX_MESSAGE_BYTES = 8192`).
- Secret/PII redaction and idempotent deduplication.
"""
import json
import uuid
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.collaboration import AgentCollaborationMessage, AgentDelegation
from app.services.intelligence.context import redact_intelligence_data

PROTOCOL_SCHEMA_VERSION = "1.0"
MAX_MESSAGE_BYTES = 8192

VALID_MESSAGE_TYPES: frozenset[str] = frozenset({
    "DELEGATION_REQUEST",
    "DELEGATION_ACCEPTED",
    "DELEGATION_REJECTED",
    "TASK_PROGRESS",
    "FINDING_SUBMITTED",
    "EVIDENCE_ATTACHED",
    "RESULT_VALIDATED",
    "DELEGATION_COMPLETED",
    "DELEGATION_FAILED",
})


class ProtocolError(ValueError):
    """Raised on malformed, oversized, or unauthorized protocol messages."""


def record_message(
    db: Session,
    *,
    delegation: AgentDelegation,
    correlation_id: str,
    sender_agent_key: str,
    receiver_agent_key: str,
    message_type: str,
    payload: Optional[dict[str, Any]] = None,
    idempotency_key: Optional[str] = None,
) -> tuple[AgentCollaborationMessage, bool]:
    m_type = (message_type or "").strip().upper()
    if m_type not in VALID_MESSAGE_TYPES:
        raise ProtocolError(f"Unsupported message_type '{message_type}'.")

    # Sender & receiver MUST be the authorized pair on this delegation
    allowed_pair = {delegation.requesting_agent_key, delegation.target_agent_key}
    if sender_agent_key not in allowed_pair or receiver_agent_key not in allowed_pair:
        raise ProtocolError(
            f"Unauthorized message participant(s): '{sender_agent_key}' -> '{receiver_agent_key}' "
            f"not in delegation pair {sorted(allowed_pair)}."
        )
    if sender_agent_key == receiver_agent_key:
        raise ProtocolError("Sender and receiver must be distinct agents.")

    norm_idem = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    if norm_idem:
        existing = db.query(AgentCollaborationMessage).filter(
            AgentCollaborationMessage.idempotency_key == norm_idem
        ).first()
        if existing:
            return existing, False

    if payload is not None and not isinstance(payload, dict):
        raise ProtocolError("Message payload must be a JSON object.")

    safe_payload = redact_intelligence_data(payload or {})
    size_bytes = len(json.dumps(safe_payload, sort_keys=True, default=str).encode("utf-8"))
    if size_bytes > MAX_MESSAGE_BYTES:
        raise ProtocolError(
            f"Message size ({size_bytes} bytes) exceeds limit ({MAX_MESSAGE_BYTES} bytes)."
        )

    msg = AgentCollaborationMessage(
        message_uid=uuid.uuid4().hex,
        collaboration_id=delegation.collaboration_id,
        delegation_id=delegation.id,
        correlation_id=correlation_id,
        sender_agent_key=sender_agent_key,
        receiver_agent_key=receiver_agent_key,
        message_type=m_type,
        schema_version=PROTOCOL_SCHEMA_VERSION,
        payload_json=safe_payload,
        size_bytes=size_bytes,
        idempotency_key=norm_idem,
        outlet_id=delegation.outlet_id,
    )
    try:
        db.add(msg)
        db.flush()
    except IntegrityError:
        db.rollback()
        if norm_idem:
            existing = db.query(AgentCollaborationMessage).filter(
                AgentCollaborationMessage.idempotency_key == norm_idem
            ).first()
            if existing:
                return existing, False
        raise
    return msg, True
