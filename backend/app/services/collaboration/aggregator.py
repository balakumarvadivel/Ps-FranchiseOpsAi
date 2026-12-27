"""
Collaborative Finding Validator & Aggregator.

- Detects duplicate underlying evidence via SHA-256 `evidence_fingerprint` so
  agreement between two agents citing identical records is NEVER treated as
  independent corroboration.
- Preserves contradictory findings verbatim.
- NEVER averages agent confidence across incompatible findings.
- REUSES Phase 7.1 `detect_and_resolve_conflicts` (zero duplicate conflict engine!)
  so unresolved conflicts seamlessly flow into Phase 7.2 Human Review Center.
"""
import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models.collaboration import (
    AgentCollaboration,
    AgentCollaborativeFinding,
    AgentDelegation,
)
from app.models.orchestration import (
    OrchestrationConflict,
    OrchestrationResult,
    OrchestrationRun,
)
from app.services.orchestration.conflicts import detect_and_resolve_conflicts
from app.services.orchestration.state_machine import transition_run


def compute_evidence_fingerprint(evidence_refs: list[dict[str, Any]]) -> str:
    """Computes canonical SHA-256 fingerprint of underlying evidence references."""
    canonical_items = []
    for ref in evidence_refs or []:
        if not isinstance(ref, dict):
            continue
        norm = {
            "source": str(ref.get("source", "")).strip().lower(),
            "record_ids": sorted(str(x) for x in (ref.get("record_ids") or ref.get("ids") or [])),
            "id": str(ref.get("id", "")) if ref.get("id") is not None else "",
        }
        canonical_items.append(norm)
    canonical_items.sort(key=lambda x: json.dumps(x, sort_keys=True))
    raw = json.dumps(canonical_items, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def aggregate_collaboration(
    db: Session,
    collaboration: AgentCollaboration,
    run: OrchestrationRun,
) -> dict[str, Any]:
    """Consolidates collaborative findings, detects duplicates/conflicts, updates status."""
    delegations = (
        db.query(AgentDelegation)
        .filter(AgentDelegation.collaboration_id == collaboration.id)
        .all()
    )
    findings = (
        db.query(AgentCollaborativeFinding)
        .filter(AgentCollaborativeFinding.collaboration_id == collaboration.id)
        .order_by(AgentCollaborativeFinding.created_at.asc(), AgentCollaborativeFinding.id.asc())
        .all()
    )

    valid_findings = [f for f in findings if f.validation_status == "VALID"]
    dup_count = sum(1 for f in valid_findings if f.is_duplicate_evidence)
    participating = sorted(
        {d.requesting_agent_key for d in delegations}
        | {d.target_agent_key for d in delegations}
        | {f.originating_agent_key for f in findings}
    )

    missing_info: list[str] = []
    if not valid_findings:
        missing_info.append("No validated collaborative findings submitted yet.")
    if any(d.status in ("FAILED", "TIMED_OUT", "REJECTED", "CANCELLED") for d in delegations):
        failed_keys = sorted({f"{d.target_agent_key}({d.status})" for d in delegations if d.status in ("FAILED", "TIMED_OUT", "REJECTED", "CANCELLED")})
        missing_info.append(f"Incomplete delegation(s): {', '.join(failed_keys)}.")
    if any(len(f.evidence_refs_json or []) == 0 for f in valid_findings):
        missing_info.append("One or more validated findings lack explicit evidence references.")

    # Reuse Phase 7.1 conflict detector by projecting valid collaborative findings
    # alongside existing run results into lightweight OrchestrationResult-like objects.
    existing_results = (
        db.query(OrchestrationResult)
        .filter(
            OrchestrationResult.run_id == run.id,
            OrchestrationResult.validation_status == "VALID",
        )
        .all()
    )
    projected = list(existing_results)
    for f in valid_findings:
        projected.append(
            OrchestrationResult(
                result_uid=f.finding_uid,
                run_id=run.id,
                task_id=f.source_task_id or 0,
                agent_key=f.originating_agent_key,
                outlet_id=f.outlet_id,
                validation_status="VALID",
                result_kind=f.finding_type if f.finding_type in ("fact", "prediction", "recommendation", "simulation") else "fact",
                signal_direction=f.signal_direction,
                severity=f.severity,
                summary=f.summary,
                evidence_refs_json=f.evidence_refs_json or [],
                confidence=f.confidence,
                data_timestamp=f.data_timestamp,
            )
        )

    detected_conflicts = detect_and_resolve_conflicts(run.id, run.outlet_id, projected)
    existing_conflict_pairs = {
        (tuple(sorted(c.involved_result_uids_json or [])), c.conflict_type)
        for c in db.query(OrchestrationConflict).filter(OrchestrationConflict.run_id == run.id).all()
    }
    new_conflicts: list[OrchestrationConflict] = []
    for c in detected_conflicts:
        pair_key = (tuple(sorted(c.involved_result_uids_json or [])), c.conflict_type)
        if pair_key not in existing_conflict_pairs:
            db.add(c)
            new_conflicts.append(c)
            existing_conflict_pairs.add(pair_key)
    if new_conflicts:
        db.flush()

    all_conflicts = db.query(OrchestrationConflict).filter(OrchestrationConflict.run_id == run.id).all()
    unresolved_conflicts = [c for c in all_conflicts if c.requires_human_review]

    needs_review = bool(unresolved_conflicts) or (len(valid_findings) == 0 and any(d.status not in ("REQUESTED", "ACCEPTED", "RUNNING") for d in delegations))

    if needs_review:
        collab_status = "NEEDS_HUMAN_REVIEW"
    elif any(d.status in ("FAILED", "TIMED_OUT") for d in delegations) and valid_findings:
        collab_status = "PARTIALLY_COMPLETED"
    elif delegations and all(d.status in ("COMPLETED", "REJECTED", "CANCELLED") for d in delegations):
        collab_status = "COMPLETED"
    else:
        collab_status = "ACTIVE"

    collaboration.status = collab_status
    collaboration.participating_agents_json = participating
    collaboration.missing_information_json = missing_info
    collaboration.duplicate_evidence_count = dup_count
    collaboration.requires_human_review = needs_review

    if unresolved_conflicts and run.status == "COMPLETED":
        # Escalate run back? Keep Phase 7.1 strict terminal semantics — surface on collaboration!
        pass
    elif unresolved_conflicts and run.status == "PLANNED":
        run.requires_human_review = True
        run.approval_required = True
    elif unresolved_conflicts and run.status in ("VALIDATING", "CONFLICT_DETECTED", "RUNNING"):
        run.requires_human_review = True
        run.approval_required = True
        transition_run(
            db, run, "NEEDS_HUMAN_REVIEW",
            actor_type="system",
            actor_label="collaboration_aggregator",
            reason=f"Collaborative findings produced {len(unresolved_conflicts)} unresolved conflict(s).",
        )

    summary = {
        "collaboration_uid": collaboration.collaboration_uid,
        "status": collab_status,
        "participating_agents": participating,
        "delegations_total": len(delegations),
        "findings_total": len(findings),
        "findings_valid": len(valid_findings),
        "findings_rejected": len(findings) - len(valid_findings),
        "duplicate_evidence_count": dup_count,
        "independent_corroboration_note": (
            "Findings sharing identical evidence fingerprints are flagged as non-independent "
            "and do NOT count as independent corroboration."
        ),
        "confidence_note": "Confidence values are never averaged across agents or contradictory findings.",
        "conflicts_detected_total": len(all_conflicts),
        "new_conflicts_added": len(new_conflicts),
        "unresolved_conflicts_count": len(unresolved_conflicts),
        "missing_information": missing_info,
        "requires_human_review": needs_review,
        "direct_mutations_executed": False,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    collaboration.summary_json = summary
    db.flush()
    return summary
