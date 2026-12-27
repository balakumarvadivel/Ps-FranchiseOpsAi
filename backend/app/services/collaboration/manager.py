"""
Central Collaboration Manager (controlled mediator for agent delegation,
shared context, structured communication, finding validation, and aggregation).

ZERO direct operational business mutations.
ZERO unrestricted direct agent-to-agent calls.
"""
import concurrent.futures
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.models.collaboration import (
    AgentCollaboration,
    AgentCollaborativeFinding,
    AgentDelegation,
    AgentSharedContext,
)
from app.models.orchestration import OrchestrationRun, OrchestrationTask
from app.models.user import User
from app.services.audit_trail import record_audit_event
from app.services.collaboration.aggregator import (
    aggregate_collaboration,
    compute_evidence_fingerprint,
)
from app.services.collaboration.context import (
    ContextValidationError,
    create_shared_context,
)
from app.services.collaboration.lifecycle import (
    DelegationLifecycleError,
    TERMINAL_DELEGATION_STATES,
    validate_delegation_transition,
)
from app.services.collaboration.policies import (
    DelegationPolicyError,
    ensure_delegation_policies_seeded,
    validate_delegation_policy,
)
from app.services.collaboration.protocol import ProtocolError, record_message
from app.services.intelligence.context import redact_intelligence_data
from app.services.orchestration.execution_manager import default_agent_executor
from app.services.orchestration.state_machine import TERMINAL_STATES as RUN_TERMINAL_STATES
from app.services.orchestration.validator import (
    VALID_SEVERITIES,
    VALID_SIGNAL_DIRECTIONS,
)
from app.services.realtime import broker

VALID_FINDING_TYPES: frozenset[str] = frozenset({
    "fact",
    "prediction",
    "recommendation",
    "observation",
})


class CollaborationError(ValueError):
    """Validation or policy error (HTTP 400)."""


class CollaborationConflictError(CollaborationError):
    """State/concurrency conflict error (HTTP 409)."""


def ensure_collaboration_for_run(db: Session, run: OrchestrationRun) -> tuple[AgentCollaboration, bool]:
    existing = db.query(AgentCollaboration).filter(AgentCollaboration.run_id == run.id).first()
    if existing:
        return existing, False
    collab = AgentCollaboration(
        collaboration_uid=uuid.uuid4().hex,
        run_id=run.id,
        outlet_id=run.outlet_id,
        objective=run.objective,
        status="CREATED",
    )
    try:
        db.add(collab)
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.query(AgentCollaboration).filter(AgentCollaboration.run_id == run.id).first()
        if existing:
            return existing, False
        raise
    return collab, True


