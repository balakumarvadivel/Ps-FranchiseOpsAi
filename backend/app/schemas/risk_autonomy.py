"""
Pydantic v2 request schemas for Module 7.5 Risk-Aware Autonomous Execution.
"""
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field


class AssessRiskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_type: str = Field(..., min_length=2, max_length=60)
    payload: dict[str, Any] = Field(default_factory=dict)
    outlet_id: Optional[int] = Field(None, ge=1)
    agent_key: Optional[str] = Field(None, max_length=60)
    evidence_confidence: Optional[float] = Field(None, ge=0, le=100)
    evidence_freshness_hours: Optional[float] = Field(None, ge=0)
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list, max_length=25)
    has_conflict: bool = False


class ExecutionDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action_type: str = Field(..., min_length=2, max_length=60)
    title: str = Field("Risk-Gated Action", min_length=3, max_length=255)
    payload: dict[str, Any] = Field(default_factory=dict)
    outlet_id: Optional[int] = Field(None, ge=1)
    agent_key: Optional[str] = Field(None, max_length=60)
    evidence_confidence: Optional[float] = Field(None, ge=0, le=100)
    evidence_freshness_hours: Optional[float] = Field(None, ge=0)
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list, max_length=25)
    has_conflict: bool = False
    idempotency_key: Optional[str] = Field(None, min_length=1, max_length=120)


class UpsertPolicyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_key: str = Field(..., min_length=3, max_length=80)
    name: str = Field(..., min_length=3, max_length=160)
    action_type: str = Field(..., min_length=2, max_length=60)
    risk_category: str = Field("LOW", pattern="^(LOW|MEDIUM|HIGH|CRITICAL|low|medium|high|critical)$")
    autonomy_level: str = Field("approval_required", pattern="^(advisory_only|approval_required|restricted_low_risk_auto)$")
    requires_approval: bool = True
    is_enabled: bool = True
    outlet_id: Optional[int] = Field(None, ge=1)
    description: Optional[str] = Field(None, max_length=1000)
    conditions: dict[str, Any] = Field(default_factory=dict)
    limits: dict[str, Any] = Field(default_factory=dict)
    expires_at: Optional[datetime] = None
    change_reason: str = Field("Policy updated", min_length=5, max_length=1000)


class TogglePolicyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_enabled: bool
    reason: str = Field(..., min_length=5, max_length=1000)


class ControlSwitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    active: bool = True
    reason: str = Field(..., min_length=5, max_length=1000)
