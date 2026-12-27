"""
Deterministic Execution Decision Engine & Safe-Action Gate.

Enforces ALL 10 decision rules before routing ANY action to the existing
Phase 4.4 Safe Action Execution Engine (`action_engine.py`):
- Never bypasses ACTION_REGISTRY, 14 authorization checks, ApprovalEngine,
  optimistic locking, execution state machine, idempotency, or audit logs.
- Always re-assesses risk immediately before execution.
- Outputs strictly: `AUTO_EXECUTE` | `REQUIRE_HUMAN_APPROVAL` | `REJECT`.
"""
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.deps import scoped_outlet_ids
from app.models.actions import ActionRecord
from app.models.risk_autonomy import ExecutionDecision
from app.models.user import User
from app.services.action_engine import (
    ActionConflictError,
    ActionError,
    ActionPermissionError,
    create_action_record,
    execute_action,
)
from app.services.action_registry import (
    ActionValidationError,
    get_action_spec,
    validate_action_payload,
)
from app.services.intelligence.autonomy import NEVER_AUTONOMOUS_ACTIONS
from app.services.realtime import broker
from app.services.risk_autonomy.assessment import assess_action_risk
from app.services.risk_autonomy.controls import (
    RiskConflictError,
    get_control_state,
    log_risk_audit,
)
from app.services.risk_autonomy.policies import (
    RISK_RANK,
    current_policy_version,
    find_matching_policy,
    is_policy_expired,
)


