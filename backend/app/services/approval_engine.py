"""
Phase 4.3 Human Approval Engine
---------------------------------
Reusable, policy-driven, multi-level approval service integrated with:
- Recommendations (Phase 4.1)
- Workflow Engine `approval_required` pause/resume (Phase 4.2)
- Append-only DecisionAuditLog
- Notification deduplication & commit-before-broadcast RealtimeBroker

Security guarantees:
- Strict self-approval block (`requested_by != approver.id`).
- Strict outlet/region scoping (network-wide requests require `admin`).
- Strict role hierarchy (`regional_manager` cannot approve `admin` levels).
- Immutable policy snapshot captured at submission.
- Optimistic version locking (+ FOR UPDATE on PostgreSQL) prevents race
  conditions, duplicate decisions, and double workflow resumption.
"""
import logging
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.deps import scoped_outlet_ids
from app.models.approvals import (
    ApprovalAssignment, ApprovalDecision, ApprovalPolicy, ApprovalRequest,
)
from app.models.user import Outlet, Role, User
from app.models.workflows import WorkflowDefinition, WorkflowInstance
from app.services.audit_trail import record_audit_event
from app.services.notifications import build_dedup_key, create_notification_idempotent
from app.services.realtime import broker, sanitize_payload

logger = logging.getLogger("franchiseops.approvals")

ROLE_RANK: dict[str, int] = {
    "outlet_manager": 1,
    "regional_manager": 2,
    "admin": 3,
}

APPROVAL_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"pending", "cancelled"}),
    "pending": frozenset({"partially_approved", "approved", "rejected", "escalated", "expired", "cancelled"}),
    "partially_approved": frozenset({"partially_approved", "approved", "rejected", "escalated", "expired", "cancelled"}),
    "escalated": frozenset({"partially_approved", "approved", "rejected", "expired", "cancelled"}),
    "approved": frozenset(),
    "rejected": frozenset(),
    "expired": frozenset(),
    "cancelled": frozenset(),
}

TERMINAL_APPROVAL_STATES = frozenset({"approved", "rejected", "expired", "cancelled"})

DEFAULT_POLICIES: list[dict[str, Any]] = [
    {
        "name": "PO Standard (<= INR 50,000)",
        "description": "Single regional manager approval for purchase orders up to INR 50,000.",
        "request_type": "purchase_order",
        "minimum_amount": Decimal("0.00"),
        "maximum_amount": Decimal("50000.00"),
        "required_approval_levels": 1,
        "approver_roles_json": ["regional_manager"],
        "sla_hours": 48,
        "escalation_after_hours": 168,
    },
    {
        "name": "PO High Value (> INR 50,000)",
        "description": "Sequential regional manager then admin approval for purchase orders above INR 50,000.",
        "request_type": "purchase_order",
        "minimum_amount": Decimal("50000.01"),
        "maximum_amount": None,
        "required_approval_levels": 2,
        "approver_roles_json": ["regional_manager", "admin"],
        "sla_hours": 48,
        "escalation_after_hours": 168,
    },
    {
        "name": "Audit Corrective Action",
        "description": "Admin verification required for compliance corrective actions.",
        "request_type": "audit_corrective_action",
        "minimum_amount": None,
        "maximum_amount": None,
        "required_approval_levels": 1,
        "approver_roles_json": ["admin"],
        "sla_hours": 48,
        "escalation_after_hours": 168,
    },
    {
        "name": "Campaign Budget Change",
        "description": "Regional manager review followed by admin approval for marketing budget changes.",
        "request_type": "campaign_budget_change",
        "minimum_amount": None,
        "maximum_amount": None,
        "required_approval_levels": 2,
        "approver_roles_json": ["regional_manager", "admin"],
        "sla_hours": 48,
        "escalation_after_hours": 168,
    },
    {
        "name": "Shift Adjustment",
        "description": "Single outlet manager (or higher) approval for shift schedule adjustments.",
        "request_type": "shift_adjustment",
        "minimum_amount": None,
        "maximum_amount": None,
        "required_approval_levels": 1,
        "approver_roles_json": ["outlet_manager"],
        "sla_hours": 48,
        "escalation_after_hours": 168,
    },
    {
        "name": "Default Operations Approval",
        "description": "Fallback policy requiring regional manager approval (48h SLA, 7d escalation).",
        "request_type": "default",
        "minimum_amount": None,
        "maximum_amount": None,
        "required_approval_levels": 1,
        "approver_roles_json": ["regional_manager"],
        "sla_hours": 48,
        "escalation_after_hours": 168,
    },
]


class ApprovalError(RuntimeError):
    """Validation or policy error (maps to HTTP 400)."""


