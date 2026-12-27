"""
Pydantic v2 request schemas for Module 7.4 Adaptive Learning & Feedback.
"""
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field


class SubmitFeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_key: str = Field(..., min_length=2, max_length=60)
    outlet_id: Optional[int] = Field(None, ge=1)
    feedback_type: str = Field(..., pattern="^(positive|negative|neutral|correction)$")
    feedback_source: str = Field("human_reviewer", pattern="^(human_reviewer|outlet_operator|system_outcome)$")
    notes: str = Field(..., min_length=5, max_length=2000)
    run_id: Optional[int] = Field(None, ge=1)
    delegation_id: Optional[int] = Field(None, ge=1)
    recommendation_id: Optional[int] = Field(None, ge=1)
    conflict_resolution_id: Optional[int] = Field(None, ge=1)
    correction: dict[str, Any] = Field(default_factory=dict)
    confidence: Optional[float] = Field(None, ge=0, le=100)
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list, max_length=25)
    idempotency_key: Optional[str] = Field(None, min_length=1, max_length=120)


class VerifyFeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: str = Field(..., pattern="^(VERIFIED|REJECTED)$")
    reason: Optional[str] = Field(None, max_length=1000)


class RecordOutcomeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_key: str = Field(..., min_length=2, max_length=60)
    outlet_id: Optional[int] = Field(None, ge=1)
    expected_summary: str = Field(..., min_length=3, max_length=2000)
    expected_metric_value: Optional[float] = None
    observed_summary: Optional[str] = Field(None, max_length=2000)
    observed_metric_value: Optional[float] = None
    outcome_alignment: str = Field("pending", pattern="^(accurate|partially_accurate|inaccurate|pending)$")
    run_id: Optional[int] = Field(None, ge=1)
    delegation_id: Optional[int] = Field(None, ge=1)
    recommendation_id: Optional[int] = Field(None, ge=1)
    linked_outcome_table: Optional[str] = Field(None, max_length=60)
    linked_outcome_id: Optional[int] = Field(None, ge=1)
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list, max_length=25)
    idempotency_key: Optional[str] = Field(None, min_length=1, max_length=120)


class VerifyOutcomeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verification_status: str = Field(..., pattern="^(VERIFIED|INSUFFICIENT_DATA|REJECTED)$")
    observed_summary: Optional[str] = Field(None, max_length=2000)
    observed_metric_value: Optional[float] = None
    outcome_alignment: Optional[str] = Field(None, pattern="^(accurate|partially_accurate|inaccurate|pending)$")
    reason: Optional[str] = Field(None, max_length=1000)


class RunEvaluationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_key: str = Field(..., min_length=2, max_length=60)
    outlet_id: Optional[int] = Field(None, ge=1)
    window_days: int = Field(30, ge=1, le=365)


class ProposeProfileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_key: str = Field(..., min_length=2, max_length=60)
    outlet_id: Optional[int] = Field(None, ge=1)
    evaluation_uid: str = Field(..., min_length=1, max_length=64)
    parameters: dict[str, Any] = Field(...)
    rationale: str = Field(..., min_length=5, max_length=2000)


class ProfileDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., min_length=5, max_length=1000)
