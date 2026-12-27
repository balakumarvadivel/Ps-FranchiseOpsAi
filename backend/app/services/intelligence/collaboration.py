"""
Phase 4.8.4 Multi-Agent Collaboration, Delegation & Conflict Resolution
------------------------------------------------------------------------
Coordinates controlled collaborative investigations across existing domain
agents (`outlet_performance`, `inventory`, `workforce`, `marketing`, `audit`)
with:
- Bounded delegation (`max_depth`, `max_tasks`, `dedup_key` uniqueness)
- Timeout, cancellation, failure isolation & partial-result preservation
- Deterministic conflict detection & resolution (LLMs never override constraints)
- Evidence provenance & deduplicated observation tracking
- Commit-before-broadcast WebSocket events & append-only DecisionAuditLog
"""
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.intelligence import (
    AgentFinding,
    AgentInvestigation,
    InvestigationConflict,
    InvestigationEvidence,
    InvestigationTask,
)
from app.models.inventory import Inventory, InventoryBatch, Product
from app.models.marketing_audit import Audit, AuditReport
from app.models.staff import Attendance, Employee
from app.models.user import Outlet
from app.services.ai.audit_ai import compute_audit_risk
from app.services.ai.intelligence import compute_inventory_demand_forecast
from app.services.ai.staff_ai import compute_employee_performance
from app.services.audit_trail import record_audit_event
from app.services.intelligence.context import (
    create_investigation,
    publish_intelligence_event,
    record_finding,
    transition_investigation,
)
from app.services.intelligence.marketing_intelligence import (
    collect_marketing_findings_for_investigation,
)
from app.services.intelligence.outlet_intelligence import (
    collect_outlet_findings_for_investigation,
)
from app.services.intelligence.reasoning_provider import (
    ProviderFactory,
    ReasoningRequest,
)

COLLABORATING_AGENTS = (
    "outlet_performance",
    "inventory",
    "workforce",
    "marketing",
    "audit",
)


def _create_delegated_task(
    db: Session,
    inv: AgentInvestigation,
    *,
    assigned_agent: str,
    objective: str,
    outlet_id: Optional[int],
    depth: int = 1,
    parent_task_id: Optional[int] = None,
    timeout_seconds: int = 30,
) -> tuple[Optional[InvestigationTask], str]:
    """
    Creates a delegated InvestigationTask enforcing depth, task budget,
    and deduplication (`uq_inv_task_dedup`).
    Returns `(task_or_None, status_reason)`.
    """
    if depth > int(inv.max_depth or 2):
        return None, "max_depth_exceeded"
    existing_count = db.query(InvestigationTask).filter(
        InvestigationTask.investigation_id == inv.id,
    ).count()
    if existing_count >= int(inv.max_tasks or 12):
        return None, "max_tasks_exceeded"
    dedup_key = f"{assigned_agent}:{outlet_id if outlet_id is not None else 'all'}:d{depth}"
    dup = db.query(InvestigationTask).filter(
        InvestigationTask.investigation_id == inv.id,
        InvestigationTask.dedup_key == dedup_key,
    ).first()
    if dup:
        return dup, "deduplicated"

    task = InvestigationTask(
        task_id=uuid.uuid4().hex,
        investigation_id=inv.id,
        parent_task_id=parent_task_id,
        assigned_agent=assigned_agent,
        objective=objective[:1000],
        outlet_id=outlet_id,
        depth=depth,
        dedup_key=dedup_key,
        status="pending",
        time_window_start=inv.time_window_start,
        time_window_end=inv.time_window_end,
        deadline_at=datetime.now(timezone.utc) + timedelta(seconds=max(5, timeout_seconds)),
        execution_budget_json={"timeout_seconds": timeout_seconds},
    )
    try:
        db.add(task)
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.query(InvestigationTask).filter(
            InvestigationTask.investigation_id == inv.id,
            InvestigationTask.dedup_key == dedup_key,
        ).first()
        return existing, "deduplicated"
    return task, "created"