def request_delegation(
    db: Session,
    *,
    run: OrchestrationRun,
    requester_user: User,
    requesting_agent_key: str,
    target_agent_key: str,
    purpose: str,
    requested_capability: str,
    parent_task_id: Optional[int] = None,
    parent_delegation_uid: Optional[str] = None,
    outlet_id: Optional[int] = None,
    priority: int = 50,
    timeout_seconds: Optional[int] = None,
    max_retries: Optional[int] = None,
    shared_context_facts: Optional[dict[str, Any]] = None,
    evidence_refs: Optional[list[dict[str, Any]]] = None,
    recommendation_refs: Optional[list[dict[str, Any]]] = None,
    inputs: Optional[dict[str, Any]] = None,
    idempotency_key: Optional[str] = None,
) -> tuple[AgentDelegation, bool]:
    """Creates a policy-validated delegation request + shared context + protocol message."""
    ensure_delegation_policies_seeded(db)
    norm_idem = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    if norm_idem:
        existing = db.query(AgentDelegation).filter(AgentDelegation.idempotency_key == norm_idem).first()
        if existing:
            if existing.run_id != run.id:
                raise CollaborationConflictError("Idempotency key already used for a different run.")
            return existing, False

    if run.status in ("CANCELLED", "FAILED"):
        raise CollaborationConflictError(
            f"Cannot delegate work under orchestration run in state '{run.status}'."
        )

    eff_outlet_id = outlet_id if outlet_id is not None else run.outlet_id
    if run.outlet_id is not None and eff_outlet_id is not None and int(eff_outlet_id) != int(run.outlet_id):
        raise CollaborationError("Cross-outlet delegation is forbidden.")

    parent_deleg: Optional[AgentDelegation] = None
    depth = 1
    if parent_delegation_uid:
        parent_deleg = db.query(AgentDelegation).filter(
            AgentDelegation.delegation_uid == parent_delegation_uid.strip(),
            AgentDelegation.run_id == run.id,
        ).first()
        if not parent_deleg:
            raise CollaborationError(f"Parent delegation '{parent_delegation_uid}' not found in this run.")
        depth = int(parent_deleg.depth) + 1

    if parent_task_id is not None:
        p_task = db.query(OrchestrationTask).filter(
            OrchestrationTask.id == parent_task_id,
            OrchestrationTask.run_id == run.id,
        ).first()
        if not p_task:
            raise CollaborationError("Parent task not found in this orchestration run.")

    # Enforce Phase 7.6 governance lifecycle for BOTH requesting and target agents
    from app.services.governance_eval.lifecycle import (
        GovernanceConflictError,
        assert_agent_governance_allowed,
    )
    try:
        assert_agent_governance_allowed(db, requesting_agent_key, block_delegation=True)
        assert_agent_governance_allowed(
            db,
            target_agent_key,
            required_capabilities=[requested_capability] if requested_capability else None,
            block_delegation=True,
        )
    except GovernanceConflictError as exc:
        raise CollaborationConflictError(str(exc)) from exc

    try:
        policy = validate_delegation_policy(
            db,
            run_id=run.id,
            requesting_agent_key=requesting_agent_key,
            target_agent_key=target_agent_key,
            requested_capability=requested_capability,
            depth=depth,
            parent_delegation=parent_deleg,
        )
    except DelegationPolicyError as exc:
        raise CollaborationError(str(exc)) from exc

    collab, collab_created = ensure_collaboration_for_run(db, run)
    if collab.status == "CREATED":
        collab.status = "ACTIVE"

    try:
        ctx = create_shared_context(
            db,
            collaboration=collab,
            owner_agent_key=requesting_agent_key,
            approved_facts=shared_context_facts,
            evidence_refs=evidence_refs,
            source_task_ids=[parent_task_id] if parent_task_id else [],
            recommendation_refs=recommendation_refs,
        )
    except ContextValidationError as exc:
        raise CollaborationError(str(exc)) from exc

    eff_timeout = min(int(policy.timeout_seconds), max(1, int(timeout_seconds or policy.timeout_seconds)))
    eff_retries = min(int(policy.max_retries), max(0, int(max_retries if max_retries is not None else policy.max_retries)))

    deleg = AgentDelegation(
        delegation_uid=uuid.uuid4().hex,
        collaboration_id=collab.id,
        run_id=run.id,
        parent_task_id=parent_task_id,
        parent_delegation_id=parent_deleg.id if parent_deleg else None,
        requesting_agent_key=requesting_agent_key,
        target_agent_key=target_agent_key,
        purpose=purpose.strip()[:1000],
        requested_capability=requested_capability.strip()[:80],
        context_id=ctx.id,
        outlet_id=eff_outlet_id,
        priority=max(1, min(100, int(priority))),
        depth=depth,
        max_depth=int(policy.max_depth),
        timeout_seconds=eff_timeout,
        max_retries=eff_retries,
        attempt_count=0,
        status="REQUESTED",
        idempotency_key=norm_idem,
        inputs_json=redact_intelligence_data(inputs or {}),
        requested_by_user_id=requester_user.id,
    )
    try:
        db.add(deleg)
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        if norm_idem:
            existing = db.query(AgentDelegation).filter(AgentDelegation.idempotency_key == norm_idem).first()
            if existing:
                return existing, False
        raise CollaborationConflictError("Duplicate delegation rejected.") from exc

    record_message(
        db,
        delegation=deleg,
        correlation_id=run.correlation_id,
        sender_agent_key=requesting_agent_key,
        receiver_agent_key=target_agent_key,
        message_type="DELEGATION_REQUEST",
        payload={
            "purpose": deleg.purpose,
            "requested_capability": deleg.requested_capability,
            "context_uid": ctx.context_uid,
            "context_version": ctx.version,
            "depth": depth,
        },
        idempotency_key=f"deleg:{deleg.delegation_uid}:request",
    )

    aggregate_collaboration(db, collab, run)
    record_audit_event(
        db,
        entity_type="agent_delegation",
        entity_id=deleg.id,
        event_name="delegation.requested",
        actor_type="user",
        actor_label=f"user:{requester_user.email}",
        actor_user_id=requester_user.id,
        outlet_id=eff_outlet_id,
        correlation_id=run.correlation_id,
        from_state="CREATED",
        to_state="REQUESTED",
        reason=deleg.purpose,
        metadata={
            "run_uid": run.run_uid,
            "delegation_uid": deleg.delegation_uid,
            "requesting_agent": requesting_agent_key,
            "target_agent": target_agent_key,
            "capability": requested_capability,
            "depth": depth,
        },
    )
    db.commit()
    db.refresh(deleg)

    if collab_created:
        broker.publish(
            "collaboration.created",
            {"run_uid": run.run_uid, "collaboration_uid": collab.collaboration_uid},
            outlet_id=run.outlet_id, source="collaboration_manager", correlation_id=run.correlation_id,
        )
    broker.publish(
        "delegation.requested",
        {
            "run_uid": run.run_uid,
            "delegation_uid": deleg.delegation_uid,
            "requesting_agent_key": requesting_agent_key,
            "target_agent_key": target_agent_key,
            "requested_capability": requested_capability,
            "status": deleg.status,
            "depth": depth,
        },
        outlet_id=eff_outlet_id, source="collaboration_manager", correlation_id=run.correlation_id,
    )
    return deleg, True