class ApprovalPermissionError(ApprovalError):
    """Unauthorized approval action (maps to HTTP 403)."""


class ApprovalTransitionError(ApprovalError):
    """Invalid state transition or concurrent conflict (maps to HTTP 409)."""


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _validate_transition(current: str, target: str) -> None:
    if target not in APPROVAL_TRANSITIONS.get(current, frozenset()):
        raise ApprovalTransitionError(f"Invalid approval transition: '{current}' -> '{target}'.")


def ensure_default_policies(db: Session) -> None:
    """Idempotently seeds the approved default policies if missing."""
    created = False
    for spec in DEFAULT_POLICIES:
        exists = db.query(ApprovalPolicy).filter(
            ApprovalPolicy.name == spec["name"],
            ApprovalPolicy.request_type == spec["request_type"],
            ApprovalPolicy.outlet_id.is_(None),
        ).first()
        if not exists:
            db.add(ApprovalPolicy(**spec, is_active=True, version=1))
            created = True
    if created:
        db.commit()


def validate_policy_payload(required_levels: int, approver_roles: list[str], min_amt, max_amt) -> None:
    if required_levels < 1 or required_levels > 5:
        raise ApprovalError("required_approval_levels must be between 1 and 5.")
    if not approver_roles or len(approver_roles) != required_levels:
        raise ApprovalError("approver_roles length must equal required_approval_levels.")
    for r in approver_roles:
        if r not in ROLE_RANK:
            raise ApprovalError(f"Unknown approver role '{r}'. Allowed: {sorted(ROLE_RANK)}")
    if min_amt is not None and max_amt is not None and Decimal(str(min_amt)) > Decimal(str(max_amt)):
        raise ApprovalError("minimum_amount cannot exceed maximum_amount.")


def select_policy(
    db: Session,
    *,
    request_type: str,
    outlet_id: Optional[int] = None,
    estimated_cost: Optional[Decimal] = None,
    risk_class: str = "approval_required",
) -> ApprovalPolicy:
    """Deterministically selects the best active policy for a request."""
    ensure_default_policies(db)
    candidates = db.query(ApprovalPolicy).filter(
        ApprovalPolicy.is_active.is_(True),
        ApprovalPolicy.request_type.in_([request_type, "default"]),
    ).all()

    cost_val = Decimal(str(estimated_cost)) if estimated_cost is not None else None
    matched: list[ApprovalPolicy] = []
    for p in candidates:
        if p.outlet_id is not None and p.outlet_id != outlet_id:
            continue
        if p.risk_class and p.risk_class != risk_class and p.request_type != "default":
            continue
        if cost_val is not None:
            if p.minimum_amount is not None and cost_val < Decimal(str(p.minimum_amount)):
                continue
            if p.maximum_amount is not None and cost_val > Decimal(str(p.maximum_amount)):
                continue
        else:
            # When amount is omitted, skip policies restricted strictly to a high min threshold
            if p.minimum_amount is not None and Decimal(str(p.minimum_amount)) > Decimal("0"):
                continue
        matched.append(p)

    if not matched:
        raise ApprovalError(f"No active approval policy matches request_type='{request_type}'.")

    def _sort_key(p: ApprovalPolicy):
        return (
            1 if (p.outlet_id is not None and p.outlet_id == outlet_id) else 0,
            1 if p.request_type == request_type else 0,
            float(p.minimum_amount) if p.minimum_amount is not None else -1.0,
            p.version,
            p.id,
        )

    matched.sort(key=_sort_key, reverse=True)
    return matched[0]


def _snapshot_policy(policy: ApprovalPolicy) -> dict[str, Any]:
    return {
        "id": policy.id,
        "name": policy.name,
        "version": policy.version,
        "request_type": policy.request_type,
        "risk_class": policy.risk_class,
        "required_approval_levels": policy.required_approval_levels,
        "approver_roles": list(policy.approver_roles_json or []),
        "sla_hours": policy.sla_hours,
        "escalation_after_hours": policy.escalation_after_hours,
    }


def _required_role_for_level(req: ApprovalRequest, level: int) -> str:
    snap = req.policy_snapshot_json or {}
    roles = snap.get("approver_roles") or ["regional_manager"]
    idx = max(0, min(level - 1, len(roles) - 1))
    base_role = roles[idx]
    if req.status == "escalated":
        # Escalated requests require at least regional_manager (or admin if already RM)
        if base_role == "outlet_manager":
            return "regional_manager"
        return "admin"
    return base_role