def _collect_inventory_findings(
    db: Session,
    inv: AgentInvestigation,
    *,
    outlet_id: Optional[int],
    task_id: Optional[int],
    allowed_outlet_ids: Optional[list[int]],
) -> list[AgentFinding]:
    inv_q = db.query(Inventory).join(Product, Product.id == Inventory.product_id)
    if outlet_id is not None:
        inv_q = inv_q.filter(Inventory.outlet_id == outlet_id)
    elif allowed_outlet_ids is not None:
        inv_q = inv_q.filter(Inventory.outlet_id.in_(allowed_outlet_ids))
    rows = inv_q.all()

    oos = [r for r in rows if r.warehouse_status == "out_of_stock" or r.quantity <= 0]
    low = [r for r in rows if r.warehouse_status == "low_stock" and r.quantity > 0]
    today = date.today()
    expiring = []
    if rows:
        inv_ids = [r.id for r in rows]
        expiring = db.query(InventoryBatch).filter(
            InventoryBatch.inventory_id.in_(inv_ids),
            InventoryBatch.expiry_date.isnot(None),
            InventoryBatch.expiry_date <= today + timedelta(days=7),
        ).all()

    findings: list[AgentFinding] = []
    completeness = 100.0 if rows else 0.0
    if oos or low:
        sev = "critical" if oos else "high" if len(low) >= 3 else "medium"
        forecasts = compute_inventory_demand_forecast(
            db, allowed_outlet_ids=allowed_outlet_ids, outlet_id=outlet_id, horizon_days=14,
        )
        risky_fc = [f for f in forecasts if f["stockout_risk"] in ("critical", "high")]
        f, _ = record_finding(
            db, inv,
            agent_key="inventory",
            domain="inventory",
            finding_type="stock_availability_insufficient",
            severity=sev,
            summary=(
                f"Inventory constraint detected: {len(oos)} out-of-stock and {len(low)} low-stock SKU(s) "
                f"across {len(rows)} tracked SKU(s) ({len(risky_fc)} high/critical 14d forecast risk)."
            ),
            analysis_method="statistical_analysis",
            outlet_id=outlet_id,
            task_id=task_id,
            metrics={
                "total_skus": len(rows),
                "out_of_stock_count": len(oos),
                "low_stock_count": len(low),
                "high_risk_forecast_count": len(risky_fc),
                "affected_skus": [r.product.name for r in (oos + low)[:10]],
            },
            evidence_items=[
                {
                    "source_table": "inventory",
                    "source_record_ids": [r.id for r in (oos + low)[:30]],
                    "metric_name": "stock_constrained_skus",
                    "metric_value": {"oos": len(oos), "low": len(low), "total": len(rows)},
                    "calculation_method": "warehouse_status_and_quantity_check",
                }
            ],
            hypotheses=["Running demand-generating promotions before replenishment may worsen stockouts."],
            confidence=None,
            confidence_kind="none",
            data_completeness=completeness,
        )
        findings.append(f)

    if expiring:
        expired_cnt = sum(1 for b in expiring if b.expiry_date < today)
        f, _ = record_finding(
            db, inv,
            agent_key="inventory",
            domain="inventory",
            finding_type="inventory_expiry_risk",
            severity="critical" if expired_cnt else "high",
            summary=f"{len(expiring)} batch(es) expiring within 7 days ({expired_cnt} already expired).",
            analysis_method="deterministic_rules",
            outlet_id=outlet_id,
            task_id=task_id,
            metrics={"expiring_count": len(expiring), "expired_count": expired_cnt},
            evidence_items=[
                {
                    "source_table": "inventory_batches",
                    "source_record_ids": [b.id for b in expiring[:20]],
                    "metric_name": "expiring_batches_7d",
                    "metric_value": len(expiring),
                    "calculation_method": "expiry_date <= today + 7d",
                }
            ],
            hypotheses=["Expired batches require quarantine; near-expiry stock may qualify for controlled FIFO clearance."],
            confidence=None,
            confidence_kind="none",
            data_completeness=completeness,
        )
        findings.append(f)

    if not findings:
        f, _ = record_finding(
            db, inv,
            agent_key="inventory",
            domain="inventory",
            finding_type="inventory_healthy",
            severity="info",
            summary=f"All {len(rows)} tracked SKU(s) are healthy with no stockout or near-expiry flags.",
            analysis_method="deterministic_rules",
            outlet_id=outlet_id,
            task_id=task_id,
            metrics={"total_skus": len(rows)},
            evidence_items=[
                {
                    "source_table": "inventory",
                    "source_record_ids": [r.id for r in rows[:20]],
                    "metric_name": "total_skus",
                    "metric_value": len(rows),
                    "calculation_method": "count(inventory)",
                }
            ],
            hypotheses=[],
            confidence=None,
            confidence_kind="none",
            data_completeness=completeness,
        )
        findings.append(f)
    return findings


