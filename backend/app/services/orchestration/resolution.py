"""
Module 7, Phase 7.2 — Human Conflict Resolution & Controlled Reanalysis Engine.

Security guarantees:
- Reviewer identity ALWAYS comes from the authenticated `User` object (JWT).
- Only unresolved conflicts (`DETECTED` / `NEEDS_HUMAN_REVIEW`) may be resolved.
- Transaction-safe row locking (`FOR UPDATE` on PostgreSQL) prevents duplicate
  or contradictory concurrent resolutions.
- Selected `result_uid` must belong to `conflict.involved_result_uids_json`.
- Meaningful reason required (min 5 chars).
- Original agent results and conflicts are ALWAYS preserved verbatim.
- Conflict resolution NEVER approves or executes any operational action.
- Reanalysis enforces bounded attempts and recursion depth, creating a new
  traceable `OrchestrationRun` linked to the original run and conflict.
"""
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.orchestration import (
    OrchestrationConflict,
    OrchestrationConflictResolution,
    OrchestrationReanalysisRequest,
    OrchestrationResult,
    OrchestrationRun,
    OrchestrationTask,
)
from app.models.user import User
from app.services.audit_trail import record_audit_event
from app.services.orchestration.coordinator import OrchestrationCoordinator
from app.services.orchestration.state_machine import transition_run
from app.services.realtime import broker, sanitize_payload

VALID_DECISION_TYPES: frozenset[str] = frozenset({
    "ACCEPT_AGENT_RESULT",
    "REJECT_AGENT_RESULT",
    "SELECT_PREFERRED_RESULT",
    "REQUEST_REANALYSIS",
    "MARK_UNRESOLVED",
})

UNRESOLVED_CONFLICT_STATUSES: frozenset[str] = frozenset({
    "DETECTED",
    "NEEDS_HUMAN_REVIEW",
})

MAX_REANALYSIS_ATTEMPTS_PER_CONFLICT = 2
MAX_REANALYSIS_DEPTH = 2


class ResolutionError(ValueError):
    """Validation error (HTTP 400)."""


class ResolutionConflictError(ResolutionError):
    """State/concurrency conflict error (HTTP 409)."""


def _lock_conflict(db: Session, conflict_id: int) -> OrchestrationConflict:
    q = db.query(OrchestrationConflict).filter(OrchestrationConflict.id == conflict_id)
    if db.get_bind().dialect.name == "postgresql":
        q = q.with_for_update()
    conflict = q.first()
    if not conflict:
        raise ResolutionError("Conflict not found.")
    return conflict


def _get_run_reanalysis_depth(run: OrchestrationRun) -> int:
    plan = run.execution_plan_json or {}
    meta = plan.get("reanalysis_metadata") or {}
    return int(meta.get("reanalysis_depth", 0))


