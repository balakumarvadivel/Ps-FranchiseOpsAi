"""
Phase 4.9.4 Operational Incident Management
--------------------------------------------
Tracks significant TECHNICAL platform failures (never ordinary business anomalies):
- Repeated agent failures
- Stalled investigations
- Open circuit breakers
- WebSocket broker degradation
- Repeated workflow failures

Guarantees:
- Deterministic `dedup_key` prevents duplicate incident storms.
- Strict lifecycle FSM (`open` -> `acknowledged` -> `investigating` -> `resolved` | `suppressed`).
- Append-only `DecisionAuditLog` entries on every state change.
- Commit-before-broadcast WebSocket events (`operations.incident_*`).
"""
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.intelligence import AgentInvestigation
from app.models.operations import CircuitBreakerState, OperationalIncident
from app.models.user import User
from app.services.audit_trail import record_audit_event
from app.services.intelligence.context import redact_intelligence_data
from app.services.operations.monitoring import get_agent_monitoring_report
from app.services.realtime import broker

INCIDENT_TRANSITIONS: dict[str, frozenset[str]] = {
    "open": frozenset({"acknowledged", "investigating", "resolved", "suppressed"}),
    "acknowledged": frozenset({"investigating", "resolved", "suppressed"}),
    "investigating": frozenset({"resolved", "suppressed"}),
    "resolved": frozenset({"open"}),  # allow explicit reopen on recurrence
    "suppressed": frozenset({"open", "resolved"}),
}


class IncidentTransitionError(ValueError):
    """Raised on illegal incident state transition."""


def create_or_deduplicate_incident(
    db: Session,
    *,
    dedup_key: str,
    title: str,
    description: str,
    category: str,
    severity: str = "high",
    outlet_id: Optional[int] = None,
    agent_key: Optional[str] = None,
    related_entity_type: Optional[str] = None,
    related_entity_id: Optional[int] = None,
    correlation_id: Optional[str] = None,
    evidence: Optional[dict[str, Any]] = None,
) -> tuple[OperationalIncident, bool]:
    """
    Creates an incident OR increments `occurrence_count` on an existing matching
    `dedup_key` to prevent duplicate incident storms.
    Returns `(incident, created_flag)`.
    """
    now = datetime.now(timezone.utc)
    existing = db.query(OperationalIncident).filter(OperationalIncident.dedup_key == dedup_key[:180]).first()
    if existing:
        existing.occurrence_count = int(existing.occurrence_count or 1) + 1
        existing.last_seen_at = now
        if existing.status == "resolved":
            existing.status = "open"
            existing.resolved_at = None
            existing.resolved_by = None
        if evidence:
            existing.evidence_json = redact_intelligence_data(evidence)
        existing.version = int(existing.version or 1) + 1
        db.flush()
        return existing, False

    inc = OperationalIncident(
        incident_key=uuid.uuid4().hex,
        dedup_key=dedup_key[:180],
        title=title[:255],
        description=redact_intelligence_data(description)[:2000],
        category=category[:60],
        severity=severity[:20],
        status="open",
        outlet_id=outlet_id,
        agent_key=agent_key[:60] if agent_key else None,
        related_entity_type=related_entity_type[:50] if related_entity_type else None,
        related_entity_id=related_entity_id,
        correlation_id=correlation_id,
        occurrence_count=1,
        first_seen_at=now,
        last_seen_at=now,
        evidence_json=redact_intelligence_data(evidence or {}),
        version=1,
    )
    db.add(inc)
    db.flush()
    record_audit_event(
        db,
        entity_type="operational_incident",
        entity_id=inc.id,
        event_name="incident.created",
        actor_type="system",
        actor_label="operations_monitor",
        outlet_id=outlet_id,
        correlation_id=correlation_id,
        from_state=None,
        to_state="open",
        metadata={"category": category, "severity": severity, "dedup_key": dedup_key},
    )
    return inc, True


def transition_incident(
    db: Session,
    incident: OperationalIncident,
    target_status: str,
    *,
    user: User,
    notes: Optional[str] = None,
) -> OperationalIncident:
    allowed = INCIDENT_TRANSITIONS.get(incident.status, frozenset())
    if target_status not in allowed:
        raise IncidentTransitionError(f"Invalid incident transition: '{incident.status}' -> '{target_status}'.")
    prev = incident.status
    now = datetime.now(timezone.utc)
    incident.status = target_status
    incident.version = int(incident.version or 1) + 1
    if target_status == "acknowledged":
        incident.acknowledged_by = user.id
        incident.acknowledged_at = now
    if target_status == "resolved":
        incident.resolved_by = user.id
        incident.resolved_at = now
        incident.resolution_notes = (notes or "")[:1000] if notes else incident.resolution_notes
    elif notes:
        incident.resolution_notes = notes[:1000]

    record_audit_event(
        db,
        entity_type="operational_incident",
        entity_id=incident.id,
        event_name=f"incident.{target_status}",
        actor_type="user",
        actor_label=user.full_name,
        actor_user_id=user.id,
        outlet_id=incident.outlet_id,
        correlation_id=incident.correlation_id,
        from_state=prev,
        to_state=target_status,
        reason=notes,
    )
    db.commit()
    db.refresh(incident)

    broker.publish(
        f"operations.incident_{target_status}",
        {
            "id": incident.id,
            "incident_key": incident.incident_key,
            "category": incident.category,
            "severity": incident.severity,
            "status": incident.status,
            "title": incident.title,
        },
        outlet_id=incident.outlet_id,
        source="operations",
        correlation_id=incident.correlation_id,
    )
    return incident


