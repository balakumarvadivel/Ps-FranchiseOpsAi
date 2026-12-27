"""
Module 7, Phase 7.2 — Controlled Action Proposal Bridge.

Bridges validated orchestration findings / human conflict decisions into the
EXISTING Phase 4.4 Safe Action Execution Engine (`action_engine.create_action_record`)
and Phase 4.3 Human Approval Engine (`ApprovalRequest`).

CRITICAL SECURITY BOUNDARIES:
- Proposals are NOT executions. NEVER calls `execute_action()`.
- Only real registered action types from `app.services.action_registry.ACTION_REGISTRY`
  are permitted. Unsupported or malformed payloads are rejected.
- Caller role must satisfy `spec.allowed_roles`.
- Risk classification, cost estimation, and approval requirements are ALWAYS
  computed server-side — never accepted from the client.
- Non-empty evidence references and business justification are mandatory.
- Zero direct inventory, purchase-order, staffing, or notification mutations.
"""
import uuid
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.actions import ActionRecord
from app.models.approvals import ApprovalRequest
from app.models.orchestration import (
    OrchestrationActionProposal,
    OrchestrationConflict,
    OrchestrationConflictResolution,
    OrchestrationResult,
    OrchestrationRun,
)
from app.models.user import User
from app.services.action_engine import ActionError, create_action_record
from app.services.action_registry import (
    ActionValidationError,
    compute_payload_hash,
    get_action_spec,
    validate_action_payload,
)
from app.services.audit_trail import record_audit_event
from app.services.realtime import broker, sanitize_payload


class ProposalError(ValueError):
    """Validation error (HTTP 400)."""


class ProposalPermissionError(ProposalError):
    """Role or scope violation (HTTP 403)."""


class ProposalConflictError(ProposalError):
    """Duplicate or state conflict error (HTTP 409)."""