def check_user_can_decide(db: Session, user: User, req: ApprovalRequest) -> tuple[bool, str]:
    """Backend-enforced authorization check for approving/rejecting a request."""
    if req.requested_by is not None and user.id == req.requested_by:
        return False, "Self-approval is strictly prohibited: requester cannot approve their own request."

    allowed = scoped_outlet_ids(user, db)
    if req.outlet_id is None:
        if allowed is not None:
            return False, "Only admins can decide network-wide approval requests."
    elif allowed is not None and req.outlet_id not in allowed:
        return False, "Not authorized for this outlet's approval requests."

    required_role = _required_role_for_level(req, req.current_approval_level)
    if ROLE_RANK.get(user.role.name, 0) < ROLE_RANK.get(required_role, 99):
        return False, f"Level {req.current_approval_level} requires '{required_role}' (or higher) authority."

    return True, ""


def _eligible_approvers(db: Session, role_name: str, outlet_id: Optional[int], exclude_user_id: Optional[int]) -> list[User]:
    min_rank = ROLE_RANK.get(role_name, 3)
    target_roles = [r for r, rank in ROLE_RANK.items() if rank >= min_rank]
    users = db.query(User).join(Role).filter(Role.name.in_(target_roles), User.is_active.is_(True)).all()
    out: list[User] = []
    for u in users:
        if exclude_user_id is not None and u.id == exclude_user_id:
            continue
        if outlet_id is None:
            if u.role.name == "admin":
                out.append(u)
        else:
            allowed = scoped_outlet_ids(u, db)
            if allowed is None or outlet_id in allowed:
                out.append(u)
    return out


def _notify_users(
    db: Session,
    users: list[User],
    *,
    event_type: str,
    title: str,
    message: str,
    severity: str,
    outlet_id: Optional[int],
    correlation_id: Optional[str],
    window_seconds: int = 3600,
) -> list[dict[str, Any]]:
    pending_ws: list[dict[str, Any]] = []
    seen: set[int] = set()
    for u in users:
        if u.id in seen:
            continue
        seen.add(u.id)
        dk = build_dedup_key(user_id=u.id, event_type=event_type, outlet_id=outlet_id, window_seconds=window_seconds)
        notif, created = create_notification_idempotent(
            db, user_id=u.id, outlet_id=outlet_id, severity=severity,
            dedup_key=dk, title=title, message=message,
        )
        if created and notif is not None:
            pending_ws.append({
                "event_type": "notification.created",
                "payload": {"id": notif.id, "title": title, "severity": severity, "message": message},
                "outlet_id": outlet_id, "source": "approval_engine",
                "correlation_id": correlation_id, "target_user_id": u.id,
            })
    return pending_ws


def _gen_request_number() -> str:
    yr = datetime.now(timezone.utc).year
    return f"APR-{yr}-{uuid.uuid4().hex[:6].upper()}"


def create_approval_request(
    db: Session,
    *,
    title: str,
    request_type: str,
    requested_by: Optional[int],
    description: Optional[str] = None,
    outlet_id: Optional[int] = None,
    recommendation_id: Optional[int] = None,
    workflow_instance_id: Optional[int] = None,
    workflow_step_execution_id: Optional[int] = None,
    correlation_id: Optional[str] = None,
    risk_class: str = "approval_required",
    severity: str = "medium",
    estimated_cost: Optional[Decimal] = None,
    currency: str = "INR",
    payload_snapshot: Optional[dict[str, Any]] = None,
    idempotency_key: Optional[str] = None,
    auto_submit: bool = False,
) -> tuple[ApprovalRequest, bool]:
    if idempotency_key:
        existing = db.query(ApprovalRequest).filter(ApprovalRequest.idempotency_key == idempotency_key).first()
        if existing:
            return existing, False

    req = ApprovalRequest(
        request_number=_gen_request_number(),
        title=title[:255],
        description=description,
        request_type=request_type[:60],
        recommendation_id=recommendation_id,
        workflow_instance_id=workflow_instance_id,
        workflow_step_execution_id=workflow_step_execution_id,
        requested_by=requested_by,
        outlet_id=outlet_id,
        correlation_id=correlation_id or uuid.uuid4().hex,
        risk_class=risk_class,
        severity=severity,
        estimated_cost=estimated_cost,
        currency=currency,
        payload_snapshot_json=sanitize_payload(payload_snapshot or {}),
        status="draft",
        idempotency_key=idempotency_key,
        version=1,
    )
    try:
        db.add(req)
        db.flush()
    except IntegrityError:
        db.rollback()
        if idempotency_key:
            existing = db.query(ApprovalRequest).filter(ApprovalRequest.idempotency_key == idempotency_key).first()
            if existing:
                return existing, False
        raise

    record_audit_event(
        db, entity_type="approval", entity_id=req.id, event_name="approval.created",
        actor_type="user" if requested_by else "system",
        actor_label=f"user:{requested_by}" if requested_by else "system",
        actor_user_id=requested_by, outlet_id=req.outlet_id,
        correlation_id=req.correlation_id, from_state=None, to_state="draft",
        metadata={"request_number": req.request_number, "request_type": request_type},
    )
    db.commit()
    db.refresh(req)

    if auto_submit:
        req = submit_approval_request(db, req.id, actor_user_id=requested_by)
    return req, True


