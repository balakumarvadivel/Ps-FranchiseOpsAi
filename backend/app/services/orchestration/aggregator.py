"""
Decision Aggregator producing structured, provenance-preserving orchestration output.

Explicitly separates facts, predictions, recommendations, and simulations.
Flags approval requirement whenever recommendations or unresolved conflicts exist.
"""
from typing import Any

from app.models.orchestration import (
    OrchestrationConflict,
    OrchestrationResult,
    OrchestrationRun,
    OrchestrationTask,
)


def aggregate_orchestration_results(
    run: OrchestrationRun,
    tasks: list[OrchestrationTask],
    results: list[OrchestrationResult],
    conflicts: list[OrchestrationConflict],
    *,
    final_status: str,
) -> dict[str, Any]:
    """Consolidates all task outputs, validations, and conflicts."""
    valid_results = [r for r in results if r.validation_status == "VALID"]
    rejected_results = [r for r in results if r.validation_status != "VALID"]

    by_kind: dict[str, list[dict[str, Any]]] = {
        "facts": [],
        "predictions": [],
        "recommendations": [],
        "simulations": [],
    }
    kind_map = {
        "fact": "facts",
        "prediction": "predictions",
        "recommendation": "recommendations",
        "simulation": "simulations",
    }
    all_evidence_refs: list[dict[str, Any]] = []
    confidence_values: list[float] = []
    participating_agents = sorted({t.assigned_agent_key for t in tasks})

    individual_results: list[dict[str, Any]] = []
    for r in results:
        entry = {
            "result_uid": r.result_uid,
            "task_id": r.task_id,
            "agent_key": r.agent_key,
            "outlet_id": r.outlet_id,
            "validation_status": r.validation_status,
            "validation_errors": list(r.validation_errors_json or []),
            "result_kind": r.result_kind,
            "signal_direction": r.signal_direction,
            "severity": r.severity,
            "summary": r.summary,
            "confidence": float(r.confidence) if r.confidence is not None else None,
            "evidence_refs": list(r.evidence_refs_json or []),
            "data_timestamp": r.data_timestamp.isoformat() if r.data_timestamp else None,
        }
        individual_results.append(entry)
        if r.validation_status == "VALID":
            bucket = kind_map.get(r.result_kind, "facts")
            by_kind[bucket].append(entry)
            all_evidence_refs.extend(list(r.evidence_refs_json or []))
            if r.confidence is not None:
                confidence_values.append(float(r.confidence))

    unresolved_conflicts = [c for c in conflicts if c.requires_human_review or c.status == "NEEDS_HUMAN_REVIEW"]
    requires_human_review = bool(unresolved_conflicts) or final_status == "NEEDS_HUMAN_REVIEW"
    has_recommendations = len(by_kind["recommendations"]) > 0
    approval_required = requires_human_review or has_recommendations

    next_steps: list[str] = []
    if unresolved_conflicts:
        next_steps.append(
            f"Human review required for {len(unresolved_conflicts)} unresolved cross-agent conflict(s) before creating any operational action."
        )
    if has_recommendations:
        next_steps.append(
            "Route proposed recommendations through existing Recommendations -> Workflow -> Approval -> Safe Action Execution pipeline. No direct mutation executed."
        )
    if any(t.status in ("FAILED", "TIMED_OUT", "SKIPPED") for t in tasks):
        next_steps.append("Inspect failed/timed-out/skipped tasks and retry only after addressing root cause.")
    if not next_steps:
        next_steps.append("No unresolved conflicts or pending operational actions detected.")

    task_counts: dict[str, int] = {}
    for t in tasks:
        task_counts[t.status] = task_counts.get(t.status, 0) + 1

    return {
        "orchestration_id": run.run_uid,
        "run_db_id": run.id,
        "correlation_id": run.correlation_id,
        "outlet_id": run.outlet_id,
        "final_status": final_status,
        "task_summary": {
            "total": len(tasks),
            "by_status": task_counts,
        },
        "participating_agents": participating_agents,
        "validated_findings_count": len(valid_results),
        "rejected_results_count": len(rejected_results),
        "facts": by_kind["facts"],
        "predictions": by_kind["predictions"],
        "recommendations": by_kind["recommendations"],
        "simulations": by_kind["simulations"],
        "individual_results": individual_results,
        "conflicts": [
            {
                "conflict_uid": c.conflict_uid,
                "conflict_type": c.conflict_type,
                "severity": c.severity,
                "status": c.status,
                "title": c.title,
                "description": c.description,
                "involved_agents": list(c.involved_agents_json or []),
                "involved_result_uids": list(c.involved_result_uids_json or []),
                "resolution_strategy": c.resolution_strategy,
                "resolution_explanation": c.resolution_explanation,
                "winning_result_uid": c.winning_result_uid,
                "requires_human_review": bool(c.requires_human_review),
            }
            for c in conflicts
        ],
        "resolution_explanations": [
            c.resolution_explanation for c in conflicts if c.resolution_explanation
        ],
        "evidence_references": all_evidence_refs,
        "confidence_info": {
            "calibrated_result_count": len(confidence_values),
            "min": round(min(confidence_values), 2) if confidence_values else None,
            "max": round(max(confidence_values), 2) if confidence_values else None,
            "note": (
                "Confidence values are only shown where returned by the source agent; "
                "incompatible agent outputs are never averaged."
            ),
        },
        "recommended_next_steps": next_steps,
        "requires_human_review": requires_human_review,
        "approval_required": approval_required,
        "direct_mutations_executed": False,
        "approval_boundary_note": (
            "Module 7.1 orchestration is strictly read-only with respect to business data. "
            "All operational actions must pass existing approval & safe action engines."
        ),
    }