def create_action_proposal(
    db: Session,
    *,
    run: OrchestrationRun,
    creator: User,
    source_result_uid: str,
    action_type: str,
    payload: dict[str, Any],
    business_justification: str,
    evidence_refs: list[dict[str, Any]],
    title: Optional[str] = None,
    conflict_uid: Optional[str] = None,
    resolution_uid: Optional[str] = None,
    idempotency_key: Optional[str] = None,
) -> tuple[OrchestrationActionProposal, bool]:
    """
    Validates and submits a controlled action proposal into the existing
    ActionRecord / ApprovalRequest pipeline WITHOUT executing any business mutation.
    """
    norm_idem = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    if norm_idem:
        existing = db.query(OrchestrationActionProposal).filter(
            OrchestrationActionProposal.idempotency_key == norm_idem
        ).first()
        if existing:
            if existing.run_id != run.id:
                raise ProposalConflictError("Idempotency key already used for a different orchestration run.")
            return existing, False

    clean_just = (business_justification or "").strip()
    if len(clean_just) < 10:
        raise ProposalError("A meaningful business_justification (at least 10 characters) is required.")

    if not evidence_refs or not isinstance(evidence_refs, list):
        raise ProposalError("At least one supporting evidence reference is required.")

    # Verify source result belongs to this run and passed validation
    src_result = db.query(OrchestrationResult).filter(
        OrchestrationResult.result_uid == source_result_uid.strip(),
        OrchestrationResult.run_id == run.id,
    ).first()
    if not src_result:
        raise ProposalError(f"Source result '{source_result_uid}' not found in orchestration run '{run.run_uid}'.")
    if src_result.validation_status != "VALID":
        raise ProposalError("Cannot create an action proposal from a REJECTED agent result.")

    # Verify optional conflict / resolution linkage belongs to this run
    conflict_obj: Optional[OrchestrationConflict] = None
    resolution_obj: Optional[OrchestrationConflictResolution] = None
    if conflict_uid:
        conflict_obj = db.query(OrchestrationConflict).filter(
            OrchestrationConflict.conflict_uid == conflict_uid.strip(),
            OrchestrationConflict.run_id == run.id,
        ).first()
        if not conflict_obj:
            raise ProposalError(f"Conflict '{conflict_uid}' not found in run '{run.run_uid}'.")
        if conflict_obj.requires_human_review:
            raise ProposalConflictError(
                "Conflict still requires human review; resolve the conflict before creating an action proposal."
            )

    if resolution_uid:
        resolution_obj = db.query(OrchestrationConflictResolution).filter(
            OrchestrationConflictResolution.resolution_uid == resolution_uid.strip(),
            OrchestrationConflictResolution.run_id == run.id,
        ).first()
        if not resolution_obj:
            raise ProposalError(f"Resolution '{resolution_uid}' not found in run '{run.run_uid}'.")

    # Validate action type & strict payload against existing ACTION_REGISTRY
    try:
        spec = get_action_spec(action_type)
        validated_payload, computed_cost = validate_action_payload(action_type, payload)
    except ActionValidationError as exc:
        raise ProposalError(str(exc)) from exc

    role_name = creator.role.name if creator.role else ""
    if role_name not in spec.allowed_roles:
        raise ProposalPermissionError(
            f"Role '{role_name}' is not authorized to propose action_type '{spec.action_type}'. "
            f"Allowed roles: {sorted(spec.allowed_roles)}."
        )

    eff_outlet_id = src_result.outlet_id if src_result.outlet_id is not None else run.outlet_id
    p_hash = compute_payload_hash(spec.action_type, eff_outlet_id, validated_payload)

    # Guard against duplicate active proposals for identical run + result + payload hash
    dup = db.query(OrchestrationActionProposal).filter(
        OrchestrationActionProposal.run_id == run.id,
        OrchestrationActionProposal.source_result_uid == src_result.result_uid,
        OrchestrationActionProposal.payload_hash == p_hash,
    ).first()
    if dup:
        raise ProposalConflictError(
            f"Duplicate action proposal already exists ({dup.proposal_uid}) for this result and payload."
        )

    proposal_uid = uuid.uuid4().hex
    action_title = (title or f"Orchestration Proposal: {spec.action_type}").strip()[:200]
    description = (
        f"{clean_just}\n"
        f"[Source Run: {run.run_uid} | Result: {src_result.result_uid} | Agent: {src_result.agent_key}]"
    )

    # Route into EXISTING Phase 4.4 Safe Action Engine with auto_submit=True.
    # For approval-required actions, this creates a Phase 4.3 ApprovalRequest (pending)
    # and sets ActionRecord to `pending_approval`. For low-risk actions, ActionRecord
    # becomes `ready` (NEVER executed here!).
    try:
        action_rec, _ = create_action_record(
            db,
            action_type=spec.action_type,
            title=action_title,
            payload=validated_payload,
            requester_id=creator.id,
            outlet_id=eff_outlet_id,
            description=description,
            correlation_id=run.correlation_id,
            idempotency_key=f"orch_prop:{proposal_uid}",
            auto_submit=True,
        )
    except ActionError as exc:
        raise ProposalError(f"Failed to register action in Safe Action Engine: {exc}") from exc

    if action_rec.status == "pending_approval":
        prop_status = "PENDING_APPROVAL"
    elif action_rec.status == "ready":
        prop_status = "READY_IN_ACTION_ENGINE"
    else:
        prop_status = "REQUIRES_REVIEW"

    proposal = OrchestrationActionProposal(
        proposal_uid=proposal_uid,
        run_id=run.id,
        conflict_id=conflict_obj.id if conflict_obj else None,
        resolution_id=resolution_obj.id if resolution_obj else None,
        source_task_id=src_result.task_id,
        source_result_uid=src_result.result_uid,
        outlet_id=eff_outlet_id,
        action_type=spec.action_type,
        validated_payload_json=sanitize_payload(validated_payload),
        payload_hash=p_hash,
        business_justification=clean_just,
        evidence_refs_json=sanitize_payload(evidence_refs),
        estimated_cost=computed_cost,
        risk_class=spec.risk_class,
        approval_required=spec.requires_approval,
        status=prop_status,
        action_record_id=action_rec.id,
        approval_request_id=action_rec.approval_request_id,
        workflow_instance_id=action_rec.source_workflow_instance_id,
        idempotency_key=norm_idem,
        created_by_user_id=creator.id,
        created_by_email=creator.email,
    )
    try:
        db.add(proposal)
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        if norm_idem:
            existing = db.query(OrchestrationActionProposal).filter(
                OrchestrationActionProposal.idempotency_key == norm_idem
            ).first()
            if existing:
                return existing, False
        raise ProposalConflictError("Concurrent duplicate proposal creation rejected.") from exc

    record_audit_event(
        db,
        entity_type="orchestration_proposal",
        entity_id=proposal.id,
        event_name="orchestration.proposal.created",
        actor_type="user",
        actor_label=f"user:{creator.email}",
        actor_user_id=creator.id,
        outlet_id=eff_outlet_id,
        correlation_id=run.correlation_id,
        from_state=None,
        to_state=prop_status,
        reason=clean_just,
        metadata={
            "run_uid": run.run_uid,
            "proposal_uid": proposal_uid,
            "source_result_uid": src_result.result_uid,
            "action_type": spec.action_type,
            "action_record_id": action_rec.id,
            "approval_request_id": action_rec.approval_request_id,
            "payload_hash": p_hash,
            "risk_class": spec.risk_class,
            "approval_required": spec.requires_approval,
            "executed": False,
        },
    )

    db.commit()
    db.refresh(proposal)

    broker.publish(
        "orchestration.proposal.created",
        {
            "run_uid": run.run_uid,
            "proposal_uid": proposal.proposal_uid,
            "action_type": proposal.action_type,
            "status": proposal.status,
            "risk_class": proposal.risk_class,
            "approval_required": bool(proposal.approval_required),
            "action_record_id": proposal.action_record_id,
            "approval_request_id": proposal.approval_request_id,
        },
        outlet_id=eff_outlet_id,
        source="proposal_bridge",
        correlation_id=run.correlation_id,
    )
    return proposal, True


