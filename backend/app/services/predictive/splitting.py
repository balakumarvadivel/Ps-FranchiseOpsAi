"""
Phase 5.1 Chronological Time-Series Splitter
--------------------------------------------
Strictly forbids random shuffling for time-series datasets.
Ensures disjoint, ordered boundaries: `max(train) < min(validation) < min(test)`.
"""
import math
from typing import Any, Optional


def _range_of(rows: list[dict[str, Any]]) -> Optional[dict[str, str]]:
    if not rows:
        return None
    return {"start": rows[0]["period_date"], "end": rows[-1]["period_date"]}


def chronological_split(
    rows: list[dict[str, Any]],
    *,
    train_ratio: float = 0.70,
    validation_ratio: float = 0.15,
    test_ratio: float = 0.15,
) -> dict[str, Any]:
    if train_ratio <= 0 or validation_ratio < 0 or test_ratio < 0:
        raise ValueError("Split ratios must be non-negative and train_ratio > 0.")
    if not math.isclose(train_ratio + validation_ratio + test_ratio, 1.0, abs_tol=1e-4):
        raise ValueError("train_ratio + validation_ratio + test_ratio must equal 1.0.")

    ordered = sorted(rows, key=lambda r: r["period_date"])
    dates = [r["period_date"] for r in ordered]
    if len(dates) != len(set(dates)):
        raise ValueError("Duplicate period_date entries detected; cannot guarantee leakage-free split.")

    n = len(ordered)
    if n < 3:
        return {
            "strategy": "chronological",
            "policy": {"train_ratio": train_ratio, "validation_ratio": validation_ratio, "test_ratio": test_ratio},
            "sufficient_for_split": False,
            "train_rows": ordered,
            "validation_rows": [],
            "test_rows": [],
            "train_count": len(ordered),
            "validation_count": 0,
            "test_count": 0,
            "train_range": _range_of(ordered),
            "validation_range": None,
            "test_range": None,
        }

    train_end = max(1, int(n * train_ratio))
    val_count = int(round(n * validation_ratio)) if validation_ratio > 0 else 0
    if test_ratio > 0 and train_end + val_count >= n:
        val_count = max(0, n - train_end - 1)
    val_end = train_end + val_count

    train_rows = ordered[:train_end]
    val_rows = ordered[train_end:val_end]
    test_rows = ordered[val_end:]

    # Explicit non-overlap invariants
    tr_r = _range_of(train_rows)
    va_r = _range_of(val_rows)
    te_r = _range_of(test_rows)
    if tr_r and va_r:
        assert tr_r["end"] < va_r["start"], "Train/validation overlap!"
    if va_r and te_r:
        assert va_r["end"] < te_r["start"], "Validation/test overlap!"
    if tr_r and te_r:
        assert tr_r["end"] < te_r["start"], "Train/test overlap!"

    return {
        "strategy": "chronological",
        "policy": {"train_ratio": train_ratio, "validation_ratio": validation_ratio, "test_ratio": test_ratio},
        "sufficient_for_split": len(train_rows) >= 1 and (len(val_rows) >= 1 or validation_ratio == 0) and (len(test_rows) >= 1 or test_ratio == 0),
        "train_rows": train_rows,
        "validation_rows": val_rows,
        "test_rows": test_rows,
        "train_count": len(train_rows),
        "validation_count": len(val_rows),
        "test_count": len(test_rows),
        "train_range": tr_r,
        "validation_range": va_r,
        "test_range": te_r,
    }
