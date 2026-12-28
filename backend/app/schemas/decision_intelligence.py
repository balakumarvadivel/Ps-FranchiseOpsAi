"""Pydantic schemas for Module 8.5 Explainable Business Decision Intelligence."""
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field

SOURCE_MODULE_PATTERN = (
    r"^(module7_recommendation|module8_1_benchmark_finding|module8_2_optimization_run|"
    r"module8_3_strategic_plan|module8_4_revenue_opportunity)$"
)

DECISION_STATUS_PATTERN = r"^(accepted|rejected|modified|deferred|escalated|outcome_recorded)$"


class GenerateExplanationRequest(BaseModel):
    source_module: str = Field(..., pattern=SOURCE_MODULE_PATTERN)
    source_record_id: int = Field(..., ge=1)
    force_new_version: bool = False
    change_reason: Optional[str] = Field(None, max_length=500)


class RecordDecisionOutcomeRequest(BaseModel):
    decision_status: str = Field(..., pattern=DECISION_STATUS_PATTERN)
    reason: Optional[str] = Field(None, max_length=2000)
    approval_request_id: Optional[int] = Field(None, ge=1)
    execution_ref: Optional[str] = Field(None, max_length=120)
    outcome_metrics: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: Optional[str] = Field(None, max_length=120)


class DecisionExplanationOut(BaseModel):
    id: int
    explanation_uid: str
    source_module: str
    source_entity: str
    source_record_id: int
    outlet_id: Optional[int] = None
    domain: str
    title: str
    category: str
    priority: str
    status: str
    coverage_status: str
    current_version: int
    methodology_version: str
    confidence_methodology_version: str
    decision_summary_json: dict[str, Any]
    evidence_json: list[dict[str, Any]]
    reasoning_chain_json: list[dict[str, Any]]
    assumptions_json: list[str]
    limitations_json: list[str]
    confidence_json: dict[str, Any]
    alternatives_json: list[dict[str, Any]]
    risk_json: dict[str, Any]
    quality_evaluation_json: dict[str, Any]
    approval_requirements_json: dict[str, Any]
    strategic_planning_run_id: Optional[int] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class DecisionExplanationVersionOut(BaseModel):
    id: int
    version_uid: str
    explanation_id: int
    version_number: int
    methodology_version: str
    snapshot_json: dict[str, Any]
    change_reason: str
    created_at: datetime

    model_config = {"from_attributes": True}


class DecisionExplanationOutcomeOut(BaseModel):
    id: int
    outcome_uid: str
    explanation_id: int
    explanation_version: int
    decision_status: str
    previous_status: Optional[str] = None
    actor_user_id: Optional[int] = None
    actor_role: str
    actor_email: str
    reason: Optional[str] = None
    approval_request_id: Optional[int] = None
    execution_ref: Optional[str] = None
    outcome_metrics_json: dict[str, Any]
    created_at: datetime

    model_config = {"from_attributes": True}