def serialize_proposal_with_live_status(db: Session, p: OrchestrationActionProposal) -> dict[str, Any]:
    """Serializes proposal enriched with live status from existing Action/Approval tables."""
    action_status = None
    approval_status = None
    approval_request_number = None
    if p.action_record_id:
        act = db.query(ActionRecord).filter(ActionRecord.id == p.action_record_id).first()
        if act:
            action_status = act.status
    if p.approval_request_id:
        apr = db.query(ApprovalRequest).filter(ApprovalRequest.id == p.approval_request_id).first()
        if apr:
            approval_status = apr.status
            approval_request_number = apr.request_number

    return {
        "id": p.id,
        "proposal_uid": p.proposal_uid,
        "run_id": p.run_id,
        "conflict_id": p.conflict_id,
        "resolution_id": p.resolution_id,
        "source_task_id": p.source_task_id,
        "source_result_uid": p.source_result_uid,
        "outlet_id": p.outlet_id,
        "action_type": p.action_type,
        "payload": p.validated_payload_json or {},
        "payload_hash": p.payload_hash,
        "business_justification": p.business_justification,
        "evidence_refs": list(p.evidence_refs_json or []),
        "estimated_cost": float(p.estimated_cost) if p.estimated_cost is not None else None,
        "risk_class": p.risk_class,
        "approval_required": bool(p.approval_required),
        "status": p.status,
        "action_record_id": p.action_record_id,
        "action_status": action_status,
        "approval_request_id": p.approval_request_id,
        "approval_request_number": approval_request_number,
        "approval_status": approval_status,
        "workflow_instance_id": p.workflow_instance_id,
        "is_executed": bool(action_status in ("completed", "compensated")),
        "created_by_user_id": p.created_by_user_id,
        "created_by_email": p.created_by_email,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
    }