def _collect_workforce_findings(
    db: Session,
    inv: AgentInvestigation,
    *,
    outlet_id: Optional[int],
    task_id: Optional[int],
    allowed_outlet_ids: Optional[list[int]],
) -> list[AgentFinding]:
    emp_q = db.query(Employee).filter(Employee.status == "active")
    if outlet_id is not None:
        emp_q = emp_q.filter(Employee.outlet_id == outlet_id)
    elif allowed_outlet_ids is not None:
        emp_q = emp_q.filter(Employee.outlet_id.in_(allowed_outlet_ids))
    emps = emp_q.all()
    if not emps:
        f, _ = record_finding(
            db, inv,
            agent_key="workforce",
            domain="staff",
            finding_type="workforce_insufficient_data",
            severity="info",
            summary="No active employee records found in scope.",
            analysis_method="deterministic_rules",
            outlet_id=outlet_id,
            task_id=task_id,
            metrics={"active_employees": 0},
            data_completeness=0.0,
        )
        return [f]

    since_30 = date.today() - timedelta(days=30)
    emp_ids = [e.id for e in emps]
    total_att = db.query(func.count(Attendance.id)).filter(
        Attendance.employee_id.in_(emp_ids), Attendance.date >= since_30,
    ).scalar() or 0
    present = db.query(func.count(Attendance.id)).filter(
        Attendance.employee_id.in_(emp_ids), Attendance.date >= since_30, Attendance.status == "present",
    ).scalar() or 0
    att_rate = round((present / total_att) * 100, 1) if total_att else None
    high_attrition = [e for e in emps if compute_employee_performance(db, e)["attrition_risk"] == "high"]

    if (att_rate is not None and att_rate < 75) or high_attrition:
        sev = "high" if (att_rate is not None and att_rate < 65) or len(high_attrition) >= 2 else "medium"
        f, _ = record_finding(
            db, inv,
            agent_key="workforce",
            domain="staff",
            finding_type="workforce_shortage_risk",
            severity=sev,
            summary=(
                f"Workforce coverage risk: 30d attendance {att_rate if att_rate is not None else 'N/A'}% "
                f"({present}/{total_att} shifts), {len(high_attrition)} high attrition-risk employee(s)."
            ),
            analysis_method="deterministic_rules",
            outlet_id=outlet_id,
            task_id=task_id,
            metrics={
                "active_employees": len(emps),
                "attendance_rate_30d": att_rate,
                "high_attrition_count": len(high_attrition),
            },
            evidence_items=[
                {
                    "source_table": "attendance",
                    "source_record_ids": emp_ids[:20],
                    "metric_name": "attendance_rate_30d",
                    "metric_value": att_rate,
                    "calculation_method": "present / total_attendance * 100",
                }
            ],
            hypotheses=["Shift shortages may reduce service throughput and affect outlet revenue."],
            confidence=None,
            confidence_kind="none",
            data_completeness=100.0 if total_att > 0 else 20.0,
        )
        return [f]

    f, _ = record_finding(
        db, inv,
        agent_key="workforce",
        domain="staff",
        finding_type="workforce_healthy",
        severity="info",
        summary=f"Workforce coverage stable ({len(emps)} active, attendance {att_rate if att_rate is not None else 'N/A'}%).",
        analysis_method="deterministic_rules",
        outlet_id=outlet_id,
        task_id=task_id,
        metrics={"active_employees": len(emps), "attendance_rate_30d": att_rate},
        data_completeness=100.0 if total_att > 0 else 20.0,
    )
    return [f]


