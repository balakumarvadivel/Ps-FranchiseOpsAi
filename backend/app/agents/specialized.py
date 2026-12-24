"""
Specialized FranchiseOps AI Agents
------------------------------------
Seven domain agents built on top of the existing statistical and rule-based
services (zero duplicate math). Each explicitly declares its `analysis_method`
(`statistical_analysis`, `deterministic_rules`, or `composite_scoring`) —
none falsely claims to call an LLM or trained ML model.
"""
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func

from app.agents.base import AgentContext, AgentResult, BaseAgent
from app.models.user import Outlet, User, Role
from app.models.sales import Sale
from app.models.inventory import Inventory, InventoryBatch, Product
from app.models.staff import Employee, Attendance
from app.models.marketing_audit import Audit, AuditReport, MarketingCampaign
from app.models.agents import AgentMessage, AgentCorrelation, ActionWorkflow
from app.services.notifications import build_dedup_key, create_notification_idempotent
from app.services.ai.health_score import compute_outlet_health_score
from app.services.ai.staff_ai import compute_employee_performance
from app.services.ai.audit_ai import compute_audit_risk
from app.services.ai.anomaly import zscore_anomalies
from app.services.ai.intelligence import compute_inventory_demand_forecast


def _scoped_outlets(ctx: AgentContext) -> list[Outlet]:
    q = ctx.db.query(Outlet)
    if ctx.outlet_id is not None:
        q = q.filter(Outlet.id == ctx.outlet_id)
    return q.all()


class OutletPerformanceAgent(BaseAgent):
    key = "outlet_performance"
    name = "Outlet Performance Agent"
    responsibility = "Monitors outlet revenue, growth drops, daily sales anomalies, and composite health scores."
    analysis_method = "composite_scoring"
    capabilities = ("revenue_monitoring", "growth_drop_detection", "zscore_anomaly_detection", "health_scoring")
    schedule_minutes = 15
    subscribed_events = ("sale.recorded", "data.imported")

    def analyze(self, ctx: AgentContext) -> AgentResult:
        outlets = _scoped_outlets(ctx)
        today = date.today()
        w_start = today - timedelta(days=30)
        prev_start = w_start - timedelta(days=30)
        alerts = recs = msgs = wfs = 0

        for o in outlets:
            cur = float(
                ctx.db.query(func.coalesce(func.sum(Sale.total_amount), 0))
                .filter(Sale.outlet_id == o.id, Sale.sale_date >= w_start)
                .scalar() or 0
            )
            prev = float(
                ctx.db.query(func.coalesce(func.sum(Sale.total_amount), 0))
                .filter(Sale.outlet_id == o.id, Sale.sale_date >= prev_start, Sale.sale_date < w_start)
                .scalar() or 0
            )
            growth = round(((cur - prev) / prev) * 100, 1) if prev > 0 else 0.0
            health = compute_outlet_health_score(ctx.db, o.id)

            # Statistical anomaly check on trailing daily revenue
            daily_rows = (
                ctx.db.query(func.sum(Sale.total_amount).label("rev"))
                .filter(Sale.outlet_id == o.id, Sale.sale_date >= w_start)
                .group_by(func.date(Sale.sale_date))
                .all()
            )
            revs = [float(r.rev or 0) for r in daily_rows]
            anomaly_count = sum(1 for flag in zscore_anomalies(revs, threshold=2.0) if flag) if len(revs) >= 5 else 0

            if health < 50 or (prev > 0 and growth < -10):
                severity = "critical" if health < 35 else "high" if (health < 50 or growth < -20) else "medium"
                evidence = {
                    "revenue_30d": round(cur, 2),
                    "prev_revenue_30d": round(prev, 2),
                    "growth_percent": growth,
                    "health_score": health,
                    "sales_anomalies_30d": anomaly_count,
                }
                if self.create_alert_if_new(
                    ctx, o.id, "poor_performance",
                    f"{o.name} health is {health}/100 with {growth}% 30d revenue change.",
                    severity,
                ):
                    alerts += 1
                if self.create_recommendation_if_new(
                    ctx, o.id,
                    f"Launch recovery plan for {o.name}",
                    f"30d revenue ₹{cur:,.0f} ({growth}%), health {health}/100, {anomaly_count} anomaly day(s).",
                    severity, "finance",
                    expected_impact="Addresses declining outlet health and revenue trend",
                    risk_class="approval_required",
                    recommended_action_type="outlet_recovery_plan",
                    evidence=evidence,
                ):
                    recs += 1
                self.emit_message(
                    ctx, "intelligence_orchestrator", "outlet.performance_risk",
                    severity, evidence,
                    "Correlate with inventory availability, staffing coverage, and active campaigns.",
                    outlet_id=o.id,
                )
                msgs += 1
            elif anomaly_count > 0:
                self.emit_message(
                    ctx, "intelligence_orchestrator", "outlet.sales_anomaly",
                    "medium", {"sales_anomalies_30d": anomaly_count, "health_score": health},
                    "Verify unusual daily sales variance for possible stockout or data-entry error.",
                    outlet_id=o.id,
                )
                msgs += 1

        ctx.log(f"Analyzed {len(outlets)} outlet(s): {alerts} alert(s), {msgs} message(s).")
        return AgentResult(
            summary=f"Monitored {len(outlets)} outlet(s); raised {alerts} alert(s) and sent {msgs} signal(s).",
            alerts_created=alerts, recommendations_created=recs, messages_sent=msgs, workflows_created=wfs,
        )


