"""
Pydantic v2 request/response schemas for Module 7.1 Orchestration API.
Strict `extra="forbid"` on inbound payloads prevents silent field injection.
"""
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field


class TaskDependencyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_key: str = Field(..., min_length=1, max_length=80)
    type: str = Field("required", pattern="^(required|sequential|optional)$")


class OrchestrationTaskSpecInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_key: str = Field(..., min_length=1, max_length=80)
    title: Optional[str] = Field(None, max_length=200)
    task_type: str = Field("outlet_analysis", min_length=2, max_length=60)
    agent_key: Optional[str] = Field(None, max_length=60)
    outlet_id: Optional[int] = Field(None, ge=1)
    priority: int = Field(50, ge=1, le=100)
    required_capabilities: list[str] = Field(default_factory=list, max_length=10)
    depends_on: list[TaskDependencyInput] = Field(default_factory=list, max_length=12)
    inputs: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: Optional[int] = Field(None, ge=1, le=120)
    max_retries: Optional[int] = Field(None, ge=0, le=3)


class CreateOrchestrationRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(..., min_length=3, max_length=200)
    objective: str = Field(..., min_length=5, max_length=4000)
    outlet_id: Optional[int] = Field(None, ge=1)
    trigger_type: str = Field("manual", pattern="^(manual|scheduled|event|api)$")
    priority: str = Field("medium", pattern="^(critical|high|medium|low)$")
    idempotency_key: Optional[str] = Field(None, min_length=1, max_length=120)
    max_concurrency: int = Field(3, ge=1, le=5)
    max_retries: int = Field(2, ge=0, le=3)
    default_timeout_seconds: int = Field(30, ge=1, le=120)
    tasks: Optional[list[OrchestrationTaskSpecInput]] = Field(None, max_length=12)
    execute_immediately: bool = False


class CancelOrchestrationRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Optional[str] = Field(None, max_length=500)


class ResolveConflictRequest(BaseModel):
    """NOTE: Reviewer identity is ALWAYS derived from JWT — never accepted here."""
    model_config = ConfigDict(extra="forbid")

    decision_type: str = Field(
        ...,
        pattern="^(ACCEPT_AGENT_RESULT|REJECT_AGENT_RESULT|SELECT_PREFERRED_RESULT|REQUEST_REANALYSIS|MARK_UNRESOLVED)$",
    )
    selected_result_uid: Optional[str] = Field(None, min_length=1, max_length=64)
    reason: str = Field(..., min_length=5, max_length=2000)
    supporting_evidence: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    idempotency_key: Optional[str] = Field(None, min_length=1, max_length=120)


class RequestReanalysisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., min_length=5, max_length=2000)
    reconsideration_notes: Optional[str] = Field(None, max_length=2000)
    evidence_focus: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    execute_immediately: bool = False
    idempotency_key: Optional[str] = Field(None, min_length=1, max_length=120)


class CreateActionProposalRequest(BaseModel):
    """NOTE: risk_class, approval_required, creator, and cost are ALWAYS server-assigned."""
    model_config = ConfigDict(extra="forbid")

    source_result_uid: str = Field(..., min_length=1, max_length=64)
    action_type: str = Field(..., min_length=2, max_length=60)
    payload: dict[str, Any] = Field(...)
    business_justification: str = Field(..., min_length=10, max_length=2000)
    evidence_refs: list[dict[str, Any]] = Field(..., min_length=1, max_length=25)
    title: Optional[str] = Field(None, min_length=3, max_length=200)
    conflict_uid: Optional[str] = Field(None, min_length=1, max_length=64)
    resolution_uid: Optional[str] = Field(None, min_length=1, max_length=64)
    idempotency_key: Optional[str] = Field(None, min_length=1, max_length=120)
