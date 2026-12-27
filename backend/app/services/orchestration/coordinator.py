"""
Central Orchestration Coordinator.

Coordinates run creation, deterministic planning, DAG wave execution,
result validation, conflict detection/resolution, aggregation, state
transitions, append-only auditing, and commit-before-broadcast WS events.

NEVER directly executes operational business mutations.
"""
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.agents.runtime import ensure_agents_seeded
from app.models.orchestration import (
    OrchestrationAgentExecution,
    OrchestrationConflict,
    OrchestrationResult,
    OrchestrationRun,
    OrchestrationTask,
    OrchestrationTaskDependency,
)
from app.services.orchestration.aggregator import aggregate_orchestration_results
from app.services.orchestration.conflicts import detect_and_resolve_conflicts
from app.services.orchestration.dependencies import evaluate_task_readiness
from app.services.orchestration.execution_manager import (
    AgentExecutorFn,
    execute_wave,
)
from app.services.orchestration.planner import (
    DeterministicTaskPlanner,
    MAX_CONCURRENCY_CAP,
    MAX_RETRIES_CAP,
    MAX_TIMEOUT_CAP,
    PlannerInterface,
    PlanningError,
)
from app.services.orchestration.state_machine import (
    IllegalStateTransitionError,
    TERMINAL_STATES,
    transition_run,
)
from app.services.orchestration.validator import validate_agent_result
from app.services.realtime import broker, sanitize_payload


class OrchestrationError(ValueError):
    """Domain error surfaced cleanly as HTTP 400/409 by the API router."""


class OrchestrationConflictError(OrchestrationError):
    """Raised on illegal state/duplicate execution conflict (HTTP 409)."""