def resolve_conflict(
    db: Session,
    *,
    run: OrchestrationRun,
    conflict_id: int,
    reviewer: User,
    decision_type: str,
    reason: str,
    selected_result_uid: Optional[str] = None,
    supporting_evidence: Optional[list[dict[str, Any]]] = None,
    idempotency_key: Optional[str] = None,
) -> tuple[OrchestrationConflictResolution, OrchestrationConflict, bool]:
    """
    Applies a human decision to an unresolved conflict transaction-safely.

    Returns `(resolution, conflict, created)` where `created=False` denotes
    an idempotent replay.
    """
    decision = (decision_type or "").strip().upper()
    if decision not in VALID_DECISION_TYPES:
        raise ResolutionError(f"Unsupported decision_type '{decision_type}'. Allowed: {sorted(VALID_DECISION_TYPES)}")

    clean_reason = (reason or "").strip()
    if len(clean_reason) < 5:
        raise ResolutionError("A meaningful reason (at least 5 characters) is required.")

    norm_idem = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    if norm_idem:
        existing = db.query(OrchestrationConflictResolution).filter(
            OrchestrationConflictResolution.idempotency_key == norm_idem
        ).first()
        if existing:
            if existing.conflict_id != conflict_id or existing.run_id != run.id:
                raise ResolutionConflictError("Idempotency key already used for a different conflict.")
            c_existing = db.query(OrchestrationConflict).filter(OrchestrationConflict.id == conflict_id).first()
            return existing, c_existing, False

    conflict = _lock_conflict(db, conflict_id)
    if conflict.run_id != run.id:
        raise ResolutionError("Conflict does not belong to this orchestration run.")

    if conflict.status not in UNRESOLVED_CONFLICT_STATUSES:
        raise ResolutionConflictError(
            f"Conflict is already in status '{conflict.status}' and cannot be resolved again."
        )

    involved_uids = list(conflict.involved_result_uids_json or [])
    needs_result_uid = decision in ("ACCEPT_AGENT_RESULT", "REJECT_AGENT_RESULT", "SELECT_PREFERRED_RESULT")
    selected_agent_key: Optional[str] = None
    norm_result_uid: Optional[str] = None

    if needs_result_uid:
        if not selected_result_uid or not selected_result_uid.strip():
            raise ResolutionError(f"Decision '{decision}' requires 'selected_result_uid'.")
        norm_result_uid = selected_result_uid.strip()
        if norm_result_uid not in involved_uids:
            raise ResolutionError(
                f"Selected result '{norm_result_uid}' does not belong to conflict '{conflict.conflict_uid}'."
            )
        res_obj = db.query(OrchestrationResult).filter(
            OrchestrationResult.result_uid == norm_result_uid,
            OrchestrationResult.run_id == run.id,
        ).first()
        if not res_obj:
            raise ResolutionError(f"Referenced result '{norm_result_uid}' not found.")
        selected_agent_key = res_obj.agent_key
    elif selected_result_uid and selected_result_uid.strip():
        norm_result_uid = selected_result_uid.strip()
        if norm_result_uid not in involved_uids:
            raise ResolutionError(
                f"Selected result '{norm_result_uid}' does not belong to conflict '{conflict.conflict_uid}'."
            )
        res_obj = db.query(OrchestrationResult).filter(
            OrchestrationResult.result_uid == norm_result_uid,
            OrchestrationResult.run_id == run.id,
        ).first()
        selected_agent_key = res_obj.agent_key if res_obj else None

    prev_status = conflict.status
    now = datetime.now(timezone.utc)
    if decision in ("ACCEPT_AGENT_RESULT", "SELECT_PREFERRED_RESULT"):
        new_status = "RESOLVED"
        conflict.winning_result_uid = norm_result_uid
        conflict.requires_human_review = False
        conflict.resolved_at = now
        conflict.resolution_strategy = f"human_{decision.lower()}"
        conflict.resolution_explanation = (
            f"Human reviewer ({reviewer.email}) selected '{selected_agent_key}' "
            f"(result {norm_result_uid[:10]}) via {decision}: {clean_reason}"
        )
    elif decision == "REJECT_AGENT_RESULT":
        # Rejecting one competing result resolves the conflict only in favor of
        # leaving the remaining non-rejected result(s) for human review/consideration —
        # NEVER executes or approves any action automatically.
        new_status = "RESOLVED"
        remaining = [u for u in involved_uids if u != norm_result_uid]
        conflict.winning_result_uid = remaining[0] if len(remaining) == 1 else None
        conflict.requires_human_review = False
        conflict.resolved_at = now
        conflict.resolution_strategy = "human_reject_agent_result"
        conflict.resolution_explanation = (
            f"Human reviewer ({reviewer.email}) rejected '{selected_agent_key}' "
            f"(result {norm_result_uid[:10]}): {clean_reason}"
        )
    elif decision == "REQUEST_REANALYSIS":
        new_status = "NEEDS_HUMAN_REVIEW"
        conflict.requires_human_review = True
        conflict.resolution_strategy = "human_requested_reanalysis"
        conflict.resolution_explanation = (
            f"Human reviewer ({reviewer.email}) requested reanalysis: {clean_reason}"
        )
    else:  # MARK_UNRESOLVED
        new_status = "NEEDS_HUMAN_REVIEW"
        conflict.requires_human_review = True
        conflict.winning_result_uid = None
        conflict.resolution_strategy = "human_marked_unresolved"
        conflict.resolution_explanation = (
            f"Human reviewer ({reviewer.email}) explicitly marked conflict unresolved: {clean_reason}"
        )

    conflict.status = new_status

    resolution = OrchestrationConflictResolution(
        resolution_uid=uuid.uuid4().hex,
        conflict_id=conflict.id,
        run_id=run.id,
        outlet_id=conflict.outlet_id if conflict.outlet_id is not None else run.outlet_id,
        reviewer_user_id=reviewer.id,
        reviewer_email=reviewer.email,
        decision_type=decision,
        selected_result_uid=norm_result_uid,
        selected_agent_key=selected_agent_key,
        reason=clean_reason,
        supporting_evidence_json=sanitize_payload(supporting_evidence or []),
        previous_conflict_status=prev_status,
        resulting_conflict_status=new_status,
        idempotency_key=norm_idem,
    )
    try:
        db.add(resolution)
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        if norm_idem:
            existing = db.query(OrchestrationConflictResolution).filter(
                OrchestrationConflictResolution.idempotency_key == norm_idem
            ).first()
            if existing:
                c_existing = db.query(OrchestrationConflict).filter(OrchestrationConflict.id == conflict_id).first()
                return existing, c_existing, False
        raise ResolutionConflictError("Concurrent or duplicate conflict resolution rejected.") from exc

    record_audit_event(
        db,
        entity_type="orchestration_conflict",
        entity_id=conflict.id,
        event_name=f"orchestration.conflict.{decision.lower()}",
        actor_type="user",
        actor_label=f"user:{reviewer.email}",
        actor_user_id=reviewer.id,
        outlet_id=conflict.outlet_id if conflict.outlet_id is not None else run.outlet_id,
        correlation_id=run.correlation_id,
        from_state=prev_status,
        to_state=new_status,
        reason=clean_reason,
        metadata={
            "run_uid": run.run_uid,
            "conflict_uid": conflict.conflict_uid,
            "resolution_uid": resolution.resolution_uid,
            "selected_result_uid": norm_result_uid,
            "selected_agent_key": selected_agent_key,
        },
    )

    pending_events: list[dict[str, Any]] = [
        {
            "event_type": "orchestration.conflict.resolved" if new_status == "RESOLVED" else "orchestration.conflict.resolution_requested",
            "outlet_id": conflict.outlet_id if conflict.outlet_id is not None else run.outlet_id,
            "source": "human_review",
            "correlation_id": run.correlation_id,
            "payload": {
                "run_uid": run.run_uid,
                "conflict_uid": conflict.conflict_uid,
                "resolution_uid": resolution.resolution_uid,
                "decision_type": decision,
                "previous_status": prev_status,
                "resulting_status": new_status,
                "selected_agent_key": selected_agent_key,
            },
        }
    ]

    # If every human-review conflict on the run is now resolved, transition run cleanly
    # from NEEDS_HUMAN_REVIEW -> COMPLETED (still zero direct mutations!).
    remaining_open = db.query(OrchestrationConflict).filter(
        OrchestrationConflict.run_id == run.id,
        OrchestrationConflict.requires_human_review.is_(True),
    ).count()
    if remaining_open == 0 and run.status == "NEEDS_HUMAN_REVIEW":
        run.requires_human_review = False
        transition_run(
            db, run, "COMPLETED",
            actor_type="user",
            actor_label=f"user:{reviewer.email}",
            actor_user_id=reviewer.id,
            reason="All human-review conflicts resolved. Action proposals remain governed by existing approval engine.",
            metadata={"conflict_uid": conflict.conflict_uid, "resolution_uid": resolution.resolution_uid},
            pending_events=pending_events,
        )

    db.commit()
    db.refresh(resolution)
    db.refresh(conflict)
    broker.publish_batch(pending_events)
    return resolution, conflict, True