def _collect_audit_findings(
    db: Session,
    inv: AgentInvestigation,
    *,
    outlet_id: Optional[int],
    task_id: Optional[int],
    allowed_outlet_ids: Optional[list[int]],
) -> list[AgentFinding]:
    aud_q = db.query(Audit)
    if outlet_id is not None:
        aud_q = aud_q.filter(Audit.outlet_id == outlet_id)
    elif allowed_outlet_ids is not None:
        aud_q = aud_q.filter(Audit.outlet_id.in_(allowed_outlet_ids))
    audits = aud_q.all()
    if not audits:
        f, _ = record_finding(
            db, inv,
            agent_key="audit",
            domain="audit",
            finding_type="audit_insufficient_data",
            severity="info",
            summary="No audit records available in scope.",
            analysis_method="deterministic_rules",
            outlet_id=outlet_id,
            task_id=task_id,
            metrics={"audit_count": 0},
            data_completeness=0.0,
        )
        return [f]

    today = date.today()
    overdue = [a for a in audits if a.status != "completed" and a.scheduled_date < today]
    high_risk = [a for a in audits if a.status == "completed" and compute_audit_risk(db, a)["risk_score"] >= 60]
    open_severe = (
        db.query(AuditReport)
        .filter(
            AuditReport.audit_id.in_([a.id for a in audits]),
            AuditReport.is_violation.is_(True),
            AuditReport.resolved.is_(False),
            AuditReport.severity.in_(["critical", "high"]),
        )
        .count()
    )
    if overdue or high_risk or open_severe:
        sev = "critical" if (open_severe > 0 or any((today - a.scheduled_date).days > 30 for a in overdue)) else "high"
        f, _ = record_finding(
            db, inv,
            agent_key="audit",
            domain="audit",
            finding_type="compliance_risk_detected",
            severity=sev,
            summary=(
                f"Compliance exposure: {len(overdue)} overdue audit(s), "
                f"{len(high_risk)} high-risk completed audit(s), {open_severe} unresolved severe violation(s)."
            ),
            analysis_method="deterministic_rules",
            outlet_id=outlet_id,
            task_id=task_id,
            metrics={
                "overdue_count": len(overdue),
                "high_risk_count": len(high_risk),
                "open_severe_violations": open_severe,
            },
            evidence_items=[
                {
                    "source_table": "audits",
                    "source_record_ids": [a.id for a in (overdue + high_risk)[:20]],
                    "metric_name": "compliance_risk_summary",
                    "metric_value": {"overdue": len(overdue), "high_risk": len(high_risk), "open_severe": open_severe},
                    "calculation_method": "audit_risk_and_deadline_check",
                }
            ],
            hypotheses=["Unresolved compliance issues should be prioritized before launching growth promotions."],
            confidence=None,
            confidence_kind="none",
            data_completeness=100.0,
        )
        return [f]

    f, _ = record_finding(
        db, inv,
        agent_key="audit",
        domain="audit",
        finding_type="compliance_healthy",
        severity="info",
        summary=f"Reviewed {len(audits)} audit(s); no overdue, high-risk, or open severe violations.",
        analysis_method="deterministic_rules",
        outlet_id=outlet_id,
        task_id=task_id,
        metrics={"audit_count": len(audits)},
        data_completeness=100.0,
    )
    return [f]