class InventoryAgent(BaseAgent):
    key = "inventory"
    name = "Inventory Agent"
    responsibility = "Monitors stockouts, low stock, expiring batches, and 14-day SKU demand forecasts; prepares approval-gated PO drafts."
    analysis_method = "statistical_analysis"
    capabilities = ("stockout_detection", "demand_forecasting", "expiry_monitoring", "po_draft_preparation")
    schedule_minutes = 15
    subscribed_events = ("inventory.updated", "inventory.low_stock", "sale.recorded", "data.imported")

    def analyze(self, ctx: AgentContext) -> AgentResult:
        outlets = _scoped_outlets(ctx)
        outlet_ids = [o.id for o in outlets]
        if not outlet_ids:
            return AgentResult(summary="No outlets in scope.")

        alerts = recs = msgs = wfs = 0
        today = date.today()
        soon = today + timedelta(days=7)

        forecasts = compute_inventory_demand_forecast(
            ctx.db, allowed_outlet_ids=outlet_ids, outlet_id=ctx.outlet_id, horizon_days=14,
        )
        risky = [f for f in forecasts if f["stockout_risk"] in ("critical", "high")]
        for item in risky[:15]:
            sev = "critical" if item["stockout_risk"] == "critical" else "high"
            if self.create_alert_if_new(
                ctx, item["outlet_id"], "low_stock",
                f"{item['product_name']} at {item['outlet_name']}: {item['current_stock']} left (risk: {item['stockout_risk']}).",
                sev,
            ):
                alerts += 1
            if self.create_recommendation_if_new(
                ctx, item["outlet_id"],
                f"Reorder {item['product_name']} at {item['outlet_name']}",
                f"Predicted 14d demand {item['predicted_demand']} units; suggested order {item['recommended_reorder_qty']} units.",
                sev, "inventory",
                expected_impact="Reduces near-term stockout risk based on 14d demand forecast",
                risk_class="approval_required",
                recommended_action_type="purchase_order",
                evidence=item,
            ):
                recs += 1
            if item["recommended_reorder_qty"] > 0 and self.propose_workflow_if_new(
                ctx, item["outlet_id"], "purchase_order",
                f"PO draft: {item['recommended_reorder_qty']}x {item['product_name']} ({item['outlet_name']})",
                f"Auto-prepared purchase order draft based on {item['method']} 14d demand forecast. Requires manager approval before purchasing.",
                evidence=item, priority=sev, assigned_role="regional_manager", requires_approval=True, due_days=2,
            ):
                wfs += 1
            self.emit_message(
                ctx, "intelligence_orchestrator", "inventory.stockout_risk", sev,
                {
                    "product_name": item["product_name"],
                    "current_stock": item["current_stock"],
                    "predicted_demand_14d": item["predicted_demand"],
                    "days_of_cover": item["days_of_cover"],
                    "recommended_reorder_qty": item["recommended_reorder_qty"],
                    "method": item["method"],
                },
                "Approve purchase order draft or execute inter-outlet stock transfer.",
                outlet_id=item["outlet_id"],
            )
            msgs += 1

        expiring = (
            ctx.db.query(InventoryBatch)
            .join(Inventory, Inventory.id == InventoryBatch.inventory_id)
            .filter(
                Inventory.outlet_id.in_(outlet_ids),
                InventoryBatch.expiry_date.isnot(None),
                InventoryBatch.expiry_date <= soon,
            )
            .all()
        )
        for batch in expiring:
            inv = batch.inventory
            is_expired = batch.expiry_date < today
            sev = "critical" if is_expired else "high"
            if self.create_alert_if_new(
                ctx, inv.outlet_id, "expired" if is_expired else "expiring_soon",
                f"Batch {batch.batch_number} of {inv.product.name} {'expired' if is_expired else 'expires'} on {batch.expiry_date}.",
                sev,
            ):
                alerts += 1
            self.emit_message(
                ctx, "intelligence_orchestrator", "inventory.expiry_risk", sev,
                {"batch_number": batch.batch_number, "product": inv.product.name, "expiry_date": str(batch.expiry_date), "expired": is_expired},
                "Quarantine expired batch or apply FIFO markdown.",
                outlet_id=inv.outlet_id,
            )
            msgs += 1

        ctx.log(f"Scanned {len(forecasts)} SKU row(s), {len(risky)} high/critical risk, {len(expiring)} expiring batch(es).")
        return AgentResult(
            summary=f"Forecasted {len(forecasts)} SKU(s); {alerts} alert(s), {wfs} PO draft(s), {msgs} signal(s).",
            alerts_created=alerts, recommendations_created=recs, messages_sent=msgs, workflows_created=wfs,
        )


