"""
Governed Agent Lifecycle State Machine & Single-Source Enforcement Gate.

States:
  ACTIVE -> MONITORED | RESTRICTED | SUSPENDED | RETIRED
  MONITORED -> ACTIVE | RESTRICTED | SUSPENDED | RETIRED
  RESTRICTED -> ACTIVE | MONITORED | SUSPENDED | RETIRED
  SUSPENDED -> MONITORED | RESTRICTED | ACTIVE | RETIRED
  RETIRED -> (terminal; historical audit records preserved forever)

Rules:
- Agents can NEVER change their own governance status.
- SUSPENDED and RETIRED require independent human approval (self-approval blocked).
- Global governance changes require `admin` role.
- Transitioning to SUSPENDED/RETIRED marks queued PENDING orchestration tasks
  for that agent as CANCELLED so stale queued work cannot bypass governance.
"""
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents.runtime import AGENT_REGISTRY, ensure_agents_seeded
from app.models.governance_eval import (
    AgentGovernanceAuditEvent,
    AgentGovernanceRequest,
    AgentGovernanceState,
)
from app.models.orchestration import OrchestrationTask
from app.models.user import User
from app.services.audit_trail import record_audit_event
from app.services.intelligence.context import redact_intelligence_data
from app.services.realtime import broker

POLICY_VERSION = "v1.0"

GOVERNANCE_STATES: frozenset[str] = frozenset({
    "ACTIVE",
    "MONITORED",
    "RESTRICTED",
    "SUSPENDED",
    "RETIRED",
})

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "ACTIVE": frozenset({"MONITORED", "RESTRICTED", "SUSPENDED", "RETIRED"}),
    "MONITORED": frozenset({"ACTIVE", "RESTRICTED", "SUSPENDED", "RETIRED"}),
    "RESTRICTED": frozenset({"ACTIVE", "MONITORED", "SUSPENDED", "RETIRED"}),
    "SUSPENDED": frozenset({"MONITORED", "RESTRICTED", "ACTIVE", "RETIRED"}),
    "RETIRED": frozenset(),  # Terminal state
}

APPROVAL_REQUIRED_TARGETS: frozenset[str] = frozenset({"SUSPENDED", "RETIRED"})


class GovernanceError(ValueError):
    """Validation or transition error (HTTP 400)."""


class GovernancePermissionError(GovernanceError):
    """Authorization or segregation-of-duties violation (HTTP 403)."""


class GovernanceConflictError(GovernanceError):
    """Concurrency, stale state, or blocked execution conflict (HTTP 409)."""


def log_governance_audit(
    db: Session,
    *,
    agent_key: str,
    event_type: str,
    actor: User,
    outlet_id: Optional[int] = None,
    from_state: Optional[str] = None,
    to_state: Optional[str] = None,
    reason: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
    mirror_entity_id: Optional[int] = None,
) -> AgentGovernanceAuditEvent:
    safe_meta = redact_intelligence_data(metadata or {})
    ev = AgentGovernanceAuditEvent(
        event_uid=uuid.uuid4().hex,
        agent_key=agent_key,
        outlet_id=outlet_id,
        event_type=event_type,
        from_state=from_state,
        to_state=to_state,
        policy_version=POLICY_VERSION,
        actor_user_id=actor.id,
        actor_email=actor.email,
        reason=reason,
        metadata_json=safe_meta,
    )
    db.add(ev)
    db.flush()
    if mirror_entity_id is not None:
        record_audit_event(
            db,
            entity_type="agent_governance",
            entity_id=mirror_entity_id,
            event_name=event_type,
            actor_type="user",
            actor_label=f"user:{actor.email}",
            actor_user_id=actor.id,
            outlet_id=outlet_id,
            from_state=from_state,
            to_state=to_state,
            reason=reason,
            metadata={"agent_key": agent_key, **safe_meta},
        )
    return ev


