"""Pydantic schemas for Module 8.1 Cross-Outlet Intelligence & Benchmarking."""
from datetime import date, datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class BenchmarkProfileCreate(BaseModel):
    profile_key: str = Field(..., min_length=2, max_length=80, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    name: str = Field(..., min_length=2, max_length=160)
    description: Optional[str] = Field(None, max_length=1000)
    domain_weights: dict[str, float] = Field(default_factory=dict)
    metric_weights: dict[str, float] = Field(default_factory=dict)
    outlier_iqr_multiplier: float = Field(1.5, ge=0.5, le=5.0)
    min_comparable_outlets: int = Field(2, ge=2, le=100)
    min_completeness_pct: float = Field(35.0, ge=0.0, le=100.0)
    include_inactive: bool = False
    is_default: bool = False


class BenchmarkProfileOut(BaseModel):
    id: int
    profile_key: str
    name: str
    description: Optional[str] = None
    methodology_version: str
    domain_weights_json: dict[str, Any]
    metric_weights_json: dict[str, Any]
    outlier_iqr_multiplier: float
    min_comparable_outlets: int
    min_completeness_pct: float
    include_inactive: bool
    is_default: bool
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class BenchmarkRunCreate(BaseModel):
    title: Optional[str] = Field(None, max_length=200)
    days: int = Field(30, ge=1, le=366)
    period_start: Optional[date] = None
    period_end: Optional[date] = None
    outlet_ids: Optional[list[int]] = Field(None, max_length=200)
    region: Optional[str] = Field(None, max_length=50)
    profile_id: Optional[int] = None
    include_inactive: Optional[bool] = None


class BenchmarkOutletScoreOut(BaseModel):
    id: int
    run_id: int
    outlet_id: int
    outlet_name: str
    outlet_code: str
    region: str
    rank: Optional[int] = None
    tier: str
    composite_score: Optional[float] = None
    financial_score: Optional[float] = None
    operational_score: Optional[float] = None
    marketing_score: Optional[float] = None
    data_completeness: float
    confidence_level: str
    comparability_group: str
    is_comparable: bool
    exclusion_reason: Optional[str] = None
    metrics_json: dict[str, Any]
    normalized_scores_json: dict[str, Any]
    missing_metrics_json: list[dict[str, Any]]
    outlier_flags_json: dict[str, Any]
    evidence_refs_json: list[dict[str, Any]]

    model_config = {"from_attributes": True}


class BenchmarkFindingOut(BaseModel):
    id: int
    finding_uid: str
    run_id: int
    finding_type: str
    domain: str
    severity: str
    source_outlet_id: Optional[int] = None
    target_outlet_id: Optional[int] = None
    metric_key: Optional[str] = None
    delta_value: Optional[float] = None
    observation_kind: str
    title: str
    explanation: str
    evidence_refs_json: list[dict[str, Any]]
    recommendation_id: Optional[int] = None
    status: str
    created_at: datetime

    model_config = {"from_attributes": True}


class BenchmarkRunSummaryOut(BaseModel):
    id: int
    run_uid: str
    profile_id: Optional[int] = None
    methodology_version: str
    title: str
    period_start: date
    period_end: date
    comparison_days: int
    scope_type: str
    region: Optional[str] = None
    outlet_ids_json: list[int]
    status: str
    outlet_count: int
    ranked_count: int
    excluded_count: int
    data_completeness_avg: Optional[float] = None
    weights_snapshot_json: dict[str, Any]
    summary_json: dict[str, Any]
    limitations_json: list[str]
    orchestration_run_id: Optional[int] = None
    created_by_user_id: Optional[int] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class BenchmarkRunDetailOut(BenchmarkRunSummaryOut):
    scores: list[BenchmarkOutletScoreOut] = Field(default_factory=list)
    findings_count: int = 0