class WorkforceAgent(BaseAgent):
    key = "workforce"
    name = "Workforce Agent"
    responsibility = "Monitors attendance rates, attrition trends, and shift coverage shortages; proposes shift adjustments."
    analysis_method = "deterministic_rules"
    capabilities = ("attendance_monitoring", "attrition_trend_detection", "shift_coverage_review")
    schedule_minutes = 30
    subscribed_events = ("attendance.marked", "leave.decided", "shift.updated", "data.imported")

    def analyze(self, ctx: AgentContext) -> AgentResult:
        outlets = _scoped_outlets(ctx)
        since_30 = date.today() - timedelta(days=30)
        alerts = recs = msgs = wfs = 0

        for o in outlets:
            emps = ctx.db.query(Employee).filter(Employee.outlet_id == o.id, Employee.status == "active").all()
            if not emps:
                continue
            emp_ids = [e.id for e in emps]
            total_att = ctx.db.query(func.count(Attendance.id)).filter(
                Attendance.employee_id.in_(emp_ids), Attendance.date >= since_30,
            ).scalar() or 0
            present = ctx.db.query(func.count(Attendance.id)).filter(
                Attendance.employee_id.in_(emp_ids), Attendance.date >= since_30, Attendance.status == "present",
            ).scalar() or 0
            rate = round((present / total_att) * 100, 1) if total_att else None

            high_attrition = [e.full_name for e in emps if compute_employee_performance(ctx.db, e)["attrition_risk"] == "high"]

            if (rate is not None and rate < 75) or high_attrition:
                sev = "high" if (rate is not None and rate < 65) or len(high_attrition) >= 2 else "medium"
                evidence = {"attendance_rate_30d": rate, "high_attrition_count": len(high_attrition), "employees_flagged": high_attrition[:5]}
                if self.create_alert_if_new(
                    ctx, o.id, "staff_shortage",
                    f"{o.name}: attendance {rate if rate is not None else 'N/A'}%, {len(high_attrition)} high attrition-risk employee(s).",
                    sev,
                ):
                    alerts += 1
                if self.create_recommendation_if_new(
                    ctx, o.id,
                    f"Rebalance staffing at {o.name}",
                    f"30d attendance {rate if rate is not None else 'N/A'}%, {len(high_attrition)} employee(s) showing declining attendance trend.",
                    sev, "staff",
                    expected_impact="Improves shift coverage without automated employee penalties",
                    risk_class="approval_required",
                    recommended_action_type="shift_adjustment",
                    evidence=evidence,
                ):
                    recs += 1
                if self.propose_workflow_if_new(
                    ctx, o.id, "shift_adjustment",
                    f"Shift coverage review for {o.name}",
                    "Review shift schedules and backup staffing. No automated employee penalties are performed.",
                    evidence=evidence, priority=sev, assigned_role="outlet_manager", requires_approval=True, due_days=2,
                ):
                    wfs += 1
                self.emit_message(
                    ctx, "intelligence_orchestrator", "workforce.shortage_risk", sev, evidence,
                    "Review shift load and approve coverage adjustments.",
                    outlet_id=o.id,
                )
                msgs += 1

        ctx.log(f"Evaluated workforce across {len(outlets)} outlet(s): {alerts} alert(s), {wfs} workflow(s).")
        return AgentResult(
            summary=f"Checked {len(outlets)} outlet(s); raised {alerts} alert(s), {wfs} shift review(s), {msgs} signal(s).",
            alerts_created=alerts, recommendations_created=recs, messages_sent=msgs, workflows_created=wfs,
        )