def _validate_and_store_finding(
    db: Session,
    *,
    delegation: AgentDelegation,
    collab: AgentCollaboration,
    run: OrchestrationRun,
    originating_agent_key: str,
    finding_type: str,
    signal_direction: str,
    severity: str,
    summary: str,
    evidence_refs: list[dict[str, Any]],
    data_timestamp: Optional[datetime] = None,
    confidence: Optional[float] = None,
    structured_data: Optional[dict[str, Any]] = None,
) -> AgentCollaborativeFinding:
    errors: list[str] = []
    if originating_agent_key != delegation.target_agent_key and originating_agent_key != delegation.requesting_agent_key:
        errors.append(f"Agent '{originating_agent_key}' is not authorized on this delegation.")
    f_type = (finding_type or "").strip().lower()
    if f_type not in VALID_FINDING_TYPES:
        errors.append(f"Invalid finding_type '{finding_type}'.")
    sig = (signal_direction or "neutral").strip().lower()
    if sig not in VALID_SIGNAL_DIRECTIONS:
        errors.append(f"Invalid signal_direction '{signal_direction}'.")
    sev = (severity or "info").strip().lower()
    if sev not in VALID_SEVERITIES:
        errors.append(f"Invalid severity '{severity}'.")
    clean_sum = (summary or "").strip()
    if len(clean_sum) < 3:
        errors.append("Finding summary must be at least 3 characters.")
    if confidence is not None and (confidence < 0 or confidence > 100):
        errors.append(f"Confidence {confidence} out of bounds [0, 100].")

    safe_refs = redact_intelligence_data(evidence_refs or [])
    if not isinstance(safe_refs, list):
        errors.append("evidence_refs must be a list.")
        safe_refs = []

    fp = compute_evidence_fingerprint(safe_refs)
    # Check duplicate underlying evidence across OTHER findings in the same collaboration
    existing_same_fp = db.query(AgentCollaborativeFinding).filter(
        AgentCollaborativeFinding.collaboration_id == collab.id,
        AgentCollaborativeFinding.evidence_fingerprint == fp,
        AgentCollaborativeFinding.validation_status == "VALID",
    ).first()
    is_dup = existing_same_fp is not None and len(safe_refs) > 0

    ts = data_timestamp or datetime.now(timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)

    finding = AgentCollaborativeFinding(
        finding_uid=uuid.uuid4().hex,
        collaboration_id=collab.id,
        delegation_id=delegation.id,
        run_id=run.id,
        source_task_id=delegation.parent_task_id,
        originating_agent_key=originating_agent_key,
        outlet_id=delegation.outlet_id,
        finding_type=f_type if f_type in VALID_FINDING_TYPES else "observation",
        signal_direction=sig if sig in VALID_SIGNAL_DIRECTIONS else "neutral",
        severity=sev if sev in VALID_SEVERITIES else "info",
        summary=clean_sum[:2000] if clean_sum else "Invalid finding",
        evidence_refs_json=safe_refs,
        evidence_fingerprint=fp,
        is_duplicate_evidence=is_dup,
        corroboration_independent=not is_dup,
        data_timestamp=ts,
        confidence=round(float(confidence), 2) if (confidence is not None and 0 <= confidence <= 100) else None,
        validation_status="VALID" if not errors else "REJECTED",
        validation_errors_json=errors,
        structured_data_json=redact_intelligence_data(structured_data or {}),
    )
    db.add(finding)
    db.flush()
    return finding