def ensure_governance_state(db: Session, agent_key: str) -> AgentGovernanceState:
    if agent_key not in AGENT_REGISTRY:
        raise GovernanceError(f"Unknown agent_key '{agent_key}'.")
    st = db.query(AgentGovernanceState).filter(AgentGovernanceState.agent_key == agent_key).first()
    if not st:
        ensure_agents_seeded(db)
        st = AgentGovernanceState(
            agent_key=agent_key,
            lifecycle_status="ACTIVE",
            restrictions_json={},
            reason="Initial default lifecycle state.",
            policy_version=POLICY_VERSION,
            version=1,
        )
        try:
            db.add(st)
            db.commit()
            db.refresh(st)
        except IntegrityError:
            db.rollback()
            st = db.query(AgentGovernanceState).filter(AgentGovernanceState.agent_key == agent_key).one()
    return st


def is_agent_governance_allowed(
    db: Session,
    agent_key: str,
    *,
    required_capabilities: Optional[list[str]] = None,
) -> tuple[bool, Optional[str]]:
    """
    Non-throwing check used by planner, delegation, and runtime.
    Returns `(allowed, blocking_reason)`.
    Never creates rows on hot read paths if table already has no entry (defaults ACTIVE).
    """
    st = db.query(AgentGovernanceState).filter(AgentGovernanceState.agent_key == agent_key).first()
    if not st:
        return True, None
    status = st.lifecycle_status
    if status in ("SUSPENDED", "RETIRED"):
        return False, f"Agent '{agent_key}' is {status} by governance policy."
    if status == "RESTRICTED":
        restrictions = st.restrictions_json or {}
        if restrictions.get("block_orchestration"):
            return False, f"Agent '{agent_key}' is RESTRICTED from orchestration tasks."
        allowed_caps = restrictions.get("allowed_capabilities")
        if isinstance(allowed_caps, list) and required_capabilities:
            req_set = set(required_capabilities)
            if not req_set.issubset(set(allowed_caps)):
                return False, f"Agent '{agent_key}' is RESTRICTED; required capabilities {sorted(req_set)} exceed allowlist."
        blocked_caps = set(restrictions.get("blocked_capabilities") or [])
        if blocked_caps and required_capabilities and blocked_caps.intersection(required_capabilities):
            return False, f"Agent '{agent_key}' is RESTRICTED from capability {sorted(blocked_caps.intersection(required_capabilities))}."
    return True, None


def assert_agent_governance_allowed(
    db: Session,
    agent_key: str,
    *,
    required_capabilities: Optional[list[str]] = None,
    block_delegation: bool = False,
) -> None:
    ok, reason = is_agent_governance_allowed(db, agent_key, required_capabilities=required_capabilities)
    if not ok:
        raise GovernanceConflictError(reason or f"Agent '{agent_key}' blocked by governance.")
    if block_delegation:
        st = db.query(AgentGovernanceState).filter(AgentGovernanceState.agent_key == agent_key).first()
        if st and st.lifecycle_status == "RESTRICTED" and (st.restrictions_json or {}).get("block_delegation"):
            raise GovernanceConflictError(f"Agent '{agent_key}' is RESTRICTED from delegation.")


def _invalidate_queued_tasks(db: Session, agent_key: str, new_status: str) -> int:
    if new_status not in ("SUSPENDED", "RETIRED"):
        return 0
    queued = (
        db.query(OrchestrationTask)
        .filter(
            OrchestrationTask.assigned_agent_key == agent_key,
            OrchestrationTask.status == "PENDING",
        )
        .all()
    )
    for t in queued:
        t.status = "CANCELLED"
        t.error_summary = f"Cancelled due to governance transition to {new_status}."
    return len(queued)