class MarketingIntelligenceAgent(BaseAgent):
    key = "marketing"
    name = "Marketing Intelligence Agent"
    responsibility = "Monitors active campaign ROI, spend efficiency, and ending campaigns; proposes budget reallocation drafts."
    analysis_method = "statistical_analysis"
    capabilities = ("roi_monitoring", "campaign_expiry_alerts", "budget_review_proposals")
    schedule_minutes = 30
    subscribed_events = ("campaign.updated",)

    def analyze(self, ctx: AgentContext) -> AgentResult:
        q = ctx.db.query(MarketingCampaign).filter(MarketingCampaign.status == "active")
        if ctx.outlet_id is not None:
            q = q.filter((MarketingCampaign.outlet_id == ctx.outlet_id) | MarketingCampaign.outlet_id.is_(None))
        campaigns = q.all()
        today = date.today()
        alerts = recs = msgs = wfs = 0

        for c in campaigns:
            if float(c.ad_cost or 0) > 0 and c.roi_percent < 0:
                sev = "high" if c.roi_percent < -25 else "medium"
                evidence = {
                    "campaign": c.name, "channel": c.channel,
                    "ad_cost": float(c.ad_cost), "revenue_generated": float(c.revenue_generated),
                    "roi_percent": c.roi_percent,
                }
                if self.create_recommendation_if_new(
                    ctx, c.outlet_id,
                    f"Optimize negative-ROI campaign: {c.name}",
                    f"Campaign ROI is {c.roi_percent}% on {c.channel} (spend ₹{float(c.ad_cost):,.0f}).",
                    sev, "marketing",
                    expected_impact="Prevents ongoing negative-ROI ad spend pending approval",
                    risk_class="approval_required",
                    recommended_action_type="campaign_adjustment",
                    evidence=evidence,
                ):
                    recs += 1
                if self.propose_workflow_if_new(
                    ctx, c.outlet_id, "campaign_adjustment",
                    f"Budget review: {c.name} ({c.roi_percent}% ROI)",
                    "Suggest pausing or reallocating budget to higher-ROI channels. Approval required before changing budgets.",
                    evidence=evidence, priority=sev, assigned_role="regional_manager", requires_approval=True, due_days=3,
                ):
                    wfs += 1
                self.emit_message(
                    ctx, "intelligence_orchestrator", "marketing.negative_roi", sev, evidence,
                    "Review channel targeting and approve budget shift.",
                    outlet_id=c.outlet_id,
                )
                msgs += 1

            if c.end_date and c.end_date <= today + timedelta(days=3):
                if self.create_alert_if_new(
                    ctx, c.outlet_id, "campaign_ending",
                    f"Campaign '{c.name}' ends on {c.end_date}.", "low",
                ):
                    alerts += 1

        ctx.log(f"Reviewed {len(campaigns)} active campaign(s): {alerts} alert(s), {wfs} budget review(s).")
        return AgentResult(
            summary=f"Monitored {len(campaigns)} active campaign(s); {alerts} alert(s), {wfs} approval item(s), {msgs} signal(s).",
            alerts_created=alerts, recommendations_created=recs, messages_sent=msgs, workflows_created=wfs,
        )


