"""
Agent Capability Registry Adapter (reuses existing `agent_registry` table).

Does NOT create a duplicate registry table. Reads real registered `BaseAgent`
instances from `app.agents.runtime.AGENT_REGISTRY` and live runtime rows from
`AgentRecord`, enriching them with orchestration contracts (task types,
input/output schemas, priority, version, concurrency limits).
"""
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.agents.runtime import AGENT_REGISTRY, ensure_agents_seeded
from app.models.agents import AgentRecord

ORCHESTRATION_AGENT_SPECS: dict[str, dict[str, Any]] = {
    "outlet_performance": {
        "version": "1.1.0",
        "supported_task_types": ("outlet_analysis", "revenue_check", "health_scoring"),
        "input_requirements": {"optional": ("outlet_id", "lookback_days")},
        "output_contract": {"required": ("agent_key", "task_key", "result_kind", "summary", "status", "data_timestamp")},
        "domain_priority": 80,
        "max_concurrent_tasks": 2,
        "mutates_business_state": False,
    },
    "inventory": {
        "version": "1.1.0",
        "supported_task_types": ("inventory_analysis", "stockout_check", "demand_forecast", "expiry_check"),
        "input_requirements": {"optional": ("outlet_id", "horizon_days")},
        "output_contract": {"required": ("agent_key", "task_key", "result_kind", "summary", "status", "data_timestamp")},
        "domain_priority": 90,
        "max_concurrent_tasks": 2,
        "mutates_business_state": False,
    },
    "workforce": {
        "version": "1.0.0",
        "supported_task_types": ("workforce_analysis", "attendance_check", "attrition_check"),
        "input_requirements": {"optional": ("outlet_id",)},
        "output_contract": {"required": ("agent_key", "task_key", "result_kind", "summary", "status", "data_timestamp")},
        "domain_priority": 70,
        "max_concurrent_tasks": 2,
        "mutates_business_state": False,
    },
    "marketing": {
        "version": "1.0.0",
        "supported_task_types": ("marketing_analysis", "campaign_roi_check", "budget_review"),
        "input_requirements": {"optional": ("outlet_id",)},
        "output_contract": {"required": ("agent_key", "task_key", "result_kind", "summary", "status", "data_timestamp")},
        "domain_priority": 65,
        "max_concurrent_tasks": 2,
        "mutates_business_state": False,
    },
    "audit": {
        "version": "1.0.0",
        "supported_task_types": ("audit_analysis", "compliance_check", "fraud_risk_check"),
        "input_requirements": {"optional": ("outlet_id",)},
        "output_contract": {"required": ("agent_key", "task_key", "result_kind", "summary", "status", "data_timestamp")},
        "domain_priority": 95,
        "max_concurrent_tasks": 2,
        "mutates_business_state": False,
    },
    "intelligence_orchestrator": {
        "version": "1.1.0",
        "supported_task_types": ("cross_domain_synthesis", "risk_prioritization", "correlation_analysis"),
        "input_requirements": {"optional": ("outlet_id", "upstream_results")},
        "output_contract": {"required": ("agent_key", "task_key", "result_kind", "summary", "status", "data_timestamp")},
        "domain_priority": 85,
        "max_concurrent_tasks": 1,
        "mutates_business_state": False,
    },
    "notification_action": {
        "version": "1.0.0",
        "supported_task_types": ("proposal_routing", "escalation_check"),
        "input_requirements": {"optional": ("outlet_id",)},
        "output_contract": {"required": ("agent_key", "task_key", "result_kind", "summary", "status", "data_timestamp")},
        "domain_priority": 60,
        "max_concurrent_tasks": 1,
        "mutates_business_state": False,  # Read-only in Phase 7.1 orchestration boundary
    },
}


def list_orchestration_agents(db: Session) -> list[dict[str, Any]]:
    """Returns enriched metadata for all real registered agents."""
    ensure_agents_seeded(db)
    order = list(AGENT_REGISTRY.keys())
    rows = db.query(AgentRecord).all()
    rows.sort(key=lambda r: order.index(r.key) if r.key in order else 999)
    out: list[dict[str, Any]] = []
    for rec in rows:
        if rec.key not in AGENT_REGISTRY:
            continue
        spec = ORCHESTRATION_AGENT_SPECS.get(rec.key, {})
        availability = "unavailable" if not rec.is_enabled else ("busy" if rec.status == "running" else "available")
        out.append({
            "key": rec.key,
            "name": rec.name,
            "responsibility": rec.responsibility,
            "analysis_method": rec.analysis_method,
            "version": spec.get("version", "1.0.0"),
            "capabilities": list(rec.capabilities_json or AGENT_REGISTRY[rec.key].capabilities),
            "supported_task_types": list(spec.get("supported_task_types", ())),
            "input_requirements": spec.get("input_requirements", {"optional": ("outlet_id",)}),
            "output_contract": spec.get("output_contract", {}),
            "domain_priority": int(spec.get("domain_priority", 50)),
            "is_enabled": bool(rec.is_enabled),
            "status": "disabled" if not rec.is_enabled else rec.status,
            "availability": availability,
            "health": rec.health,
            "execution_limits": {
                "timeout_seconds": int(rec.timeout_seconds or 30),
                "max_retries": int(rec.max_retries if rec.max_retries is not None else 2),
                "max_concurrent_tasks": int(spec.get("max_concurrent_tasks", 1)),
            },
            "mutates_business_state": bool(spec.get("mutates_business_state", False)),
            "last_run_at": rec.last_run_at.isoformat() if rec.last_run_at else None,
            "total_runs": int(rec.total_runs or 0),
            "successful_runs": int(rec.successful_runs or 0),
            "failed_runs": int(rec.failed_runs or 0),
        })
    return out


def get_orchestration_agent(db: Session, agent_key: str) -> Optional[dict[str, Any]]:
    for a in list_orchestration_agents(db):
        if a["key"] == agent_key:
            return a
    return None


def find_agent_for_capability_or_type(
    db: Session,
    *,
    task_type: Optional[str] = None,
    required_capabilities: Optional[list[str]] = None,
    preferred_agent_key: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Deterministically selects an enabled, governance-permitted registered agent matching constraints."""
    from app.services.governance_eval.lifecycle import is_agent_governance_allowed

    agents = list_orchestration_agents(db)
    req_caps = set(required_capabilities or [])

    if preferred_agent_key:
        for a in agents:
            if a["key"] == preferred_agent_key:
                if not a["is_enabled"]:
                    return None
                if req_caps and not req_caps.issubset(set(a["capabilities"])):
                    return None
                gov_ok, _ = is_agent_governance_allowed(db, a["key"], required_capabilities=list(req_caps))
                if not gov_ok:
                    return None
                return a
        return None

    candidates = []
    for a in agents:
        if not a["is_enabled"]:
            continue
        if task_type and task_type not in a["supported_task_types"]:
            continue
        if req_caps and not req_caps.issubset(set(a["capabilities"])):
            continue
        gov_ok, _ = is_agent_governance_allowed(db, a["key"], required_capabilities=list(req_caps))
        if not gov_ok:
            continue
        candidates.append(a)
    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item["domain_priority"], item["key"]))
    return candidates[0]