def _apply_transition(
    db: Session,
    *,
    agent_key: str,
    target_status: str,
    restrictions: Optional[dict[str, Any]],
    reason: str,
    actor: User,
) -> tuple[AgentGovernanceState, int]:
    target = target_status.upper()
    if target not in GOVERNANCE_STATES:
        raise GovernanceError(f"Invalid lifecycle_status '{target_status}'.")
    st_q = db.query(AgentGovernanceState).filter(AgentGovernanceState.agent_key == agent_key)
    if db.get_bind().dialect.name == "postgresql":
        st_q = st_q.with_for_update()
    st = st_q.first()
    if not st:
        st = ensure_governance_state(db, agent_key)

    prev = st.lifecycle_status
    if target == prev and restrictions is None:
        raise GovernanceConflictError(f"Agent '{agent_key}' is already in state '{prev}'.")
    if target != prev and target not in ALLOWED_TRANSITIONS.get(prev, frozenset()):
        raise GovernanceConflictError(f"Illegal governance transition: '{prev}' -> '{target}'.")

    st.lifecycle_status = target
    if restrictions is not None:
        st.restrictions_json = redact_intelligence_data(restrictions)
    elif target == "ACTIVE":
        st.restrictions_json = {}
    st.reason = reason[:1000]
    st.policy_version = POLICY_VERSION
    st.version += 1
    st.updated_by_user_id = actor.id
    st.updated_by_email = actor.email

    cancelled_tasks = _invalidate_queued_tasks(db, agent_key, target)
    log_governance_audit(
        db,
        agent_key=agent_key,
        event_type=f"governance.status.{target.lower()}",
        actor=actor,
        from_state=prev,
        to_state=target,
        reason=reason,
        metadata={"restrictions": st.restrictions_json, "cancelled_queued_tasks": cancelled_tasks},
        mirror_entity_id=st.id,
    )
    db.commit()
    db.refresh(st)
    broker.publish(
        "governance.status_changed",
        {
            "agent_key": agent_key,
            "from_state": prev,
            "to_state": target,
            "cancelled_queued_tasks": cancelled_tasks,
        },
        outlet_id=None,
        source="agent_governance",
    )
    return st, cancelled_tasks


def update_governance_status_direct(
    db: Session,
    *,
    agent_key: str,
    target_status: str,
    reason: str,
    actor: User,
    restrictions: Optional[dict[str, Any]] = None,
) -> tuple[AgentGovernanceState, int]:
    """Direct transition for non-critical states (ACTIVE/MONITORED/RESTRICTED). SUSPENDED/RETIRED require approval!"""
    if (actor.role.name if actor.role else "") != "admin":
        raise GovernancePermissionError("Only admin may change agent governance status.")
    target = (target_status or "").strip().upper()
    if target in APPROVAL_REQUIRED_TARGETS:
        raise GovernanceError(
            f"Transition to '{target}' requires formal human approval workflow via /governance/requests."
        )
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 5:
        raise GovernanceError("Governance reason must be at least 5 characters.")
    ensure_governance_state(db, agent_key)
    return _apply_transition(
        db,
        agent_key=agent_key,
        target_status=target,
        restrictions=restrictions,
        reason=clean_reason,
        actor=actor,
    )


def request_governance_transition(
    db: Session,
    *,
    agent_key: str,
    requested_status: str,
    reason: str,
    requester: User,
    outlet_id: Optional[int] = None,
    restrictions: Optional[dict[str, Any]] = None,
    evidence_refs: Optional[list[dict[str, Any]]] = None,
) -> AgentGovernanceRequest:
    role_name = requester.role.name if requester.role else ""
    if role_name not in ("admin", "regional_manager"):
        raise GovernancePermissionError("Only admin or regional_manager may request governance transitions.")
    target = (requested_status or "").strip().upper()
    if target not in GOVERNANCE_STATES:
        raise GovernanceError(f"Invalid requested_status '{requested_status}'.")
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 5:
        raise GovernanceError("Governance request reason must be at least 5 characters.")

    st = ensure_governance_state(db, agent_key)
    if target != st.lifecycle_status and target not in ALLOWED_TRANSITIONS.get(st.lifecycle_status, frozenset()):
        raise GovernanceConflictError(
            f"Illegal governance transition requested: '{st.lifecycle_status}' -> '{target}'."
        )

    req = AgentGovernanceRequest(
        request_uid=uuid.uuid4().hex,
        agent_key=agent_key,
        outlet_id=outlet_id,
        current_status=st.lifecycle_status,
        requested_status=target,
        restrictions_json=redact_intelligence_data(restrictions or {}),
        reason=clean_reason[:1000],
        evidence_refs_json=redact_intelligence_data(evidence_refs or []),
        status="PENDING_APPROVAL",
        requested_by_user_id=requester.id,
        requested_by_email=requester.email,
    )
    db.add(req)
    db.flush()
    log_governance_audit(
        db,
        agent_key=agent_key,
        outlet_id=outlet_id,
        event_type="governance.request.created",
        actor=requester,
        from_state=st.lifecycle_status,
        to_state=target,
        reason=clean_reason,
        metadata={"request_uid": req.request_uid},
        mirror_entity_id=req.id,
    )
    db.commit()
    db.refresh(req)
    broker.publish(
        "governance.request_created",
        {"request_uid": req.request_uid, "agent_key": agent_key, "requested_status": target},
        outlet_id=outlet_id,
        source="agent_governance",
    )
    return req


