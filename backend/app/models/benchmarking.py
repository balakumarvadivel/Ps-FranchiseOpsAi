"""
Module 8.1 — Cross-Outlet Intelligence & Benchmarking Models
------------------------------------------------------------
Additive SQLAlchemy 2.0 models (compatible with PostgreSQL 18 and SQLite):
- BenchmarkProfile      : configurable metric weights, outlier & completeness rules
- BenchmarkRun          : persisted snapshot of a cross-outlet benchmark execution
- BenchmarkOutletScore  : per-outlet normalized scores, raw metrics, confidence & provenance
- BenchmarkFinding      : explainable gaps, best-practice transfers, conflicts & data quality notes

Reuses existing Outlet, User, Recommendation, and OrchestrationRun tables without
creating duplicate registries or competing orchestration engines.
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
    UniqueConstraint,
)
from sqlalchemy.sql import func

from app.database import Base


class BenchmarkProfile(Base):
    __tablename__ = "benchmark_profiles"

    id = Column(Integer, primary_key=True)
    profile_key = Column(String(80), unique=True, nullable=False, index=True)
    name = Column(String(160), nullable=False)
    description = Column(Text, nullable=True)
    methodology_version = Column(String(20), nullable=False, default="v1.0")
    domain_weights_json = Column(JSON, nullable=False, default=dict)
    metric_weights_json = Column(JSON, nullable=False, default=dict)
    outlier_iqr_multiplier = Column(Numeric(5, 2), nullable=False, default=1.5)
    min_comparable_outlets = Column(Integer, nullable=False, default=2)
    min_completeness_pct = Column(Numeric(5, 2), nullable=False, default=35.0)
    include_inactive = Column(Boolean, nullable=False, default=False)
    is_default = Column(Boolean, nullable=False, default=False)
    is_active = Column(Boolean, nullable=False, default=True)
    created_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class BenchmarkRun(Base):
    __tablename__ = "benchmark_runs"
    __table_args__ = (
        Index("idx_bm_run_scope_time", "scope_type", "created_at"),
        Index("idx_bm_run_region", "region"),
    )

    id = Column(Integer, primary_key=True)
    run_uid = Column(String(64), unique=True, nullable=False, index=True)
    profile_id = Column(Integer, ForeignKey("benchmark_profiles.id", ondelete="SET NULL"), nullable=True)
    methodology_version = Column(String(20), nullable=False, default="v1.0")
    title = Column(String(200), nullable=False)
    period_start = Column(Date, nullable=False)
    period_end = Column(Date, nullable=False)
    comparison_days = Column(Integer, nullable=False)
    scope_type = Column(String(30), nullable=False, index=True)  # network | region | custom | single_outlet
    region = Column(String(50), nullable=True)
    outlet_ids_json = Column(JSON, nullable=False, default=list)
    status = Column(String(30), nullable=False, default="COMPLETED", index=True)
    outlet_count = Column(Integer, nullable=False, default=0)
    ranked_count = Column(Integer, nullable=False, default=0)
    excluded_count = Column(Integer, nullable=False, default=0)
    data_completeness_avg = Column(Numeric(5, 2), nullable=True)
    weights_snapshot_json = Column(JSON, nullable=False, default=dict)
    summary_json = Column(JSON, nullable=False, default=dict)
    limitations_json = Column(JSON, nullable=False, default=list)
    orchestration_run_id = Column(Integer, ForeignKey("orchestration_runs.id", ondelete="SET NULL"), nullable=True)
    created_by_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class BenchmarkOutletScore(Base):
    __tablename__ = "benchmark_outlet_scores"
    __table_args__ = (
        UniqueConstraint("run_id", "outlet_id", name="uq_bm_score_run_outlet"),
        Index("idx_bm_score_run_rank", "run_id", "rank"),
        Index("idx_bm_score_outlet", "outlet_id"),
    )

    id = Column(Integer, primary_key=True)
    run_id = Column(Integer, ForeignKey("benchmark_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="CASCADE"), nullable=False)
    outlet_name = Column(String(150), nullable=False)
    outlet_code = Column(String(20), nullable=False)
    region = Column(String(50), nullable=False)
    rank = Column(Integer, nullable=True)  # NULL if INSUFFICIENT_DATA / excluded
    tier = Column(String(30), nullable=False)  # LEADER | AVERAGE | LAGGING | INSUFFICIENT_DATA | SINGLE_OUTLET_SCOPE
    composite_score = Column(Numeric(5, 2), nullable=True)
    financial_score = Column(Numeric(5, 2), nullable=True)
    operational_score = Column(Numeric(5, 2), nullable=True)
    marketing_score = Column(Numeric(5, 2), nullable=True)
    data_completeness = Column(Numeric(5, 2), nullable=False, default=0)
    confidence_level = Column(String(20), nullable=False, default="INSUFFICIENT")  # HIGH | MEDIUM | LOW | INSUFFICIENT
    comparability_group = Column(String(80), nullable=False, default="standard")
    is_comparable = Column(Boolean, nullable=False, default=True)
    exclusion_reason = Column(Text, nullable=True)
    metrics_json = Column(JSON, nullable=False, default=dict)
    normalized_scores_json = Column(JSON, nullable=False, default=dict)
    missing_metrics_json = Column(JSON, nullable=False, default=list)
    outlier_flags_json = Column(JSON, nullable=False, default=dict)
    evidence_refs_json = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class BenchmarkFinding(Base):
    __tablename__ = "benchmark_findings"
    __table_args__ = (
        Index("idx_bm_find_run_type", "run_id", "finding_type"),
        Index("idx_bm_find_severity", "severity"),
    )

    id = Column(Integer, primary_key=True)
    finding_uid = Column(String(64), unique=True, nullable=False, index=True)
    run_id = Column(Integer, ForeignKey("benchmark_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    finding_type = Column(String(30), nullable=False, index=True)  # GAP | BEST_PRACTICE | CONFLICT | OUTLIER | DATA_QUALITY
    domain = Column(String(30), nullable=False, index=True)  # financial | operational | marketing | cross_domain
    severity = Column(String(20), nullable=False, default="medium")  # info | low | medium | high
    source_outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True)
    target_outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True)
    metric_key = Column(String(60), nullable=True)
    delta_value = Column(Numeric(14, 4), nullable=True)
    observation_kind = Column(String(20), nullable=False, default="inferred")  # observed | calculated | inferred
    title = Column(String(240), nullable=False)
    explanation = Column(Text, nullable=False)
    evidence_refs_json = Column(JSON, nullable=False, default=list)
    recommendation_id = Column(Integer, ForeignKey("recommendations.id", ondelete="SET NULL"), nullable=True)
    status = Column(String(30), nullable=False, default="OPEN", index=True)  # OPEN | ROUTED_TO_RECOMMENDATION | DISMISSED
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
