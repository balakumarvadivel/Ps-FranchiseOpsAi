"""
Outlet-scoping registry
-------------------------
Single source of truth for which SQLAlchemy models represent outlet-owned
data. Both `apply_outlet_scope` (a small helper routers can use directly)
and `tests/test_query_scoping_guard.py` (a static-analysis regression test)
read from this same list, so there's exactly one place to update when a new
outlet-owned model is added — not one place to remember to update the
helper and a separate place to remember to update the test.
"""
from typing import Type

from sqlalchemy.orm import Query, Session

from app.models.sales import Sale, Customer
from app.models.inventory import Inventory
from app.models.staff import Employee
from app.models.marketing_audit import Audit, MarketingCampaign
from app.models.ai import Recommendation, Alert, AIInsight
from app.models.agents import AgentMessage, AgentCorrelation, ActionWorkflow
from app.models.governance import DecisionAuditLog
from app.models.workflows import WorkflowInstance
from app.models.approvals import ApprovalPolicy, ApprovalRequest
from app.models.actions import ActionRecord, PurchaseOrderDraft
from app.models.integrations import IntegrationConnector, ConnectorEvent
from app.models.intelligence import (
    AgentInvestigation, InvestigationTask, AgentFinding, InvestigationEvidence,
    InvestigationConflict, DecisionReport, RecommendationOutcome,
    AutonomyPolicy, LLMCallLedger,
)
from app.models.operations import (
    OperationalTelemetryEvent, OperationalIncident, RecoveryAttempt,
)
from app.models.predictive import (
    PredictiveDataset, PredictiveDatasetVersion,
    PredictiveDataQualityReport, PredictiveModelEvaluation,
    SalesForecastRun, SalesForecastPoint, SalesForecastModelResult,
    InventoryDemandForecastRun, InventoryDemandForecastPoint, InventoryRiskAssessment,
    ForecastActualEvaluation, ForecastGovernanceDecision, ForecastDriftEvent,
    PrescriptiveRecommendation, ScenarioSimulation, RecommendationFeedback,
    PrescriptiveOutcome, PrescriptiveOutcomeObservation, PrescriptiveImpactAssessment,
)

# Every model with a direct outlet_id column. Order doesn't matter.
SCOPED_MODELS: dict[str, Type] = {
    "Sale": Sale,
    "Customer": Customer,
    "Inventory": Inventory,
    "Employee": Employee,
    "Audit": Audit,
    "MarketingCampaign": MarketingCampaign,
    "Recommendation": Recommendation,
    "Alert": Alert,
    "AIInsight": AIInsight,
    "AgentMessage": AgentMessage,
    "AgentCorrelation": AgentCorrelation,
    "ActionWorkflow": ActionWorkflow,
    "DecisionAuditLog": DecisionAuditLog,
    "WorkflowInstance": WorkflowInstance,
    "ApprovalPolicy": ApprovalPolicy,
    "ApprovalRequest": ApprovalRequest,
    "ActionRecord": ActionRecord,
    "PurchaseOrderDraft": PurchaseOrderDraft,
    "IntegrationConnector": IntegrationConnector,
    "ConnectorEvent": ConnectorEvent,
    "AgentInvestigation": AgentInvestigation,
    "InvestigationTask": InvestigationTask,
    "AgentFinding": AgentFinding,
    "InvestigationEvidence": InvestigationEvidence,
    "InvestigationConflict": InvestigationConflict,
    "DecisionReport": DecisionReport,
    "RecommendationOutcome": RecommendationOutcome,
    "AutonomyPolicy": AutonomyPolicy,
    "LLMCallLedger": LLMCallLedger,
    "OperationalTelemetryEvent": OperationalTelemetryEvent,
    "OperationalIncident": OperationalIncident,
    "RecoveryAttempt": RecoveryAttempt,
    "PredictiveDataset": PredictiveDataset,
    "PredictiveDatasetVersion": PredictiveDatasetVersion,
    "PredictiveDataQualityReport": PredictiveDataQualityReport,
    "PredictiveModelEvaluation": PredictiveModelEvaluation,
    "SalesForecastRun": SalesForecastRun,
    "SalesForecastPoint": SalesForecastPoint,
    "SalesForecastModelResult": SalesForecastModelResult,
    "InventoryDemandForecastRun": InventoryDemandForecastRun,
    "InventoryDemandForecastPoint": InventoryDemandForecastPoint,
    "InventoryRiskAssessment": InventoryRiskAssessment,
    "ForecastActualEvaluation": ForecastActualEvaluation,
    "ForecastGovernanceDecision": ForecastGovernanceDecision,
    "ForecastDriftEvent": ForecastDriftEvent,
    "PrescriptiveRecommendation": PrescriptiveRecommendation,
    "ScenarioSimulation": ScenarioSimulation,
    "RecommendationFeedback": RecommendationFeedback,
    "PrescriptiveOutcome": PrescriptiveOutcome,
    "PrescriptiveOutcomeObservation": PrescriptiveOutcomeObservation,
    "PrescriptiveImpactAssessment": PrescriptiveImpactAssessment,
}


def apply_outlet_scope(query: Query, model: Type, allowed_outlet_ids: list[int] | None) -> Query:
    """
    Applies outlet scoping to a query, if the model is registered as
    outlet-owned and the caller isn't unrestricted (allowed_outlet_ids is
    None means admin / no restriction).

    Models whose outlet_id is nullable (MarketingCampaign, Recommendation,
    Alert, AIInsight — NULL means "network-wide") keep NULL rows visible to
    everyone, matching the existing convention used across the routers.
    """
    if allowed_outlet_ids is None:
        return query
    if model not in SCOPED_MODELS.values():
        return query

    nullable_ok = model in (
        MarketingCampaign, Recommendation, Alert, AIInsight,
        AgentMessage, AgentCorrelation, ActionWorkflow, DecisionAuditLog,
        WorkflowInstance, ApprovalPolicy, ApprovalRequest, ActionRecord,
        IntegrationConnector, ConnectorEvent,
        AgentInvestigation, InvestigationTask, AgentFinding, InvestigationEvidence,
        InvestigationConflict, DecisionReport, RecommendationOutcome,
        AutonomyPolicy, LLMCallLedger,
        OperationalTelemetryEvent, OperationalIncident, RecoveryAttempt,
        PredictiveDataset, PredictiveDatasetVersion,
        PredictiveDataQualityReport, PredictiveModelEvaluation,
        SalesForecastRun, SalesForecastPoint, SalesForecastModelResult,
        ForecastActualEvaluation, ForecastGovernanceDecision, ForecastDriftEvent,
        PrescriptiveRecommendation, ScenarioSimulation, RecommendationFeedback,
        PrescriptiveOutcome, PrescriptiveOutcomeObservation, PrescriptiveImpactAssessment,
    )
    if nullable_ok:
        return query.filter(model.outlet_id.in_(allowed_outlet_ids) | model.outlet_id.is_(None))
    return query.filter(model.outlet_id.in_(allowed_outlet_ids))
