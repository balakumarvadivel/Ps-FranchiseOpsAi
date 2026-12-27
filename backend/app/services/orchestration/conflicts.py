"""
Deterministic Conflict Detector & Resolver.

Detects incompatible recommendations/signals across validated agent results.
Never blindly averages incompatible signals. Resolves deterministically only
when evidence quality, freshness, capability priority, and calibrated
confidence produce a clear margin; otherwise marks `NEEDS_HUMAN_REVIEW` and
preserves every original agent result verbatim.
"""
import uuid
from datetime import datetime, timezone
from typing import Any

from app.models.orchestration import OrchestrationConflict, OrchestrationResult
from app.services.orchestration.registry import ORCHESTRATION_AGENT_SPECS

# Incompatible `(direction_a, direction_b)` pairs (symmetric)
INCOMPATIBLE_SIGNAL_RULES: list[tuple[frozenset[str], str, str]] = [
    (
        frozenset({"reduce_stock", "demand_up"}),
        "inventory_demand_contradiction",
        "Stock reduction conflicts with rising demand forecast",
    ),
    (
        frozenset({"reduce_stock", "stockout_risk"}),
        "inventory_stockout_contradiction",
        "Stock reduction conflicts with reported stockout risk",
    ),
    (
        frozenset({"reduce_stock", "increase_stock"}),
        "inventory_direction_conflict",
        "Agents issued opposing inventory adjustment directions",
    ),
    (
        frozenset({"promote", "stockout_risk"}),
        "promotion_vs_stockout_conflict",
        "Demand promotion conflicts with active stockout risk",
    ),
    (
        frozenset({"increase_stock", "demand_down"}),
        "overstock_risk_conflict",
        "Stock increase recommendation conflicts with declining demand signal",
    ),
    (
        frozenset({"healthy", "escalate"}),
        "health_vs_escalation_conflict",
        "Healthy assessment conflicts with escalation signal",
    ),
]

# Minimum score advantage required to auto-resolve without human review
AUTO_RESOLVE_MARGIN = 18.0


def _score_result(res: OrchestrationResult, now: datetime) -> tuple[float, dict[str, float]]:
    """Computes transparent deterministic ranking score for conflict resolution."""
    evidence_count = len(res.evidence_refs_json or [])
    evidence_score = min(30.0, evidence_count * 10.0)

    ts = res.data_timestamp
    if ts is not None and ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    age_hours = max(0.0, (now - ts).total_seconds() / 3600.0) if ts else 72.0
    if age_hours <= 1:
        freshness_score = 25.0
    elif age_hours <= 24:
        freshness_score = 20.0
    elif age_hours <= 72:
        freshness_score = 12.0
    else:
        freshness_score = 4.0

    spec = ORCHESTRATION_AGENT_SPECS.get(res.agent_key, {})
    priority_score = float(spec.get("domain_priority", 50)) * 0.25  # max ~24

    conf_val = float(res.confidence) if res.confidence is not None else 0.0
    confidence_score = conf_val * 0.20  # max 20 (only when calibrated/present)

    total = round(evidence_score + freshness_score + priority_score + confidence_score, 2)
    return total, {
        "evidence_quality": round(evidence_score, 2),
        "data_freshness": round(freshness_score, 2),
        "capability_priority": round(priority_score, 2),
        "confidence_contribution": round(confidence_score, 2),
        "total": total,
    }


# Meta-agents (synthesizer / proposal router) summarize upstream signals rather
# than emitting independent domain-peer observations, so comparing their
# aggregate `escalate` against an unrelated domain's `healthy` creates false
# contradictions. Only domain-peer results are checked pairwise.
META_ORCHESTRATION_AGENTS: frozenset[str] = frozenset({
    "intelligence_orchestrator",
    "notification_action",
})


