"""
Task Dependency DAG Manager (Kahn's algorithm topological wave ordering).

Rejects circular dependencies, self-dependencies, and unknown references
before any task executes. Computes parallelizable execution waves.
"""
from collections import defaultdict, deque
from typing import Iterable


class DependencyGraphError(ValueError):
    """Raised on invalid, missing, self-referencing, or circular DAG edges."""


def build_execution_waves(
    task_keys: Iterable[str],
    edges: Iterable[tuple[str, str]],
) -> tuple[dict[str, int], list[list[str]]]:
    """
    Validates a task DAG and computes topological waves.

    Args:
        task_keys: unique task identifiers in the run.
        edges: iterable of `(task_key, depends_on_task_key)` tuples.

    Returns:
        (level_by_task, waves) where `level_by_task[k]` is the 0-based wave
        index and `waves[i]` is the deterministically sorted list of tasks
        eligible to run in parallel in wave `i`.
    """
    nodes = sorted(set(task_keys))
    node_set = set(nodes)
    if not nodes:
        raise DependencyGraphError("Execution plan must contain at least one task.")

    adj: dict[str, set[str]] = defaultdict(set)
    indegree: dict[str, int] = {k: 0 for k in nodes}
    seen_edges: set[tuple[str, str]] = set()

    for task_key, dep_key in edges:
        if task_key not in node_set:
            raise DependencyGraphError(f"Dependency references unknown task '{task_key}'.")
        if dep_key not in node_set:
            raise DependencyGraphError(f"Task '{task_key}' depends on unknown task '{dep_key}'.")
        if task_key == dep_key:
            raise DependencyGraphError(f"Circular self-dependency detected on task '{task_key}'.")
        pair = (task_key, dep_key)
        if pair in seen_edges:
            continue
        seen_edges.add(pair)
        adj[dep_key].add(task_key)
        indegree[task_key] += 1

    queue = deque(sorted(k for k, deg in indegree.items() if deg == 0))
    level_by_task: dict[str, int] = {}
    waves: list[list[str]] = []
    visited = 0

    while queue:
        current_wave = sorted(queue)
        queue.clear()
        wave_idx = len(waves)
        waves.append(current_wave)
        next_ready: list[str] = []
        for node in current_wave:
            level_by_task[node] = wave_idx
            visited += 1
            for child in sorted(adj.get(node, ())):
                indegree[child] -= 1
                if indegree[child] == 0:
                    next_ready.append(child)
        for nxt in sorted(next_ready):
            queue.append(nxt)

    if visited != len(nodes):
        remaining = sorted(k for k in nodes if k not in level_by_task)
        raise DependencyGraphError(
            f"Circular dependency detected among tasks: {', '.join(remaining)}."
        )

    return level_by_task, waves


def evaluate_task_readiness(
    deps: list[tuple[str, str]],
    status_by_task_key: dict[str, str],
) -> tuple[bool, list[str]]:
    """
    Checks whether a task's prerequisites allow execution.

    Args:
        deps: list of `(depends_on_task_key, dependency_type)` where
              `dependency_type` is `required`, `sequential`, or `optional`.
        status_by_task_key: current status map of all tasks in the run.

    Returns:
        `(can_run, failed_required_deps)`.
    """
    failed_required: list[str] = []
    for dep_key, dep_type in deps:
        st = status_by_task_key.get(dep_key, "PENDING")
        if st in ("PENDING", "READY", "RUNNING"):
            return False, []
        if dep_type in ("required", "sequential") and st != "SUCCEEDED":
            failed_required.append(dep_key)
    return len(failed_required) == 0, failed_required