def submit_approval_request(
    db: Session,
    request_id: int,
    *,
    actor_user_id: Optional[int] = None,
) -> ApprovalRequest:
    req = db.query(ApprovalRequest).filter(ApprovalRequest.id == request_id).first()
    if not req:
        raise ApprovalError("Approval request not found.")
    _validate_transition(req.status, "pending")

    policy = select_policy(
        db,
        request_type=req.request_type,
        outlet_id=req.outlet_id,
        estimated_cost=req.estimated_cost,
        risk_class=req.risk_class,
    )
    snap = _snapshot_policy(policy)
    now = datetime.now(timezone.utc)
    level_1_role = snap["approver_roles"][0]

    req.approval_policy_id = policy.id
    req.policy_snapshot_json = snap
    req.required_approval_levels = policy.required_approval_levels
    req.current_approval_level = 1
    req.status = "pending"
    req.submitted_at = now
    req.due_at = now + timedelta(hours=policy.sla_hours)
    req.expires_at = now + timedelta(hours=policy.escalation_after_hours)
    req.version += 1

    assign = ApprovalAssignment(
        approval_request_id=req.id,
        approval_level=1,
        assigned_role=level_1_role,
        status="active",
        assigned_by=actor_user_id,
    )
    db.add(assign)

    record_audit_event(
        db, entity_type="approval", entity_id=req.id, event_name="approval.requested",
        actor_type="user" if actor_user_id else "system",
        actor_label=f"user:{actor_user_id}" if actor_user_id else "system",
        actor_user_id=actor_user_id, outlet_id=req.outlet_id,
        correlation_id=req.correlation_id, from_state="draft", to_state="pending",
        metadata={"policy_id": policy.id, "policy_version": policy.version, "levels": policy.required_approval_levels},
    )
    approvers = _eligible_approvers(db, level_1_role, req.outlet_id, exclude_user_id=req.requested_by)
    notif_ws = _notify_users(
        db, approvers,
        event_type=f"approval.requested.{req.id}.L1",
        title=f"Approval Needed: {req.title}",
        message=f"Request {req.request_number} ({req.request_type}) requires level 1 ({level_1_role}) review.",
        severity=req.severity, outlet_id=req.outlet_id, correlation_id=req.correlation_id,
    )
    db.commit()
    db.refresh(req)

    broker.publish(
        "approval.requested",
        {
            "id": req.id, "request_number": req.request_number, "title": req.title,
            "request_type": req.request_type, "status": req.status,
            "current_level": req.current_approval_level, "required_levels": req.required_approval_levels,
            "workflow_instance_id": req.workflow_instance_id,
        },
        outlet_id=req.outlet_id, source="approval_engine", correlation_id=req.correlation_id,
    )
    broker.publish(
        "approval.assigned",
        {"id": req.id, "request_number": req.request_number, "level": 1, "assigned_role": level_1_role},
        outlet_id=req.outlet_id, source="approval_engine", correlation_id=req.correlation_id,
    )
    if notif_ws:
        broker.publish_batch(notif_ws)
    return req


def _lock_request(db: Session, request_id: int) -> ApprovalRequest:
    q = db.query(ApprovalRequest).filter(ApprovalRequest.id == request_id)
    if db.get_bind().dialect.name == "postgresql":
        q = q.with_for_update()
    req = q.first()
    if not req:
        raise ApprovalError("Approval request not found.")
    return req


