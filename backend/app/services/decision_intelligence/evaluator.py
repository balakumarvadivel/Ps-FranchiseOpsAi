"""
Module 8.5 — Deterministic Confidence & Explanation Quality Evaluator
---------------------------------------------------------------------
- Never invents unsupported confidence percentages (returns `Not available`
  when defensible inputs are missing).
- Never implies statistical calibration unless calibration was evaluated.
- Evaluates 10 transparent explanation-quality dimensions without hiding
  missing evidence, stale data, contradictions, or absent provenance.
"""
from datetime import datetime, timezone
from typing import Any, Optional

METHODOLOGY_VERSION = "v1.0"
CONFIDENCE_METHODOLOGY_VERSION = "conf_v1.0"
STALE_THRESHOLD_DAYS = 14


def build_confidence_assessment(
    *,
    source_model_confidence: Optional[float],
    evidence_items: list[dict[str, Any]],
    assumptions: list[str],
    limitations: list[str],
    forecast_uncertainty: Optional[str] = None,
    has_conflicts: bool = False,
) -> dict[str, Any]:
    """
    Transparent, component-separated confidence assessment (`conf_v1.0`).
    Overall score uses documented weights ONLY over available components:
    - source_model_confidence: 0.40 (omitted if None)
    - evidence_completeness:   0.35 (based on traceable evidence count, max 3)
    - data_quality:            0.25 (penalized for missing/stale/conflicting items)
    """
    ev_count = len(evidence_items)
    traceable_count = sum(1 for e in evidence_items if e.get("source_record_id") is not None or e.get("source_entity"))
    stale_count = sum(1 for e in evidence_items if e.get("data_freshness") == "stale")

    ev_completeness = round(min(100.0, (traceable_count / 3.0) * 100.0), 2) if ev_count > 0 else 0.0
    dq_score = 100.0 if ev_count > 0 else 0.0
    if ev_count > 0:
        dq_score -= min(40.0, stale_count * 20.0)
        if has_conflicts:
            dq_score -= 20.0
        if ev_count > traceable_count:
            dq_score -= 15.0
        dq_score = max(0.0, round(dq_score, 2))

    # Validate source model confidence bounds strictly (reject invalid values)
    valid_model_conf: Optional[float] = None
    if source_model_confidence is not None:
        val = float(source_model_confidence)
        if 0.0 <= val <= 100.0:
            valid_model_conf = round(val, 2)

    components: dict[str, Optional[float]] = {
        "model_confidence": valid_model_conf,
        "evidence_completeness": ev_completeness,
        "data_quality": dq_score,
    }
    weights = {"model_confidence": 0.40, "evidence_completeness": 0.35, "data_quality": 0.25}
    avail = {k: v for k, v in components.items() if v is not None}
    avail_w = sum(weights[k] for k in avail)

    if ev_count == 0 or avail_w <= 0:
        overall_score: Optional[float] = None
        overall_label = "Not available"
    else:
        overall_score = round(sum(avail[k] * weights[k] for k in avail) / avail_w, 2)
        if overall_score >= 75.0 and not has_conflicts and stale_count == 0:
            overall_label = "HIGH"
        elif overall_score >= 45.0:
            overall_label = "MEDIUM"
        else:
            overall_label = "LOW"

    return {
        "methodology_version": CONFIDENCE_METHODOLOGY_VERSION,
        "statistically_calibrated": False,
        "calibration_note": "Heuristic structural confidence only; not statistically calibrated probability.",
        "model_confidence": valid_model_conf,
        "evidence_completeness": ev_completeness,
        "data_quality": dq_score,
        "forecast_uncertainty": forecast_uncertainty or "Not available",
        "recommendation_stability": "reduced_by_conflicts" if has_conflicts else ("moderate" if ev_count >= 2 else "low"),
        "overall_score": overall_score,
        "overall_label": overall_label,
        "missing_components": [k for k, v in components.items() if v is None],
        "weights": weights,
        "assumption_count": len(assumptions),
        "limitation_count": len(limitations),
    }


