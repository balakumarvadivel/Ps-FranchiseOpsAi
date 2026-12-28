"""
Module 8.4 — Revenue & Profitability Optimization Models
--------------------------------------------------------
Minimal additive SQLAlchemy 2.0 models (3 tables: 130 -> 133):
- RevenueAnalysisRun          (`revenue_analysis_runs`)
- RevenueOpportunity          (`revenue_opportunities`)
- RevenueScenarioEvaluation   (`revenue_scenario_evaluations`)

Reuses existing sales, products, inventory, payroll, marketing_campaigns,
benchmark_runs (M8.1), business_optimization_runs (M8.2),
strategic_planning_runs (M8.3), and scenario_simulations (M5).
"""
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
)
from sqlalchemy.sql import func

from app.database import Base


class RevenueAnalysisRun(Base):
    __tablename__ = "revenue_analysis_runs"
    __table_args__ = (
        Index("idx_rev_run_scope_time", "scope_type", "created_at"),
        Index("idx_rev_run_region", "region"),
    )

    id = Column(Integer, primary_key=True)
    run_uid = Column(String(64), unique=True, nullable=False, index=True)
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)
    title = Column(String(200), nullable=False)
    scope_type = Column(String(30), nullable=False, index=True)  # network | region | custom | single_outlet
    region = Column(String(50), nullable=True)
    outlet_ids_json = Column(JSON, nullable=False, default=list)
    period_start = Column(Date, nullable=False)
    period_end = Column(Date, nullable=False)
    comparison_days = Column(Integer, nullable=False)
    methodology_version = Column(String(20), nullable=False, default="v1.0")
    status = Column(String(30), nullable=False, default="COMPLETED", index=True)
    data_availability_json = Column(JSON, nullable=False, default=dict)
    summary_json = Column(JSON, nullable=False, default=dict)
    outlet_metrics_json = Column(JSON, nullable=False, default=list)
    product_mix_json = Column(JSON, nullable=False, default=list)
    trends_json = Column(JSON, nullable=False, default=dict)
    profitability_json = Column(JSON, nullable=False, default=dict)
    limitations_json = Column(JSON, nullable=False, default=list)
    benchmark_run_id = Column(Integer, ForeignKey("benchmark_runs.id", ondelete="SET NULL"), nullable=True)
    optimization_run_id = Column(Integer, ForeignKey("business_optimization_runs.id", ondelete="SET NULL"), nullable=True)
    strategic_planning_run_id = Column(Integer, ForeignKey("strategic_planning_runs.id", ondelete="SET NULL"), nullable=True)
    created_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class RevenueOpportunity(Base):
    __tablename__ = "revenue_opportunities"

    id = Column(Integer, primary_key=True)
    opportunity_uid = Column(String(64), unique=True, nullable=False, index=True)
    dedup_key = Column(String(160), unique=True, nullable=True)
    analysis_run_id = Column(Integer, ForeignKey("revenue_analysis_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="SET NULL"), nullable=True, index=True)
    category = Column(String(40), nullable=False, index=True)
    # revenue_recovery | product_mix | inventory_availability | declining_product |
    # underperforming_outlet | concentration_risk | workforce_alignment | promotion_review | pricing_review
    priority = Column(String(20), nullable=False, default="medium")
    priority_score = Column(Numeric(6, 2), nullable=False, default=50.0)
    title = Column(String(240), nullable=False)
    evidence_json = Column(JSON, nullable=False, default=dict)
    supporting_metrics_json = Column(JSON, nullable=False, default=dict)
    expected_impact_json = Column(JSON, nullable=False, default=dict)
    assumptions_json = Column(JSON, nullable=False, default=list)
    uncertainty_note = Column(Text, nullable=False)
    confidence_level = Column(String(20), nullable=False, default="LOW")
    resource_requirements_json = Column(JSON, nullable=False, default=dict)
    execution_complexity = Column(String(20), nullable=False, default="MEDIUM")
    risk_level = Column(String(20), nullable=False, default="MEDIUM")
    horizon_days = Column(Integer, nullable=False, default=30)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    approval_required = Column(Boolean, nullable=False, default=True)
    status = Column(String(30), nullable=False, default="OPEN", index=True)
    # OPEN | ROUTED_TO_STRATEGY | DISMISSED | EXPIRED
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class RevenueScenarioEvaluation(Base):
    __tablename__ = "revenue_scenario_evaluations"

    id = Column(Integer, primary_key=True)
    scenario_uid = Column(String(64), unique=True, nullable=False, index=True)
    idempotency_key = Column(String(120), unique=True, nullable=True, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    scenario_type = Column(String(40), nullable=False, index=True)
    # price_change | volume_change | product_mix | promo_budget | inventory_availability |
    # workforce_alignment | recovery_target
    scenario_name = Column(String(120), nullable=False)
    scenario_version = Column(String(20), nullable=False, default="v1.0")
    baseline_metrics_json = Column(JSON, nullable=False, default=dict)
    assumptions_json = Column(JSON, nullable=False, default=dict)
    simulated_metrics_json = Column(JSON, nullable=False, default=dict)
    sensitivity_json = Column(JSON, nullable=False, default=list)
    margin_basis = Column(String(40), nullable=False, default="unavailable")
    # catalog_cost_basis | unavailable
    uncertainty_note = Column(Text, nullable=False)
    is_simulation_only = Column(Boolean, nullable=False, default=True)
    linked_scenario_simulation_id = Column(Integer, ForeignKey("scenario_simulations.id", ondelete="SET NULL"), nullable=True)
    created_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