def detect_and_resolve_conflicts(
    db: Session,
    inv: AgentInvestigation,
    findings: list[AgentFinding],
) -> list[InvestigationConflict]:
    """
    Deterministic cross-agent conflict resolution.
    Business constraints ALWAYS win over promotion expansion or growth proposals.
    Never delegates conflict resolution to an LLM.
    """
    by_type: dict[str, list[AgentFinding]] = {}
    for f in findings:
        by_type.setdefault(f.finding_type, []).append(f)

    conflicts: list[InvestigationConflict] = []
    now = datetime.now(timezone.utc)

    promo_findings = by_type.get("promotion_expansion_candidate", [])
    stock_findings = by_type.get("stock_availability_insufficient", [])
    workforce_findings = by_type.get("workforce_shortage_risk", [])
    compliance_findings = by_type.get("compliance_risk_detected", [])

    # Rule 1: Marketing wants to expand promotion vs Inventory reports insufficient stock
    for pf in promo_findings:
        for sf in stock_findings:
            c = InvestigationConflict(
                conflict_id=uuid.uuid4().hex,
                investigation_id=inv.id,
                outlet_id=inv.outlet_id,
                conflict_type="promotion_vs_stock_constraint",
                severity="high",
                finding_a_id=pf.id,
                finding_b_id=sf.id,
                agent_a=pf.agent_key,
                agent_b=sf.agent_key,
                description=(
                    f"Marketing proposed expanding promotion spend ({pf.metrics_json.get('name', 'campaign')}) "
                    f"while Inventory reported {sf.metrics_json.get('out_of_stock_count', 0)} out-of-stock "
                    f"and {sf.metrics_json.get('low_stock_count', 0)} low-stock SKU(s)."
                ),
                resolution_status="resolved",
                resolution_rule="rule_stock_before_promotion_v1",
                resolution_rationale=(
                    "Deterministic business constraint: inventory availability takes precedence over demand-driving "
                    "promotion expansion. Immediate promotion execution is blocked until stock is replenished."
                ),
                blocked_action_type="promotion_spend_increase",
                suggested_alternative=(
                    "Create an approval-gated purchase order draft first; schedule promotion expansion after stock recovery."
                ),
                evidence_json={
                    "marketing_metrics": pf.metrics_json,
                    "inventory_metrics": sf.metrics_json,
                },
                resolved_at=now,
            )
            db.add(c)
            conflicts.append(c)

    # Rule 2: Marketing wants to expand promotion vs Workforce shortage
    for pf in promo_findings:
        for wf in workforce_findings:
            c = InvestigationConflict(
                conflict_id=uuid.uuid4().hex,
                investigation_id=inv.id,
                outlet_id=inv.outlet_id,
                conflict_type="promotion_vs_workforce_shortage",
                severity="medium",
                finding_a_id=pf.id,
                finding_b_id=wf.id,
                agent_a=pf.agent_key,
                agent_b=wf.agent_key,
                description=(
                    f"Marketing proposed expanding promotion ({pf.metrics_json.get('name', 'campaign')}) "
                    f"during a workforce coverage risk (attendance {wf.metrics_json.get('attendance_rate_30d')}%)."
                ),
                resolution_status="resolved",
                resolution_rule="rule_capacity_before_promotion_v1",
                resolution_rationale=(
                    "Deterministic capacity constraint: scaling promotional traffic during staffing shortages "
                    "risks service degradation. Recommend shift rebalancing prior to promotion launch."
                ),
                blocked_action_type="promotion_spend_increase",
                suggested_alternative="Approve shift coverage adjustments before increasing campaign spend.",
                evidence_json={
                    "marketing_metrics": pf.metrics_json,
                    "workforce_metrics": wf.metrics_json,
                },
                resolved_at=now,
            )
            db.add(c)
            conflicts.append(c)

    # Rule 3: Growth/promo candidate vs open severe compliance issue
    for pf in promo_findings:
        for cf in compliance_findings:
            if cf.severity in ("critical", "high"):
                c = InvestigationConflict(
                    conflict_id=uuid.uuid4().hex,
                    investigation_id=inv.id,
                    outlet_id=inv.outlet_id,
                    conflict_type="promotion_vs_compliance_risk",
                    severity="high",
                    finding_a_id=pf.id,
                    finding_b_id=cf.id,
                    agent_a=pf.agent_key,
                    agent_b=cf.agent_key,
                    description=(
                        f"Marketing promotion expansion overlaps with open high/critical compliance risk "
                        f"({cf.metrics_json.get('open_severe_violations', 0)} severe violation(s))."
                    ),
                    resolution_status="resolved",
                    resolution_rule="rule_compliance_first_v1",
                    resolution_rationale=(
                        "Governance constraint: resolve open severe audit/compliance violations before "
                        "amplifying customer traffic through expanded promotions."
                    ),
                    blocked_action_type="promotion_spend_increase",
                    suggested_alternative="Close compliance corrective actions with verified evidence first.",
                    evidence_json={
                        "marketing_metrics": pf.metrics_json,
                        "audit_metrics": cf.metrics_json,
                    },
                    resolved_at=now,
                )
                db.add(c)
                conflicts.append(c)

    db.flush()
    return conflicts