class AuditComplianceAgent(BaseAgent):
    key = "audit"
    name = "Audit & Compliance Agent"
    responsibility = "Monitors overdue audits, fraud risk flags, and unresolved severe violations; tracks corrective action workflows."
    analysis_method = "deterministic_rules"
    capabilities = ("overdue_audit_detection", "fraud_risk_flagging", "corrective_action_tracking")
    schedule_minutes = 30
    subscribed_events = ("audit.completed", "audit.finding_added", "audit.deadline_missed")

    def analyze(self, ctx: AgentContext) -> AgentResult:
        outlets = _scoped_outlets(ctx)
        outlet_ids = [o.id for o in outlets]
        if not outlet_ids:
            return AgentResult(summary="No outlets in scope.")

        today = date.today()
        alerts = recs = msgs = wfs = 0

        overdue = ctx.db.query(Audit).filter(
            Audit.outlet_id.in_(outlet_ids), Audit.status != "completed", Audit.scheduled_date < today,
        ).all()
        for a in overdue:
            days_late = (today - a.scheduled_date).days
            sev = "critical" if days_late > 30 else "high"
            if self.create_alert_if_new(
                ctx, a.outlet_id, "audit_due",
                f"Audit #{a.id} for outlet #{a.outlet_id} is {days_late} days overdue.", sev,
            ):
                alerts += 1
            if self.create_recommendation_if_new(
                ctx, a.outlet_id,
                f"Complete overdue audit #{a.id}",
                f"Scheduled {a.scheduled_date.isoformat()} ({days_late}d overdue).",
                sev, "audit",
                expected_impact="Addresses overdue compliance review exposure",
                risk_class="approval_required",
                recommended_action_type="audit_corrective_action",
                evidence={"audit_id": a.id, "scheduled_date": a.scheduled_date.isoformat(), "days_overdue": days_late},
            ):
                recs += 1
            self.emit_message(
                ctx, "intelligence_orchestrator", "audit.overdue", sev,
                {"audit_id": a.id, "days_overdue": days_late},
                "Assign auditor and complete compliance review.",
                outlet_id=a.outlet_id,
            )
            msgs += 1

        completed = ctx.db.query(Audit).filter(
            Audit.outlet_id.in_(outlet_ids), Audit.status == "completed",
        ).all()
        for a in completed:
            risk = compute_audit_risk(ctx.db, a)
            if risk["fraud_risk_flag"] or risk["risk_score"] >= 60:
                sev = "critical" if risk["fraud_risk_flag"] else "high"
                if self.propose_workflow_if_new(
                    ctx, a.outlet_id, "audit_corrective_action",
                    f"Compliance corrective action (Audit #{a.id})",
                    f"Risk score {risk['risk_score']}/100 (fraud flag: {risk['fraud_risk_flag']}). Requires authorized verification before closure.",
                    evidence=risk, priority=sev, assigned_role="admin", requires_approval=True, due_days=5,
                ):
                    wfs += 1
                self.emit_message(
                    ctx, "intelligence_orchestrator", "audit.high_risk", sev, risk,
                    "Escalate to internal audit and verify corrective evidence.",
                    outlet_id=a.outlet_id,
                )
                msgs += 1

        unresolved_crit = (
            ctx.db.query(AuditReport, Audit)
            .join(Audit, Audit.id == AuditReport.audit_id)
            .filter(
                Audit.outlet_id.in_(outlet_ids),
                AuditReport.is_violation.is_(True),
                AuditReport.resolved.is_(False),
                AuditReport.severity.in_(["critical", "high"]),
            )
            .count()
        )
        ctx.log(f"Checked {len(overdue)} overdue, {len(completed)} completed audits; {unresolved_crit} open severe violation(s).")
        return AgentResult(
            summary=f"Audited {len(outlet_ids)} outlet(s): {len(overdue)} overdue, {wfs} corrective workflow(s), {msgs} signal(s).",
            alerts_created=alerts, recommendations_created=recs, messages_sent=msgs, workflows_created=wfs,
        )


