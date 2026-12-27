"""
Phase 4.8.1 Investigation Context, Lifecycle & Persistence Helpers
------------------------------------------------------------------
Provides:
- Immutable `InvestigationContext` (outlet scope cannot be mutated mid-run).
- Strict lifecycle transition table (`pending` -> `investigating` -> `synthesizing` -> `completed` | `failed` | `cancelled`).
- Safe persistence helpers for `AgentInvestigation`, `AgentFinding`, `InvestigationEvidence`.
- Recursive PII / secret redaction (reuses `sanitize_payload` + extra PII fields).
- Commit-before-broadcast WebSocket emission helper.
"""
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.intelligence import (
    AgentFinding,
    AgentInvestigation,
    InvestigationEvidence,
)
from app.services.realtime import broker, sanitize_payload

INVESTIGATION_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"investigating", "failed", "cancelled"}),
    "investigating": frozenset({"synthesizing", "completed", "failed", "cancelled"}),
    "synthesizing": frozenset({"completed", "failed", "cancelled"}),
    "completed": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
}

VALID_FINDING_SEVERITIES = frozenset({"critical", "high", "medium", "low", "info"})
VALID_CONFIDENCE_KINDS = frozenset({"statistical", "heuristic", "none"})

EXTRA_REDACT_KEYS = frozenset({
    "email", "phone", "mobile", "address", "ssn", "pan", "aadhaar",
    "bank_account", "credit_card", "api_secret", "client_secret", "private_key",
})

_SECRET_PATTERN = re.compile(
    r"(sk-[a-zA-Z0-9_-]{16,}|ghp_[a-zA-Z0-9]{20,}|AKIA[0-9A-Z]{16}|Bearer\s+[A-Za-z0-9\-._~+/]+=*)",
    re.IGNORECASE,
)


def redact_intelligence_data(value: Any) -> Any:
    """Recursively removes secrets and minimizes PII before persisting findings/evidence."""
    cleaned = sanitize_payload(value)
    if isinstance(cleaned, dict):
        return {
            k: "[REDACTED]" if str(k).lower() in EXTRA_REDACT_KEYS else redact_intelligence_data(v)
            for k, v in cleaned.items()
        }
    if isinstance(cleaned, list):
        return [redact_intelligence_data(item) for item in cleaned]
    if isinstance(cleaned, str):
        return _SECRET_PATTERN.sub("[REDACTED_SECRET]", cleaned)
    return cleaned


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


@dataclass(frozen=True)
class InvestigationContext:
    """
    Immutable execution context shared across collaborating agents.
    Never holds a SQLAlchemy Session, secrets, or mutable outlet scope.
    """
    investigation_id: str
    correlation_id: str
    outlet_id: Optional[int]
    initiator_agent: str
    objective: str
    trigger_type: str = "manual"
    trigger_event_id: Optional[str] = None
    time_window_start: Optional[datetime] = None
    time_window_end: Optional[datetime] = None
    allowed_outlet_ids: Optional[tuple[int, ...]] = None
    evidence_references: tuple[str, ...] = ()
    data_completeness: Optional[float] = None
    execution_budget: dict[str, Any] = field(default_factory=lambda: {"max_tasks": 12, "max_depth": 2, "timeout_seconds": 60})
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if not self.investigation_id or not self.correlation_id:
            raise ValueError("investigation_id and correlation_id are required.")
        if self.allowed_outlet_ids is not None:
            if self.outlet_id is not None and self.outlet_id not in self.allowed_outlet_ids:
                raise PermissionError(
                    f"Investigation outlet_id={self.outlet_id} is outside allowed scope."
                )

    def assert_outlet_allowed(self, outlet_id: Optional[int]) -> None:
        if self.outlet_id is not None and outlet_id != self.outlet_id:
            raise PermissionError(
                f"Cross-outlet access blocked: requested {outlet_id}, scoped to {self.outlet_id}."
            )
        if self.allowed_outlet_ids is not None:
            if outlet_id is None:
                raise PermissionError("Network-wide outlet access not permitted for scoped investigation.")
            if outlet_id not in self.allowed_outlet_ids:
                raise PermissionError(f"Outlet {outlet_id} outside allowed_outlet_ids.")

    def to_safe_dict(self) -> dict[str, Any]:
        return redact_intelligence_data({
            "investigation_id": self.investigation_id,
            "correlation_id": self.correlation_id,
            "outlet_id": self.outlet_id,
            "initiator_agent": self.initiator_agent,
            "objective": self.objective,
            "trigger_type": self.trigger_type,
            "trigger_event_id": self.trigger_event_id,
            "time_window_start": self.time_window_start.isoformat() if self.time_window_start else None,
            "time_window_end": self.time_window_end.isoformat() if self.time_window_end else None,
            "allowed_outlet_ids": list(self.allowed_outlet_ids) if self.allowed_outlet_ids is not None else None,
            "evidence_references": list(self.evidence_references),
            "data_completeness": self.data_completeness,
            "execution_budget": dict(self.execution_budget),
            "created_at": self.created_at.isoformat(),
        })