def _resume_or_fail_linked_workflow(
    db: Session,
    req: ApprovalRequest,
    *,
    outcome: str,
    actor_user_id: Optional[int],
    reason: Optional[str] = None,
) -> None:
    if not req.workflow_instance_id:
        return
    from app.services.workflow_engine import _finalize_instance, run_workflow_instance

    inst = db.query(WorkflowInstance).filter(WorkflowInstance.id == req.workflow_instance_id).first()
    if not inst or inst.status != "paused":
        return

    if outcome == "approved":
        # Find the step immediately AFTER the paused approval_required step
        defn = db.query(WorkflowDefinition).filter(WorkflowDefinition.id == inst.workflow_definition_id).one()
        ordered = sorted(defn.steps, key=lambda s: (s.sequence, s.id))
        cur_idx = next((i for i, s in enumerate(ordered) if s.step_key == inst.current_step), -1)
        next_key: Optional[str] = None
        if cur_idx >= 0:
            cur_step = ordered[cur_idx]
            if cur_step.next_step_key:
                next_key = cur_step.next_step_key
            elif cur_idx + 1 < len(ordered):
                next_key = ordered[cur_idx + 1].step_key

        if next_key is None:
            _finalize_instance(
                db, inst, "completed", actor_user_id=actor_user_id,
                reason=f"Approval {req.request_number} completed final workflow step.",
            )
            return

        # Resume atomically via workflow engine's optimistic version lock
        run_workflow_instance(db, inst.id, actor_user_id=actor_user_id, resume_from_step=next_key)
    elif outcome == "rejected":
        _finalize_instance(
            db, inst, "failed", actor_user_id=actor_user_id,
            error_details=f"Approval {req.request_number} rejected: {reason or 'No reason provided'}",
        )
    elif outcome == "expired":
        _finalize_instance(
            db, inst, "expired", actor_user_id=None,
            error_details=f"Approval {req.request_number} expired.",
        )


