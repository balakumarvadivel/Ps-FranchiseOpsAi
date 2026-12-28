"""Pydantic schemas for Module 8.6 Enterprise Optimization Governance & Evaluation."""
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class PolicyUpdateRequest(BaseModel):
    thresholds: dict[str, Any] = Field(default_factory=dict)
    is_active: Optional[bool] = None
    is_blocking: Optional[bool] = None
    change_reason: str = Field(..., min_length=5, max_length=500)


class GovernancePolicyOut(BaseModel):
    id: int
    policy_key: str
    name: str
    category: str
    description: str
    current_version: int
    thresholds_json: dict[str, Any]
    severity: str
    is_active: bool
    is_blocking: bool
    source_reference: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class GovernancePolicyVersionOut(BaseModel):
    id: int
    version_uid: str
    policy_id: int
    version_number: int
    thresholds_json: dict[str, Any]
    change_reason: str
    created_at: datetime

    model_config = {"from_attributes": True}


class GovernanceRunCreate(BaseModel):
    title: Optional[str] = Field(None, max_length=200)
    outlet_ids: Optional[list[int]] = Field(None, max_length=50)
    region: Optional[str] = Field(None, max_length=50)
    idempotency_key: Optional[str] = Field(None, max_length=120)


class GovernanceRunOut(BaseModel):
    id: int
    run_uid: str
    idempotency_key: Optional[str] = None
    title: str
    scope_type: str
    region: Optional[str] = None
    outlet_ids_json: list[int]
    methodology_version: str
    status: str
    policy_results_json: list[dict[str, Any]]
    policy_summary_json: dict[str, Any]
    scorecard_json: dict[str, Any]
    monitoring_json: dict[str, Any]
    limitations_json: list[str]
    created_at: datetime

    model_config = {"from_attributes": True}


class GovernanceIssueActionRequest(BaseModel):
    reason: str = Field(..., min_length=5, max_length=1000)


class GovernanceIssueOut(BaseModel):
    id: int
    issue_uid: str
    governance_run_id: Optional[int] = None
    outlet_id: Optional[int] = None
    category: str
    severity: str
    source_module: str
    source_entity: str
    source_record_id: Optional[int] = None
    title: str
    description: str
    evidence_json: dict[str, Any]
    remediation: str
    status: str
    history_json: list[dict[str, Any]]
    resolved_by_user_id: Optional[int] = None
    resolved_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