def approve_governance_request(
    db: Session,
    *,
    request_uid: str,
    approver: User,
    reason: str,
) -> tuple[AgentGovernanceRequest, AgentGovernanceState, int]:
    if (approver.role.name if approver.role else "") != "admin":
        raise GovernancePermissionError("Only admin may approve agent governance requests.")
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 5:
        raise GovernanceError("Approval decision reason must be at least 5 characters.")

    rq = db.query(AgentGovernanceRequest).filter(AgentGovernanceRequest.request_uid == request_uid)
    if db.get_bind().dialect.name == "postgresql":
        rq = rq.with_for_update()
    req = rq.first()
    if not req:
        raise GovernanceError("Governance request not found.")
    if req.status != "PENDING_APPROVAL":
        raise GovernanceConflictError(f"Governance request already decided (status='{req.status}').")
    if req.requested_by_user_id is not None and req.requested_by_user_id == approver.id:
        raise GovernancePermissionError(
            "Self-approval is blocked: requester cannot approve their own governance transition."
        )

    st, cancelled_tasks = _apply_transition(
        db,
        agent_key=req.agent_key,
        target_status=req.requested_status,
        restrictions=req.restrictions_json if req.restrictions_json else None,
        reason=clean_reason,
        actor=approver,
    )
    req.status = "APPROVED"
    req.decided_by_user_id = approver.id
    req.decided_by_email = approver.email
    req.decision_reason = clean_reason[:1000]
    req.decided_at = datetime.now(timezone.utc)
    log_governance_audit(
        db,
        agent_key=req.agent_key,
        outlet_id=req.outlet_id,
        event_type="governance.request.approved",
        actor=approver,
        from_state=req.current_status,
        to_state=req.requested_status,
        reason=clean_reason,
        metadata={"request_uid": req.request_uid, "cancelled_queued_tasks": cancelled_tasks},
        mirror_entity_id=req.id,
    )
    db.commit()
    db.refresh(req)
    return req, st, cancelled_tasks


def reject_governance_request(
    db: Session,
    *,
    request_uid: str,
    reviewer: User,
    reason: str,
) -> AgentGovernanceRequest:
    if (reviewer.role.name if reviewer.role else "") != "admin":
        raise GovernancePermissionError("Only admin may reject agent governance requests.")
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 5:
        raise GovernanceError("Rejection reason must be at least 5 characters.")

    rq = db.query(AgentGovernanceRequest).filter(AgentGovernanceRequest.request_uid == request_uid)
    if db.get_bind().dialect.name == "postgresql":
        rq = rq.with_for_update()
    req = rq.first()
    if not req:
        raise GovernanceError("Governance request not found.")
    if req.status != "PENDING_APPROVAL":
        raise GovernanceConflictError(f"Governance request already decided (status='{req.status}').")

    req.status = "REJECTED"
    req.decided_by_user_id = reviewer.id
    req.decided_by_email = reviewer.email
    req.decision_reason = clean_reason[:1000]
    req.decided_at = datetime.now(timezone.utc)
    log_governance_audit(
        db,
        agent_key=req.agent_key,
        outlet_id=req.outlet_id,
        event_type="governance.request.rejected",
        actor=reviewer,
        from_state="PENDING_APPROVAL",
        to_state="REJECTED",
        reason=clean_reason,
        metadata={"request_uid": req.request_uid},
        mirror_entity_id=req.id,
    )
    db.commit()
    db.refresh(req)
    return req