def decide_approval_request(
    db: Session,
    request_id: int,
    *,
    user: User,
    decision: str,  # approved | rejected
    comments: Optional[str] = None,
    expected_version: Optional[int] = None,
) -> ApprovalRequest:
    if decision not in ("approved", "rejected"):
        raise ApprovalError("decision must be 'approved' or 'rejected'.")
    if decision == "rejected" and not (comments and comments.strip()):
        raise ApprovalError("Rejection requires non-empty comments explaining the reason.")

    req = _lock_request(db, request_id)
    if expected_version is not None and req.version != expected_version:
        raise ApprovalTransitionError("Approval request was updated concurrently; reload and retry.")

    if req.status in TERMINAL_APPROVAL_STATES:
        raise ApprovalTransitionError(f"Approval request is already in terminal state '{req.status}'.")
    if req.status not in ("pending", "partially_approved", "escalated"):
        raise ApprovalTransitionError(f"Cannot decide approval request in status '{req.status}'.")

    # Enforce expiry immediately before allowing approval
    now = datetime.now(timezone.utc)
    if req.expires_at and now >= _as_utc(req.expires_at):
        _expire_single(db, req, now)
        raise ApprovalTransitionError("Approval request has expired and cannot be approved or rejected.")

    ok, err_msg = check_user_can_decide(db, user, req)
    if not ok:
        raise ApprovalPermissionError(err_msg)

    # Guard against duplicate replay decisions at this level by the same user
    dup = db.query(ApprovalDecision).filter(
        ApprovalDecision.approval_request_id == req.id,
        ApprovalDecision.approval_level == req.current_approval_level,
        ApprovalDecision.decided_by == user.id,
        ApprovalDecision.decision == decision,
    ).first()
    if dup:
        raise ApprovalTransitionError("Duplicate decision rejected: you already recorded this decision.")

    prev_status = req.status
    cur_level = req.current_approval_level
    expected_ver = req.version
    is_final_approval = (decision == "approved" and cur_level >= req.required_approval_levels)
    if decision == "rejected":
        new_status = "rejected"
    elif is_final_approval:
        new_status = "approved"
    else:
        new_status = "partially_approved"

    _validate_transition(prev_status, new_status)

    # Optimistic compare-and-swap update (works across both PG and SQLite)
    updates: dict[Any, Any] = {
        ApprovalRequest.status: new_status,
        ApprovalRequest.version: expected_ver + 1,
    }
    if new_status == "partially_approved":
        updates[ApprovalRequest.current_approval_level] = cur_level + 1
    if new_status in ("approved", "rejected"):
        updates[ApprovalRequest.completed_at] = now

    rows = db.query(ApprovalRequest).filter(
        ApprovalRequest.id == req.id, ApprovalRequest.version == expected_ver,
    ).update(updates, synchronize_session=False)
    if rows != 1:
        db.rollback()
        raise ApprovalTransitionError("Concurrent approval decision detected; reload and retry.")

    try:
        db.add(ApprovalDecision(
            approval_request_id=req.id,
            approval_level=cur_level,
            decision=decision,
            decided_by=user.id,
            comments=comments,
            previous_status=prev_status,
            new_status=new_status,
        ))
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ApprovalTransitionError("Duplicate approval decision blocked by database constraint.")

    # Complete active assignment(s) for current level
    db.query(ApprovalAssignment).filter(
        ApprovalAssignment.approval_request_id == req.id,
        ApprovalAssignment.approval_level == cur_level,
        ApprovalAssignment.status == "active",
    ).update({"status": "completed", "completed_at": now}, synchronize_session=False)

    notif_ws: list[dict[str, Any]] = []
    next_role: Optional[str] = None
    if new_status == "partially_approved":
        next_level = cur_level + 1
        snap = req.policy_snapshot_json or {}
        roles = snap.get("approver_roles") or ["admin"]
        next_role = roles[min(next_level - 1, len(roles) - 1)]
        db.add(ApprovalAssignment(
            approval_request_id=req.id,
            approval_level=next_level,
            assigned_role=next_role,
            status="active",
            assigned_by=user.id,
        ))
        next_approvers = _eligible_approvers(db, next_role, req.outlet_id, exclude_user_id=req.requested_by)
        notif_ws.extend(_notify_users(
            db, next_approvers,
            event_type=f"approval.assigned.{req.id}.L{next_level}",
            title=f"Level {next_level} Approval Needed: {req.title}",
            message=f"{req.request_number} passed level {cur_level} and awaits level {next_level} ({next_role}).",
            severity=req.severity, outlet_id=req.outlet_id, correlation_id=req.correlation_id,
        ))
    elif req.requested_by:
        requester = db.query(User).filter(User.id == req.requested_by).first()
        if requester:
            notif_ws.extend(_notify_users(
                db, [requester],
                event_type=f"approval.{new_status}.{req.id}",
                title=f"Approval {new_status.title()}: {req.title}",
                message=f"Request {req.request_number} was {new_status} by {user.full_name}.",
                severity="high" if new_status == "rejected" else "low",
                outlet_id=req.outlet_id, correlation_id=req.correlation_id,
            ))

    event_name = f"approval.{new_status}"
    record_audit_event(
        db, entity_type="approval", entity_id=req.id, event_name=event_name,
        actor_type="user", actor_label=user.full_name, actor_user_id=user.id,
        outlet_id=req.outlet_id, correlation_id=req.correlation_id,
        from_state=prev_status, to_state=new_status, reason=comments,
        metadata={"level": cur_level, "decision": decision},
    )
    db.commit()
    db.refresh(req)

    broker.publish(
        event_name,
        {
            "id": req.id, "request_number": req.request_number, "status": req.status,
            "approval_level": cur_level, "decided_by": user.full_name,
            "workflow_instance_id": req.workflow_instance_id,
        },
        outlet_id=req.outlet_id, source=f"user:{user.id}", correlation_id=req.correlation_id,
    )
    if next_role:
        broker.publish(
            "approval.assigned",
            {"id": req.id, "request_number": req.request_number, "level": cur_level + 1, "assigned_role": next_role},
            outlet_id=req.outlet_id, source="approval_engine", correlation_id=req.correlation_id,
        )
    if notif_ws:
        broker.publish_batch(notif_ws)

    # Sync any linked Phase 4.4 ActionRecord before workflow resume/fail
    from app.services.action_engine import execute_action, sync_action_with_approval
    linked_action = sync_action_with_approval(db, req, outcome=new_status)

    # Trigger linked workflow ONLY on final approval or rejection
    if new_status == "approved":
        if linked_action is not None and linked_action.source_workflow_instance_id:
            if linked_action.status == "approved":
                exec_user = db.query(User).filter(User.id == user.id).first()
                try:
                    done_action = execute_action(db, linked_action.id, user=exec_user)
                    if done_action.status == "completed":
                        _resume_or_fail_linked_workflow(db, req, outcome="approved", actor_user_id=user.id)
                    else:
                        _resume_or_fail_linked_workflow(
                            db, req, outcome="rejected", actor_user_id=user.id,
                            reason=f"Action #{done_action.id} execution failed.",
                        )
                except Exception as exc:
                    _resume_or_fail_linked_workflow(
                        db, req, outcome="rejected", actor_user_id=user.id,
                        reason=f"Action #{linked_action.id} failed validation/execution: {exc}",
                    )
            else:
                _resume_or_fail_linked_workflow(
                    db, req, outcome="rejected", actor_user_id=user.id,
                    reason=linked_action.manual_intervention_reason or "Action invalidated after approval.",
                )
        else:
            _resume_or_fail_linked_workflow(db, req, outcome="approved", actor_user_id=user.id)
    elif new_status == "rejected":
        _resume_or_fail_linked_workflow(db, req, outcome="rejected", actor_user_id=user.id, reason=comments)

    return req