class InvestigationTransitionError(ValueError):
    """Raised on illegal AgentInvestigation state transitions."""


def transition_investigation(
    db: Session,
    inv: AgentInvestigation,
    target_status: str,
    *,
    summary: Optional[str] = None,
    error_message: Optional[str] = None,
    data_completeness: Optional[float] = None,
) -> AgentInvestigation:
    allowed = INVESTIGATION_TRANSITIONS.get(inv.status, frozenset())
    if target_status not in allowed:
        raise InvestigationTransitionError(
            f"Invalid investigation transition: '{inv.status}' -> '{target_status}'."
        )
    now = datetime.now(timezone.utc)
    inv.status = target_status
    inv.version = int(inv.version or 1) + 1
    if target_status == "investigating" and inv.started_at is None:
        inv.started_at = now
    if target_status in ("completed", "failed", "cancelled"):
        inv.completed_at = now
    if summary is not None:
        inv.summary = redact_intelligence_data(summary)
    if error_message is not None:
        inv.error_message = redact_intelligence_data(error_message)
    if data_completeness is not None:
        inv.data_completeness = Decimal(str(round(max(0.0, min(100.0, float(data_completeness))), 2)))
    db.flush()
    return inv


def create_investigation(
    db: Session,
    *,
    initiator_agent: str,
    objective: str,
    outlet_id: Optional[int] = None,
    trigger_type: str = "manual",
    trigger_event_id: Optional[str] = None,
    correlation_id: Optional[str] = None,
    allowed_outlet_ids: Optional[list[int]] = None,
    window_days: int = 30,
    max_depth: int = 2,
    max_tasks: int = 12,
    timeout_seconds: int = 60,
    reasoning_mode: str = "deterministic",
    created_by: Optional[int] = None,
) -> tuple[AgentInvestigation, InvestigationContext]:
    if allowed_outlet_ids is not None:
        if outlet_id is not None and outlet_id not in allowed_outlet_ids:
            raise PermissionError("Cannot create investigation outside allowed outlet scope.")
        if outlet_id is None:
            raise PermissionError("Scoped users must specify an authorized outlet_id.")

    now = datetime.now(timezone.utc)
    w_start = now - timedelta(days=max(1, window_days))
    inv_uid = uuid.uuid4().hex
    corr_uid = correlation_id or uuid.uuid4().hex
    budget = {
        "max_depth": max(0, min(5, int(max_depth))),
        "max_tasks": max(1, min(30, int(max_tasks))),
        "timeout_seconds": max(5, min(300, int(timeout_seconds))),
    }
    inv = AgentInvestigation(
        investigation_id=inv_uid,
        correlation_id=corr_uid,
        outlet_id=outlet_id,
        initiator_agent=initiator_agent[:60],
        objective=redact_intelligence_data(objective)[:2000],
        trigger_type=trigger_type[:30],
        trigger_event_id=trigger_event_id,
        status="pending",
        reasoning_mode=reasoning_mode,
        time_window_start=w_start,
        time_window_end=now,
        allowed_outlet_ids_json=list(allowed_outlet_ids) if allowed_outlet_ids is not None else None,
        execution_budget_json=budget,
        max_depth=budget["max_depth"],
        max_tasks=budget["max_tasks"],
        created_by=created_by,
        version=1,
    )
    db.add(inv)
    db.flush()

    ctx = InvestigationContext(
        investigation_id=inv_uid,
        correlation_id=corr_uid,
        outlet_id=outlet_id,
        initiator_agent=inv.initiator_agent,
        objective=inv.objective,
        trigger_type=inv.trigger_type,
        trigger_event_id=trigger_event_id,
        time_window_start=_as_utc(inv.time_window_start),
        time_window_end=_as_utc(inv.time_window_end),
        allowed_outlet_ids=tuple(allowed_outlet_ids) if allowed_outlet_ids is not None else None,
        execution_budget=budget,
        created_at=now,
    )
    return inv, ctx


