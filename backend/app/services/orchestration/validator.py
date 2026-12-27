"""
Strict Result Validator for agent outputs before aggregation.

Rejects malformed, incomplete, out-of-scope, or failed results.
Never silently converts failed results into successful ones.
"""
from datetime import datetime, timezone
from typing import Any, Optional

VALID_RESULT_KINDS: frozenset[str] = frozenset({
    "fact",
    "prediction",
    "recommendation",
    "simulation",
})

VALID_SIGNAL_DIRECTIONS: frozenset[str] = frozenset({
    "increase_stock",
    "reduce_stock",
    "demand_up",
    "demand_down",
    "stockout_risk",
    "promote",
    "pause_campaign",
    "investigate",
    "healthy",
    "escalate",
    "neutral",
})

VALID_SEVERITIES: frozenset[str] = frozenset({
    "critical",
    "high",
    "medium",
    "low",
    "info",
})

REQUIRED_FIELDS: tuple[str, ...] = (
    "agent_key",
    "task_key",
    "result_kind",
    "summary",
    "status",
    "data_timestamp",
)


def _parse_timestamp(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def validate_agent_result(
    payload: Any,
    *,
    expected_agent_key: str,
    expected_task_key: str,
    expected_outlet_id: Optional[int],
    allowed_outlet_ids: Optional[list[int]] = None,
) -> tuple[bool, list[str], dict[str, Any]]:
    """
    Validates a raw agent output dict against the Phase 7.1 result contract.

    Returns `(is_valid, errors, normalized_dict)`.
    """
    errors: list[str] = []
    if not isinstance(payload, dict):
        return False, ["Result payload must be a JSON object."], {}

    for field in REQUIRED_FIELDS:
        if field not in payload or payload[field] is None or (isinstance(payload[field], str) and not payload[field].strip()):
            errors.append(f"Missing required field: '{field}'.")

    agent_key = payload.get("agent_key")
    if agent_key is not None and agent_key != expected_agent_key:
        errors.append(
            f"Agent identity mismatch: expected '{expected_agent_key}', got '{agent_key}'."
        )

    task_key = payload.get("task_key")
    if task_key is not None and task_key != expected_task_key:
        errors.append(
            f"Task identity mismatch: expected '{expected_task_key}', got '{task_key}'."
        )

    result_status = str(payload.get("status", "")).upper()
    if result_status != "SUCCEEDED":
        errors.append(f"Result status is '{payload.get('status')}', expected 'SUCCEEDED'.")

    result_kind = payload.get("result_kind")
    if result_kind not in VALID_RESULT_KINDS:
        errors.append(
            f"Invalid result_kind '{result_kind}'. Expected one of: {sorted(VALID_RESULT_KINDS)}."
        )

    signal_direction = payload.get("signal_direction", "neutral")
    if signal_direction not in VALID_SIGNAL_DIRECTIONS:
        errors.append(
            f"Invalid signal_direction '{signal_direction}'."
        )

    severity = payload.get("severity", "info")
    if severity not in VALID_SEVERITIES:
        errors.append(f"Invalid severity '{severity}'.")

    summary = payload.get("summary")
    if not isinstance(summary, str) or len(summary.strip()) < 3:
        errors.append("Field 'summary' must be a non-empty string (min 3 chars).")

    # Outlet scope enforcement
    out_outlet = payload.get("outlet_id")
    if expected_outlet_id is not None:
        if out_outlet is not None and int(out_outlet) != int(expected_outlet_id):
            errors.append(
                f"Out-of-scope outlet_id: expected {expected_outlet_id}, got {out_outlet}."
            )
    elif out_outlet is not None and allowed_outlet_ids is not None:
        if int(out_outlet) not in allowed_outlet_ids:
            errors.append(
                f"Unauthorized outlet_id {out_outlet} outside caller scope."
            )

    # Data timestamp validation
    parsed_ts = _parse_timestamp(payload.get("data_timestamp"))
    if parsed_ts is None:
        errors.append("Field 'data_timestamp' must be a valid ISO-8601 timestamp.")

    # Evidence references validation
    evidence_refs = payload.get("evidence_refs", [])
    if not isinstance(evidence_refs, list):
        errors.append("Field 'evidence_refs' must be a list.")
        evidence_refs = []
    else:
        for idx, ref in enumerate(evidence_refs):
            if not isinstance(ref, dict) or not ref.get("source"):
                errors.append(f"evidence_refs[{idx}] must be an object with non-empty 'source'.")

    # Confidence bounds (optional; None means uncalibrated/unsupported)
    conf = payload.get("confidence")
    normalized_conf: Optional[float] = None
    if conf is not None:
        if isinstance(conf, bool) or not isinstance(conf, (int, float)):
            errors.append("Field 'confidence' must be numeric (0-100) or null.")
        elif conf < 0 or conf > 100:
            errors.append(f"Field 'confidence' value {conf} out of bounds [0, 100].")
        else:
            normalized_conf = round(float(conf), 2)

    data_obj = payload.get("data", {})
    if data_obj is None:
        data_obj = {}
    elif not isinstance(data_obj, dict):
        errors.append("Field 'data' must be an object when provided.")
        data_obj = {}

    normalized = {
        "agent_key": expected_agent_key,
        "task_key": expected_task_key,
        "outlet_id": expected_outlet_id if out_outlet is None else out_outlet,
        "result_kind": result_kind if result_kind in VALID_RESULT_KINDS else "fact",
        "signal_direction": signal_direction if signal_direction in VALID_SIGNAL_DIRECTIONS else "neutral",
        "severity": severity if severity in VALID_SEVERITIES else "info",
        "summary": str(summary).strip()[:2000] if summary else "Invalid agent result",
        "data": data_obj,
        "evidence_refs": evidence_refs,
        "confidence": normalized_conf,
        "data_timestamp": parsed_ts or datetime.now(timezone.utc),
    }
    return len(errors) == 0, errors, normalized