def accept_delegation(
    db: Session,
    *,
    delegation: AgentDelegation,
    run: OrchestrationRun,
    actor_user: User,
    execute_now: bool = True,
    allowed_outlet_ids: Optional[list[int]] = None,
    executor_fn: Optional[Callable[..., dict[str, Any]]] = None,
) -> AgentDelegation:
    if delegation.status in TERMINAL_DELEGATION_STATES:
        raise CollaborationConflictError(
            f"Cannot accept delegation in terminal state '{delegation.status}'."
        )
    try:
        validate_delegation_transition(delegation.status, "ACCEPTED")
    except DelegationLifecycleError as exc:
        raise CollaborationConflictError(str(exc)) from exc

    collab = db.query(AgentCollaboration).filter(AgentCollaboration.id == delegation.collaboration_id).first()
    delegation.status = "ACCEPTED"
    record_message(
        db,
        delegation=delegation,
        correlation_id=run.correlation_id,
        sender_agent_key=delegation.target_agent_key,
        receiver_agent_key=delegation.requesting_agent_key,
        message_type="DELEGATION_ACCEPTED",
        payload={"accepted_by_user": actor_user.email},
        idempotency_key=f"deleg:{delegation.delegation_uid}:accepted",
    )
    db.commit()
    broker.publish(
        "delegation.accepted",
        {"run_uid": run.run_uid, "delegation_uid": delegation.delegation_uid, "target_agent_key": delegation.target_agent_key},
        outlet_id=delegation.outlet_id, source="collaboration_manager", correlation_id=run.correlation_id,
    )

    if not execute_now:
        db.refresh(delegation)
        return delegation

    # Execute bounded read-only subtask using existing Phase 7.1 runner
    delegation.status = "RUNNING"
    delegation.started_at = datetime.now(timezone.utc)
    delegation.attempt_count = 1
    db.commit()
    broker.publish(
        "delegation.started",
        {"run_uid": run.run_uid, "delegation_uid": delegation.delegation_uid},
        outlet_id=delegation.outlet_id, source="collaboration_manager", correlation_id=run.correlation_id,
    )

    fn = executor_fn or default_agent_executor
    session_factory = sessionmaker(bind=db.get_bind(), autocommit=False, autoflush=False)
    synth_task = OrchestrationTask(
        id=delegation.parent_task_id or 0,
        task_uid=f"deleg_{delegation.delegation_uid[:12]}",
        run_id=run.id,
        task_key=f"deleg_{delegation.delegation_uid[:8]}",
        title=delegation.purpose[:200],
        task_type=delegation.requested_capability,
        assigned_agent_key=delegation.target_agent_key,
        outlet_id=delegation.outlet_id,
        timeout_seconds=delegation.timeout_seconds,
        max_retries=delegation.max_retries,
    )

    def _run_subtask() -> dict[str, Any]:
        w_db = session_factory()
        try:
            ctx = {"allowed_outlet_ids": allowed_outlet_ids, "upstream_results": []}
            return fn(w_db, synth_task, ctx, threading.Event())
        finally:
            w_db.rollback()
            w_db.close()

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        raw_out = pool.submit(_run_subtask).result(timeout=max(0.05, float(delegation.timeout_seconds)))
    except concurrent.futures.TimeoutError:
        delegation.status = "TIMED_OUT"
        delegation.error_message = f"Delegation timed out after {delegation.timeout_seconds}s."
        delegation.completed_at = datetime.now(timezone.utc)
        record_message(
            db, delegation=delegation, correlation_id=run.correlation_id,
            sender_agent_key=delegation.target_agent_key, receiver_agent_key=delegation.requesting_agent_key,
            message_type="DELEGATION_FAILED", payload={"error": delegation.error_message},
        )
        aggregate_collaboration(db, collab, run)
        db.commit()
        broker.publish(
            "delegation.failed",
            {"run_uid": run.run_uid, "delegation_uid": delegation.delegation_uid, "status": "TIMED_OUT"},
            outlet_id=delegation.outlet_id, source="collaboration_manager", correlation_id=run.correlation_id,
        )
        db.refresh(delegation)
        return delegation
    except Exception as exc:
        delegation.status = "FAILED"
        delegation.error_message = f"{type(exc).__name__}: {exc}"
        delegation.completed_at = datetime.now(timezone.utc)
        record_message(
            db, delegation=delegation, correlation_id=run.correlation_id,
            sender_agent_key=delegation.target_agent_key, receiver_agent_key=delegation.requesting_agent_key,
            message_type="DELEGATION_FAILED", payload={"error": delegation.error_message},
        )
        aggregate_collaboration(db, collab, run)
        db.commit()
        broker.publish(
            "delegation.failed",
            {"run_uid": run.run_uid, "delegation_uid": delegation.delegation_uid, "status": "FAILED"},
            outlet_id=delegation.outlet_id, source="collaboration_manager", correlation_id=run.correlation_id,
        )
        db.refresh(delegation)
        return delegation
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    delegation.status = "FINDINGS_SUBMITTED"
    finding = _validate_and_store_finding(
        db,
        delegation=delegation,
        collab=collab,
        run=run,
        originating_agent_key=delegation.target_agent_key,
        finding_type=str(raw_out.get("result_kind", "fact")),
        signal_direction=str(raw_out.get("signal_direction", "neutral")),
        severity=str(raw_out.get("severity", "info")),
        summary=str(raw_out.get("summary", "")),
        evidence_refs=list(raw_out.get("evidence_refs") or []),
        confidence=raw_out.get("confidence"),
        structured_data=raw_out.get("data") if isinstance(raw_out.get("data"), dict) else {},
    )
    record_message(
        db, delegation=delegation, correlation_id=run.correlation_id,
        sender_agent_key=delegation.target_agent_key, receiver_agent_key=delegation.requesting_agent_key,
        message_type="FINDING_SUBMITTED",
        payload={"finding_uid": finding.finding_uid, "validation_status": finding.validation_status, "signal_direction": finding.signal_direction},
    )
    if finding.validation_status == "VALID":
        delegation.status = "COMPLETED"
        delegation.result_summary_json = {
            "finding_uid": finding.finding_uid,
            "summary": finding.summary,
            "signal_direction": finding.signal_direction,
            "is_duplicate_evidence": bool(finding.is_duplicate_evidence),
        }
        record_message(
            db, delegation=delegation, correlation_id=run.correlation_id,
            sender_agent_key=delegation.requesting_agent_key, receiver_agent_key=delegation.target_agent_key,
            message_type="DELEGATION_COMPLETED",
            payload={"finding_uid": finding.finding_uid},
        )
    else:
        delegation.status = "FAILED"
        delegation.error_message = f"Finding validation failed: {'; '.join(finding.validation_errors_json or [])}"

    delegation.completed_at = datetime.now(timezone.utc)
    aggregate_collaboration(db, collab, run)
    record_audit_event(
        db, entity_type="agent_delegation", entity_id=delegation.id,
        event_name=f"delegation.{delegation.status.lower()}",
        actor_type="user", actor_label=f"user:{actor_user.email}", actor_user_id=actor_user.id,
        outlet_id=delegation.outlet_id, correlation_id=run.correlation_id,
        from_state="RUNNING", to_state=delegation.status,
        metadata={"delegation_uid": delegation.delegation_uid, "finding_uid": finding.finding_uid},
    )
    db.commit()
    db.refresh(delegation)
    broker.publish(
        "collaboration.finding_submitted",
        {"run_uid": run.run_uid, "delegation_uid": delegation.delegation_uid, "finding_uid": finding.finding_uid},
        outlet_id=delegation.outlet_id, source="collaboration_manager", correlation_id=run.correlation_id,
    )
    broker.publish(
        "delegation.completed" if delegation.status == "COMPLETED" else "delegation.failed",
        {"run_uid": run.run_uid, "delegation_uid": delegation.delegation_uid, "status": delegation.status},
        outlet_id=delegation.outlet_id, source="collaboration_manager", correlation_id=run.correlation_id,
    )
    return delegation