def request_reanalysis(
    db: Session,
    *,
    run: OrchestrationRun,
    conflict_id: int,
    reviewer: User,
    reason: str,
    reconsideration_notes: Optional[str] = None,
    evidence_focus: Optional[list[dict[str, Any]]] = None,
    execute_immediately: bool = False,
    allowed_outlet_ids: Optional[list[int]] = None,
    idempotency_key: Optional[str] = None,
) -> tuple[OrchestrationReanalysisRequest, Optional[OrchestrationRun], bool]:
    """
    Creates a bounded, traceable reanalysis run linked to the original run and
    conflict. Preserves original run, tasks, and agent results unchanged.
    """
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 5:
        raise ResolutionError("A meaningful reanalysis reason (at least 5 characters) is required.")

    norm_idem = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    if norm_idem:
        existing = db.query(OrchestrationReanalysisRequest).filter(
            OrchestrationReanalysisRequest.idempotency_key == norm_idem
        ).first()
        if existing:
            if existing.conflict_id != conflict_id or existing.original_run_id != run.id:
                raise ResolutionConflictError("Idempotency key already used for a different reanalysis request.")
            linked = db.query(OrchestrationRun).filter(OrchestrationRun.id == existing.new_run_id).first() if existing.new_run_id else None
            return existing, linked, False

    conflict = _lock_conflict(db, conflict_id)
    if conflict.run_id != run.id:
        raise ResolutionError("Conflict does not belong to this orchestration run.")

    current_depth = _get_run_reanalysis_depth(run)
    next_depth = current_depth + 1
    if next_depth > MAX_REANALYSIS_DEPTH:
        raise ResolutionConflictError(
            f"Maximum reanalysis recursion depth ({MAX_REANALYSIS_DEPTH}) reached; recursive loop prevented."
        )

    existing_attempts = db.query(OrchestrationReanalysisRequest).filter(
        OrchestrationReanalysisRequest.conflict_id == conflict.id
    ).count()
    if existing_attempts >= MAX_REANALYSIS_ATTEMPTS_PER_CONFLICT:
        raise ResolutionConflictError(
            f"Maximum reanalysis attempts ({MAX_REANALYSIS_ATTEMPTS_PER_CONFLICT}) reached for this conflict."
        )

    attempt_num = existing_attempts + 1
    req_uid = uuid.uuid4().hex

    # Build targeted task specs re-running ONLY the agents involved in the conflict
    involved_agents = list(conflict.involved_agents_json or [])
    orig_tasks = db.query(OrchestrationTask).filter(OrchestrationTask.run_id == run.id).all()
    requested_tasks: list[dict[str, Any]] = []
    for t in orig_tasks:
        if t.assigned_agent_key in involved_agents:
            requested_tasks.append({
                "task_key": f"re_{t.task_key}"[:80],
                "title": f"Reanalysis: {t.title}"[:200],
                "task_type": t.task_type,
                "agent_key": t.assigned_agent_key,
                "outlet_id": t.outlet_id,
                "priority": t.priority,
                "required_capabilities": list(t.required_capabilities_json or []),
                "inputs": {
                    **(t.inputs_json or {}),
                    "reanalysis_of_run_uid": run.run_uid,
                    "source_conflict_uid": conflict.conflict_uid,
                },
                "timeout_seconds": t.timeout_seconds,
                "max_retries": min(int(t.max_retries or 1), 1),
            })

    if not requested_tasks:
        raise ResolutionError("No eligible participating agents found to reanalyze for this conflict.")

    re_req = OrchestrationReanalysisRequest(
        request_uid=req_uid,
        original_run_id=run.id,
        conflict_id=conflict.id,
        outlet_id=conflict.outlet_id if conflict.outlet_id is not None else run.outlet_id,
        requested_by_user_id=reviewer.id,
        requested_by_email=reviewer.email,
        reason=clean_reason,
        reconsideration_notes=reconsideration_notes.strip()[:2000] if reconsideration_notes else None,
        evidence_focus_json=sanitize_payload(evidence_focus or []),
        reanalysis_depth=next_depth,
        attempt_number=attempt_num,
        status="REQUESTED",
        idempotency_key=norm_idem,
    )
    db.add(re_req)
    db.flush()

    coord = OrchestrationCoordinator()
    new_run, _ = coord.create_run(
        db,
        title=f"Reanalysis #{attempt_num}: {run.title}"[:200],
        objective=f"[Reanalysis of {run.run_uid[:10]} / conflict {conflict.conflict_uid[:10]}] {clean_reason}"[:4000],
        outlet_id=run.outlet_id,
        network_region=run.network_region,
        trigger_type="manual",
        priority=run.priority,
        idempotency_key=f"reanalysis:{req_uid}",
        requested_tasks=requested_tasks,
        max_concurrency=run.max_concurrency,
        max_retries=1,
        default_timeout_seconds=run.default_timeout_seconds,
        requested_by_user_id=reviewer.id,
        actor_label=f"user:{reviewer.email}",
    )

    # Embed linkage metadata into the new run's execution plan JSON
    plan_copy = dict(new_run.execution_plan_json or {})
    plan_copy["reanalysis_metadata"] = {
        "parent_run_uid": run.run_uid,
        "parent_run_id": run.id,
        "source_conflict_uid": conflict.conflict_uid,
        "source_conflict_id": conflict.id,
        "reanalysis_request_uid": req_uid,
        "reanalysis_depth": next_depth,
        "attempt_number": attempt_num,
    }
    new_run.execution_plan_json = plan_copy

    re_req.new_run_id = new_run.id
    re_req.status = "LINKED_RUN_CREATED"

    # Also log the resolution history entry
    res_entry = OrchestrationConflictResolution(
        resolution_uid=uuid.uuid4().hex,
        conflict_id=conflict.id,
        run_id=run.id,
        outlet_id=conflict.outlet_id if conflict.outlet_id is not None else run.outlet_id,
        reviewer_user_id=reviewer.id,
        reviewer_email=reviewer.email,
        decision_type="REQUEST_REANALYSIS",
        reason=clean_reason,
        supporting_evidence_json=sanitize_payload(evidence_focus or []),
        previous_conflict_status=conflict.status,
        resulting_conflict_status="NEEDS_HUMAN_REVIEW",
    )
    db.add(res_entry)
    conflict.status = "NEEDS_HUMAN_REVIEW"
    conflict.requires_human_review = True
    conflict.resolution_strategy = "human_requested_reanalysis"
    conflict.resolution_explanation = (
        f"Reanalysis #{attempt_num} (depth {next_depth}) requested by {reviewer.email}: "
        f"linked run {new_run.run_uid[:10]}. Original results preserved."
    )

    record_audit_event(
        db,
        entity_type="orchestration_conflict",
        entity_id=conflict.id,
        event_name="orchestration.reanalysis.requested",
        actor_type="user",
        actor_label=f"user:{reviewer.email}",
        actor_user_id=reviewer.id,
        outlet_id=conflict.outlet_id if conflict.outlet_id is not None else run.outlet_id,
        correlation_id=run.correlation_id,
        from_state=res_entry.previous_conflict_status,
        to_state="NEEDS_HUMAN_REVIEW",
        reason=clean_reason,
        metadata={
            "request_uid": req_uid,
            "original_run_uid": run.run_uid,
            "new_run_uid": new_run.run_uid,
            "reanalysis_depth": next_depth,
            "attempt_number": attempt_num,
        },
    )

    db.commit()
    db.refresh(re_req)
    db.refresh(new_run)

    broker.publish(
        "orchestration.reanalysis.requested",
        {
            "run_uid": run.run_uid,
            "conflict_uid": conflict.conflict_uid,
            "request_uid": req_uid,
            "new_run_uid": new_run.run_uid,
            "reanalysis_depth": next_depth,
            "attempt_number": attempt_num,
        },
        outlet_id=conflict.outlet_id if conflict.outlet_id is not None else run.outlet_id,
        source="human_review",
        correlation_id=run.correlation_id,
    )

    if execute_immediately and new_run.status == "PLANNED":
        new_run = coord.execute_run(
            db,
            new_run,
            allowed_outlet_ids=allowed_outlet_ids,
            actor_user_id=reviewer.id,
            actor_label=f"user:{reviewer.email}",
        )
        re_req.status = "COMPLETED" if new_run.status in ("COMPLETED", "NEEDS_HUMAN_REVIEW") else "FAILED"
        db.commit()
        db.refresh(re_req)

    return re_req, new_run, True
