"""
Common Multi-Agent Execution Contract
--------------------------------------
Every specialized agent inherits from `BaseAgent`, receives a structured
`AgentContext`, persists standardized `AgentMessage` envelopes for
collaboration, creates deduplicated `Alert` / `Recommendation` records,
and proposes approval-gated `ActionWorkflow` items without performing
irreversible business actions automatically.
"""
import threading
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.ai import Alert, Recommendation
from app.models.agents import AgentMessage, ActionWorkflow
from app.models.governance import RecommendationSource
from app.services.audit_trail import record_audit_event
from app.services.realtime import broker


class AgentCancelledError(RuntimeError):
    """Raised when an agent execution is cancelled due to timeout or shutdown."""


@dataclass
class AgentContext:
    db: Session
    correlation_id: str
    trigger_type: str  # scheduled | event | manual | retry
    outlet_id: Optional[int] = None
    event_type: Optional[str] = None
    event_payload: dict[str, Any] = field(default_factory=dict)
    logs: list[str] = field(default_factory=list)
    pending_ws_events: list[dict[str, Any]] = field(default_factory=list)
    cancelled: threading.Event = field(default_factory=threading.Event)
    execution_id: Optional[int] = None

    @property
    def is_cancelled(self) -> bool:
        return self.cancelled.is_set()

    def check_cancelled(self) -> None:
        if self.cancelled.is_set():
            raise AgentCancelledError("Agent execution was cancelled after timeout.")

    def log(self, message: str) -> None:
        ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
        self.logs.append(f"[{ts}] {message}")

    def queue_event(
        self,
        event_type: str,
        payload: dict[str, Any],
        outlet_id: Optional[int] = None,
        source: str = "system",
        target_user_id: Optional[int] = None,
        event_id: Optional[str] = None,
    ) -> None:
        """Buffers a WS event so it is ONLY broadcast after db.commit() succeeds."""
        self.pending_ws_events.append({
            "event_type": event_type,
            "payload": payload,
            "outlet_id": outlet_id,
            "source": source,
            "correlation_id": self.correlation_id,
            "target_user_id": target_user_id,
            "event_id": event_id,
        })

    def flush_events(self) -> int:
        events = self.pending_ws_events[:]
        self.pending_ws_events.clear()
        return broker.publish_batch(events)

    def discard_events(self) -> None:
        self.pending_ws_events.clear()


@dataclass
class AgentResult:
    summary: str
    alerts_created: int = 0
    recommendations_created: int = 0
    messages_sent: int = 0
    workflows_created: int = 0