def reject_delegation(
    db: Session,
    *,
    delegation: AgentDelegation,
    run: OrchestrationRun,
    actor_user: User,
    reason: str,
) -> AgentDelegation:
    try:
        validate_delegation_transition(delegation.status, "REJECTED")
    except DelegationLifecycleError as exc:
        raise CollaborationConflictError(str(exc)) from exc

    clean_reason = (reason or "").strip()
    if len(clean_reason) < 3:
        raise CollaborationError("Rejection reason must be at least 3 characters.")

    collab = db.query(AgentCollaboration).filter(AgentCollaboration.id == delegation.collaboration_id).first()
    prev = delegation.status
    delegation.status = "REJECTED"
    delegation.rejection_reason = clean_reason
    delegation.completed_at = datetime.now(timezone.utc)
    record_message(
        db, delegation=delegation, correlation_id=run.correlation_id,
        sender_agent_key=delegation.target_agent_key, receiver_agent_key=delegation.requesting_agent_key,
        message_type="DELEGATION_REJECTED", payload={"reason": clean_reason},
    )
    aggregate_collaboration(db, collab, run)
    record_audit_event(
        db, entity_type="agent_delegation", entity_id=delegation.id,
        event_name="delegation.rejected", actor_type="user", actor_label=f"user:{actor_user.email}",
        actor_user_id=actor_user.id, outlet_id=delegation.outlet_id, correlation_id=run.correlation_id,
        from_state=prev, to_state="REJECTED", reason=clean_reason,
    )
    db.commit()
    db.refresh(delegation)
    return delegation