class OrchestrationCoordinator:
    """Stateless coordinator operating on provided SQLAlchemy sessions."""

    def __init__(self, planner: Optional[PlannerInterface] = None) -> None:
        self.planner = planner or DeterministicTaskPlanner()

    def create_run(
        self,
        db: Session,
        *,
        title: str,
        objective: str,
        outlet_id: Optional[int] = None,
        network_region: Optional[str] = None,
        trigger_type: str = "manual",
        priority: str = "medium",
        idempotency_key: Optional[str] = None,
        requested_tasks: Optional[list[dict[str, Any]]] = None,
        max_concurrency: int = 3,
        max_retries: int = 2,
        default_timeout_seconds: int = 30,
        requested_by_user_id: Optional[int] = None,
        actor_label: str = "orchestration_coordinator",
    ) -> tuple[OrchestrationRun, bool]:
        """
        Creates and plans an orchestration run idempotently.

        Returns `(run, created)` where `created=False` indicates an idempotent
        replay matched an existing `idempotency_key`.
        """
        ensure_agents_seeded(db)
        norm_idem = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
        if norm_idem:
            existing = db.query(OrchestrationRun).filter(
                OrchestrationRun.idempotency_key == norm_idem
            ).first()
            if existing:
                return existing, False

        bounded_conc = max(1, min(int(max_concurrency), MAX_CONCURRENCY_CAP))
        bounded_retries = max(0, min(int(max_retries), MAX_RETRIES_CAP))
        bounded_timeout = max(1, min(int(default_timeout_seconds), MAX_TIMEOUT_CAP))

        pending_events: list[dict[str, Any]] = []
        run = OrchestrationRun(
            run_uid=uuid.uuid4().hex,
            correlation_id=uuid.uuid4().hex,
            idempotency_key=norm_idem,
            title=title.strip()[:200],
            objective=objective.strip()[:4000],
            trigger_type=trigger_type,
            outlet_id=outlet_id,
            network_region=network_region,
            status="CREATED",
            priority=priority,
            max_concurrency=bounded_conc,
            max_retries=bounded_retries,
            default_timeout_seconds=bounded_timeout,
            requested_by=requested_by_user_id,
            execution_plan_json={},
            version=1,
        )
        try:
            db.add(run)
            db.flush()
        except IntegrityError:
            db.rollback()
            if norm_idem:
                existing = db.query(OrchestrationRun).filter(
                    OrchestrationRun.idempotency_key == norm_idem
                ).first()
                if existing:
                    return existing, False
            raise

        pending_events.append({
            "event_type": "orchestration.created",
            "outlet_id": run.outlet_id,
            "source": "orchestration_coordinator",
            "correlation_id": run.correlation_id,
            "payload": {
                "run_uid": run.run_uid,
                "title": run.title,
                "status": run.status,
                "trigger_type": run.trigger_type,
            },
        })

        transition_run(
            db, run, "PLANNING",
            actor_type="user" if requested_by_user_id else "system",
            actor_label=actor_label,
            actor_user_id=requested_by_user_id,
            reason="Starting deterministic task planning.",
            pending_events=pending_events,
        )

        try:
            plan = self.planner.build_plan(
                db,
                objective=objective,
                outlet_id=outlet_id,
                requested_tasks=requested_tasks,
                default_timeout_seconds=bounded_timeout,
                max_retries=bounded_retries,
            )
        except PlanningError as exc:
            db.rollback()
            raise OrchestrationError(str(exc)) from exc

        run.execution_plan_json = plan.to_dict()
        task_map: dict[str, OrchestrationTask] = {}
        for tspec in plan.tasks:
            t_row = OrchestrationTask(
                task_uid=uuid.uuid4().hex,
                run_id=run.id,
                task_key=tspec.task_key,
                title=tspec.title,
                task_type=tspec.task_type,
                assigned_agent_key=tspec.assigned_agent_key,
                outlet_id=tspec.outlet_id,
                priority=tspec.priority,
                execution_order=tspec.execution_order,
                status="PENDING",
                inputs_json=sanitize_payload(tspec.inputs),
                required_capabilities_json=tspec.required_capabilities,
                timeout_seconds=tspec.timeout_seconds,
                max_retries=tspec.max_retries,
                attempt_count=0,
            )
            db.add(t_row)
            db.flush()
            task_map[tspec.task_key] = t_row
            pending_events.append({
                "event_type": "task.assigned",
                "outlet_id": t_row.outlet_id,
                "source": "orchestration_coordinator",
                "correlation_id": run.correlation_id,
                "payload": {
                    "run_uid": run.run_uid,
                    "task_key": t_row.task_key,
                    "assigned_agent_key": t_row.assigned_agent_key,
                    "execution_order": t_row.execution_order,
                },
            })

        for tspec in plan.tasks:
            child = task_map[tspec.task_key]
            for dep_key, dep_type in tspec.depends_on:
                parent = task_map[dep_key]
                db.add(
                    OrchestrationTaskDependency(
                        run_id=run.id,
                        task_id=child.id,
                        depends_on_task_id=parent.id,
                        dependency_type=dep_type,
                    )
                )

        transition_run(
            db, run, "PLANNED",
            actor_type="system",
            actor_label="deterministic_planner",
            actor_user_id=requested_by_user_id,
            reason=f"Planned {len(plan.tasks)} task(s) across {len(plan.waves)} DAG wave(s).",
            metadata={"total_tasks": len(plan.tasks), "wave_count": len(plan.waves)},
            pending_events=pending_events,
        )

        db.commit()
        db.refresh(run)
        broker.publish_batch(pending_events)
        return run, True

    def execute_run(
        self,
        db: Session,
        run: OrchestrationRun,
        *,
        allowed_outlet_ids: Optional[list[int]] = None,
        actor_user_id: Optional[int] = None,
        actor_label: str = "orchestration_coordinator",
        executor_fn: Optional[AgentExecutorFn] = None,
    ) -> OrchestrationRun:
        """
        Executes a PLANNED run wave-by-wave with DAG enforcement, validation,
        conflict detection/resolution, and commit-before-broadcast WS events.
        """
        if run.status in TERMINAL_STATES:
            raise OrchestrationConflictError(
                f"Cannot execute orchestration run in terminal state '{run.status}'."
            )
        if run.status != "PLANNED":
            raise OrchestrationConflictError(
                f"Orchestration run must be in state 'PLANNED' to execute (current: '{run.status}')."
            )

        ensure_agents_seeded(db)
        session_factory = sessionmaker(bind=db.get_bind(), autocommit=False, autoflush=False)
        pending_events: list[dict[str, Any]] = []

        transition_run(
            db, run, "RUNNING",
            actor_type="user" if actor_user_id else "system",
            actor_label=actor_label,
            actor_user_id=actor_user_id,
            reason="Dispatching planned DAG waves to registered agents.",
            pending_events=pending_events,
        )
        db.commit()
        broker.publish_batch(pending_events)
        pending_events.clear()

        tasks = (
            db.query(OrchestrationTask)
            .filter(OrchestrationTask.run_id == run.id)
            .order_by(OrchestrationTask.execution_order.asc(), OrchestrationTask.priority.desc(), OrchestrationTask.task_key.asc())
            .all()
        )
        id_to_key = {t.id: t.task_key for t in tasks}
        deps_by_task_id: dict[int, list[tuple[str, str]]] = {t.id: [] for t in tasks}
        for dep in db.query(OrchestrationTaskDependency).filter(OrchestrationTaskDependency.run_id == run.id).all():
            deps_by_task_id.setdefault(dep.task_id, []).append((id_to_key[dep.depends_on_task_id], dep.dependency_type))

        wave_numbers = sorted({t.execution_order for t in tasks})
        status_by_key: dict[str, str] = {t.task_key: t.status for t in tasks}
        upstream_valid_outputs: list[dict[str, Any]] = []
        cancel_event = threading.Event()
        persisted_results: list[OrchestrationResult] = []
        cancelled_mid_run = False

        for wave_num in wave_numbers:
            # Refresh run status to honor external cancellation between waves
            db.refresh(run)
            if run.status == "CANCELLED":
                cancel_event.set()
                cancelled_mid_run = True
                break

            wave_tasks = [t for t in tasks if t.execution_order == wave_num]
            ready_tasks: list[OrchestrationTask] = []
            for t in wave_tasks:
                can_run, failed_deps = evaluate_task_readiness(deps_by_task_id.get(t.id, []), status_by_key)
                if not can_run:
                    t.status = "SKIPPED"
                    t.error_message = f"Skipped due to failed/incomplete required dependency: {', '.join(failed_deps)}."
                    t.completed_at = datetime.now(timezone.utc)
                    status_by_key[t.task_key] = "SKIPPED"
                    continue
                t.status = "RUNNING"
                t.started_at = datetime.now(timezone.utc)
                status_by_key[t.task_key] = "RUNNING"
                ready_tasks.append(t)
                pending_events.append({
                    "event_type": "agent.started",
                    "outlet_id": t.outlet_id,
                    "source": t.assigned_agent_key,
                    "correlation_id": run.correlation_id,
                    "payload": {
                        "run_uid": run.run_uid,
                        "task_key": t.task_key,
                        "agent_key": t.assigned_agent_key,
                        "execution_order": wave_num,
                    },
                })
            db.commit()
            broker.publish_batch(pending_events)
            pending_events.clear()

            if not ready_tasks:
                continue

            wave_outcomes = execute_wave(
                session_factory,
                run,
                ready_tasks,
                max_concurrency=run.max_concurrency,
                allowed_outlet_ids=allowed_outlet_ids,
                upstream_results=list(upstream_valid_outputs),
                cancel_event=cancel_event,
                executor_fn=executor_fn,
            )

            outcome_by_id = {o["task_id"]: o for o in wave_outcomes}
            for t in ready_tasks:
                outcome = outcome_by_id[t.id]
                t.attempt_count = outcome["attempts"]
                t.completed_at = datetime.now(timezone.utc)
                t.error_message = outcome["error_message"]

                for rec in outcome["exec_records"]:
                    db.add(
                        OrchestrationAgentExecution(
                            execution_uid=rec["execution_uid"],
                            run_id=run.id,
                            task_id=t.id,
                            agent_key=t.assigned_agent_key,
                            outlet_id=t.outlet_id,
                            attempt=rec["attempt"],
                            status=rec["status"],
                            duration_ms=rec["duration_ms"],
                            raw_output_json=sanitize_payload(rec["raw_output"]) if rec["raw_output"] is not None else None,
                            error_message=rec["error_message"],
                            started_at=rec["started_at"],
                            finished_at=rec["finished_at"],
                        )
                    )

                if outcome["status"] == "SUCCEEDED":
                    is_valid, errors, norm = validate_agent_result(
                        outcome["raw_output"],
                        expected_agent_key=t.assigned_agent_key,
                        expected_task_key=t.task_key,
                        expected_outlet_id=t.outlet_id,
                        allowed_outlet_ids=allowed_outlet_ids,
                    )
                    res_row = OrchestrationResult(
                        result_uid=uuid.uuid4().hex,
                        run_id=run.id,
                        task_id=t.id,
                        agent_key=t.assigned_agent_key,
                        outlet_id=norm.get("outlet_id", t.outlet_id),
                        validation_status="VALID" if is_valid else "REJECTED",
                        validation_errors_json=errors,
                        result_kind=norm["result_kind"],
                        signal_direction=norm["signal_direction"],
                        severity=norm["severity"],
                        summary=norm["summary"],
                        structured_data_json=sanitize_payload(norm["data"]),
                        evidence_refs_json=sanitize_payload(norm["evidence_refs"]),
                        confidence=norm["confidence"],
                        data_timestamp=norm["data_timestamp"],
                    )
                    db.add(res_row)
                    persisted_results.append(res_row)

                    if is_valid:
                        t.status = "SUCCEEDED"
                        status_by_key[t.task_key] = "SUCCEEDED"
                        upstream_valid_outputs.append({
                            "task_key": t.task_key,
                            "agent_key": t.assigned_agent_key,
                            "result_kind": norm["result_kind"],
                            "signal_direction": norm["signal_direction"],
                            "severity": norm["severity"],
                            "summary": norm["summary"],
                            "confidence": norm["confidence"],
                        })
                        pending_events.append({
                            "event_type": "agent.completed",
                            "outlet_id": t.outlet_id,
                            "source": t.assigned_agent_key,
                            "correlation_id": run.correlation_id,
                            "payload": {
                                "run_uid": run.run_uid,
                                "task_key": t.task_key,
                                "agent_key": t.assigned_agent_key,
                                "validation_status": "VALID",
                                "signal_direction": norm["signal_direction"],
                            },
                        })
                    else:
                        t.status = "FAILED"
                        t.error_message = f"Result validation failed: {'; '.join(errors)}"
                        status_by_key[t.task_key] = "FAILED"
                        pending_events.append({
                            "event_type": "agent.failed",
                            "outlet_id": t.outlet_id,
                            "source": t.assigned_agent_key,
                            "correlation_id": run.correlation_id,
                            "payload": {
                                "run_uid": run.run_uid,
                                "task_key": t.task_key,
                                "agent_key": t.assigned_agent_key,
                                "reason": "validation_rejected",
                                "errors": errors,
                            },
                        })
                else:
                    t.status = outcome["status"]
                    status_by_key[t.task_key] = outcome["status"]
                    if outcome["status"] == "CANCELLED":
                        cancelled_mid_run = True
                    pending_events.append({
                        "event_type": "agent.failed",
                        "outlet_id": t.outlet_id,
                        "source": t.assigned_agent_key,
                        "correlation_id": run.correlation_id,
                        "payload": {
                            "run_uid": run.run_uid,
                            "task_key": t.task_key,
                            "agent_key": t.assigned_agent_key,
                            "status": outcome["status"],
                            "error": outcome["error_message"],
                        },
                    })

            db.commit()
            broker.publish_batch(pending_events)
            pending_events.clear()

        if cancelled_mid_run:
            # Mark any remaining pending tasks as CANCELLED
            for t in tasks:
                if t.status in ("PENDING", "READY"):
                    t.status = "CANCELLED"
                    t.completed_at = datetime.now(timezone.utc)
            if run.status != "CANCELLED":
                transition_run(
                    db, run, "CANCELLED",
                    actor_type="user" if actor_user_id else "system",
                    actor_label=actor_label,
                    actor_user_id=actor_user_id,
                    reason="Orchestration cancelled during execution.",
                    pending_events=pending_events,
                )
            run.aggregated_result_json = aggregate_orchestration_results(
                run, tasks, persisted_results, [], final_status="CANCELLED"
            )
            db.commit()
            broker.publish_batch(pending_events)
            db.refresh(run)
            return run

        # Determine post-execution lifecycle path
        succeeded_count = sum(1 for t in tasks if t.status == "SUCCEEDED")
        failed_count = sum(1 for t in tasks if t.status in ("FAILED", "TIMED_OUT", "SKIPPED"))

        if succeeded_count == 0 and failed_count > 0:
            run.error_summary = "All orchestration tasks failed, timed out, or were skipped."
            transition_run(
                db, run, "FAILED",
                actor_type="system",
                actor_label="orchestration_coordinator",
                actor_user_id=actor_user_id,
                reason=run.error_summary,
                pending_events=pending_events,
            )
            run.aggregated_result_json = aggregate_orchestration_results(
                run, tasks, persisted_results, [], final_status="FAILED"
            )
            db.commit()
            broker.publish_batch(pending_events)
            db.refresh(run)
            return run

        if failed_count > 0:
            transition_run(
                db, run, "PARTIALLY_COMPLETED",
                actor_type="system",
                actor_label="orchestration_coordinator",
                actor_user_id=actor_user_id,
                reason=f"{succeeded_count} succeeded, {failed_count} failed/skipped.",
                pending_events=pending_events,
            )

        transition_run(
            db, run, "VALIDATING",
            actor_type="system",
            actor_label="result_validator",
            actor_user_id=actor_user_id,
            reason=f"Validating {len(persisted_results)} agent result(s) and checking conflicts.",
            pending_events=pending_events,
        )

        valid_results = [r for r in persisted_results if r.validation_status == "VALID"]
        conflicts = detect_and_resolve_conflicts(run.id, run.outlet_id, valid_results)
        for c in conflicts:
            db.add(c)
        db.flush()

        unresolved = [c for c in conflicts if c.requires_human_review]
        if conflicts:
            transition_run(
                db, run, "CONFLICT_DETECTED",
                actor_type="system",
                actor_label="conflict_resolver",
                actor_user_id=actor_user_id,
                reason=f"Detected {len(conflicts)} cross-agent conflict(s) ({len(unresolved)} require human review).",
                metadata={"conflict_count": len(conflicts), "unresolved_count": len(unresolved)},
                pending_events=pending_events,
            )

        if unresolved:
            run.requires_human_review = True
            run.approval_required = True
            final_state = "NEEDS_HUMAN_REVIEW"
            reason = f"{len(unresolved)} unresolved conflict(s) require human review."
        else:
            has_recs = any(r.result_kind == "recommendation" for r in valid_results)
            run.approval_required = has_recs
            run.requires_human_review = False
            final_state = "COMPLETED"
            reason = (
                f"Completed with {succeeded_count} succeeded task(s)"
                f"{f', {failed_count} failed/skipped (partial results preserved)' if failed_count else ''}."
            )

        run.aggregated_result_json = aggregate_orchestration_results(
            run, tasks, persisted_results, conflicts, final_status=final_state
        )
        transition_run(
            db, run, final_state,
            actor_type="system",
            actor_label="decision_aggregator",
            actor_user_id=actor_user_id,
            reason=reason,
            metadata={
                "succeeded_tasks": succeeded_count,
                "failed_or_skipped_tasks": failed_count,
                "conflict_count": len(conflicts),
            },
            pending_events=pending_events,
        )

        db.commit()
        broker.publish_batch(pending_events)
        db.refresh(run)
        return run

    def cancel_run(
        self,
        db: Session,
        run: OrchestrationRun,
        *,
        actor_user_id: Optional[int] = None,
        actor_label: str = "user",
        reason: Optional[str] = None,
    ) -> OrchestrationRun:
        if run.status in TERMINAL_STATES:
            raise OrchestrationConflictError(
                f"Cannot cancel orchestration run in terminal state '{run.status}'."
            )
        pending_events: list[dict[str, Any]] = []
        try:
            transition_run(
                db, run, "CANCELLED",
                actor_type="user" if actor_user_id else "system",
                actor_label=actor_label,
                actor_user_id=actor_user_id,
                reason=reason or "Cancelled by operator.",
                pending_events=pending_events,
            )
        except IllegalStateTransitionError as exc:
            raise OrchestrationConflictError(str(exc)) from exc

        for t in db.query(OrchestrationTask).filter(OrchestrationTask.run_id == run.id).all():
            if t.status in ("PENDING", "READY", "RUNNING"):
                t.status = "CANCELLED"
                t.completed_at = datetime.now(timezone.utc)
        db.commit()
        broker.publish_batch(pending_events)
        db.refresh(run)
        return run