def run_collaborative_investigation(
    db: Session,
    *,
    objective: str,
    outlet_id: Optional[int] = None,
    initiator_agent: str = "intelligence_orchestrator",
    trigger_type: str = "manual",
    trigger_event_id: Optional[str] = None,
    participating_agents: Optional[list[str]] = None,
    allowed_outlet_ids: Optional[list[int]] = None,
    window_days: int = 30,
    max_depth: int = 2,
    max_tasks: int = 12,
    created_by: Optional[int] = None,
) -> AgentInvestigation:
    """
    Executes a complete, persistent, failure-isolated collaborative investigation:
    1. Creates AgentInvestigation + immutable InvestigationContext
    2. Delegates bounded tasks to requested domain agents (dedup + budget enforced)
    3. Collects structured AgentFindings + traceable InvestigationEvidence
    4. Runs deterministic conflict detection & resolution
    5. Synthesizes summary via ProviderFactory (deterministic by default)
    6. Persists audit trail & broadcasts sanitized commit-safe WS events
    """
    if outlet_id is not None:
        outlet = db.query(Outlet).filter(Outlet.id == outlet_id).first()
        if not outlet:
            raise ValueError(f"Outlet #{outlet_id} not found.")

    inv, ctx = create_investigation(
        db,
        initiator_agent=initiator_agent,
        objective=objective,
        outlet_id=outlet_id,
        trigger_type=trigger_type,
        trigger_event_id=trigger_event_id,
        allowed_outlet_ids=allowed_outlet_ids,
        window_days=window_days,
        max_depth=max_depth,
        max_tasks=max_tasks,
        created_by=created_by,
    )
    transition_investigation(db, inv, "investigating")
    record_audit_event(
        db,
        entity_type="investigation",
        entity_id=inv.id,
        event_name="investigation.created",
        actor_type="user" if created_by else "agent",
        actor_label=f"user:{created_by}" if created_by else initiator_agent,
        actor_user_id=created_by,
        outlet_id=outlet_id,
        correlation_id=inv.correlation_id,
        from_state="pending",
        to_state="investigating",
        metadata={"investigation_id": inv.investigation_id, "trigger_type": trigger_type},
    )
    db.commit()
    publish_intelligence_event(
        "investigation.created",
        {"investigation_id": inv.investigation_id, "id": inv.id, "status": inv.status, "objective": inv.objective},
        outlet_id=outlet_id,
        source=initiator_agent,
        correlation_id=inv.correlation_id,
    )

    agents = [a for a in (participating_agents or list(COLLABORATING_AGENTS)) if a in COLLABORATING_AGENTS]
    if not agents:
        agents = list(COLLABORATING_AGENTS)

    all_findings: list[AgentFinding] = []
    partial_failures: list[str] = []

    for agent_key in agents:
        # Honor cancellation if updated concurrently
        db.refresh(inv)
        if inv.status == "cancelled":
            return inv

        task, reason = _create_delegated_task(
            db, inv,
            assigned_agent=agent_key,
            objective=f"Analyze {agent_key} domain signals for: {objective[:200]}",
            outlet_id=outlet_id,
            depth=1,
        )
        if task is None or reason == "deduplicated" and task.status == "completed":
            continue

        task.status = "running"
        task.started_at = datetime.now(timezone.utc)
        db.commit()
        publish_intelligence_event(
            "investigation.task_started",
            {"investigation_id": inv.investigation_id, "task_id": task.task_id, "agent_key": agent_key},
            outlet_id=outlet_id, source=agent_key, correlation_id=inv.correlation_id,
        )

        t0 = time.perf_counter()
        try:
            produced: list[AgentFinding] = []
            if agent_key == "outlet_performance":
                if outlet_id is not None:
                    produced, _ = collect_outlet_findings_for_investigation(
                        db, inv, outlet_id, task_id=task.id,
                        window_days=window_days, allowed_outlet_ids=allowed_outlet_ids,
                        create_recommendation=True,
                    )
                else:
                    out_q = db.query(Outlet)
                    if allowed_outlet_ids is not None:
                        out_q = out_q.filter(Outlet.id.in_(allowed_outlet_ids))
                    for o in out_q.limit(5).all():
                        of, _ = collect_outlet_findings_for_investigation(
                            db, inv, o.id, task_id=task.id,
                            window_days=window_days, allowed_outlet_ids=allowed_outlet_ids,
                            create_recommendation=False,
                        )
                        produced.extend(of)
            elif agent_key == "inventory":
                produced = _collect_inventory_findings(
                    db, inv, outlet_id=outlet_id, task_id=task.id, allowed_outlet_ids=allowed_outlet_ids,
                )
            elif agent_key == "workforce":
                produced = _collect_workforce_findings(
                    db, inv, outlet_id=outlet_id, task_id=task.id, allowed_outlet_ids=allowed_outlet_ids,
                )
            elif agent_key == "marketing":
                produced, _ = collect_marketing_findings_for_investigation(
                    db, inv, outlet_id=outlet_id, task_id=task.id, allowed_outlet_ids=allowed_outlet_ids,
                )
            elif agent_key == "audit":
                produced = _collect_audit_findings(
                    db, inv, outlet_id=outlet_id, task_id=task.id, allowed_outlet_ids=allowed_outlet_ids,
                )

            task.status = "completed"
            task.completed_at = datetime.now(timezone.utc)
            task.duration_ms = Decimal(str(round((time.perf_counter() - t0) * 1000, 2)))
            task.evidence_refs_json = [f.finding_id for f in produced]
            task.result_summary = f"Produced {len(produced)} finding(s)."
            all_findings.extend(produced)
            db.commit()
            publish_intelligence_event(
                "investigation.task_completed",
                {"investigation_id": inv.investigation_id, "task_id": task.task_id, "agent_key": agent_key, "findings_count": len(produced)},
                outlet_id=outlet_id, source=agent_key, correlation_id=inv.correlation_id,
            )
            for pf in produced:
                publish_intelligence_event(
                    "finding.created",
                    {
                        "investigation_id": inv.investigation_id,
                        "finding_id": pf.finding_id,
                        "agent_key": pf.agent_key,
                        "severity": pf.severity,
                        "finding_type": pf.finding_type,
                    },
                    outlet_id=pf.outlet_id, source=agent_key, correlation_id=inv.correlation_id,
                )
        except Exception as exc:
            db.rollback()
            task = db.query(InvestigationTask).filter(InvestigationTask.id == task.id).first()
            if task:
                task.status = "failed"
                task.completed_at = datetime.now(timezone.utc)
                task.duration_ms = Decimal(str(round((time.perf_counter() - t0) * 1000, 2)))
                task.error_message = f"{type(exc).__name__}: {str(exc)[:300]}"
                db.commit()
            partial_failures.append(f"{agent_key}:{type(exc).__name__}")
            inv = db.query(AgentInvestigation).filter(AgentInvestigation.id == inv.id).one()

    # Synthesize & resolve conflicts deterministically
    db.refresh(inv)
    if inv.status == "cancelled":
        return inv

    transition_investigation(db, inv, "synthesizing")
    persisted_findings = db.query(AgentFinding).filter(AgentFinding.investigation_id == inv.id).all()
    conflicts = detect_and_resolve_conflicts(db, inv, persisted_findings)
    evidence_count = db.query(func.count(InvestigationEvidence.id)).filter(
        InvestigationEvidence.investigation_id == inv.id,
    ).scalar() or 0

    dc_vals = [float(f.data_completeness) for f in persisted_findings if f.data_completeness is not None]
    avg_completeness = round(sum(dc_vals) / len(dc_vals), 1) if dc_vals else 0.0

    reasoning_resp = ProviderFactory.synthesize_and_record(
        db,
        ReasoningRequest(
            purpose="investigation_synthesis",
            objective=objective,
            findings=[
                {
                    "agent_key": f.agent_key,
                    "severity": f.severity,
                    "finding_type": f.finding_type,
                    "summary": f.summary,
                    "hypotheses": f.hypotheses_json or [],
                }
                for f in persisted_findings
            ],
            conflicts=[
                {"conflict_type": c.conflict_type, "description": c.description, "resolution_rationale": c.resolution_rationale}
                for c in conflicts
            ],
            evidence_count=int(evidence_count),
            investigation_id=inv.id,
            outlet_id=outlet_id,
        ),
    )

    summary_text = reasoning_resp.summary
    if partial_failures:
        summary_text += f" Partial agent failure(s): {', '.join(partial_failures)}."

    transition_investigation(
        db, inv, "completed",
        summary=summary_text,
        data_completeness=avg_completeness,
    )
    record_audit_event(
        db,
        entity_type="investigation",
        entity_id=inv.id,
        event_name="investigation.completed",
        actor_type="agent",
        actor_label=initiator_agent,
        outlet_id=outlet_id,
        correlation_id=inv.correlation_id,
        from_state="synthesizing",
        to_state="completed",
        metadata={
            "findings_count": len(persisted_findings),
            "conflicts_count": len(conflicts),
            "evidence_count": int(evidence_count),
            "partial_failures": partial_failures,
            "reasoning_mode": reasoning_resp.mode,
        },
    )
    db.commit()
    db.refresh(inv)

    for c in conflicts:
        publish_intelligence_event(
            "conflict.detected",
            {
                "investigation_id": inv.investigation_id,
                "conflict_id": c.conflict_id,
                "conflict_type": c.conflict_type,
                "agent_a": c.agent_a,
                "agent_b": c.agent_b,
                "blocked_action_type": c.blocked_action_type,
            },
            outlet_id=outlet_id, source="intelligence_orchestrator", correlation_id=inv.correlation_id,
        )
    publish_intelligence_event(
        "investigation.completed",
        {
            "investigation_id": inv.investigation_id,
            "id": inv.id,
            "status": inv.status,
            "findings_count": len(persisted_findings),
            "conflicts_count": len(conflicts),
        },
        outlet_id=outlet_id, source=initiator_agent, correlation_id=inv.correlation_id,
    )
    return inv


