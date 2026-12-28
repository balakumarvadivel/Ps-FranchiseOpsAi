"""Pydantic schemas for Module 8.4 Revenue & Profitability Optimization."""
from datetime import date, datetime
from typing import Any, Optional

from pydantic import BaseModel, Field

SCENARIO_TYPE_PATTERN = (
    r"^(price_change|volume_change|product_mix|promo_budget|"
    r"inventory_availability|workforce_alignment|recovery_target)$"
)


class RevenueAnalysisRunCreate(BaseModel):
    title: Optional[str] = Field(None, max_length=200)
    comparison_days: int = Field(30, ge=7, le=365)
    outlet_ids: Optional[list[int]] = Field(None, max_length=50)
    region: Optional[str] = Field(None, max_length=50)
    idempotency_key: Optional[str] = Field(None, max_length=120)


class RevenueAnalysisRunOut(BaseModel):
    id: int
    run_uid: str
    idempotency_key: Optional[str] = None
    title: str
    scope_type: str
    region: Optional[str] = None
    outlet_ids_json: list[int]
    period_start: date
    period_end: date
    comparison_days: int
    methodology_version: str
    status: str
    data_availability_json: dict[str, Any]
    summary_json: dict[str, Any]
    outlet_metrics_json: list[dict[str, Any]]
    product_mix_json: list[dict[str, Any]]
    trends_json: dict[str, Any]
    profitability_json: dict[str, Any]
    limitations_json: list[str]
    benchmark_run_id: Optional[int] = None
    optimization_run_id: Optional[int] = None
    strategic_planning_run_id: Optional[int] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class RevenueOpportunityOut(BaseModel):
    id: int
    opportunity_uid: str
    analysis_run_id: int
    outlet_id: Optional[int] = None
    product_id: Optional[int] = None
    category: str
    priority: str
    priority_score: float
    title: str
    evidence_json: dict[str, Any]
    supporting_metrics_json: dict[str, Any]
    expected_impact_json: dict[str, Any]
    assumptions_json: list[str]
    uncertainty_note: str
    confidence_level: str
    resource_requirements_json: dict[str, Any]
    execution_complexity: str
    risk_level: str
    horizon_days: int
    expires_at: Optional[datetime] = None
    approval_required: bool
    status: str
    created_at: datetime

    model_config = {"from_attributes": True}


class RevenueScenarioCreate(BaseModel):
    outlet_id: int = Field(..., ge=1)
    product_id: Optional[int] = Field(None, ge=1)
    scenario_type: str = Field(..., pattern=SCENARIO_TYPE_PATTERN)
    scenario_name: str = Field(..., min_length=2, max_length=120)
    inputs: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: Optional[str] = Field(None, max_length=120)


class RevenueScenarioOut(BaseModel):
    id: int
    scenario_uid: str
    idempotency_key: Optional[str] = None
    outlet_id: Optional[int] = None
    product_id: Optional[int] = None
    scenario_type: str
    scenario_name: str
    scenario_version: str
    baseline_metrics_json: dict[str, Any]
    assumptions_json: dict[str, Any]
    simulated_metrics_json: dict[str, Any]
    sensitivity_json: list[dict[str, Any]]
    margin_basis: str
    uncertainty_note: str
    is_simulation_only: bool
    linked_scenario_simulation_id: Optional[int] = None
    created_at: datetime

    model_config = {"from_attributes": True}
