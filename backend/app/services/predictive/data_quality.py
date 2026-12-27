"""
Phase 5.1 Data-Quality Validation Service
-----------------------------------------
Produces structured, transparent validation reports without silently discarding
problematic records. Covers all 9 required check domains:
1. Outlet reference validity
2. Date-range consistency
3. Missing values & calendar gaps
4. Duplicate observations
5. Invalid numerical values
6. Statistical outliers (IQR / z-score)
7. Historical period sufficiency
8. Training record sufficiency
9. Data leakage risk checks
"""
import math
import uuid
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.models.predictive import PredictiveDataQualityReport
from app.models.user import Outlet
from app.services.predictive.data_extraction import ExtractedSalesBundle

MIN_DAILY_PERIODS = 14
MIN_WEEKLY_PERIODS = 6
MIN_OBSERVED_RECORDS = 10


def _detect_outliers_iqr(values: list[float]) -> list[int]:
    """Returns indices of IQR statistical outliers (requires >= 8 observations)."""
    if len(values) < 8:
        return []
    ordered = sorted(values)
    n = len(ordered)
    q1 = ordered[n // 4]
    q3 = ordered[(3 * n) // 4]
    iqr = q3 - q1
    if iqr <= 0:
        return []
    lo = q1 - 1.5 * iqr
    hi = q3 + 1.5 * iqr
    return [i for i, v in enumerate(values) if v < lo or v > hi]


def validate_predictive_data(
    db: Session,
    bundle: ExtractedSalesBundle,
    matrix: dict[str, Any],
    *,
    requested_features: Optional[list[str]] = None,
    split_result: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    score = 100.0

    def _add(name: str, status: str, detail: str, penalty: float = 0.0, metric: Any = None):
        nonlocal score
        checks.append({"check": name, "status": status, "detail": detail, "metric": metric})
        score = max(0.0, score - penalty)

    # 1. Outlet reference validity
    invalid_outlet_refs = 0
    if bundle.outlet_id is not None:
        exists = db.query(Outlet.id).filter(Outlet.id == bundle.outlet_id).first() is not None
        if not exists:
            invalid_outlet_refs = 1
            issues.append({"code": "invalid_outlet_reference", "severity": "critical", "outlet_id": bundle.outlet_id})
    _add(
        "outlet_reference_validity",
        "fail" if invalid_outlet_refs else "pass",
        "Requested outlet exists." if not invalid_outlet_refs else f"Outlet {bundle.outlet_id} not found.",
        penalty=30.0 if invalid_outlet_refs else 0.0,
        metric=invalid_outlet_refs,
    )

    # 2. Date range consistency
    span = (bundle.date_end - bundle.date_start).days + 1
    date_ok = bundle.date_start <= bundle.date_end and span > 0
    _add(
        "date_range_consistency",
        "pass" if date_ok else "fail",
        f"{bundle.date_start.isoformat()} to {bundle.date_end.isoformat()} ({span} days).",
        penalty=0.0 if date_ok else 25.0,
        metric=span,
    )

    # 3. Missing values & calendar gaps
    missing_num = sum(
        1
        for r in bundle.raw_records
        if r["quantity"] is None or r["unit_price"] is None or r["total_amount"] is None or r["sale_date_utc"] is None
    )
    missing_dates = int(matrix["missing_date_count"])
    if missing_num > 0:
        issues.append({"code": "missing_required_fields", "severity": "high", "count": missing_num})
    if missing_dates > 0:
        issues.append({"code": "missing_calendar_periods", "severity": "medium", "count": missing_dates})
    gap_status = "fail" if missing_num > 0 else ("warning" if missing_dates > 0 else "pass")
    gap_penalty = min(20.0, missing_num * 5.0 + (5.0 if missing_dates > 0 and matrix["coverage_ratio"] < 0.8 else 0.0))
    _add(
        "missing_values_and_gaps",
        gap_status,
        f"{missing_num} record(s) with NULL fields; {missing_dates} calendar gap(s) (coverage {matrix['coverage_ratio']:.2%}).",
        penalty=gap_penalty,
        metric={"null_records": missing_num, "missing_dates": missing_dates, "coverage_ratio": matrix["coverage_ratio"]},
    )

    # 4. Duplicate observations
    dup_cnt = int(bundle.duplicate_count)
    if dup_cnt > 0:
        issues.append({
            "code": "duplicate_observations",
            "severity": "medium",
            "count": dup_cnt,
            "sample_sale_ids": [r["sale_id"] for r in bundle.duplicate_records[:10]],
        })
    _add(
        "duplicate_observations",
        "warning" if dup_cnt > 0 else "pass",
        f"{dup_cnt} exact duplicate sale record(s) detected and excluded from aggregation." if dup_cnt else "No duplicate observations detected.",
        penalty=min(15.0, dup_cnt * 2.0),
        metric=dup_cnt,
    )

    # 5. Invalid numerical values
    invalid_num_ids: list[int] = []
    for r in bundle.deduped_records:
        q, p, tot, disc = r["quantity"], r["unit_price"], r["total_amount"], r["discount"]
        if q is None or p is None or tot is None:
            continue
        if q <= 0 or p < 0 or tot < 0 or (disc is not None and disc < 0) or (disc is not None and disc > q * p + 0.01):
            invalid_num_ids.append(r["sale_id"])
    if invalid_num_ids:
        issues.append({
            "code": "invalid_numerical_values",
            "severity": "high",
            "count": len(invalid_num_ids),
            "sample_sale_ids": invalid_num_ids[:10],
        })
    _add(
        "invalid_numerical_values",
        "fail" if invalid_num_ids else "pass",
        f"{len(invalid_num_ids)} record(s) with negative/invalid quantity, price, total, or discount." if invalid_num_ids else "All numerical values valid.",
        penalty=min(25.0, len(invalid_num_ids) * 5.0),
        metric=len(invalid_num_ids),
    )

    # 6. Statistical outliers (flagged, never silently discarded)
    active_sales = [float(r["sales_total"]) for r in matrix["rows"] if r.get("has_sales_observation")]
    outlier_idxs = _detect_outliers_iqr(active_sales)
    if outlier_idxs:
        active_dates = [r["period_date"] for r in matrix["rows"] if r.get("has_sales_observation")]
        issues.append({
            "code": "statistical_outliers",
            "severity": "low",
            "count": len(outlier_idxs),
            "period_dates": [active_dates[i] for i in outlier_idxs[:10]],
        })
    _add(
        "outlier_detection",
        "warning" if outlier_idxs else "pass",
        f"{len(outlier_idxs)} IQR outlier period(s) flagged for review (retained in dataset)." if outlier_idxs else "No statistical IQR outliers flagged.",
        penalty=min(5.0, len(outlier_idxs) * 1.0),
        metric=len(outlier_idxs),
    )

    # 7. Historical period sufficiency
    min_periods = MIN_DAILY_PERIODS if bundle.granularity == "daily" else MIN_WEEKLY_PERIODS
    obs_periods = int(matrix["observed_period_count"])
    hist_ok = obs_periods >= min_periods
    if not hist_ok:
        issues.append({
            "code": "insufficient_historical_periods",
            "severity": "high",
            "observed_periods": obs_periods,
            "minimum_required": min_periods,
        })
    _add(
        "historical_period_coverage",
        "pass" if hist_ok else "warning",
        f"{obs_periods} observed {bundle.granularity} period(s) (recommended minimum: {min_periods}).",
        penalty=0.0 if hist_ok else 15.0,
        metric={"observed": obs_periods, "minimum_required": min_periods},
    )

    # 8. Training record sufficiency
    rec_ok = len(bundle.deduped_records) >= MIN_OBSERVED_RECORDS
    if not rec_ok:
        issues.append({
            "code": "insufficient_training_records",
            "severity": "high",
            "source_records": len(bundle.deduped_records),
            "minimum_required": MIN_OBSERVED_RECORDS,
        })
    _add(
        "training_record_sufficiency",
        "pass" if rec_ok else "warning",
        f"{len(bundle.deduped_records)} deduplicated source record(s) (recommended minimum: {MIN_OBSERVED_RECORDS}).",
        penalty=0.0 if rec_ok else 10.0,
        metric={"records": len(bundle.deduped_records), "minimum_required": MIN_OBSERVED_RECORDS},
    )

    # 9. Leakage risk check
    leakage_errors: list[str] = []
    period_dates = [r["period_date"] for r in matrix["rows"]]
    if period_dates != sorted(period_dates):
        leakage_errors.append("rows_not_chronologically_ordered")
    if len(period_dates) != len(set(period_dates)):
        leakage_errors.append("duplicate_period_keys")
    if requested_features and "current_stock_snapshot" in requested_features:
        leakage_errors.append("non_historical_snapshot_feature_requested")
    if split_result:
        tr = split_result.get("train_range")
        va = split_result.get("validation_range")
        te = split_result.get("test_range")
        if tr and va and tr["end"] >= va["start"]:
            leakage_errors.append("train_validation_overlap")
        if va and te and va["end"] >= te["start"]:
            leakage_errors.append("validation_test_overlap")
        if tr and te and tr["end"] >= te["start"]:
            leakage_errors.append("train_test_overlap")
    if leakage_errors:
        issues.append({"code": "data_leakage_risk", "severity": "critical", "reasons": leakage_errors})
    _add(
        "leakage_risk_check",
        "fail" if leakage_errors else "pass",
        "No chronological, overlap, or snapshot leakage detected." if not leakage_errors else f"Leakage risks: {', '.join(leakage_errors)}",
        penalty=30.0 if leakage_errors else 0.0,
        metric=leakage_errors,
    )

    statuses = {c["status"] for c in checks}
    overall = "fail" if "fail" in statuses else ("warning" if "warning" in statuses else "pass")
    return {
        "overall_status": overall,
        "quality_score": round(score, 2),
        "total_records_checked": bundle.source_row_count,
        "checks": checks,
        "issues": issues,
    }


def persist_quality_report(
    db: Session,
    *,
    bundle: ExtractedSalesBundle,
    validation: dict[str, Any],
    dataset_version_id: Optional[int] = None,
    created_by: Optional[int] = None,
) -> PredictiveDataQualityReport:
    report = PredictiveDataQualityReport(
        report_uid=uuid.uuid4().hex,
        dataset_version_id=dataset_version_id,
        outlet_id=bundle.outlet_id,
        product_id=bundle.product_id,
        granularity=bundle.granularity,
        date_start=bundle.date_start,
        date_end=bundle.date_end,
        overall_status=validation["overall_status"],
        quality_score=validation["quality_score"],
        total_records_checked=validation["total_records_checked"],
        checks_json=validation["checks"],
        issues_json=validation["issues"],
        created_by=created_by,
    )
    db.add(report)
    db.flush()
    return report
