"""
Module 5, Phase 5.1 — Predictive Data Foundation Models
--------------------------------------------------------
Additive SQLAlchemy 2.0 models (compatible with PostgreSQL 18 and SQLite):
- PredictiveFeatureDefinition   (global catalog of available & unavailable features)
- PredictiveDataset             (outlet/product dataset metadata container)
- PredictiveDatasetVersion      (immutable reproducible feature matrix & split metadata)
- PredictiveDataQualityReport   (structured validation checks & issues)
- PredictiveModelEvaluation     (honest metrics computed from real actual vs predicted)
"""
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.sql import func

from app.database import Base


class PredictiveFeatureDefinition(Base):
    __tablename__ = "predictive_feature_definitions"

    id = Column(Integer, primary_key=True)
    feature_key = Column(String(80), unique=True, nullable=False)
    name = Column(String(160), nullable=False)
    feature_group = Column(String(40), nullable=False, index=True)
    source_tables_json = Column(JSON, nullable=False, default=list)
    aggregation_level = Column(String(30), nullable=False, default="daily")
    value_type = Column(String(30), nullable=False, default="numeric")
    availability_status = Column(String(20), nullable=False, default="available", index=True)
    # available | partial | unavailable
    is_leakage_safe = Column(Boolean, nullable=False, default=True)
    requires_future_source = Column(Text, nullable=True)
    formula_summary = Column(Text, nullable=False)
    description = Column(Text, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class PredictiveDataset(Base):
    __tablename__ = "predictive_datasets"

    id = Column(Integer, primary_key=True)
    dataset_key = Column(String(120), unique=True, nullable=False)
    name = Column(String(160), nullable=False)
    description = Column(Text, nullable=True)
    scope_type = Column(String(30), nullable=False, default="outlet", index=True)
    # outlet | product | outlet_product | network
    granularity = Column(String(20), nullable=False, default="daily")
    # daily | weekly
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="SET NULL"), nullable=True, index=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class PredictiveDatasetVersion(Base):
    __tablename__ = "predictive_dataset_versions"
    __table_args__ = (
        UniqueConstraint("dataset_id", "version_number", name="uq_pred_ds_ver"),
    )

    id = Column(Integer, primary_key=True)
    version_uid = Column(String(64), unique=True, nullable=False)
    dataset_id = Column(Integer, ForeignKey("predictive_datasets.id", ondelete="CASCADE"), nullable=False, index=True)
    version_number = Column(Integer, nullable=False)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    granularity = Column(String(20), nullable=False, default="daily")
    date_start = Column(Date, nullable=False)
    date_end = Column(Date, nullable=False)
    feature_keys_json = Column(JSON, nullable=False, default=list)
    row_count = Column(Integer, nullable=False, default=0)
    source_row_count = Column(Integer, nullable=False, default=0)
    duplicate_rows_detected = Column(Integer, nullable=False, default=0)
    missing_date_count = Column(Integer, nullable=False, default=0)
    coverage_ratio = Column(Numeric(6, 4), nullable=False, default=0)
    content_hash = Column(String(64), nullable=False, index=True)
    split_policy_json = Column(JSON, nullable=False, default=dict)
    train_count = Column(Integer, nullable=False, default=0)
    validation_count = Column(Integer, nullable=False, default=0)
    test_count = Column(Integer, nullable=False, default=0)
    train_range_json = Column(JSON, nullable=True)
    validation_range_json = Column(JSON, nullable=True)
    test_range_json = Column(JSON, nullable=True)
    rows_json = Column(JSON, nullable=False, default=list)
    status = Column(String(30), nullable=False, default="ready")
    # ready | quality_warning | insufficient_data
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class PredictiveDataQualityReport(Base):
    __tablename__ = "predictive_data_quality_reports"

    id = Column(Integer, primary_key=True)
    report_uid = Column(String(64), unique=True, nullable=False)
    dataset_version_id = Column(
        Integer, ForeignKey("predictive_dataset_versions.id", ondelete="CASCADE"), nullable=True, index=True,
    )
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    granularity = Column(String(20), nullable=False, default="daily")
    date_start = Column(Date, nullable=False)
    date_end = Column(Date, nullable=False)
    overall_status = Column(String(20), nullable=False, default="pass", index=True)
    # pass | warning | fail
    quality_score = Column(Numeric(5, 2), nullable=False, default=100)
    total_records_checked = Column(Integer, nullable=False, default=0)
    checks_json = Column(JSON, nullable=False, default=list)
    issues_json = Column(JSON, nullable=False, default=list)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class PredictiveModelEvaluation(Base):
    __tablename__ = "predictive_model_evaluations"

    id = Column(Integer, primary_key=True)
    evaluation_uid = Column(String(64), unique=True, nullable=False)
    dataset_version_id = Column(
        Integer, ForeignKey("predictive_dataset_versions.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    model_identifier = Column(String(80), nullable=False, index=True)
    model_version = Column(String(40), nullable=False, default="v1")
    training_period_json = Column(JSON, nullable=False, default=dict)
    evaluation_period_json = Column(JSON, nullable=False, default=dict)
    sample_count = Column(Integer, nullable=False)
    mae = Column(Numeric(16, 4), nullable=False)
    rmse = Column(Numeric(16, 4), nullable=False)
    mape_pct = Column(Numeric(12, 4), nullable=True)  # NULL when all actuals are 0
    mape_zero_actuals_skipped = Column(Integer, nullable=False, default=0)
    smape_pct = Column(Numeric(12, 4), nullable=True)  # NULL when all (|y|+|yhat|) are 0
    smape_zero_pairs_skipped = Column(Integer, nullable=False, default=0)
    forecast_bias = Column(Numeric(16, 4), nullable=False)
    notes = Column(Text, nullable=True)
    evaluated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    evaluated_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class SalesForecastRun(Base):
    __tablename__ = "sales_forecast_runs"

    id = Column(Integer, primary_key=True)
    forecast_uid = Column(String(64), unique=True, nullable=False)
    idempotency_key = Column(String(160), unique=True, nullable=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    dataset_version_id = Column(
        Integer, ForeignKey("predictive_dataset_versions.id", ondelete="SET NULL"), nullable=True, index=True,
    )
    frequency = Column(String(20), nullable=False, default="daily", index=True)
    horizon = Column(Integer, nullable=False)
    status = Column(String(30), nullable=False, default="completed", index=True)
    # completed | baseline_fallback | insufficient_data | failed
    status_reason = Column(Text, nullable=True)
    selected_model = Column(String(80), nullable=True)
    selected_model_version = Column(String(40), nullable=True)
    selection_method = Column(String(50), nullable=False, default="expanding_window_backtest")
    is_baseline_fallback = Column(Boolean, nullable=False, default=False)
    training_start = Column(Date, nullable=True)
    training_end = Column(Date, nullable=True)
    training_periods = Column(Integer, nullable=False, default=0)
    observed_active_periods = Column(Integer, nullable=False, default=0)
    zero_sales_periods = Column(Integer, nullable=False, default=0)
    invalid_rows_excluded = Column(Integer, nullable=False, default=0)
    duplicate_rows_excluded = Column(Integer, nullable=False, default=0)
    monetary_definition = Column(String(80), nullable=False, default="net_sales_total_amount_utc")
    interval_coverage_pct = Column(Numeric(5, 2), nullable=True)
    interval_method = Column(String(80), nullable=True)
    interval_assumptions = Column(Text, nullable=True)
    clipping_applied = Column(Boolean, nullable=False, default=False)
    mae = Column(Numeric(16, 4), nullable=True)
    rmse = Column(Numeric(16, 4), nullable=True)
    mape_pct = Column(Numeric(12, 4), nullable=True)
    smape_pct = Column(Numeric(12, 4), nullable=True)
    forecast_bias = Column(Numeric(16, 4), nullable=True)
    historical_tail_json = Column(JSON, nullable=False, default=list)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class SalesForecastPoint(Base):
    __tablename__ = "sales_forecast_points"
    __table_args__ = (
        UniqueConstraint("forecast_run_id", "step_index", name="uq_sf_point_step"),
    )

    id = Column(Integer, primary_key=True)
    forecast_run_id = Column(
        Integer, ForeignKey("sales_forecast_runs.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    step_index = Column(Integer, nullable=False)
    target_period_date = Column(Date, nullable=False, index=True)
    predicted_sales = Column(Numeric(16, 4), nullable=False)
    raw_predicted_sales = Column(Numeric(16, 4), nullable=False)
    was_clipped = Column(Boolean, nullable=False, default=False)
    lower_bound = Column(Numeric(16, 4), nullable=True)
    upper_bound = Column(Numeric(16, 4), nullable=True)
    interval_coverage_pct = Column(Numeric(5, 2), nullable=True)


class SalesForecastModelResult(Base):
    __tablename__ = "sales_forecast_model_results"

    id = Column(Integer, primary_key=True)
    forecast_run_id = Column(
        Integer, ForeignKey("sales_forecast_runs.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    model_name = Column(String(80), nullable=False, index=True)
    model_version = Column(String(40), nullable=False, default="v1.0")
    model_family = Column(String(30), nullable=False, default="baseline")
    status = Column(String(40), nullable=False, default="evaluated")
    skip_reason = Column(Text, nullable=True)
    is_selected = Column(Boolean, nullable=False, default=False)
    is_baseline = Column(Boolean, nullable=False, default=False)
    params_json = Column(JSON, nullable=False, default=dict)
    backtest_folds = Column(Integer, nullable=False, default=0)
    backtest_samples = Column(Integer, nullable=False, default=0)
    training_window_json = Column(JSON, nullable=True)
    validation_window_json = Column(JSON, nullable=True)
    mae = Column(Numeric(16, 4), nullable=True)
    rmse = Column(Numeric(16, 4), nullable=True)
    mape_pct = Column(Numeric(12, 4), nullable=True)
    mape_zero_actuals_skipped = Column(Integer, nullable=False, default=0)
    smape_pct = Column(Numeric(12, 4), nullable=True)
    smape_zero_pairs_skipped = Column(Integer, nullable=False, default=0)
    forecast_bias = Column(Numeric(16, 4), nullable=True)
    evaluated_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class InventoryDemandForecastRun(Base):
    __tablename__ = "inventory_demand_forecast_runs"

    id = Column(Integer, primary_key=True)
    demand_uid = Column(String(64), unique=True, nullable=False)
    idempotency_key = Column(String(160), unique=True, nullable=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    frequency = Column(String(20), nullable=False, default="daily")
    horizon = Column(Integer, nullable=False)
    status = Column(String(30), nullable=False, default="completed", index=True)
    # completed | baseline_fallback | insufficient_data | failed
    status_reason = Column(Text, nullable=True)
    selected_model = Column(String(80), nullable=True)
    selected_model_version = Column(String(40), nullable=True)
    selection_method = Column(String(50), nullable=False, default="expanding_window_backtest")
    is_baseline_fallback = Column(Boolean, nullable=False, default=False)
    is_intermittent = Column(Boolean, nullable=False, default=False)
    zero_demand_ratio = Column(Numeric(6, 4), nullable=False, default=0)
    possible_censored_demand = Column(Boolean, nullable=False, default=True)
    censored_demand_note = Column(Text, nullable=True)
    training_start = Column(Date, nullable=True)
    training_end = Column(Date, nullable=True)
    training_periods = Column(Integer, nullable=False, default=0)
    observed_active_periods = Column(Integer, nullable=False, default=0)
    zero_demand_periods = Column(Integer, nullable=False, default=0)
    missing_calendar_periods = Column(Integer, nullable=False, default=0)
    invalid_rows_excluded = Column(Integer, nullable=False, default=0)
    duplicate_rows_excluded = Column(Integer, nullable=False, default=0)
    total_forecast_demand = Column(Numeric(16, 4), nullable=True)
    mae = Column(Numeric(16, 4), nullable=True)
    rmse = Column(Numeric(16, 4), nullable=True)
    mape_pct = Column(Numeric(12, 4), nullable=True)
    smape_pct = Column(Numeric(12, 4), nullable=True)
    forecast_bias = Column(Numeric(16, 4), nullable=True)
    model_comparison_json = Column(JSON, nullable=False, default=list)
    historical_tail_json = Column(JSON, nullable=False, default=list)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class InventoryDemandForecastPoint(Base):
    __tablename__ = "inventory_demand_forecast_points"
    __table_args__ = (
        UniqueConstraint("demand_run_id", "step_index", name="uq_idf_point_step"),
    )

    id = Column(Integer, primary_key=True)
    demand_run_id = Column(
        Integer, ForeignKey("inventory_demand_forecast_runs.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    step_index = Column(Integer, nullable=False)
    target_period_date = Column(Date, nullable=False, index=True)
    predicted_demand = Column(Numeric(16, 4), nullable=False)
    raw_predicted_demand = Column(Numeric(16, 4), nullable=False)
    was_clipped = Column(Boolean, nullable=False, default=False)


class InventoryRiskAssessment(Base):
    __tablename__ = "inventory_risk_assessments"

    id = Column(Integer, primary_key=True)
    assessment_uid = Column(String(64), unique=True, nullable=False)
    demand_run_id = Column(
        Integer, ForeignKey("inventory_demand_forecast_runs.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="CASCADE"), nullable=False, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="CASCADE"), nullable=False, index=True)
    current_stock = Column(Integer, nullable=False)
    reorder_level = Column(Integer, nullable=False, default=0)
    forecast_horizon_demand = Column(Numeric(16, 4), nullable=True)
    avg_daily_demand = Column(Numeric(16, 4), nullable=True)
    estimated_days_of_cover = Column(Numeric(12, 2), nullable=True)
    expected_depletion_date = Column(Date, nullable=True)
    stockout_risk_category = Column(String(20), nullable=False, default="unknown", index=True)
    # critical | high | medium | low | unknown
    suggested_replenishment_qty = Column(Integer, nullable=True)
    replenishment_basis = Column(Text, nullable=False)
    lead_time_days_used = Column(Integer, nullable=True)   # NULL until real supplier lead-time data exists
    safety_stock_used = Column(Integer, nullable=True)
    is_advisory_only = Column(Boolean, nullable=False, default=True)
    assumptions_json = Column(JSON, nullable=False, default=dict)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class ForecastActualEvaluation(Base):
    __tablename__ = "forecast_actual_evaluations"
    __table_args__ = (
        UniqueConstraint("forecast_type", "forecast_run_id", name="uq_fae_type_run"),
    )

    id = Column(Integer, primary_key=True)
    evaluation_uid = Column(String(64), unique=True, nullable=False)
    forecast_type = Column(String(30), nullable=False, index=True)  # sales | inventory_demand
    forecast_run_id = Column(Integer, nullable=False)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="SET NULL"), nullable=True, index=True)
    frequency = Column(String(20), nullable=False, default="daily")
    model_name = Column(String(80), nullable=True, index=True)
    model_version = Column(String(40), nullable=True)
    evaluation_state = Column(String(30), nullable=False, default="pending_actuals", index=True)
    # pending_actuals | partially_evaluated | evaluated | insufficient_data | evaluation_error
    total_forecast_points = Column(Integer, nullable=False, default=0)
    evaluated_points_count = Column(Integer, nullable=False, default=0)
    pending_points_count = Column(Integer, nullable=False, default=0)
    missing_actual_points_count = Column(Integer, nullable=False, default=0)
    possible_censored_demand = Column(Boolean, nullable=False, default=False)
    mae = Column(Numeric(16, 4), nullable=True)
    rmse = Column(Numeric(16, 4), nullable=True)
    wape_pct = Column(Numeric(12, 4), nullable=True)
    wape_unavailable_reason = Column(Text, nullable=True)
    accuracy_pct = Column(Numeric(12, 4), nullable=True)
    mape_pct = Column(Numeric(12, 4), nullable=True)
    mape_zero_actuals_skipped = Column(Integer, nullable=False, default=0)
    smape_pct = Column(Numeric(12, 4), nullable=True)
    smape_zero_pairs_skipped = Column(Integer, nullable=False, default=0)
    forecast_bias = Column(Numeric(16, 4), nullable=True)
    evaluation_window_start = Column(Date, nullable=True)
    evaluation_window_end = Column(Date, nullable=True)
    points_detail_json = Column(JSON, nullable=False, default=list)
    evaluated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    evaluated_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class ForecastGovernanceDecision(Base):
    __tablename__ = "forecast_governance_decisions"

    id = Column(Integer, primary_key=True)
    decision_uid = Column(String(64), unique=True, nullable=False)
    forecast_type = Column(String(30), nullable=False, index=True)
    model_name = Column(String(80), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    status_before = Column(String(30), nullable=True)
    status_after = Column(String(30), nullable=False, index=True)
    # insufficient_evidence | healthy | under_review | degraded | unavailable
    evaluated_observations = Column(Integer, nullable=False, default=0)
    evaluation_runs_count = Column(Integer, nullable=False, default=0)
    mae = Column(Numeric(16, 4), nullable=True)
    rmse = Column(Numeric(16, 4), nullable=True)
    wape_pct = Column(Numeric(12, 4), nullable=True)
    forecast_bias = Column(Numeric(16, 4), nullable=True)
    baseline_wape_pct = Column(Numeric(12, 4), nullable=True)
    thresholds_json = Column(JSON, nullable=False, default=dict)
    evaluation_window_json = Column(JSON, nullable=False, default=dict)
    reason = Column(Text, nullable=False)
    is_advisory_only = Column(Boolean, nullable=False, default=True)
    decided_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    decided_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class ForecastDriftEvent(Base):
    __tablename__ = "forecast_drift_events"

    id = Column(Integer, primary_key=True)
    drift_uid = Column(String(64), unique=True, nullable=False)
    dedup_key = Column(String(200), unique=True, nullable=False)
    forecast_type = Column(String(30), nullable=False, index=True)
    model_name = Column(String(80), nullable=False, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    drift_type = Column(String(40), nullable=False)
    # error_increase | persistent_overforecast | persistent_underforecast | baseline_degradation
    severity = Column(String(20), nullable=False, default="medium")
    status = Column(String(20), nullable=False, default="active", index=True)
    # active | recovered
    detection_method = Column(String(40), nullable=False, default="operational_threshold")
    recent_window_json = Column(JSON, nullable=False, default=dict)
    reference_window_json = Column(JSON, nullable=False, default=dict)
    recent_wape_pct = Column(Numeric(12, 4), nullable=True)
    reference_wape_pct = Column(Numeric(12, 4), nullable=True)
    recent_bias = Column(Numeric(16, 4), nullable=True)
    recent_samples = Column(Integer, nullable=False, default=0)
    reference_samples = Column(Integer, nullable=False, default=0)
    explanation = Column(Text, nullable=False)
    detected_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    recovered_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class PrescriptiveRecommendation(Base):
    __tablename__ = "prescriptive_recommendations"

    id = Column(Integer, primary_key=True)
    recommendation_uid = Column(String(64), unique=True, nullable=False)
    dedup_key = Column(String(220), unique=True, nullable=False)
    category = Column(String(40), nullable=False, index=True)  # sales | inventory | operational
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="SET NULL"), nullable=True, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False)
    recommended_action = Column(Text, nullable=False)
    status = Column(String(30), nullable=False, default="generated", index=True)
    # generated | pending_review | accepted | rejected | in_progress | completed | expired
    priority = Column(String(20), nullable=False, default="medium", index=True)
    # critical | high | medium | low | informational
    priority_score = Column(Numeric(5, 2), nullable=False, default=0)
    priority_explanation = Column(Text, nullable=False)
    confidence_level = Column(String(20), nullable=False, default="low")
    governance_status = Column(String(30), nullable=False, default="insufficient_evidence")
    drift_detected = Column(Boolean, nullable=False, default=False)
    expected_impact_json = Column(JSON, nullable=True)
    impact_basis = Column(Text, nullable=True)
    evidence_json = Column(JSON, nullable=False, default=dict)
    assumptions_json = Column(JSON, nullable=False, default=list)
    uncertainty_note = Column(Text, nullable=False)
    missing_inputs_json = Column(JSON, nullable=False, default=list)
    supporting_forecast_type = Column(String(30), nullable=True)
    supporting_forecast_id = Column(Integer, nullable=True)
    supporting_evaluation_id = Column(Integer, ForeignKey("forecast_actual_evaluations.id", ondelete="SET NULL"), nullable=True)
    supporting_governance_id = Column(Integer, ForeignKey("forecast_governance_decisions.id", ondelete="SET NULL"), nullable=True)
    supporting_risk_id = Column(Integer, ForeignKey("inventory_risk_assessments.id", ondelete="SET NULL"), nullable=True)
    rejection_reason = Column(Text, nullable=True)
    completion_notes = Column(Text, nullable=True)
    is_advisory_only = Column(Boolean, nullable=False, default=True)
    review_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    reviewed_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class ScenarioSimulation(Base):
    __tablename__ = "scenario_simulations"

    id = Column(Integer, primary_key=True)
    simulation_uid = Column(String(64), unique=True, nullable=False)
    scenario_type = Column(String(30), nullable=False, index=True)  # sales | demand | inventory
    scenario_name = Column(String(60), nullable=False)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    baseline_ref_type = Column(String(40), nullable=False)  # sales_forecast_run | inventory_demand_run
    baseline_ref_id = Column(Integer, nullable=False)
    assumptions_json = Column(JSON, nullable=False, default=dict)
    changed_inputs_json = Column(JSON, nullable=False, default=dict)
    baseline_metrics_json = Column(JSON, nullable=False, default=dict)
    scenario_metrics_json = Column(JSON, nullable=False, default=dict)
    points_comparison_json = Column(JSON, nullable=False, default=list)
    uncertainty_note = Column(Text, nullable=False)
    is_simulation_only = Column(Boolean, nullable=False, default=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)


class RecommendationFeedback(Base):
    __tablename__ = "recommendation_feedback"

    id = Column(Integer, primary_key=True)
    recommendation_id = Column(
        Integer, ForeignKey("prescriptive_recommendations.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    rating = Column(Integer, nullable=True)
    comment = Column(Text, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PrescriptiveOutcome(Base):
    __tablename__ = "prescriptive_outcomes"
    __table_args__ = (
        UniqueConstraint("recommendation_id", "window_label", name="uq_presc_outcome_rec_window"),
    )

    id = Column(Integer, primary_key=True)
    outcome_uid = Column(String(64), unique=True, nullable=False)
    recommendation_id = Column(
        Integer, ForeignKey("prescriptive_recommendations.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    network_region = Column(String(50), nullable=True, index=True)
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    product_id = Column(Integer, ForeignKey("products.id", ondelete="SET NULL"), nullable=True, index=True)
    outcome_type = Column(String(40), nullable=False, index=True)
    # sales_revenue | inventory_demand_and_stock | forecast_error_reduction | outlet_performance | manual_observation
    window_label = Column(String(30), nullable=False, default="initial", index=True)
    # initial | intermediate | long_term | custom
    frequency = Column(String(20), nullable=False, default="daily")  # daily | weekly
    baseline_start = Column(Date, nullable=False)
    baseline_end = Column(Date, nullable=False)
    followup_start = Column(Date, nullable=False)
    followup_end = Column(Date, nullable=False)
    metric_name = Column(String(60), nullable=False)
    metric_unit = Column(String(30), nullable=False)
    baseline_metric = Column(Numeric(16, 4), nullable=True)
    followup_metric = Column(Numeric(16, 4), nullable=True)
    absolute_change = Column(Numeric(16, 4), nullable=True)
    pct_change = Column(Numeric(12, 4), nullable=True)
    baseline_obs_count = Column(Integer, nullable=False, default=0)
    followup_obs_count = Column(Integer, nullable=False, default=0)
    expected_impact_json = Column(JSON, nullable=True)
    observed_impact_json = Column(JSON, nullable=True)
    impact_comparison_json = Column(JSON, nullable=False, default=dict)
    outcome_status = Column(String(40), nullable=False, default="awaiting_follow_up", index=True)
    # awaiting_follow_up | measuring | positive_observed_outcome | negative_observed_outcome
    # | no_material_change | inconclusive | insufficient_data | measurement_error
    confidence_level = Column(String(20), nullable=False, default="none")
    data_completeness_pct = Column(Numeric(6, 2), nullable=False, default=0)
    missing_data_note = Column(Text, nullable=True)
    attribution_limitation = Column(Text, nullable=False)
    calculation_basis = Column(Text, nullable=False)
    is_causal_claim = Column(Boolean, nullable=False, default=False)
    source_record_refs_json = Column(JSON, nullable=False, default=dict)
    last_evaluated_at = Column(DateTime(timezone=True), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class PrescriptiveOutcomeObservation(Base):
    __tablename__ = "prescriptive_outcome_observations"
    __table_args__ = (
        UniqueConstraint("outcome_id", "period_start", "observation_source", "metric_name", name="uq_presc_obs_dedup"),
    )

    id = Column(Integer, primary_key=True)
    outcome_id = Column(
        Integer, ForeignKey("prescriptive_outcomes.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    observation_source = Column(String(40), nullable=False)
    # automated_sales | automated_inventory_risk | automated_forecast_eval | manual
    period_start = Column(Date, nullable=False, index=True)
    period_end = Column(Date, nullable=False)
    metric_name = Column(String(60), nullable=False)
    metric_value = Column(Numeric(16, 4), nullable=True)
    metric_unit = Column(String(30), nullable=False)
    is_complete_period = Column(Boolean, nullable=False, default=True)
    possible_censored_demand = Column(Boolean, nullable=False, default=False)
    source_ref_type = Column(String(40), nullable=True)
    source_ref_id = Column(Integer, nullable=True)
    note = Column(Text, nullable=True)
    recorded_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    recorded_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PrescriptiveImpactAssessment(Base):
    __tablename__ = "prescriptive_impact_assessments"
    __table_args__ = (
        UniqueConstraint("recommendation_id", name="uq_presc_impact_rec"),
    )

    id = Column(Integer, primary_key=True)
    assessment_uid = Column(String(64), unique=True, nullable=False)
    recommendation_id = Column(
        Integer, ForeignKey("prescriptive_recommendations.id", ondelete="CASCADE"), nullable=False,
    )
    outlet_id = Column(Integer, ForeignKey("outlets.id", ondelete="SET NULL"), nullable=True, index=True)
    windows_evaluated = Column(Integer, nullable=False, default=0)
    windows_json = Column(JSON, nullable=False, default=list)
    sustained_status = Column(String(40), nullable=False, default="insufficient_history", index=True)
    # insufficient_history | sustained_improvement | reversed_improvement | persistent_decline | mixed_or_flat
    reversal_detected = Column(Boolean, nullable=False, default=False)
    repeated_weak_pattern = Column(Boolean, nullable=False, default=False)
    advisory_feedback_note = Column(Text, nullable=False)
    missing_history_note = Column(Text, nullable=True)
    evaluated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    evaluated_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
