"""
Deterministic Task Planner (with clean PlannerInterface for future LLM planners).

Builds an explicit, validated DAG execution plan using only real registered
and enabled agents from `agent_registry`. Never requires an LLM at runtime.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.services.orchestration.dependencies import DependencyGraphError, build_execution_waves
from app.services.orchestration.registry import find_agent_for_capability_or_type

MAX_TASKS_PER_RUN = 12
MAX_CONCURRENCY_CAP = 5
MAX_RETRIES_CAP = 3
MAX_TIMEOUT_CAP = 120


class PlanningError(ValueError):
    """Raised when a deterministic execution plan cannot be constructed safely."""


@dataclass
class PlannedTaskSpec:
    task_key: str
    title: str
    task_type: str
    assigned_agent_key: str
    outlet_id: Optional[int]
    priority: int
    execution_order: int
    inputs: dict[str, Any] = field(default_factory=dict)
    required_capabilities: list[str] = field(default_factory=list)
    depends_on: list[tuple[str, str]] = field(default_factory=list)  # (task_key, dep_type)
    timeout_seconds: int = 30
    max_retries: int = 2


@dataclass
class ExecutionPlan:
    tasks: list[PlannedTaskSpec]
    waves: list[list[str]]
    planner_type: str = "deterministic"
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "planner_type": self.planner_type,
            "total_tasks": len(self.tasks),
            "waves": self.waves,
            "notes": self.notes,
            "tasks": [
                {
                    "task_key": t.task_key,
                    "title": t.title,
                    "task_type": t.task_type,
                    "assigned_agent_key": t.assigned_agent_key,
                    "outlet_id": t.outlet_id,
                    "priority": t.priority,
                    "execution_order": t.execution_order,
                    "required_capabilities": t.required_capabilities,
                    "depends_on": [{"task_key": d, "type": dt} for d, dt in t.depends_on],
                    "timeout_seconds": t.timeout_seconds,
                    "max_retries": t.max_retries,
                }
                for t in self.tasks
            ],
        }


class PlannerInterface(ABC):
    """Abstract planner interface allowing future LLM-assisted planners."""

    @abstractmethod
    def build_plan(
        self,
        db: Session,
        *,
        objective: str,
        outlet_id: Optional[int],
        requested_tasks: Optional[list[dict[str, Any]]] = None,
        default_timeout_seconds: int = 30,
        max_retries: int = 2,
    ) -> ExecutionPlan:
        ...


def _default_task_specs_for_objective(objective: str) -> list[dict[str, Any]]:
    """Deterministically derives multi-agent task specs from the objective text."""
    text = (objective or "").lower()
    specs: list[dict[str, Any]] = []

    want_outlet = any(k in text for k in ("outlet", "sales", "revenue", "performance", "health", "full", "comprehensive", "overall"))
    want_inventory = any(k in text for k in ("inventory", "stock", "stockout", "demand", "forecast", "expiry", "reorder", "full", "comprehensive", "overall"))
    want_marketing = any(k in text for k in ("marketing", "campaign", "roi", "promo", "budget", "full", "comprehensive", "overall"))
    want_workforce = any(k in text for k in ("staff", "workforce", "attendance", "attrition", "shift", "full", "comprehensive", "overall"))
    want_audit = any(k in text for k in ("audit", "compliance", "risk", "fraud", "full", "comprehensive", "overall"))

    # Default comprehensive read-only assessment when objective is broad
    if not any((want_outlet, want_inventory, want_marketing, want_workforce, want_audit)):
        want_outlet = want_inventory = want_marketing = want_audit = True

    if want_outlet:
        specs.append({
            "task_key": "outlet_check",
            "title": "Outlet Performance & Health Assessment",
            "task_type": "outlet_analysis",
            "agent_key": "outlet_performance",
            "priority": 80,
            "required_capabilities": ["health_scoring"],
        })
    if want_inventory:
        specs.append({
            "task_key": "inventory_check",
            "title": "Inventory Stock & Demand Forecast Check",
            "task_type": "inventory_analysis",
            "agent_key": "inventory",
            "priority": 90,
            "required_capabilities": ["stockout_detection", "demand_forecasting"],
        })
    if want_workforce:
        specs.append({
            "task_key": "workforce_check",
            "title": "Workforce Attendance & Attrition Review",
            "task_type": "workforce_analysis",
            "agent_key": "workforce",
            "priority": 70,
            "required_capabilities": ["attendance_monitoring"],
        })
    if want_marketing:
        specs.append({
            "task_key": "marketing_check",
            "title": "Marketing Campaign ROI & Budget Check",
            "task_type": "marketing_analysis",
            "agent_key": "marketing",
            "priority": 65,
            "required_capabilities": ["roi_monitoring"],
        })
    if want_audit:
        specs.append({
            "task_key": "audit_check",
            "title": "Audit & Compliance Risk Review",
            "task_type": "audit_analysis",
            "agent_key": "audit",
            "priority": 95,
            "required_capabilities": ["overdue_audit_detection"],
        })

    # Always add a downstream cross-domain synthesis task depending on wave-0 checks
    upstream_keys = [s["task_key"] for s in specs]
    if len(upstream_keys) >= 2:
        specs.append({
            "task_key": "cross_domain_synthesis",
            "title": "Cross-Domain Correlation & Risk Prioritization",
            "task_type": "cross_domain_synthesis",
            "agent_key": "intelligence_orchestrator",
            "priority": 85,
            "required_capabilities": ["cross_agent_correlation"],
            "depends_on": [{"task_key": k, "type": "required"} for k in upstream_keys],
        })
    return specs


class DeterministicTaskPlanner(PlannerInterface):
    """Rule-based deterministic planner producing validated DAG waves."""

    def build_plan(
        self,
        db: Session,
        *,
        objective: str,
        outlet_id: Optional[int],
        requested_tasks: Optional[list[dict[str, Any]]] = None,
        default_timeout_seconds: int = 30,
        max_retries: int = 2,
    ) -> ExecutionPlan:
        raw_tasks = requested_tasks if requested_tasks else _default_task_specs_for_objective(objective)
        if not raw_tasks:
            raise PlanningError("No tasks could be planned for this objective.")
        if len(raw_tasks) > MAX_TASKS_PER_RUN:
            raise PlanningError(f"Task count ({len(raw_tasks)}) exceeds max limit ({MAX_TASKS_PER_RUN}).")

        seen_keys: set[str] = set()
        planned_items: list[tuple[dict[str, Any], dict[str, Any], list[tuple[str, str]]]] = []
        edges: list[tuple[str, str]] = []
        notes: list[str] = []

        if not requested_tasks:
            notes.append("Generated deterministically from objective keywords using enabled registered agents.")

        for idx, spec in enumerate(raw_tasks):
            t_key = str(spec.get("task_key") or f"task_{idx + 1}").strip()
            if not t_key:
                raise PlanningError(f"Task at index {idx} has empty task_key.")
            if t_key in seen_keys:
                raise PlanningError(f"Duplicate task_key '{t_key}' in execution plan.")
            seen_keys.add(t_key)

            task_type = str(spec.get("task_type") or "outlet_analysis").strip()
            req_caps = list(spec.get("required_capabilities") or [])
            preferred_agent = spec.get("agent_key")

            agent_meta = find_agent_for_capability_or_type(
                db,
                task_type=None if preferred_agent else task_type,
                required_capabilities=req_caps,
                preferred_agent_key=preferred_agent,
            )
            if agent_meta is None:
                # If default auto-plan picked a disabled agent, skip gracefully with note
                if not requested_tasks and preferred_agent:
                    notes.append(f"Skipped disabled/unavailable agent '{preferred_agent}' for task '{t_key}'.")
                    continue
                raise PlanningError(
                    f"No enabled registered agent satisfies task '{t_key}' "
                    f"(agent={preferred_agent}, task_type={task_type}, capabilities={req_caps})."
                )

            raw_deps = spec.get("depends_on") or []
            norm_deps: list[tuple[str, str]] = []
            for d in raw_deps:
                if isinstance(d, str):
                    dep_key, dep_type = d.strip(), "required"
                elif isinstance(d, dict):
                    dep_key = str(d.get("task_key", "")).strip()
                    dep_type = str(d.get("type", "required")).strip().lower()
                else:
                    raise PlanningError(f"Invalid dependency specification on task '{t_key}'.")
                if dep_type not in ("required", "sequential", "optional"):
                    raise PlanningError(f"Invalid dependency type '{dep_type}' on task '{t_key}'.")
                norm_deps.append((dep_key, dep_type))
                edges.append((t_key, dep_key))

            planned_items.append((spec, agent_meta, norm_deps))

        if not planned_items:
            raise PlanningError("All eligible agents are disabled or unavailable.")

        active_keys = {spec["task_key"] if spec.get("task_key") else f"task_{i+1}" for i, (spec, _, _) in enumerate(planned_items)}
        # Prune auto-plan optional references if an agent was skipped
        filtered_edges: list[tuple[str, str]] = []
        cleaned_items: list[tuple[dict[str, Any], dict[str, Any], list[tuple[str, str]]]] = []
        for spec, agent_meta, norm_deps in planned_items:
            t_key = str(spec.get("task_key")).strip()
            if not requested_tasks:
                kept = [(dk, dt) for dk, dt in norm_deps if dk in active_keys]
            else:
                kept = norm_deps
            for dk, _ in kept:
                filtered_edges.append((t_key, dk))
            cleaned_items.append((spec, agent_meta, kept))

        try:
            levels, waves = build_execution_waves(active_keys, filtered_edges)
        except DependencyGraphError as exc:
            raise PlanningError(str(exc)) from exc

        final_tasks: list[PlannedTaskSpec] = []
        for spec, agent_meta, kept_deps in cleaned_items:
            t_key = str(spec.get("task_key")).strip()
            eff_timeout = min(
                MAX_TIMEOUT_CAP,
                max(1, int(spec.get("timeout_seconds") or agent_meta["execution_limits"]["timeout_seconds"] or default_timeout_seconds)),
            )
            eff_retries = min(
                MAX_RETRIES_CAP,
                max(0, int(spec.get("max_retries") if spec.get("max_retries") is not None else min(max_retries, agent_meta["execution_limits"]["max_retries"]))),
            )
            final_tasks.append(
                PlannedTaskSpec(
                    task_key=t_key,
                    title=str(spec.get("title") or t_key)[:200],
                    task_type=str(spec.get("task_type") or "analysis")[:60],
                    assigned_agent_key=agent_meta["key"],
                    outlet_id=spec.get("outlet_id") if spec.get("outlet_id") is not None else outlet_id,
                    priority=max(1, min(100, int(spec.get("priority", agent_meta["domain_priority"])))),
                    execution_order=levels[t_key],
                    inputs=dict(spec.get("inputs") or {}),
                    required_capabilities=list(spec.get("required_capabilities") or []),
                    depends_on=kept_deps,
                    timeout_seconds=eff_timeout,
                    max_retries=eff_retries,
                )
            )

        final_tasks.sort(key=lambda t: (t.execution_order, -t.priority, t.task_key))
        return ExecutionPlan(tasks=final_tasks, waves=waves, planner_type="deterministic", notes=notes)
