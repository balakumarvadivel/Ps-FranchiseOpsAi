"""Pydantic schemas for Module 8.3 Multi-Agent Strategic Planning."""
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field

OBJECTIVE_PATTERN = (
    r"^(revenue_recovery|operational_efficiency|inventory_workforce_alignment|"
    r"marketing_strategy|cross_outlet_improvement|risk_reduction|balanced)$"
)


class StrategicWeightsOverride(BaseModel):
    expected_business_impact: float = Field(0.25, ge=0.0, le=1.0)
    evidence_strength: float = Field(0.20, ge=0.0, le=1.0)
    feasibility: float = Field(0.15, ge=0.0, le=1.0)
    resource_availability: float = Field(0.10, ge=0.0, le=1.0)
    operational_risk: float = Field(0.15, ge=0.0, le=1.0)
    execution_complexity: float = Field(0.05, ge=0.0, le=1.0)
    strategic_alignment: float = Field(0.10, ge=0.0, le=1.0)


class StrategicPlanningRunCreate(BaseModel):
    title: Optional[str] = Field(None, max_length=200)
    objective_type: str = Field("balanced", pattern=OBJECTIVE_PATTERN)
    objective_text: str = Field(
        "Coordinate multi-agent strategic recovery and resource allocation across authorized outlets.",
        min_length=10,
        max_length=2000,
    )
    horizon_days: int = Field(30, ge=7, le=180)
    lookback_days: int = Field(30, ge=7, le=365)
    outlet_ids: Optional[list[int]] = Field(None, max_length=25)
    region: Optional[str] = Field(None, max_length=50)
    idempotency_key: Optional[str] = Field(None, max_length=120)
    run_orchestration: bool = True
    weights: Optional[StrategicWeightsOverride] = None


class StrategicPlanningRunSummaryOut(BaseModel):
    id: int
    run_uid: str
    idempotency_key: Optional[str] = None
    title: str
    objective_type: str
    objective_text: str
    scope_type: str
    region: Optional[str] = None
    outlet_ids_json: list[int]
    horizon_days: int
    lookback_days: int
    methodology_version: str
    weights_version: str
    weights_snapshot_json: dict[str, Any]
    status: str
    participating_agents_json: list[str]
    agent_summary_json: dict[str, Any]
    missing_inputs_json: list[str]
    limitations_json: list[str]
    orchestration_run_id: Optional[int] = None
    optimization_run_id: Optional[int] = None
    benchmark_run_id: Optional[int] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class StrategicAgentContributionOut(BaseModel):
    id: int
    contribution_uid: str
    planning_run_id: int
    agent_key: str
    outlet_id: Optional[int] = None
    orchestration_result_uid: Optional[str] = None
    domain: str
    status: str
    signal_direction: str
    confidence: Optional[float] = None
    summary: str
    recommendations_json: list[dict[str, Any]]
    evidence_refs_json: list[str]
    assumptions_json: list[str]
    missing_data_json: list[str]
    data_timestamp: Optional[datetime] = None
    duration_ms: Optional[float] = None
    error_message: Optional[str] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class StrategicPlanningConflictOut(BaseModel):
    id: int
    conflict_uid: str
    planning_run_id: int
    outlet_id: Optional[int] = None
    conflict_category: str
    severity: str
    status: str
    involved_agents_json: list[str]
    conflicting_recommendations_json: list[dict[str, Any]]
    evidence_refs_json: list[str]
    title: str
    description: str
    resolution_method: Optional[str] = None
    final_resolution: Optional[str] = None
    requires_human_intervention: bool
    resolved_by_user_id: Optional[int] = None
    resolved_at: Optional[datetime] = None
    orchestration_conflict_id: Optional[int] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class ConflictResolveRequest(BaseModel):
    resolution_method: str = Field(
        ...,
        pattern=r"^(accept_constraint|sequence_initiatives|modify_scope|defer_initiative|override_with_evidence)$",
    )
    final_resolution: str = Field(..., min_length=10, max_length=2000)


class StrategicPlanOut(BaseModel):
    id: int
    plan_uid: str
    planning_run_id: int
    outlet_id: Optional[int] = None
    strategy_key: str
    title: str
    objective_type: str
    summary: str
    is_candidate: bool
    is_selected: bool
    rank: Optional[int] = None
    status: str
    initiatives_json: list[dict[str, Any]]
    expected_outcome_json: dict[str, Any]
    evidence_refs_json: list[str]
    assumptions_json: list[str]
    uncertainty_note: str
    resource_requirements_json: dict[str, Any]
    financial_implications_json: dict[str, Any]
    constraints_json: list[dict[str, Any]]
    hard_constraints_passed: bool
    constraint_violations_json: list[str]
    unknown_constraints_json: list[str]
    evaluation_scores_json: dict[str, Any]
    weighted_score: Optional[float] = None
    confidence_level: str
    execution_complexity: str
    operational_risk_level: str
    horizon_days: int
    dependencies_json: list[str]
    conflict_uids_json: list[str]
    scenario_simulation_ids_json: list[int]
    approval_request_id: Optional[int] = None
    submitted_by_user_id: Optional[int] = None
    decided_by_user_id: Optional[int] = None
    decision_reason: Optional[str] = None
    submitted_at: Optional[datetime] = None
    decided_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    outcome_evaluation_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class StrategicPlanApprovalDecision(BaseModel):
    decision: str = Field(..., pattern=r"^(approved|rejected)$")
    comments: Optional[str] = Field(None, max_length=2000)


class StrategicPlanOutcomeRecord(BaseModel):
    execution_confirmed: bool = False
    observed_summary: str = Field(..., min_length=5, max_length=2000)
    actual_metrics: dict[str, Any] = Field(default_factory=dict)
    lessons_learned: Optional[str] = Field(None, max_length=2000)


class StrategicScenarioCompareRequest(BaseModel):
    outlet_id: int = Field(..., ge=1)
    workforce_headcount_delta: int = Field(0, ge=-50, le=50)
    workforce_attendance_target_pct: float = Field(90.0, ge=0.0, le=100.0)
    inventory_stock_adj_qty: int = Field(0, ge=-100000, le=100000)
    inventory_reorder_delta_pct: float = Field(0.0, ge=-200.0, le=200.0)
    campaign_budget_multiplier: Optional[float] = Field(None, ge=0.0, le=5.0)