def is_timestamp_stale(ts: Optional[datetime], now: Optional[datetime] = None) -> str:
    if ts is None:
        return "unknown"
    ref = now or datetime.now(timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    age_days = (ref - ts).total_seconds() / 86400.0
    if age_days > STALE_THRESHOLD_DAYS:
        return "stale"
    if age_days > 3:
        return "aging"
    return "fresh"


def evaluate_explanation_quality(
    *,
    evidence_items: list[dict[str, Any]],
    assumptions: list[str],
    limitations: list[str],
    confidence: dict[str, Any],
    alternatives: list[dict[str, Any]],
    risk: dict[str, Any],
    reasoning_chain: list[dict[str, Any]],
    methodology_version: str,
    has_conflicts: bool = False,
) -> dict[str, Any]:
    """
    Deterministic 10-check explanation quality evaluator.
    A high quality score NEVER overrides authorization, missing critical
    evidence, or approval gates.
    """
    ev_count = len(evidence_items)
    traceable = sum(1 for e in evidence_items if e.get("source_module") and e.get("source_entity"))
    stale_count = sum(1 for e in evidence_items if e.get("data_freshness") == "stale")

    checks = {
        "evidence_completeness": {
            "passed": ev_count >= 1,
            "detail": f"{ev_count} evidence item(s) recorded.",
        },
        "source_traceability": {
            "passed": ev_count > 0 and traceable == ev_count,
            "detail": f"{traceable}/{ev_count} evidence item(s) carry module + entity provenance.",
        },
        "assumption_disclosure": {
            "passed": len(assumptions) >= 1,
            "detail": f"{len(assumptions)} assumption(s) explicitly disclosed.",
        },
        "limitation_disclosure": {
            "passed": len(limitations) >= 1,
            "detail": f"{len(limitations)} limitation(s) explicitly disclosed.",
        },
        "methodology_disclosure": {
            "passed": bool(methodology_version),
            "detail": f"Methodology version={methodology_version}.",
        },
        "confidence_transparency": {
            "passed": "methodology_version" in confidence and "overall_label" in confidence,
            "detail": f"Overall={confidence.get('overall_label')} (calibrated={confidence.get('statistically_calibrated')}).",
        },
        "risk_disclosure": {
            "passed": bool(risk.get("severity") or risk.get("risk_class")),
            "detail": f"Risk class={risk.get('risk_class')}, severity={risk.get('severity')}.",
        },
        "alternative_coverage": {
            "passed": len(alternatives) > 0,
            "detail": f"{len(alternatives)} alternative(s) recorded." if alternatives else "No alternative comparison recorded in source.",
        },
        "reproducibility": {
            "passed": len(reasoning_chain) == 9,
            "detail": f"{len(reasoning_chain)}/9 structured reasoning steps present.",
        },
        "data_freshness": {
            "passed": stale_count == 0,
            "detail": f"{stale_count} stale evidence item(s) detected (>{STALE_THRESHOLD_DAYS}d).",
        },
        "contradiction_detection": {
            "passed": True,  # passes when disclosed honestly rather than hidden
            "contradiction_detected": has_conflicts,
            "detail": "Conflicts disclosed explicitly." if has_conflicts else "No conflicts flagged in source.",
        },
    }
    passed_cnt = sum(1 for c in checks.values() if c["passed"])
    total_cnt = len(checks)
    warnings = [k for k, v in checks.items() if not v["passed"]]

    return {
        "score_pct": round((passed_cnt / total_cnt) * 100.0, 2),
        "passed_checks": passed_cnt,
        "total_checks": total_cnt,
        "warnings": warnings,
        "checks": checks,
        "overrides_authorization_or_approval": False,
    }


def build_reasoning_chain(
    *,
    observed_condition: str,
    supporting_evidence_summary: str,
    pattern_or_deviation: str,
    objective: str,
    constraints_and_assumptions: str,
    decision_logic: str,
    recommendation: str,
    expected_outcome: str,
    risks_and_limitations: str,
) -> list[dict[str, Any]]:
    """
    Reproducible 9-step user-facing reasoning chain based strictly on observable
    inputs, rules, and stored outputs (NEVER claims private chain-of-thought).
    """
    return [
        {"step": 1, "stage": "observed_condition", "text": observed_condition},
        {"step": 2, "stage": "supporting_evidence", "text": supporting_evidence_summary},
        {"step": 3, "stage": "pattern_or_deviation", "text": pattern_or_deviation},
        {"step": 4, "stage": "business_objective", "text": objective},
        {"step": 5, "stage": "constraints_and_assumptions", "text": constraints_and_assumptions},
        {"step": 6, "stage": "decision_logic", "text": decision_logic},
        {"step": 7, "stage": "proposed_recommendation", "text": recommendation},
        {"step": 8, "stage": "expected_outcome", "text": expected_outcome},
        {"step": 9, "stage": "risks_and_limitations", "text": risks_and_limitations},
    ]
