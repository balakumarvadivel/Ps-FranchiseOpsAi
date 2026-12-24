from datetime import datetime
from decimal import Decimal
from typing import Any, Optional
from pydantic import BaseModel, ConfigDict


class RecommendationSourceOut(BaseModel):
    id: int
    agent_key: str
    execution_id: Optional[int] = None
    message_id: Optional[int] = None
    evidence_json: Optional[dict[str, Any]] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class RecommendationOut(BaseModel):
    id: int
    outlet_id: Optional[int] = None
    title: str
    description: Optional[str] = None
    priority: str
    category: Optional[str] = None
    status: str
    source_agent: Optional[str] = None
    source_execution_id: Optional[int] = None
    correlation_id: Optional[str] = None
    analysis_method: Optional[str] = None
    severity: Optional[str] = None
    confidence: Optional[Decimal] = None
    expected_impact: Optional[str] = None
    estimated_cost: Optional[Decimal] = None
    risk_class: str = "approval_required"
    recommended_action_type: Optional[str] = None
    evidence_json: Optional[dict[str, Any]] = None
    review_at: Optional[datetime] = None
    expires_at: Optional[datetime] = None
    superseded_by_id: Optional[int] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class RecommendationDetailOut(RecommendationOut):
    sources: list[RecommendationSourceOut] = []
    audit_history: list[dict[str, Any]] = []


class RecommendationStatusUpdate(BaseModel):
    status: str  # open | proposed | accepted | in_progress | resolved | dismissed | expired | superseded
    reason: Optional[str] = None