def detect_and_resolve_conflicts(
    run_id: int,
    outlet_id: int | None,
    valid_results: list[OrchestrationResult],
) -> list[OrchestrationConflict]:
    """
    Scans pairs of VALID results for opposing signals within the same outlet
    scope and returns `OrchestrationConflict` objects (not yet committed).
    """
    now = datetime.now(timezone.utc)
    conflicts: list[OrchestrationConflict] = []
    seen_pairs: set[tuple[str, str, str]] = set()

    for i in range(len(valid_results)):
        for j in range(i + 1, len(valid_results)):
            r1 = valid_results[i]
            r2 = valid_results[j]
            if r1.agent_key == r2.agent_key:
                continue
            if r1.agent_key in META_ORCHESTRATION_AGENTS or r2.agent_key in META_ORCHESTRATION_AGENTS:
                continue
            # Only compare signals sharing scope (same outlet or either network-wide)
            if r1.outlet_id is not None and r2.outlet_id is not None and r1.outlet_id != r2.outlet_id:
                continue

            pair_dirs = frozenset({r1.signal_direction, r2.signal_direction})
            for rule_dirs, c_type, c_title in INCOMPATIBLE_SIGNAL_RULES:
                if pair_dirs != rule_dirs:
                    continue
                dedup = (min(r1.result_uid, r2.result_uid), max(r1.result_uid, r2.result_uid), c_type)
                if dedup in seen_pairs:
                    continue
                seen_pairs.add(dedup)

                s1, b1 = _score_result(r1, now)
                s2, b2 = _score_result(r2, now)
                margin = round(abs(s1 - s2), 2)

                # Safety bias: stockout/escalation conflicts with promotions or stock reduction
                # always escalate to human review unless overwhelming factual margin exists.
                high_stakes = c_type in (
                    "inventory_demand_contradiction",
                    "inventory_stockout_contradiction",
                    "inventory_direction_conflict",
                    "promotion_vs_stockout_conflict",
                )
                effective_threshold = 28.0 if high_stakes else AUTO_RESOLVE_MARGIN

                if margin >= effective_threshold:
                    winner, loser = (r1, r2) if s1 >= s2 else (r2, r1)
                    wb, lb = (b1, b2) if s1 >= s2 else (b2, b1)
                    status = "RESOLVED"
                    requires_human = False
                    winning_uid = winner.result_uid
                    strategy = "deterministic_evidence_priority"
                    explanation = (
                        f"Resolved in favor of '{winner.agent_key}' ({wb['total']}) over "
                        f"'{loser.agent_key}' ({lb['total']}) with margin {margin} >= {effective_threshold}. "
                        f"Breakdown winner={wb}, other={lb}. Original results preserved."
                    )
                    resolved_at = now
                else:
                    status = "NEEDS_HUMAN_REVIEW"
                    requires_human = True
                    winning_uid = None
                    strategy = "escalate_to_human_review"
                    explanation = (
                        f"Cannot safely auto-resolve '{r1.agent_key}' ({b1['total']}, signal={r1.signal_direction}) "
                        f"vs '{r2.agent_key}' ({b2['total']}, signal={r2.signal_direction}); "
                        f"margin {margin} < threshold {effective_threshold}. "
                        f"Escalated to NEEDS_HUMAN_REVIEW with all original results preserved."
                    )
                    resolved_at = None

                conflicts.append(
                    OrchestrationConflict(
                        conflict_uid=uuid.uuid4().hex,
                        run_id=run_id,
                        outlet_id=r1.outlet_id if r1.outlet_id is not None else (r2.outlet_id if r2.outlet_id is not None else outlet_id),
                        conflict_type=c_type,
                        severity="high" if high_stakes else "medium",
                        status=status,
                        title=c_title,
                        description=(
                            f"{r1.agent_key} reported '{r1.signal_direction}' ({r1.summary}) "
                            f"while {r2.agent_key} reported '{r2.signal_direction}' ({r2.summary})."
                        ),
                        involved_agents_json=sorted({r1.agent_key, r2.agent_key}),
                        involved_result_uids_json=[r1.result_uid, r2.result_uid],
                        resolution_strategy=strategy,
                        resolution_explanation=explanation,
                        winning_result_uid=winning_uid,
                        requires_human_review=requires_human,
                        resolved_at=resolved_at,
                    )
                )
    return conflicts
