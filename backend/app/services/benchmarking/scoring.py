"""
Deterministic Cross-Outlet Benchmarking Scoring Engine (Pure Math, Zero DB)
---------------------------------------------------------------------------
Methodology v1.0:
1. Configurable domain & metric weights (must be non-negative; normalized over
   available metrics only — NO artificial neutral defaults masking missing data).
2. Tukey IQR winsorization for outlier protection when >= 4 comparable outlets
   report a metric; preserves raw observed values and records explicit outlier flags.
3. Min-max normalization to [0, 100] respecting `higher_is_better` vs
   `lower_is_better`. Zero-variance ties map to 50.0 (flagged ZERO_VARIANCE).
4. Minimum comparable outlets check (`min_comparable_outlets`, default 2) before
   computing cross-outlet normalized scores or rankings.
5. Explicit `data_completeness` (%) and `confidence_level`:
     HIGH >= 80%, MEDIUM >= 50%, LOW >= min_completeness_pct, INSUFFICIENT < min.
   Outlets below `min_completeness_pct` receive `rank = None` and
   `tier = INSUFFICIENT_DATA`.
6. Relative percentile tiering (no arbitrary revenue thresholds):
     - Single outlet scope: tier = SINGLE_OUTLET_SCOPE (no peer comparison claimed).
     - Ranked N >= 2: LEADER / AVERAGE / LAGGING based on relative spread around median.
"""
from math import ceil
from statistics import median
from typing import Any, Optional

METHODOLOGY_VERSION = "v1.0"

METRIC_SPECS: dict[str, dict[str, Any]] = {
    # Financial domain (default 0.40)
    "revenue": {
        "domain": "financial",
        "label": "Period Revenue",
        "unit": "currency",
        "direction": "higher_is_better",
        "default_weight": 0.40,
        "observation_kind": "observed",
        "formula": "SUM(sales.total_amount) within [period_start, period_end]",
    },
    "gross_margin_pct": {
        "domain": "financial",
        "label": "Gross Margin %",
        "unit": "percent",
        "direction": "higher_is_better",
        "default_weight": 0.30,
        "observation_kind": "calculated",
        "formula": "(SUM(total_amount) - SUM(quantity * product.cost_price)) / SUM(total_amount) * 100",
    },
    "discount_rate_pct": {
        "domain": "financial",
        "label": "Discount Rate %",
        "unit": "percent",
        "direction": "lower_is_better",
        "default_weight": 0.15,
        "observation_kind": "calculated",
        "formula": "SUM(sales.discount) / SUM(sales.quantity * sales.unit_price) * 100",
    },
    "payroll_cost_ratio_pct": {
        "domain": "financial",
        "label": "Payroll Cost Ratio %",
        "unit": "percent",
        "direction": "lower_is_better",
        "default_weight": 0.15,
        "observation_kind": "calculated",
        "formula": "SUM(payroll.net_pay) / SUM(sales.total_amount) * 100",
    },
    # Operational domain (default 0.40)
    "inventory_health_pct": {
        "domain": "operational",
        "label": "Inventory In-Stock %",
        "unit": "percent",
        "direction": "higher_is_better",
        "default_weight": 0.20,
        "observation_kind": "observed",
        "formula": "COUNT(inventory WHERE warehouse_status='in_stock') / COUNT(inventory) * 100",
    },
    "stockout_rate_pct": {
        "domain": "operational",
        "label": "Stockout Rate %",
        "unit": "percent",
        "direction": "lower_is_better",
        "default_weight": 0.15,
        "observation_kind": "observed",
        "formula": "COUNT(inventory WHERE warehouse_status='out_of_stock') / COUNT(inventory) * 100",
    },
    "inventory_turnover": {
        "domain": "operational",
        "label": "Inventory Turnover Ratio",
        "unit": "ratio",
        "direction": "higher_is_better",
        "default_weight": 0.10,
        "observation_kind": "calculated",
        "formula": "SUM(sales.quantity in period) / SUM(inventory.quantity current)",
    },
    "attendance_rate_pct": {
        "domain": "operational",
        "label": "Workforce Attendance %",
        "unit": "percent",
        "direction": "higher_is_better",
        "default_weight": 0.15,
        "observation_kind": "observed",
        "formula": "COUNT(attendance WHERE status='present') / COUNT(attendance) * 100",
    },
    "shift_completion_pct": {
        "domain": "operational",
        "label": "Shift Completion %",
        "unit": "percent",
        "direction": "higher_is_better",
        "default_weight": 0.10,
        "observation_kind": "observed",
        "formula": "COUNT(shifts WHERE status='completed') / COUNT(shifts WHERE shift_date <= period_end) * 100",
    },
    "audit_compliance_score": {
        "domain": "operational",
        "label": "Audit Compliance Score",
        "unit": "score_0_100",
        "direction": "higher_is_better",
        "default_weight": 0.20,
        "observation_kind": "observed",
        "formula": "AVG(audits.compliance_score WHERE status='completed')",
    },
    "incident_count": {
        "domain": "operational",
        "label": "Operational Incidents",
        "unit": "count",
        "direction": "lower_is_better",
        "default_weight": 0.10,
        "observation_kind": "observed",
        "formula": "COUNT(operational_incidents created in period)",
    },
    # Marketing domain (default 0.20)
    "campaign_roi_pct": {
        "domain": "marketing",
        "label": "Campaign ROI %",
        "unit": "percent",
        "direction": "higher_is_better",
        "default_weight": 0.45,
        "observation_kind": "calculated",
        "formula": "(SUM(revenue_generated) - SUM(ad_cost)) / SUM(ad_cost) * 100 (outlet-specific campaigns)",
    },
    "conversion_rate_pct": {
        "domain": "marketing",
        "label": "Lead Conversion Rate %",
        "unit": "percent",
        "direction": "higher_is_better",
        "default_weight": 0.35,
        "observation_kind": "calculated",
        "formula": "SUM(conversions) / SUM(leads) * 100 (outlet-specific campaigns)",
    },
    "cost_per_conversion": {
        "domain": "marketing",
        "label": "Cost per Conversion",
        "unit": "currency",
        "direction": "lower_is_better",
        "default_weight": 0.20,
        "observation_kind": "calculated",
        "formula": "SUM(ad_cost) / SUM(conversions) (outlet-specific campaigns)",
    },
}