def evaluate_execution_decision(
    db: Session,
    *,
    actor: User,
    action_type: str,
    payload: dict[str, Any],
    outlet_id: Optional[int],
    agent_key: Optional[str] = None,
    evidence_confidence: Optional[float] = None,
    evidence_freshness_hours: Optional[float] = None,
    evidence_refs: Optional[list[dict[str, Any]]] = None,
    has_conflict: bool = False,
    action_record_id: Optional[int] = None,
    is_reassessment: bool = False,
    idempotency_key: Optional[str] = None,
) -> ExecutionDecision:
    norm_idem = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    if norm_idem:
        existing = db.query(ExecutionDecision).filter(ExecutionDecision.idempotency_key == norm_idem).first()
        if existing:
            return existing

    matched_pol = find_matching_policy(db, action_type=action_type, outlet_id=outlet_id)
    pol_ver = current_policy_version(db, matched_pol.id) if matched_pol else None

    ra = assess_action_risk(
        db,
        actor=actor,
        action_type=action_type,
        payload=payload,
        outlet_id=outlet_id,
        agent_key=agent_key,
        evidence_confidence=evidence_confidence,
        evidence_freshness_hours=evidence_freshness_hours,
        evidence_refs=evidence_refs,
        has_conflict=has_conflict,
        action_record_id=action_record_id,
        is_reassessment=is_reassessment,
        policy=matched_pol,
    )

    blocking: list[str] = []
    reasons: list[str] = []
    checks: dict[str, bool] = {}

    # 1. Registry + payload check
    spec = None
    try:
        spec = get_action_spec(action_type)
        validate_action_payload(action_type, payload)
        checks["registry_and_payload_valid"] = True
    except ActionValidationError as exc:
        checks["registry_and_payload_valid"] = False
        blocking.append("invalid_action_or_payload")
        reasons.append(f"REJECT: {exc}")

    # 2. Role & outlet authorization (fail-closed)
    role_name = actor.role.name if actor.role else ""
    allowed_outlets = scoped_outlet_ids(actor, db)
    role_ok = bool(spec and role_name in spec.allowed_roles)
    outlet_ok = (outlet_id is not None and (allowed_outlets is None or outlet_id in allowed_outlets)) or (
        outlet_id is None and allowed_outlets is None
    )
    checks["role_authorized"] = role_ok
    checks["outlet_authorized"] = outlet_ok
    if spec and not role_ok:
        blocking.append("role_unauthorized")
        reasons.append(f"REJECT: role '{role_name}' is not authorized for '{action_type}'.")
    if not outlet_ok:
        blocking.append("cross_outlet_unauthorized")
        reasons.append("REJECT: cross-outlet or global scope is not authorized for caller.")

    # 3. Critical risk rule
    checks["not_critical_risk"] = ra.risk_level != "CRITICAL"
    if ra.risk_level == "CRITICAL":
        blocking.append("critical_risk")
        reasons.append(f"CRITICAL risk (score={float(ra.risk_score)}): autonomous execution permanently prohibited.")

    # Hard REJECT for registry/auth/cross-outlet violations
    hard_reject_gates = {"invalid_action_or_payload", "role_unauthorized", "cross_outlet_unauthorized"}
    if any(g in hard_reject_gates for g in blocking):
        decision_val = "REJECT"
        exec_status = "REJECTED"
    else:
        ctrl = get_control_state(db)
        checks["emergency_stop_inactive"] = not ctrl["emergency_stop_active"]
        checks["approval_only_inactive"] = not ctrl["approval_only_mode"]
        if ctrl["emergency_stop_active"]:
            blocking.append("emergency_stop_active")
            reasons.append("Global emergency stop is active; autonomous execution halted.")
        if ctrl["approval_only_mode"]:
            blocking.append("approval_only_mode")
            reasons.append("Global approval-only mode is active; human approval required.")

        # Allowlist / NEVER_AUTONOMOUS check
        auto_allowed_action = bool(
            spec and action_type not in NEVER_AUTONOMOUS_ACTIONS and not spec.requires_approval and spec.risk_class == "low"
        )
        checks["action_allowlisted_for_autonomy"] = auto_allowed_action
        if not auto_allowed_action:
            blocking.append("action_not_allowlisted")
            reasons.append(f"Action '{action_type}' requires human approval by registry/safety policy.")

        # Risk level gate
        checks["risk_level_low"] = ra.risk_level == "LOW"
        if ra.risk_level == "HIGH":
            blocking.append("high_risk")
            reasons.append(f"HIGH risk (score={float(ra.risk_score)}) requires human approval.")
        elif ra.risk_level == "MEDIUM":
            blocking.append("medium_risk")
            reasons.append(f"MEDIUM risk (score={float(ra.risk_score)}) requires explicit policy & approval.")

        # Evidence completeness, freshness, conflict
        checks["no_missing_evidence"] = len(ra.missing_metrics_json or []) == 0
        checks["no_conflict"] = not has_conflict
        if ra.missing_metrics_json:
            blocking.append("incomplete_evidence")
            reasons.append(f"Incomplete evidence metrics: {ra.missing_metrics_json}.")
        if has_conflict:
            blocking.append("conflicting_evidence")
            reasons.append("Conflicting evidence detected; human review required.")

        # Policy checks
        now = datetime.now(timezone.utc)
        pol_ok = False
        if not matched_pol:
            blocking.append("policy_missing")
            reasons.append("No matching autonomy policy configured; defaulting to human approval.")
        elif not matched_pol.is_enabled:
            blocking.append("policy_disabled")
            reasons.append(f"Autonomy policy '{matched_pol.policy_key}' is disabled.")
        elif is_policy_expired(matched_pol, now):
            blocking.append("policy_expired")
            reasons.append(f"Autonomy policy '{matched_pol.policy_key}' has expired.")
        elif matched_pol.autonomy_level != "restricted_low_risk_auto" or matched_pol.requires_approval:
            blocking.append("policy_requires_approval")
            reasons.append(f"Policy '{matched_pol.policy_key}' mandates human approval.")
        else:
            limits = matched_pol.limits_json or {}
            # Risk ceiling
            max_rk = (matched_pol.risk_category or "low").upper()
            if RISK_RANK.get(ra.risk_level, 4) > RISK_RANK.get(max_rk, 1):
                blocking.append("exceeds_policy_risk_limit")
                reasons.append(f"Risk level {ra.risk_level} exceeds policy limit {max_rk}.")
            # Financial ceiling
            max_cost = limits.get("max_financial_impact")
            if max_cost is not None and ra.estimated_cost is not None and float(ra.estimated_cost) > float(max_cost):
                blocking.append("exceeds_financial_limit")
                reasons.append(f"Cost {float(ra.estimated_cost):.2f} exceeds policy limit {float(max_cost):.2f}.")
            # Evidence confidence ceiling
            min_conf = limits.get("min_evidence_confidence", 80.0)
            if evidence_confidence is None or float(evidence_confidence) < float(min_conf):
                blocking.append("below_policy_confidence")
                reasons.append(f"Evidence confidence below policy threshold ({min_conf}%).")
            # Frequency cap (per UTC day)
            max_day = limits.get("max_per_day")
            if isinstance(max_day, int) and max_day >= 0:
                since_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
                cnt = db.query(func.count(ExecutionDecision.id)).filter(
                    ExecutionDecision.action_type == action_type,
                    ExecutionDecision.decision == "AUTO_EXECUTE",
                    ExecutionDecision.execution_status == "EXECUTED",
                    ExecutionDecision.created_at >= since_day,
                ).scalar() or 0
                if cnt >= max_day:
                    blocking.append("daily_frequency_cap_reached")
                    reasons.append(f"Daily autonomous execution cap ({max_day}) reached.")
            pol_ok = not any(
                g in blocking
                for g in (
                    "exceeds_policy_risk_limit",
                    "exceeds_financial_limit",
                    "below_policy_confidence",
                    "daily_frequency_cap_reached",
                )
            )
        checks["policy_permits_autonomy"] = pol_ok

        # Learning reliability check (degraded blocks autonomy!)
        if ra.learning_status == "DEGRADED":
            blocking.append("agent_learning_degraded")
            reasons.append("Agent has recent learning degradation; human approval required.")
        checks["learning_not_degraded"] = ra.learning_status != "DEGRADED"

        if ra.risk_level == "CRITICAL":
            decision_val = "REJECT"
            exec_status = "REJECTED"
        elif not blocking:
            decision_val = "AUTO_EXECUTE"
            exec_status = "APPROVED"
            reasons.append(f"All safety gates and policy '{matched_pol.policy_key}' v{pol_ver} satisfied for LOW-risk execution.")
        else:
            decision_val = "REQUIRE_HUMAN_APPROVAL"
            exec_status = "PENDING_APPROVAL"

    ed = ExecutionDecision(
        decision_uid=uuid.uuid4().hex,
        risk_assessment_id=ra.id,
        action_record_id=action_record_id,
        action_type=action_type,
        agent_key=agent_key,
        outlet_id=outlet_id,
        policy_id=matched_pol.id if matched_pol else None,
        policy_version=pol_ver,
        decision=decision_val,
        decision_reasons_json=reasons,
        blocking_gates_json=blocking,
        checks_json=checks,
        execution_status=exec_status,
        idempotency_key=norm_idem,
        requested_by_user_id=actor.id,
    )
    try:
        db.add(ed)
        db.flush()
    except IntegrityError:
        db.rollback()
        if norm_idem:
            existing = db.query(ExecutionDecision).filter(ExecutionDecision.idempotency_key == norm_idem).first()
            if existing:
                return existing
        raise

    log_risk_audit(
        db,
        event_type=f"execution.decision.{decision_val.lower()}",
        entity_type="decision",
        entity_uid=ed.decision_uid,
        actor=actor,
        action_type=action_type,
        agent_key=agent_key,
        outlet_id=outlet_id,
        from_state=None,
        to_state=decision_val,
        reason="; ".join(reasons)[:500],
        metadata={"risk_level": ra.risk_level, "risk_score": float(ra.risk_score), "blocking_gates": blocking},
        mirror_entity_id=ed.id,
    )
    db.commit()
    db.refresh(ed)
    broker.publish(
        "autonomy.decision_made",
        {
            "decision_uid": ed.decision_uid,
            "action_type": action_type,
            "decision": decision_val,
            "risk_level": ra.risk_level,
            "blocking_gates": blocking,
        },
        outlet_id=outlet_id,
        source="risk_autonomy",
    )
    return ed