def cancel_approval_request(db: Session, req: ApprovalRequest, *, user: User, reason: Optional[str] = None) -> ApprovalRequest:
    _validate_transition(req.status, "cancelled")
    prev = req.status
    now = datetime.now(timezone.utc)
    req.status = "cancelled"
    req.completed_at = now
    req.version += 1
    db.query(ApprovalAssignment).filter(
        ApprovalAssignment.approval_request_id == req.id,
        ApprovalAssignment.status == "active",
    ).update({"status": "cancelled", "completed_at": now}, synchronize_session=False)
    record_audit_event(
        db, entity_type="approval", entity_id=req.id, event_name="approval.cancelled",
        actor_type="user", actor_label=user.full_name, actor_user_id=user.id,
        outlet_id=req.outlet_id, correlation_id=req.correlation_id,
        from_state=prev, to_state="cancelled", reason=reason or "Cancelled by user.",
    )
    db.commit()
    db.refresh(req)
    broker.publish(
        "approval.cancelled",
        {"id": req.id, "request_number": req.request_number, "status": "cancelled"},
        outlet_id=req.outlet_id, source=f"user:{user.id}", correlation_id=req.correlation_id,
    )
    return req


def escalate_approval_request(
    db: Session, req: ApprovalRequest, *, actor_user_id: Optional[int] = None, reason: Optional[str] = None,
) -> ApprovalRequest:
    _validate_transition(req.status, "escalated")
    prev = req.status
    now = datetime.now(timezone.utc)
    req.status = "escalated"
    req.escalated_at = now
    req.version += 1

    new_role = _required_role_for_level(req, req.current_approval_level)
    db.query(ApprovalAssignment).filter(
        ApprovalAssignment.approval_request_id == req.id,
        ApprovalAssignment.status == "active",
    ).update({"status": "reassigned", "completed_at": now}, synchronize_session=False)
    db.add(ApprovalAssignment(
        approval_request_id=req.id,
        approval_level=req.current_approval_level,
        assigned_role=new_role,
        status="active",
        assigned_by=actor_user_id,
    ))
    record_audit_event(
        db, entity_type="approval", entity_id=req.id, event_name="approval.escalated",
        actor_type="user" if actor_user_id else "system",
        actor_label=f"user:{actor_user_id}" if actor_user_id else "sla_scheduler",
        actor_user_id=actor_user_id, outlet_id=req.outlet_id,
        correlation_id=req.correlation_id, from_state=prev, to_state="escalated",
        reason=reason or "Escalated due to SLA threshold.", metadata={"new_role": new_role},
    )
    targets = _eligible_approvers(db, new_role, req.outlet_id, exclude_user_id=req.requested_by)
    notif_ws = _notify_users(
        db, targets,
        event_type=f"approval.escalated.{req.id}",
        title=f"ESCALATED Approval: {req.title}",
        message=f"Request {req.request_number} escalated to {new_role}.",
        severity="critical", outlet_id=req.outlet_id, correlation_id=req.correlation_id,
    )
    db.commit()
    db.refresh(req)
    broker.publish(
        "approval.escalated",
        {"id": req.id, "request_number": req.request_number, "status": "escalated", "assigned_role": new_role},
        outlet_id=req.outlet_id, source="approval_engine", correlation_id=req.correlation_id,
    )
    if notif_ws:
        broker.publish_batch(notif_ws)
    return req


def reassign_approval_request(
    db: Session, req: ApprovalRequest, *, target_user_id: int, actor: User, reason: Optional[str] = None,
) -> ApprovalRequest:
    if req.status in TERMINAL_APPROVAL_STATES:
        raise ApprovalTransitionError(f"Cannot reassign terminal request '{req.status}'.")
    target = db.query(User).filter(User.id == target_user_id, User.is_active.is_(True)).first()
    if not target:
        raise ApprovalError("Target approver user not found or inactive.")
    ok, err_msg = check_user_can_decide(db, target, req)
    if not ok:
        raise ApprovalPermissionError(f"Target user cannot be assigned: {err_msg}")

    now = datetime.now(timezone.utc)
    db.query(ApprovalAssignment).filter(
        ApprovalAssignment.approval_request_id == req.id,
        ApprovalAssignment.approval_level == req.current_approval_level,
        ApprovalAssignment.status == "active",
    ).update({"status": "reassigned", "completed_at": now}, synchronize_session=False)
    db.add(ApprovalAssignment(
        approval_request_id=req.id,
        approval_level=req.current_approval_level,
        assigned_role=target.role.name,
        assigned_user_id=target.id,
        status="active",
        assigned_by=actor.id,
    ))
    record_audit_event(
        db, entity_type="approval", entity_id=req.id, event_name="approval.reassigned",
        actor_type="user", actor_label=actor.full_name, actor_user_id=actor.id,
        outlet_id=req.outlet_id, correlation_id=req.correlation_id,
        from_state=req.status, to_state=req.status, reason=reason,
        metadata={"target_user_id": target.id, "target_role": target.role.name},
    )
    notif_ws = _notify_users(
        db, [target],
        event_type=f"approval.assigned.{req.id}.u{target.id}",
        title=f"Approval Assigned: {req.title}",
        message=f"Request {req.request_number} was assigned to you by {actor.full_name}.",
        severity=req.severity, outlet_id=req.outlet_id, correlation_id=req.correlation_id,
    )
    db.commit()
    db.refresh(req)
    broker.publish(
        "approval.assigned",
        {"id": req.id, "request_number": req.request_number, "assigned_user_id": target.id},
        outlet_id=req.outlet_id, source=f"user:{actor.id}", correlation_id=req.correlation_id,
    )
    if notif_ws:
        broker.publish_batch(notif_ws)
    return req