DEFAULT_DOMAIN_WEIGHTS: dict[str, float] = {
    "financial": 0.40,
    "operational": 0.40,
    "marketing": 0.20,
}

DEFAULT_METRIC_WEIGHTS: dict[str, float] = {
    k: v["default_weight"] for k, v in METRIC_SPECS.items()
}

UNAVAILABLE_METRICS_DISCLOSURE: list[dict[str, str]] = [
    {
        "metric_key": "operating_expenses_total",
        "domain": "financial",
        "reason": "No general-ledger operating expense table (rent, utilities, overhead) exists in the current schema. Only payroll net_pay and product COGS are recorded.",
    },
    {
        "metric_key": "net_profit",
        "domain": "financial",
        "reason": "Cannot be computed honestly without operating expenses. Gross profit margin is provided instead.",
    },
    {
        "metric_key": "network_campaign_attribution",
        "domain": "marketing",
        "reason": "Network-wide marketing campaigns (outlet_id IS NULL) are excluded from per-outlet scoring to prevent arbitrary attribution bias.",
    },
]


def _quantile(sorted_vals: list[float], q: float) -> float:
    """Linear-interpolation quantile matching standard statistical definitions."""
    n = len(sorted_vals)
    if n == 0:
        raise ValueError("Cannot compute quantile of empty list")
    if n == 1:
        return sorted_vals[0]
    pos = (n - 1) * q
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    frac = pos - lo
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac


def compute_iqr_bounds(values: list[float], multiplier: float = 1.5) -> Optional[dict[str, float]]:
    """Returns Tukey IQR winsorization fences when n >= 4; otherwise None."""
    if len(values) < 4:
        return None
    s = sorted(values)
    q1 = _quantile(s, 0.25)
    q3 = _quantile(s, 0.75)
    iqr = q3 - q1
    return {
        "q1": round(q1, 4),
        "q3": round(q3, 4),
        "iqr": round(iqr, 4),
        "lower_fence": round(q1 - multiplier * iqr, 4),
        "upper_fence": round(q3 + multiplier * iqr, 4),
    }


def validate_weights(
    domain_weights: dict[str, float],
    metric_weights: dict[str, float],
) -> tuple[dict[str, float], dict[str, float]]:
    """Validates non-negative weights and ensures every domain sums > 0."""
    dw = dict(DEFAULT_DOMAIN_WEIGHTS)
    dw.update({k: float(v) for k, v in (domain_weights or {}).items() if k in DEFAULT_DOMAIN_WEIGHTS})
    if any(v < 0 for v in dw.values()) or sum(dw.values()) <= 0:
        raise ValueError("Domain weights must be non-negative and sum to > 0")

    mw = dict(DEFAULT_METRIC_WEIGHTS)
    mw.update({k: float(v) for k, v in (metric_weights or {}).items() if k in METRIC_SPECS})
    if any(v < 0 for v in mw.values()):
        raise ValueError("Metric weights must be non-negative")

    for domain in DEFAULT_DOMAIN_WEIGHTS:
        keys = [k for k, s in METRIC_SPECS.items() if s["domain"] == domain]
        if dw[domain] > 0 and sum(mw[k] for k in keys) <= 0:
            raise ValueError(f"Domain '{domain}' has positive weight but zero total metric weight")

    return dw, mw