def record_finding(
    db: Session,
    inv: AgentInvestigation,
    *,
    agent_key: str,
    domain: str,
    finding_type: str,
    severity: str,
    summary: str,
    analysis_method: str,
    outlet_id: Optional[int] = None,
    task_id: Optional[int] = None,
    execution_id: Optional[int] = None,
    metrics: Optional[dict[str, Any]] = None,
    evidence_items: Optional[list[dict[str, Any]]] = None,
    hypotheses: Optional[list[str]] = None,
    confidence: Optional[float] = None,
    confidence_kind: Optional[str] = None,
    data_completeness: Optional[float] = None,
) -> tuple[AgentFinding, list[InvestigationEvidence]]:
    sev = severity.lower() if severity else "info"
    if sev not in VALID_FINDING_SEVERITIES:
        sev = "info"

    conf_val: Optional[Decimal] = None
    conf_kind: Optional[str] = "none"
    if confidence is not None:
        clamped = max(0.0, min(100.0, float(confidence)))
        conf_val = Decimal(str(round(clamped, 2)))
        conf_kind = confidence_kind if confidence_kind in VALID_CONFIDENCE_KINDS else "heuristic"

    dc_val: Optional[Decimal] = None
    if data_completeness is not None:
        dc_val = Decimal(str(round(max(0.0, min(100.0, float(data_completeness))), 2)))

    effective_outlet = outlet_id if outlet_id is not None else inv.outlet_id
    if inv.outlet_id is not None and effective_outlet != inv.outlet_id:
        raise PermissionError(
            f"Finding outlet_id={effective_outlet} violates investigation outlet scope {inv.outlet_id}."
        )

    finding_uid = uuid.uuid4().hex
    finding = AgentFinding(
        finding_id=finding_uid,
        investigation_id=inv.id,
        task_id=task_id,
        outlet_id=effective_outlet,
        agent_key=agent_key[:60],
        domain=domain[:40],
        finding_type=finding_type[:80],
        severity=sev,
        summary=redact_intelligence_data(summary),
        metrics_json=redact_intelligence_data(metrics or {}),
        evidence_refs_json=[],
        hypotheses_json=redact_intelligence_data(hypotheses or []),
        confidence=conf_val,
        confidence_kind=conf_kind,
        data_completeness=dc_val,
        analysis_method=analysis_method[:60],
        execution_id=execution_id,
    )
    db.add(finding)
    db.flush()

    created_evidence: list[InvestigationEvidence] = []
    ev_refs: list[str] = []
    for item in (evidence_items or []):
        ev_uid = uuid.uuid4().hex
        ev = InvestigationEvidence(
            evidence_id=ev_uid,
            investigation_id=inv.id,
            finding_id=finding.id,
            outlet_id=effective_outlet,
            source_table=str(item.get("source_table", "unknown"))[:80],
            source_record_ids_json=[str(x) for x in (item.get("source_record_ids") or [])][:50],
            observation_start=_as_utc(item.get("observation_start")) or _as_utc(inv.time_window_start),
            observation_end=_as_utc(item.get("observation_end")) or _as_utc(inv.time_window_end),
            metric_name=str(item.get("metric_name", "metric"))[:100],
            metric_value_json=redact_intelligence_data(item.get("metric_value")),
            calculation_method=str(item.get("calculation_method", analysis_method))[:120],
            producing_agent=agent_key[:60],
        )
        db.add(ev)
        created_evidence.append(ev)
        ev_refs.append(ev_uid)

    db.flush()
    finding.evidence_refs_json = ev_refs
    db.flush()
    return finding, created_evidence


def publish_intelligence_event(
    event_type: str,
    payload: dict[str, Any],
    *,
    outlet_id: Optional[int],
    source: str,
    correlation_id: Optional[str] = None,
    event_id: Optional[str] = None,
) -> None:
    """Publishes sanitized intelligence events after DB commit."""
    broker.publish(
        event_type,
        redact_intelligence_data(payload),
        outlet_id=outlet_id,
        source=source,
        correlation_id=correlation_id,
        event_id=event_id,
    )
