"""
Explicit 11-state delegation lifecycle and transition enforcement.
"""
DELEGATION_STATES: frozenset[str] = frozenset({
    "CREATED",
    "REQUESTED",
    "ACCEPTED",
    "RUNNING",
    "FINDINGS_SUBMITTED",
    "VALIDATING",
    "COMPLETED",
    "REJECTED",
    "FAILED",
    "TIMED_OUT",
    "CANCELLED",
})

TERMINAL_DELEGATION_STATES: frozenset[str] = frozenset({
    "COMPLETED",
    "REJECTED",
    "FAILED",
    "TIMED_OUT",
    "CANCELLED",
})

ALLOWED_DELEGATION_TRANSITIONS: dict[str, frozenset[str]] = {
    "CREATED": frozenset({"REQUESTED", "REJECTED", "CANCELLED"}),
    "REQUESTED": frozenset({"ACCEPTED", "REJECTED", "CANCELLED"}),
    "ACCEPTED": frozenset({"RUNNING", "FINDINGS_SUBMITTED", "FAILED", "TIMED_OUT", "CANCELLED"}),
    "RUNNING": frozenset({"FINDINGS_SUBMITTED", "VALIDATING", "FAILED", "TIMED_OUT", "CANCELLED"}),
    "FINDINGS_SUBMITTED": frozenset({"VALIDATING", "COMPLETED", "FAILED", "CANCELLED"}),
    "VALIDATING": frozenset({"COMPLETED", "FAILED", "CANCELLED"}),
    "COMPLETED": frozenset(),
    "REJECTED": frozenset(),
    "FAILED": frozenset(),
    "TIMED_OUT": frozenset(),
    "CANCELLED": frozenset(),
}


class DelegationLifecycleError(ValueError):
    """Raised on illegal delegation state transitions."""


def validate_delegation_transition(current: str, target: str) -> None:
    if target not in DELEGATION_STATES:
        raise DelegationLifecycleError(f"Unknown delegation state '{target}'.")
    if target not in ALLOWED_DELEGATION_TRANSITIONS.get(current, frozenset()):
        raise DelegationLifecycleError(
            f"Illegal delegation transition: '{current}' -> '{target}'."
        )