def classify_confidence(completeness_pct: float, min_completeness_pct: float = 35.0) -> str:
    if completeness_pct < min_completeness_pct:
        return "INSUFFICIENT"
    if completeness_pct >= 80.0:
        return "HIGH"
    if completeness_pct >= 50.0:
        return "MEDIUM"
    return "LOW"


def normalize_metric_values(
    raw_by_outlet: dict[int, Optional[float]],
    direction: str,
    *,
    iqr_multiplier: float = 1.5,
    min_comparable_outlets: int = 2,
) -> dict[str, Any]:
    """
    Normalizes raw observed/calculated values across comparable outlets to [0, 100].
    Preserves exact raw values; clips only the normalization input via Tukey IQR
    when >= 4 outlets provide values.
    """
    valid_items = [(oid, float(val)) for oid, val in raw_by_outlet.items() if val is not None]
    stats: dict[str, Any] = {
        "valid_count": len(valid_items),
        "raw_min": round(min(v for _, v in valid_items), 4) if valid_items else None,
        "raw_max": round(max(v for _, v in valid_items), 4) if valid_items else None,
        "raw_median": round(median(v for _, v in valid_items), 4) if valid_items else None,
        "iqr_bounds": None,
        "zero_variance": False,
        "insufficient_peers": False,
        "scores": {},
        "outliers": {},
    }

    if len(valid_items) < min_comparable_outlets:
        stats["insufficient_peers"] = True
        for oid in raw_by_outlet:
            stats["scores"][oid] = None
        return stats

    values = [v for _, v in valid_items]
    fences = compute_iqr_bounds(values, multiplier=iqr_multiplier)
    stats["iqr_bounds"] = fences

    clipped: dict[int, float] = {}
    for oid, v in valid_items:
        if fences is not None and fences["iqr"] > 0:
            if v > fences["upper_fence"]:
                stats["outliers"][oid] = "HIGH_OUTLIER"
                clipped[oid] = fences["upper_fence"]
            elif v < fences["lower_fence"]:
                stats["outliers"][oid] = "LOW_OUTLIER"
                clipped[oid] = fences["lower_fence"]
            else:
                clipped[oid] = v
        else:
            clipped[oid] = v

    c_min = min(clipped.values())
    c_max = max(clipped.values())
    span = c_max - c_min

    if span == 0:
        stats["zero_variance"] = True
        for oid in raw_by_outlet:
            stats["scores"][oid] = 50.0 if raw_by_outlet[oid] is not None else None
        return stats

    for oid in raw_by_outlet:
        if oid not in clipped:
            stats["scores"][oid] = None
            continue
        ratio = (clipped[oid] - c_min) / span
        if direction == "lower_is_better":
            ratio = 1.0 - ratio
        stats["scores"][oid] = round(max(0.0, min(100.0, ratio * 100.0)), 2)

    return stats


