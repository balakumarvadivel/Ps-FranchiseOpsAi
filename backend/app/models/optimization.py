"""
Module 8.2 — Predictive Business Optimization Model
---------------------------------------------------
Single minimal additive table (`business_optimization_runs`, 125 -> 126).

Reuses all authoritative existing tables WITHOUT duplication:
- Module 5: sales_forecast_runs, inventory_demand_forecast_runs,
  inventory_risk_assessments, forecast_actual_evaluations,
  forecast_governance_decisions, forecast_drift_events,
  prescriptive_recommendations, scenario_simulations, prescriptive_outcomes
- Module 7: orchestration_runs, agent_evaluation_runs, decision_audit_logs
- Module 8.1: benchmark_runs, benchmark_outlet_scores, benchmark_findings
"""
from sqlalchemy import (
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


class BusinessOptimizationRun(Base):
    __tablename__ = "business_optimization_runs"
    __table_args__ = (
        Index("idx_bopt_run_scope_time", "scope_type", "created_at"),
        Index("idx_bopt_run_region", "region"),
    )

    id = Column(Integer, primary_key=True)
    run_uid = Column(String(64), unique=True, nullable=False, index=True)
    title = Column(String(200), nullable=False)
    scope_type = Column(String(30), nullable=False, index=True)  # network | region | custom | single_outlet
    region = Column(String(50), nullable=True)
    outlet_ids_json = Column(JSON, nullable=False, default=list)
    horizon_days = Column(Integer, nullable=False, default=14)
    lookback_days = Column(Integer, nullable=False, default=30)
    as_of_date = Column(Date, nullable=False)
    methodology_version = Column(String(20), nullable=False, default="v1.0")
    status = Column(String(30), nullable=False, default="COMPLETED", index=True)
    outlet_count = Column(Integer, nullable=False, default=0)
    high_risk_count = Column(Integer, nullable=False, default=0)
    opportunity_count = Column(Integer, nullable=False, default=0)
    data_completeness_avg = Column(Numeric(5, 2), nullable=True)
    summary_json = Column(JSON, nullable=False, default=dict)
    outlet_assessments_json = Column(JSON, nullable=False, default=list)
    opportunities_json = Column(JSON, nullable=False, default=list)
    limitations_json = Column(JSON, nullable=False, default=list)
    benchmark_run_id = Column(Integer, ForeignKey("benchmark_runs.id", ondelete="SET NULL"), nullable=True)
    orchestration_run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="SET NULL"), nullable=True)
    created_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
