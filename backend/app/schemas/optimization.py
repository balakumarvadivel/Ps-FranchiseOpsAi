"""Pydantic schemas for Module 8.2 Predictive Business Optimization."""
from datetime import date, datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class OptimizationRunCreate(BaseModel):
    title: Optional[str] = Field(None, max_length=200)
    horizon_days: int = Field(14, ge=1, le=90)
    lookback_days: int = Field(30, ge=7, le=365)
    outlet_ids: Optional[list[int]] = Field(None, max_length=200)
    region: Optional[str] = Field(None, max_length=50)


class OptimizationRunSummaryOut(BaseModel):
    id: int
    run_uid: str
    title: str
    scope_type: str
    region: Optional[str] = None
    outlet_ids_json: list[int]
    horizon_days: int
    lookback_days: int
    as_of_date: date
    methodology_version: str
    status: str
    outlet_count: int
    high_risk_count: int
    opportunity_count: int
    data_completeness_avg: Optional[float] = None
    summary_json: dict[str, Any]
    limitations_json: list[str]
    benchmark_run_id: Optional[int] = None
    orchestration_run_id: Optional[int] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class OptimizationRunDetailOut(OptimizationRunSummaryOut):
    outlet_assessments_json: list[dict[str, Any]]
    opportunities_json: list[dict[str, Any]]


class OptimizationScenarioCreate(BaseModel):
    outlet_id: int = Field(..., ge=1)
    scenario_type: str = Field(..., pattern=r"^(workforce|inventory_reorder|campaign_budget)$")
    scenario_name: str = Field(..., min_length=2, max_length=60)
    inputs: dict[str, Any] = Field(default_factory=dict)


class OptimizationScenarioOut(BaseModel):
    id: int
    simulation_uid: str
    scenario_type: str
    scenario_name: str
    outlet_id: Optional[int] = None
    baseline_ref_type: str
    assumptions_json: dict[str, Any]
    changed_inputs_json: dict[str, Any]
    baseline_metrics_json: dict[str, Any]
    scenario_metrics_json: dict[str, Any]
    points_comparison_json: list[dict[str, Any]]
    uncertainty_note: str
    is_simulation_only: bool
    created_at: datetime

    model_config = {"from_attributes": True}
