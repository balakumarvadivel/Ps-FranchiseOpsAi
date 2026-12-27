"""
Phase 5.1 Reproducible Dataset Manager
--------------------------------------
Orchestrates extraction -> feature engineering -> chronological split ->
data-quality report -> SHA-256 content-hashed immutable dataset version.
"""
import hashlib
import json
import uuid
from datetime import date
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.predictive import (
    PredictiveDataset,
    PredictiveDatasetVersion,
    PredictiveDataQualityReport,
)
from app.services.predictive.data_extraction import extract_sales_history
from app.services.predictive.data_quality import (
    persist_quality_report,
    validate_predictive_data,
)
from app.services.predictive.feature_engineering import build_feature_matrix
from app.services.predictive.splitting import chronological_split


def compute_dataset_hash(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def create_dataset_version(
    db: Session,
    *,
    dataset_key: str,
    name: str,
    date_start: date,
    date_end: date,
    granularity: str = "daily",
    scope_type: str = "outlet",
    outlet_id: Optional[int] = None,
    product_id: Optional[int] = None,
    description: Optional[str] = None,
    requested_features: Optional[list[str]] = None,
    train_ratio: float = 0.70,
    validation_ratio: float = 0.15,
    test_ratio: float = 0.15,
    allowed_outlet_ids: Optional[list[int]] = None,
    created_by: Optional[int] = None,
) -> tuple[PredictiveDataset, PredictiveDatasetVersion, PredictiveDataQualityReport]:
    if scope_type not in ("outlet", "product", "outlet_product", "network"):
        raise ValueError("scope_type must be one of: outlet, product, outlet_product, network")

    bundle = extract_sales_history(
        db,
        date_start=date_start,
        date_end=date_end,
        granularity=granularity,
        allowed_outlet_ids=allowed_outlet_ids,
        outlet_id=outlet_id,
        product_id=product_id,
    )
    matrix = build_feature_matrix(bundle, requested_features=requested_features)
    split = chronological_split(
        matrix["rows"],
        train_ratio=train_ratio,
        validation_ratio=validation_ratio,
        test_ratio=test_ratio,
    )
    validation = validate_predictive_data(
        db,
        bundle,
        matrix,
        requested_features=requested_features,
        split_result=split,
    )

    content_hash = compute_dataset_hash({
        "dataset_key": dataset_key,
        "granularity": granularity,
        "date_start": date_start.isoformat(),
        "date_end": date_end.isoformat(),
        "outlet_id": outlet_id,
        "product_id": product_id,
        "feature_keys": matrix["feature_keys"],
        "split_policy": split["policy"],
        "rows": matrix["rows"],
    })

    dataset = db.query(PredictiveDataset).filter(PredictiveDataset.dataset_key == dataset_key).first()
    if not dataset:
        dataset = PredictiveDataset(
            dataset_key=dataset_key[:120],
            name=name[:160],
            description=description,
            scope_type=scope_type,
            granularity=granularity,
            outlet_id=outlet_id,
            product_id=product_id,
            created_by=created_by,
        )
        db.add(dataset)
        db.flush()

    max_ver = (
        db.query(func.max(PredictiveDatasetVersion.version_number))
        .filter(PredictiveDatasetVersion.dataset_id == dataset.id)
        .scalar()
    )
    next_ver = int(max_ver or 0) + 1

    if validation["overall_status"] == "fail":
        ver_status = "insufficient_data" if bundle.source_row_count == 0 else "quality_warning"
    elif any(i["code"] in ("insufficient_historical_periods", "insufficient_training_records") for i in validation["issues"]):
        ver_status = "insufficient_data"
    elif validation["overall_status"] == "warning":
        ver_status = "quality_warning"
    else:
        ver_status = "ready"

    version = PredictiveDatasetVersion(
        version_uid=uuid.uuid4().hex,
        dataset_id=dataset.id,
        version_number=next_ver,
        outlet_id=outlet_id,
        product_id=product_id,
        granularity=granularity,
        date_start=date_start,
        date_end=date_end,
        feature_keys_json=matrix["feature_keys"],
        row_count=matrix["row_count"],
        source_row_count=bundle.source_row_count,
        duplicate_rows_detected=bundle.duplicate_count,
        missing_date_count=matrix["missing_date_count"],
        coverage_ratio=matrix["coverage_ratio"],
        content_hash=content_hash,
        split_policy_json={
            "strategy": split["strategy"],
            **split["policy"],
            "sufficient_for_split": split["sufficient_for_split"],
        },
        train_count=split["train_count"],
        validation_count=split["validation_count"],
        test_count=split["test_count"],
        train_range_json=split["train_range"],
        validation_range_json=split["validation_range"],
        test_range_json=split["test_range"],
        rows_json=matrix["rows"],
        status=ver_status,
        created_by=created_by,
    )
    db.add(version)
    db.flush()

    dq_report = persist_quality_report(
        db,
        bundle=bundle,
        validation=validation,
        dataset_version_id=version.id,
        created_by=created_by,
    )
    db.commit()
    db.refresh(dataset)
    db.refresh(version)
    db.refresh(dq_report)
    return dataset, version, dq_report