class FranchiseIntelligenceOrchestrator(BaseAgent):
    key = "intelligence_orchestrator"
    name = "Franchise Intelligence Orchestrator"
    responsibility = "Correlates cross-agent signals per outlet to detect combined operational risks (explicitly distinguishing correlation from causation)."
    analysis_method = "deterministic_rules"
    capabilities = ("cross_agent_correlation", "risk_prioritization", "recovery_plan_coordination")
    schedule_minutes = 15
    subscribed_events = ()

    def analyze(self, ctx: AgentContext) -> AgentResult:
        since = datetime.now(timezone.utc) - timedelta(hours=24)
        q = ctx.db.query(AgentMessage).filter(
            AgentMessage.target_agent == self.key,
            AgentMessage.created_at >= since,
            AgentMessage.outlet_id.isnot(None),
        )
        if ctx.outlet_id is not None:
            q = q.filter(AgentMessage.outlet_id == ctx.outlet_id)

        by_outlet: dict[int, list[AgentMessage]] = {}
        for m in q.all():
            by_outlet.setdefault(m.outlet_id, []).append(m)

        corr_created = wfs = msgs = 0
        for oid, outlet_msgs in by_outlet.items():
            distinct_agents = sorted({m.source_agent for m in outlet_msgs})
            if len(distinct_agents) < 2:
                continue  # Correlation requires >= 2 independent agents signaling the same outlet

            outlet = ctx.db.query(Outlet).filter(Outlet.id == oid).first()
            outlet_name = outlet.name if outlet else f"Outlet #{oid}"
            existing = (
                ctx.db.query(AgentCorrelation)
                .filter(
                    AgentCorrelation.outlet_id == oid,
                    AgentCorrelation.status == "open",
                    AgentCorrelation.created_at >= since,
                )
                .first()
            )
            if existing:
                continue

            severities = {m.severity for m in outlet_msgs}
            overall_sev = "critical" if "critical" in severities else "high" if "high" in severities else "medium"
            signals = [
                {
                    "agent": m.source_agent,
                    "event_type": m.event_type,
                    "severity": m.severity,
                    "evidence": m.evidence_json,
                }
                for m in outlet_msgs[:10]
            ]
            domain_coverage_pct = round((len(distinct_agents) / 5) * 100, 1)
            explanation = (
                f"{len(distinct_agents)} agents ({', '.join(distinct_agents)}) flagged concurrent issues "
                f"at {outlet_name} within the last 24h (domain coverage: {domain_coverage_pct}%). "
                f"Note: co-occurrence indicates correlated operational risk — verify evidence before assuming direct causation."
            )
            action = "Coordinate outlet recovery plan addressing stock, staffing, and compliance items together."
            corr = AgentCorrelation(
                correlation_id=ctx.correlation_id,
                outlet_id=oid,
                title=f"Multi-agent risk correlation at {outlet_name} ({len(distinct_agents)} domains)",
                severity=overall_sev,
                signals_json=signals,
                explanation=explanation,
                recommended_action=action,
                analysis_method=self.analysis_method,
                status="open",
            )
            ctx.db.add(corr)
            ctx.db.flush()
            corr_created += 1

            ctx.queue_event(
                "correlation.created",
                {"id": corr.id, "title": corr.title, "severity": overall_sev, "agents": distinct_agents},
                outlet_id=oid, source=self.key,
            )

            if self.propose_workflow_if_new(
                ctx, oid, "outlet_recovery_plan",
                f"Combined recovery plan: {outlet_name}",
                explanation, evidence={"signals": signals},
                priority=overall_sev, assigned_role="regional_manager", requires_approval=True, due_days=3,
            ):
                wfs += 1

            self.emit_message(
                ctx, "notification_action", "orchestrator.correlated_risk", overall_sev,
                {"correlation_id": corr.id, "agents": distinct_agents, "outlet_name": outlet_name},
                "Notify authorized managers and track recovery workflow.",
                outlet_id=oid,
            )
            msgs += 1

        ctx.log(f"Correlated signals across {len(by_outlet)} outlet(s): {corr_created} new correlation(s).")
        return AgentResult(
            summary=f"Evaluated {len(by_outlet)} outlet(s); created {corr_created} cross-agent correlation(s) and {wfs} recovery plan(s).",
            messages_sent=msgs, workflows_created=wfs,
        )