class BaseAgent(ABC):
    key: str
    name: str
    responsibility: str
    analysis_method: str  # statistical_analysis | deterministic_rules | composite_scoring
    capabilities: tuple[str, ...] = ()
    schedule_minutes: int = 15
    timeout_seconds: int = 30
    max_retries: int = 2
    subscribed_events: tuple[str, ...] = ()

    @abstractmethod
    def analyze(self, ctx: AgentContext) -> AgentResult:
        """Execute domain monitoring/analysis and return structured result."""

    # --- Collaboration & Persistence Helpers ---------------------------
    def emit_message(
        self,
        ctx: AgentContext,
        target_agent: str,
        event_type: str,
        severity: str,
        evidence: dict[str, Any],
        recommended_next_step: str,
        outlet_id: Optional[int] = None,
    ) -> AgentMessage:
        ctx.check_cancelled()
        msg = AgentMessage(
            event_id=uuid.uuid4().hex,
            correlation_id=ctx.correlation_id,
            source_agent=self.key,
            target_agent=target_agent,
            outlet_id=outlet_id,
            event_type=event_type,
            severity=severity,
            analysis_method=self.analysis_method,
            evidence_json=evidence,
            recommended_next_step=recommended_next_step,
        )
        ctx.db.add(msg)
        ctx.db.flush()
        ctx.queue_event(
            "agent.message",
            {
                "id": msg.id,
                "source_agent": self.key,
                "target_agent": target_agent,
                "event_type": event_type,
                "severity": severity,
                "analysis_method": self.analysis_method,
                "evidence": evidence,
                "recommended_next_step": recommended_next_step,
            },
            outlet_id=outlet_id,
            source=self.key,
            event_id=msg.event_id,
        )
        return msg

    def create_alert_if_new(
        self,
        ctx: AgentContext,
        outlet_id: Optional[int],
        alert_type: str,
        message: str,
        severity: str,
        dedup_hours: int = 24,
    ) -> bool:
        ctx.check_cancelled()
        since = datetime.now(timezone.utc) - timedelta(hours=dedup_hours)
        existing = (
            ctx.db.query(Alert)
            .filter(Alert.outlet_id == outlet_id, Alert.type == alert_type, Alert.created_at >= since)
            .first()
        )
        if existing:
            return False
        alert = Alert(outlet_id=outlet_id, type=alert_type, message=message, severity=severity)
        ctx.db.add(alert)
        ctx.db.flush()
        ctx.queue_event(
            "alert.created",
            {"id": alert.id, "type": alert_type, "severity": severity, "message": message},
            outlet_id=outlet_id,
            source=self.key,
        )
        return True

    def create_recommendation_if_new(
        self,
        ctx: AgentContext,
        outlet_id: Optional[int],
        title: str,
        description: str,
        priority: str,
        category: str,
        *,
        expected_impact: Optional[str] = None,
        estimated_cost: Optional[float] = None,
        risk_class: str = "approval_required",
        recommended_action_type: Optional[str] = None,
        evidence: Optional[dict[str, Any]] = None,
        confidence: Optional[float] = None,
    ) -> bool:
        ctx.check_cancelled()
        existing = (
            ctx.db.query(Recommendation)
            .filter(
                Recommendation.outlet_id == outlet_id,
                Recommendation.title == title,
                Recommendation.status.in_(["open", "proposed", "accepted", "in_progress"]),
            )
            .first()
        )
        if existing:
            return False
        now = datetime.now(timezone.utc)
        rec = Recommendation(
            outlet_id=outlet_id,
            title=title,
            description=description,
            priority=priority,
            severity=priority,
            category=category,
            status="open",
            source_agent=self.key,
            source_execution_id=ctx.execution_id,
            correlation_id=ctx.correlation_id,
            analysis_method=self.analysis_method,
            confidence=confidence,
            expected_impact=expected_impact,
            estimated_cost=estimated_cost,
            risk_class=risk_class,
            recommended_action_type=recommended_action_type,
            evidence_json=evidence,
            review_at=now + timedelta(days=3),
            expires_at=now + timedelta(days=7),
        )
        ctx.db.add(rec)
        ctx.db.flush()
        ctx.db.add(RecommendationSource(
            recommendation_id=rec.id,
            agent_key=self.key,
            execution_id=ctx.execution_id,
            evidence_json=evidence,
        ))
        record_audit_event(
            ctx.db,
            entity_type="recommendation",
            entity_id=rec.id,
            event_name="recommendation.created",
            actor_type="agent",
            actor_label=self.key,
            outlet_id=outlet_id,
            correlation_id=ctx.correlation_id,
            from_state=None,
            to_state="open",
            metadata={
                "analysis_method": self.analysis_method,
                "execution_id": ctx.execution_id,
                "risk_class": risk_class,
            },
        )
        ctx.queue_event(
            "recommendation.created",
            {
                "id": rec.id,
                "title": title,
                "priority": priority,
                "category": category,
                "source_agent": self.key,
                "risk_class": risk_class,
            },
            outlet_id=outlet_id,
            source=self.key,
        )
        return True

    def propose_workflow_if_new(
        self,
        ctx: AgentContext,
        outlet_id: Optional[int],
        action_type: str,
        title: str,
        description: str,
        evidence: dict[str, Any],
        priority: str,
        assigned_role: str = "regional_manager",
        requires_approval: bool = True,
        due_days: int = 3,
    ) -> bool:
        ctx.check_cancelled()
        existing = (
            ctx.db.query(ActionWorkflow)
            .filter(
                ActionWorkflow.outlet_id == outlet_id,
                ActionWorkflow.action_type == action_type,
                ActionWorkflow.title == title,
                ActionWorkflow.status.in_(["pending_approval", "approved", "in_progress", "escalated"]),
            )
            .first()
        )
        if existing:
            return False
        wf = ActionWorkflow(
            correlation_id=ctx.correlation_id,
            source_agent=self.key,
            outlet_id=outlet_id,
            action_type=action_type,
            title=title,
            description=description,
            evidence_json=evidence,
            priority=priority,
            requires_approval=requires_approval,
            status="pending_approval" if requires_approval else "in_progress",
            assigned_role=assigned_role,
            due_date=date.today() + timedelta(days=due_days),
        )
        ctx.db.add(wf)
        ctx.db.flush()
        ctx.queue_event(
            "workflow.created",
            {
                "id": wf.id,
                "action_type": action_type,
                "title": title,
                "priority": priority,
                "status": wf.status,
                "requires_approval": requires_approval,
            },
            outlet_id=outlet_id,
            source=self.key,
        )
        return True