def score_outlets(
    outlet_metrics: dict[int, dict[str, Any]],
    *,
    domain_weights: Optional[dict[str, float]] = None,
    metric_weights: Optional[dict[str, float]] = None,
    outlier_iqr_multiplier: float = 1.5,
    min_comparable_outlets: int = 2,
    min_completeness_pct: float = 35.0,
    comparable_flags: Optional[dict[int, tuple[bool, Optional[str]]]] = None,
) -> tuple[dict[int, dict[str, Any]], dict[str, dict[str, Any]]]:
    """
    Executes full deterministic cross-outlet scoring.

    Returns:
      - results_by_outlet: {outlet_id: {rank, tier, composite_score, domain scores,
          data_completeness, confidence_level, normalized_scores, missing_metrics, outlier_flags}}
      - metric_stats: {metric_key: normalization metadata & peer distribution}
    """
    dw, mw = validate_weights(domain_weights or {}, metric_weights or {})
    flags = comparable_flags or {oid: (True, None) for oid in outlet_metrics}

    comparable_ids = [oid for oid in outlet_metrics if flags.get(oid, (True, None))[0]]
    total_metric_weight_sum = sum(
        dw[spec["domain"]] * (mw[mk] / sum(mw[k] for k, s in METRIC_SPECS.items() if s["domain"] == spec["domain"]))
        for mk, spec in METRIC_SPECS.items()
        if dw[spec["domain"]] > 0
        and sum(mw[k] for k, s in METRIC_SPECS.items() if s["domain"] == spec["domain"]) > 0
    )

    metric_stats: dict[str, dict[str, Any]] = {}
    for mk, spec in METRIC_SPECS.items():
        raw_map = {
            oid: (
                outlet_metrics[oid].get(mk, {}).get("value")
                if outlet_metrics[oid].get(mk, {}).get("value") is not None
                else None
            )
            for oid in comparable_ids
        }
        metric_stats[mk] = normalize_metric_values(
            raw_map,
            spec["direction"],
            iqr_multiplier=outlier_iqr_multiplier,
            min_comparable_outlets=min_comparable_outlets,
        )

    results: dict[int, dict[str, Any]] = {}
    single_scope = len(comparable_ids) == 1

    for oid, metrics in outlet_metrics.items():
        is_comp, excl_reason = flags.get(oid, (True, None))
        missing: list[dict[str, str]] = []
        outlier_flags: dict[str, str] = {}
        norm_scores: dict[str, Optional[float]] = {}
        available_weight_sum = 0.0

        domain_scores: dict[str, Optional[float]] = {}
        for domain in DEFAULT_DOMAIN_WEIGHTS:
            d_keys = [k for k, s in METRIC_SPECS.items() if s["domain"] == domain]
            d_total_w = sum(mw[k] for k in d_keys)
            w_num = 0.0
            w_den = 0.0
            for mk in d_keys:
                m_entry = metrics.get(mk, {})
                val = m_entry.get("value")
                if val is None:
                    missing.append({
                        "metric_key": mk,
                        "domain": domain,
                        "reason": m_entry.get("reason") or "no_data_in_period",
                    })
                    norm_scores[mk] = None
                    continue
                if d_total_w > 0 and dw[domain] > 0:
                    available_weight_sum += dw[domain] * (mw[mk] / d_total_w)
                if not is_comp or single_scope:
                    norm_scores[mk] = None
                    continue
                ns = metric_stats[mk]["scores"].get(oid)
                norm_scores[mk] = ns
                if oid in metric_stats[mk]["outliers"]:
                    outlier_flags[mk] = metric_stats[mk]["outliers"][oid]
                if ns is not None and mw[mk] > 0:
                    w_num += ns * mw[mk]
                    w_den += mw[mk]
            domain_scores[domain] = round(w_num / w_den, 2) if w_den > 0 else None

        completeness_pct = (
            round((available_weight_sum / total_metric_weight_sum) * 100.0, 2)
            if total_metric_weight_sum > 0
            else 0.0
        )
        confidence = classify_confidence(completeness_pct, min_completeness_pct=min_completeness_pct)

        comp_num = 0.0
        comp_den = 0.0
        for domain, d_weight in dw.items():
            ds = domain_scores.get(domain)
            if ds is not None and d_weight > 0:
                comp_num += ds * d_weight
                comp_den += d_weight
        composite = round(comp_num / comp_den, 2) if comp_den > 0 else None

        results[oid] = {
            "is_comparable": is_comp,
            "exclusion_reason": excl_reason,
            "rank": None,
            "tier": "INSUFFICIENT_DATA",
            "composite_score": composite,
            "financial_score": domain_scores["financial"],
            "operational_score": domain_scores["operational"],
            "marketing_score": domain_scores["marketing"],
            "data_completeness": completeness_pct,
            "confidence_level": confidence,
            "normalized_scores": norm_scores,
            "missing_metrics": missing,
            "outlier_flags": outlier_flags,
        }

    if single_scope:
        only_id = comparable_ids[0]
        results[only_id]["tier"] = "SINGLE_OUTLET_SCOPE"
        results[only_id]["rank"] = None
        results[only_id]["exclusion_reason"] = (
            "Cross-outlet ranking requires at least 2 authorized comparable outlets; showing raw metrics only."
        )
        return results, metric_stats

    ranked_candidates = [
        (oid, r["composite_score"])
        for oid, r in results.items()
        if r["is_comparable"] and r["composite_score"] is not None and r["confidence_level"] != "INSUFFICIENT"
    ]
    ranked_candidates.sort(key=lambda item: (-item[1], item[0]))

    n_ranked = len(ranked_candidates)
    if n_ranked >= 2:
        scores_only = [s for _, s in ranked_candidates]
        med = median(scores_only)
        spread = max(scores_only) - min(scores_only)
        top_cut = max(1, ceil(n_ranked * 0.25))
        for idx, (oid, sc) in enumerate(ranked_candidates, start=1):
            results[oid]["rank"] = idx
            if spread < 5.0:
                results[oid]["tier"] = "AVERAGE"
            elif idx <= top_cut and sc >= med + 5.0:
                results[oid]["tier"] = "LEADER"
            elif (n_ranked - idx + 1) <= top_cut and sc <= med - 5.0:
                results[oid]["tier"] = "LAGGING"
            else:
                results[oid]["tier"] = "AVERAGE"
    elif n_ranked == 1:
        oid, _ = ranked_candidates[0]
        results[oid]["rank"] = 1
        results[oid]["tier"] = "INSUFFICIENT_DATA"
        results[oid]["exclusion_reason"] = "Fewer than 2 outlets met minimum completeness threshold for peer ranking."

    return results, metric_stats