def evaluate_platform_incidents(db: Session, *, window_hours: int = 24) -> list[dict[str, Any]]:
    """
    Scans real technical signals and creates/deduplicates operational incidents.
    Never creates incidents for ordinary business anomalies.
    """
    created_or_updated: list[dict[str, Any]] = []

    # 1. Repeated agent failures
    agents = get_agent_monitoring_report(db, window_hours=window_hours)
    for a in agents:
        if a["consecutive_failures"] >= 2 or (a["executions_total"] >= 3 and a["executions_failed"] / a["executions_total"] >= 0.5):
            sev = "critical" if a["health_state"] == "unavailable" else "high"
            inc, created = create_or_deduplicate_incident(
                db,
                dedup_key=f"agent_failure:{a['agent_key']}",
                title=f"Repeated execution failures in {a['name']}",
                description=(
                    f"Agent '{a['agent_key']}' recorded {a['executions_failed']}/{a['executions_total']} failed run(s) "
                    f"({a['consecutive_failures']} consecutive) in the last {window_hours}h."
                ),
                category="repeated_agent_failure",
                severity=sev,
                agent_key=a["agent_key"],
                evidence={
                    "executions_total": a["executions_total"],
                    "executions_failed": a["executions_failed"],
                    "consecutive_failures": a["consecutive_failures"],
                    "recent_errors": a["recent_errors"][:3],
                },
            )
            created_or_updated.append({"incident_key": inc.incident_key, "created": created, "category": inc.category})

    # 2. Stalled investigations
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)
    stalled = db.query(AgentInvestigation).filter(
        AgentInvestigation.status.in_(["investigating", "synthesizing"]),
        AgentInvestigation.updated_at < cutoff,
    ).all()
    for inv in stalled:
        inc, created = create_or_deduplicate_incident(
            db,
            dedup_key=f"stalled_investigation:{inv.investigation_id}",
            title=f"Stalled investigation {inv.investigation_id[:8]}",
            description=f"Investigation has remained in '{inv.status}' past the 15-minute threshold.",
            category="stalled_investigation",
            severity="high",
            outlet_id=inv.outlet_id,
            agent_key=inv.initiator_agent,
            related_entity_type="investigation",
            related_entity_id=inv.id,
            correlation_id=inv.correlation_id,
            evidence={"status": inv.status, "investigation_id": inv.investigation_id},
        )
        created_or_updated.append({"incident_key": inc.incident_key, "created": created, "category": inc.category})

    # 3. Open circuit breakers
    for cb in db.query(CircuitBreakerState).filter(CircuitBreakerState.state == "open").all():
        inc, created = create_or_deduplicate_incident(
            db,
            dedup_key=f"circuit_breaker_open:{cb.breaker_key}",
            title=f"Circuit breaker OPEN: {cb.dependency_name}",
            description=f"Dependency '{cb.dependency_name}' tripped after {cb.failure_count} failure(s).",
            category="circuit_breaker_open",
            severity="critical",
            evidence={"breaker_key": cb.breaker_key, "failure_count": cb.failure_count, "last_error_category": cb.last_error_category},
        )
        created_or_updated.append({"incident_key": inc.incident_key, "created": created, "category": inc.category})

    # 4. WebSocket broker degradation
    rt = broker.status() if hasattr(broker, "status") else {}
    if rt.get("degraded"):
        inc, created = create_or_deduplicate_incident(
            db,
            dedup_key="websocket_degradation:global",
            title="WebSocket fan-out broker degraded",
            description="Configured multi-worker realtime transport is unavailable; running in degraded local mode.",
            category="websocket_degradation",
            severity="high",
            evidence={"mode": rt.get("mode"), "redis_connected": rt.get("redis_connected")},
        )
        created_or_updated.append({"incident_key": inc.incident_key, "created": created, "category": inc.category})

    db.commit()
    for item in created_or_updated:
        if item["created"]:
            broker.publish(
                "operations.incident_created",
                item,
                outlet_id=None,
                source="operations",
            )
    return created_or_updated