def _expire_single(db: Session, req: ApprovalRequest, now: datetime) -> None:
    prev = req.status
    req.status = "expired"
    req.completed_at = now
    req.version += 1
    db.query(ApprovalAssignment).filter(
        ApprovalAssignment.approval_request_id == req.id,
        ApprovalAssignment.status == "active",
    ).update({"status": "cancelled", "completed_at": now}, synchronize_session=False)
    record_audit_event(
        db, entity_type="approval", entity_id=req.id, event_name="approval.expired",
        actor_type="system", actor_label="sla_scheduler",
        outlet_id=req.outlet_id, correlation_id=req.correlation_id,
        from_state=prev, to_state="expired", reason="Approval TTL expired.",
    )
    db.commit()
    broker.publish(
        "approval.expired",
        {"id": req.id, "request_number": req.request_number, "status": "expired"},
        outlet_id=req.outlet_id, source="sla_scheduler", correlation_id=req.correlation_id,
    )
    from app.services.action_engine import sync_action_with_approval
    sync_action_with_approval(db, req, outcome="expired")
    _resume_or_fail_linked_workflow(db, req, outcome="expired", actor_user_id=None)


def process_approval_slas(db: Session, *, now: Optional[datetime] = None) -> dict[str, int]:
    """
    Idempotent SLA scanner (invoked by APScheduler every 15 minutes):
    - Sends reminder at >= 75% of SLA window elapsed.
    - Escalates requests past `due_at`.
    - Expires requests past `expires_at` (and expires linked paused workflow).
    Note: business-hours/holiday calendars are not yet configured (wall-clock UTC SLA).
    """
    ts = now or datetime.now(timezone.utc)
    open_reqs = db.query(ApprovalRequest).filter(
        ApprovalRequest.status.in_(["pending", "partially_approved", "escalated"]),
    ).all()
    reminded = escalated = expired = 0
    for req in open_reqs:
        if req.expires_at and ts >= _as_utc(req.expires_at):
            _expire_single(db, req, ts)
            expired += 1
            continue
        if req.status != "escalated" and req.due_at and ts >= _as_utc(req.due_at):
            escalate_approval_request(db, req, actor_user_id=None, reason="SLA due_at elapsed.")
            escalated += 1
            continue
        if req.submitted_at and req.due_at and req.status in ("pending", "partially_approved"):
            total_s = max(1.0, (_as_utc(req.due_at) - _as_utc(req.submitted_at)).total_seconds())
            elapsed_s = (ts - _as_utc(req.submitted_at)).total_seconds()
            if elapsed_s >= 0.75 * total_s:
                role = _required_role_for_level(req, req.current_approval_level)
                targets = _eligible_approvers(db, role, req.outlet_id, exclude_user_id=req.requested_by)
                ws = _notify_users(
                    db, targets,
                    event_type=f"approval.reminder.{req.id}.L{req.current_approval_level}",
                    title=f"Reminder: Approval Due Soon — {req.title}",
                    message=f"Request {req.request_number} is approaching its SLA deadline.",
                    severity="high", outlet_id=req.outlet_id, correlation_id=req.correlation_id,
                    window_seconds=21600,  # at most once per 6h per user
                )
                if ws:
                    db.commit()
                    broker.publish(
                        "approval.reminder",
                        {"id": req.id, "request_number": req.request_number},
                        outlet_id=req.outlet_id, source="sla_scheduler", correlation_id=req.correlation_id,
                    )
                    broker.publish_batch(ws)
                    reminded += 1
    return {"reminded": reminded, "escalated": escalated, "expired": expired}
