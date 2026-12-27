"""
Pydantic v2 request schemas for Module 7.6 Agent Performance Evaluation & Governance.
"""
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field


class RunAgentEvaluationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope_type: str = Field("system", pattern="^(system|agent|orchestration_run)$")
    agent_key: Optional[str] = Field(None, max_length=60)
    outlet_id: Optional[int] = Field(None, ge=1)
    window_days: int = Field(30, ge=1, le=365)
    orchestration_run_id: Optional[int] = Field(None, ge=1)
    idempotency_key: Optional[str] = Field(None, min_length=1, max_length=120)


class DirectGovernanceUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_status: str = Field(..., pattern="^(ACTIVE|MONITORED|RESTRICTED|SUSPENDED|RETIRED|active|monitored|restricted|suspended|retired)$")
    reason: str = Field(..., min_length=5, max_length=1000)
    restrictions: Optional[dict[str, Any]] = None


class CreateGovernanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_key: str = Field(..., min_length=2, max_length=60)
    requested_status: str = Field(..., pattern="^(ACTIVE|MONITORED|RESTRICTED|SUSPENDED|RETIRED|active|monitored|restricted|suspended|retired)$")
    outlet_id: Optional[int] = Field(None, ge=1)
    restrictions: dict[str, Any] = Field(default_factory=dict)
    reason: str = Field(..., min_length=5, max_length=1000)
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list, max_length=25)


class GovernanceDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., min_length=5, max_length=1000)
