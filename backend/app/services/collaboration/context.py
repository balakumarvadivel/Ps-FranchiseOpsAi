"""
Controlled Shared Context Manager.

Enforces:
- Strict schema validation & secret/PII redaction (`redact_intelligence_data`).
- Size cap (`MAX_CONTEXT_BYTES = 16384`).
- Outlet scoping, versioning, and provenance references (never dumps full run history).
"""
import json
import uuid
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.collaboration import AgentCollaboration, AgentSharedContext
from app.services.intelligence.context import redact_intelligence_data

MAX_CONTEXT_BYTES = 16384
CONTEXT_SCHEMA_VERSION = "1.0"


class ContextValidationError(ValueError):
    """Raised when shared context violates size or schema constraints."""


def create_shared_context(
    db: Session,
    *,
    collaboration: AgentCollaboration,
    owner_agent_key: str,
    approved_facts: Optional[dict[str, Any]] = None,
    evidence_refs: Optional[list[dict[str, Any]]] = None,
    source_task_ids: Optional[list[int]] = None,
    recommendation_refs: Optional[list[dict[str, Any]]] = None,
) -> AgentSharedContext:
    facts = redact_intelligence_data(approved_facts or {})
    if not isinstance(facts, dict):
        raise ContextValidationError("approved_facts must be a JSON object.")

    ev = redact_intelligence_data(evidence_refs or [])
    if not isinstance(ev, list):
        raise ContextValidationError("evidence_refs must be a list.")

    rec_refs = redact_intelligence_data(recommendation_refs or [])
    if not isinstance(rec_refs, list):
        raise ContextValidationError("recommendation_refs must be a list.")

    task_ids = [int(tid) for tid in (source_task_ids or [])]

    serialized = json.dumps(
        {
            "approved_facts": facts,
            "evidence_refs": ev,
            "source_task_ids": task_ids,
            "recommendation_refs": rec_refs,
        },
        sort_keys=True,
        default=str,
    ).encode("utf-8")
    size_bytes = len(serialized)
    if size_bytes > MAX_CONTEXT_BYTES:
        raise ContextValidationError(
            f"Shared context size ({size_bytes} bytes) exceeds limit ({MAX_CONTEXT_BYTES} bytes)."
        )

    max_ver = (
        db.query(func.coalesce(func.max(AgentSharedContext.version), 0))
        .filter(AgentSharedContext.collaboration_id == collaboration.id)
        .scalar() or 0
    )

    ctx = AgentSharedContext(
        context_uid=uuid.uuid4().hex,
        collaboration_id=collaboration.id,
        run_id=collaboration.run_id,
        outlet_id=collaboration.outlet_id,
        version=int(max_ver) + 1,
        schema_version=CONTEXT_SCHEMA_VERSION,
        owner_agent_key=owner_agent_key,
        approved_facts_json=facts,
        evidence_refs_json=ev,
        source_task_ids_json=task_ids,
        recommendation_refs_json=rec_refs,
        size_bytes=size_bytes,
        is_sanitized=True,
    )
    db.add(ctx)
    db.flush()
    return ctx