def cancel_investigation(db: Session, inv: AgentInvestigation, *, actor_user_id: Optional[int], reason: str = "") -> AgentInvestigation:
    prev = inv.status
    transition_investigation(db, inv, "cancelled", error_message=reason or "Cancelled by authorized user.")
    # Propagate cancellation to pending/running tasks
    db.query(InvestigationTask).filter(
        InvestigationTask.investigation_id == inv.id,
        InvestigationTask.status.in_(["pending", "running"]),
    ).update({"status": "cancelled", "completed_at": datetime.now(timezone.utc)}, synchronize_session=False)
    record_audit_event(
        db,
        entity_type="investigation",
        entity_id=inv.id,
        event_name="investigation.cancelled",
        actor_type="user" if actor_user_id else "system",
        actor_label=f"user:{actor_user_id}" if actor_user_id else "system",
        actor_user_id=actor_user_id,
        outlet_id=inv.outlet_id,
        correlation_id=inv.correlation_id,
        from_state=prev,
        to_state="cancelled",
        reason=reason or None,
    )
    db.commit()
    db.refresh(inv)
    return inv


def recover_interrupted_investigations(db: Session) -> int:
    """Marks orphaned running/investigating records after restart as failed cleanly."""
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)
    stale = db.query(AgentInvestigation).filter(
        AgentInvestigation.status.in_(["investigating", "synthesizing"]),
        AgentInvestigation.updated_at < cutoff,
    ).all()
    for inv in stale:
        transition_investigation(db, inv, "failed", error_message="Recovered after unexpected interruption.")
        db.query(InvestigationTask).filter(
            InvestigationTask.investigation_id == inv.id,
            InvestigationTask.status == "running",
        ).update({"status": "timed_out", "completed_at": datetime.now(timezone.utc)}, synchronize_session=False)
    if stale:
        db.commit()
    return len(stale)
