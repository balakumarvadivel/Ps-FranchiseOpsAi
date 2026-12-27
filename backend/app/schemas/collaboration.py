"""
Pydantic v2 request schemas for Module 7.3 Agent Collaboration & Delegation.
Strict `extra="forbid"` blocks spoofed or unexpected fields.
"""
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field


class CreateDelegationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requesting_agent_key: str = Field(..., min_length=2, max_length=60)
    target_agent_key: str = Field(..., min_length=2, max_length=60)
    purpose: str = Field(..., min_length=5, max_length=1000)
    requested_capability: str = Field(..., min_length=2, max_length=80)
    parent_task_id: Optional[int] = Field(None, ge=1)
    parent_delegation_uid: Optional[str] = Field(None, min_length=1, max_length=64)
    outlet_id: Optional[int] = Field(None, ge=1)
    priority: int = Field(50, ge=1, le=100)
    timeout_seconds: Optional[int] = Field(None, ge=1, le=120)
    max_retries: Optional[int] = Field(None, ge=0, le=2)
    shared_context_facts: dict[str, Any] = Field(default_factory=dict)
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list, max_length=25)
    recommendation_refs: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    inputs: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: Optional[str] = Field(None, min_length=1, max_length=120)


class AcceptDelegationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    execute_now: bool = True


class RejectDelegationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., min_length=3, max_length=1000)


class PostCollaborationMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sender_agent_key: str = Field(..., min_length=2, max_length=60)
    receiver_agent_key: str = Field(..., min_length=2, max_length=60)
    message_type: str = Field(..., min_length=3, max_length=40)
    payload: dict[str, Any] = Field(default_factory=dict)
    idempotency_key: Optional[str] = Field(None, min_length=1, max_length=120)


class SubmitCollaborativeFindingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    originating_agent_key: str = Field(..., min_length=2, max_length=60)
    finding_type: str = Field("fact", pattern="^(fact|prediction|recommendation|observation)$")
    signal_direction: str = Field("neutral", min_length=2, max_length=40)
    severity: str = Field("info", pattern="^(critical|high|medium|low|info)$")
    summary: str = Field(..., min_length=3, max_length=2000)
    evidence_refs: list[dict[str, Any]] = Field(default_factory=list, max_length=25)
    confidence: Optional[float] = Field(None, ge=0, le=100)
    structured_data: dict[str, Any] = Field(default_factory=dict)