def execute_with_risk_gate(
    db: Session,
    *,
    actor: User,
    action_type: str,
    title: str,
    payload: dict[str, Any],
    outlet_id: Optional[int],
    agent_key: Optional[str] = None,
    evidence_confidence: Optional[float] = None,
    evidence_freshness_hours: Optional[float] = None,
    evidence_refs: Optional[list[dict[str, Any]]] = None,
    has_conflict: bool = False,
    idempotency_key: Optional[str] = None,
) -> dict[str, Any]:
    """
    Executes an action ONLY through the existing Phase 4.4 Safe Action Engine
    after a fresh, real-time risk re-assessment immediately before execution:
    - Idempotent replay returns the prior decision without re-executing.
    - `REJECT`: creates ZERO ActionRecords or business mutations.
    - `REQUIRE_HUMAN_APPROVAL`: routes into existing `create_action_record(auto_submit=True)`
      without calling `execute_action()`.
    - `AUTO_EXECUTE`: routes into `create_action_record(auto_submit=True)` and calls
      `execute_action()` (all 14 authorization checks + optimistic locking + verification).
    """
    norm_idem = idempotency_key.strip() if idempotency_key and idempotency_key.strip() else None
    if norm_idem:
        existing = db.query(ExecutionDecision).filter(ExecutionDecision.idempotency_key == norm_idem).first()
        if existing:
            return {"decision": existing, "action_record": None, "idempotent_replay": True, "executed": existing.execution_status == "EXECUTED"}

    # Always re-assess immediately before execution (prevents stale decisions)
    ed = evaluate_execution_decision(
        db,
        actor=actor,
        action_type=action_type,
        payload=payload,
        outlet_id=outlet_id,
        agent_key=agent_key,
        evidence_confidence=evidence_confidence,
        evidence_freshness_hours=evidence_freshness_hours,
        evidence_refs=evidence_refs,
        has_conflict=has_conflict,
        is_reassessment=True,
        idempotency_key=norm_idem,
    )

    if ed.decision == "REJECT":
        return {"decision": ed, "action_record": None, "idempotent_replay": False, "executed": False}

    # Create validated ActionRecord via EXISTING Phase 4.4 Safe Action Engine
    action_idem = f"risk_gate:{ed.decision_uid}"
    try:
        action_rec, _ = create_action_record(
            db,
            action_type=action_type,
            title=title[:255],
            payload=payload,
            requester_id=actor.id,
            outlet_id=outlet_id,
            description=f"Risk-gated action (decision={ed.decision}, uid={ed.decision_uid})",
            idempotency_key=action_idem,
            auto_submit=True,
        )
    except (ActionError, ActionPermissionError, ActionConflictError) as exc:
        ed.execution_status = "BLOCKED"
        db.commit()
        raise RiskConflictError(f"Safe action engine rejected action: {exc}") from exc

    ed.action_record_id = action_rec.id

    if ed.decision == "REQUIRE_HUMAN_APPROVAL":
        ed.execution_status = "PENDING_APPROVAL"
        db.commit()
        db.refresh(ed)
        return {"decision": ed, "action_record": action_rec, "idempotent_replay": False, "executed": False}

    # AUTO_EXECUTE: run through existing Phase 4.4 `execute_action()` (all 14 checks enforced!)
    try:
        executed_rec = execute_action(db, action_rec.id, user=actor)
    except (ActionError, ActionPermissionError, ActionConflictError) as exc:
        ed.execution_status = "BLOCKED"
        log_risk_audit(
            db,
            event_type="execution.blocked_by_action_engine",
            entity_type="execution",
            entity_uid=ed.decision_uid,
            actor=actor,
            action_type=action_type,
            agent_key=agent_key,
            outlet_id=outlet_id,
            from_state="APPROVED",
            to_state="BLOCKED",
            reason=str(exc),
            mirror_entity_id=ed.id,
        )
        db.commit()
        db.refresh(ed)
        return {"decision": ed, "action_record": action_rec, "idempotent_replay": False, "executed": False, "error": str(exc)}

    ed.executed_action_id = executed_rec.id
    ed.executed_at = datetime.now(timezone.utc)
    ed.execution_status = "EXECUTED" if executed_rec.status == "completed" else "FAILED"
    log_risk_audit(
        db,
        event_type=f"execution.auto_{ed.execution_status.lower()}",
        entity_type="execution",
        entity_uid=ed.decision_uid,
        actor=actor,
        action_type=action_type,
        agent_key=agent_key,
        outlet_id=outlet_id,
        from_state="APPROVED",
        to_state=ed.execution_status,
        reason=f"Executed via Phase 4.4 Safe Action Engine (action #{executed_rec.id}, status={executed_rec.status})",
        metadata={"action_record_id": executed_rec.id, "action_status": executed_rec.status},
        mirror_entity_id=ed.id,
    )
    db.commit()
    db.refresh(ed)
    broker.publish(
        "autonomy.action_executed",
        {"decision_uid": ed.decision_uid, "action_record_id": executed_rec.id, "status": ed.execution_status},
        outlet_id=outlet_id,
        source="risk_autonomy",
    )
    return {"decision": ed, "action_record": executed_rec, "idempotent_replay": False, "executed": executed_rec.status == "completed"}