def submit_delegation_finding(
    db: Session,
    *,
    delegation: AgentDelegation,
    run: OrchestrationRun,
    actor_user: User,
    originating_agent_key: str,
    finding_type: str,
    signal_direction: str,
    severity: str,
    summary: str,
    evidence_refs: list[dict[str, Any]],
    confidence: Optional[float] = None,
    structured_data: Optional[dict[str, Any]] = None,
) -> AgentCollaborativeFinding:
    if delegation.status in TERMINAL_DELEGATION_STATES:
        raise CollaborationConflictError(f"Cannot submit findings for delegation in terminal state '{delegation.status}'.")
    if originating_agent_key not in (delegation.target_agent_key, delegation.requesting_agent_key):
        raise CollaborationError("Originating agent is not authorized on this delegation.")

    collab = db.query(AgentCollaboration).filter(AgentCollaboration.id == delegation.collaboration_id).first()
    finding = _validate_and_store_finding(
        db, delegation=delegation, collab=collab, run=run,
        originating_agent_key=originating_agent_key,
        finding_type=finding_type, signal_direction=signal_direction,
        severity=severity, summary=summary, evidence_refs=evidence_refs,
        confidence=confidence, structured_data=structured_data,
    )
    if finding.validation_status == "VALID":
        delegation.status = "FINDINGS_SUBMITTED"
        record_message(
            db, delegation=delegation, correlation_id=run.correlation_id,
            sender_agent_key=originating_agent_key,
            receiver_agent_key=delegation.requesting_agent_key if originating_agent_key == delegation.target_agent_key else delegation.target_agent_key,
            message_type="FINDING_SUBMITTED",
            payload={"finding_uid": finding.finding_uid, "signal_direction": finding.signal_direction},
        )
    aggregate_collaboration(db, collab, run)
    db.commit()
    db.refresh(finding)
    broker.publish(
        "collaboration.finding_submitted",
        {"run_uid": run.run_uid, "delegation_uid": delegation.delegation_uid, "finding_uid": finding.finding_uid},
        outlet_id=delegation.outlet_id, source="collaboration_manager", correlation_id=run.correlation_id,
    )
    return finding