class NotificationActionAgent(BaseAgent):
    key = "notification_action"
    name = "Notification & Action Agent"
    responsibility = "Routes high/critical agent signals to authorized users as in-app notifications and escalates overdue action workflows."
    analysis_method = "deterministic_rules"
    capabilities = ("role_based_notifications", "overdue_workflow_escalation", "approval_routing")
    schedule_minutes = 15
    subscribed_events = ()

    def analyze(self, ctx: AgentContext) -> AgentResult:
        today = date.today()
        escalated = notified = 0

        # 1. Escalate overdue open workflows
        overdue_wfs = ctx.db.query(ActionWorkflow).filter(
            ActionWorkflow.status.in_(["pending_approval", "approved", "in_progress"]),
            ActionWorkflow.due_date.isnot(None),
            ActionWorkflow.due_date < today,
        ).all()
        for wf in overdue_wfs:
            wf.status = "escalated"
            wf.priority = "critical"
            escalated += 1
            ctx.queue_event(
                "workflow.updated",
                {"id": wf.id, "title": wf.title, "status": wf.status, "priority": wf.priority},
                outlet_id=wf.outlet_id, source=self.key,
            )

        # 2. Deliver in-app notifications for recent critical/high orchestrator messages
        since = datetime.now(timezone.utc) - timedelta(hours=1)
        urgent_msgs = ctx.db.query(AgentMessage).filter(
            AgentMessage.target_agent == self.key,
            AgentMessage.severity.in_(["critical", "high"]),
            AgentMessage.created_at >= since,
        ).all()
        admins = ctx.db.query(User).join(Role).filter(Role.name == "admin", User.is_active.is_(True)).all()
        for msg in urgent_msgs:
            outlet = ctx.db.query(Outlet).filter(Outlet.id == msg.outlet_id).first() if msg.outlet_id else None
            targets = list(admins)
            if outlet:
                rms = ctx.db.query(User).join(Role).filter(
                    Role.name == "regional_manager", User.region == outlet.region, User.is_active.is_(True),
                ).all()
                oms = ctx.db.query(User).join(Role).filter(
                    Role.name == "outlet_manager", User.outlet_id == outlet.id, User.is_active.is_(True),
                ).all()
                targets.extend(rms + oms)
            seen_ids = set()
            for u in targets:
                if u.id in seen_ids:
                    continue
                seen_ids.add(u.id)
                title = f"[{msg.severity.upper()}] {msg.event_type.replace('.', ' ').replace('_', ' ').title()}"
                dedup_key = build_dedup_key(
                    user_id=u.id,
                    event_type=msg.event_type,
                    outlet_id=msg.outlet_id,
                    window_seconds=3600,
                )
                notif, created = create_notification_idempotent(
                    ctx.db,
                    user_id=u.id,
                    outlet_id=msg.outlet_id,
                    severity=msg.severity,
                    dedup_key=dedup_key,
                    title=title,
                    message=msg.recommended_next_step or "Action required — inspect Agent Control Center.",
                )
                if not created or notif is None:
                    continue
                notified += 1
                ctx.queue_event(
                    "notification.created",
                    {"id": notif.id, "title": title, "severity": msg.severity, "message": notif.message},
                    outlet_id=msg.outlet_id, source=self.key,
                    target_user_id=u.id,
                )

        ctx.log(f"Delivered {notified} notification(s), escalated {escalated} overdue workflow(s).")
        return AgentResult(
            summary=f"Delivered {notified} notification(s) and escalated {escalated} overdue workflow(s).",
            alerts_created=escalated,
        )
