from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

POLICY_VERSION = "policy-v1"
ALLOWED_SIMULATIONS = frozenset({"notify_owner"})


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    action_name: str
    policy_version: str
    decision: str
    reason: str
    preconditions: tuple[str, ...]
    postconditions: tuple[str, ...]
    approval_required: bool
    live_execution_enabled: bool


class PolicyDenied(ValueError):
    """Raised when a requested action does not satisfy deterministic policy."""


def evaluate_simulation(incident: Mapping[str, Any], action_name: str) -> PolicyDecision:
    """Evaluate a bounded simulation; this policy never authorizes live execution."""
    if action_name not in ALLOWED_SIMULATIONS:
        raise PolicyDenied("Only the notify_owner simulation is allowlisted")
    try:
        incident_status = incident["status"]
    except (KeyError, IndexError, TypeError):
        incident_status = None
    if incident_status != "open":
        raise PolicyDenied("A simulation requires an open incident")

    return PolicyDecision(
        allowed=True,
        action_name=action_name,
        policy_version=POLICY_VERSION,
        decision="simulate_only",
        reason="The action is allowlisted for simulation, but no live adapter is enabled.",
        preconditions=(
            "incident_exists",
            "incident_is_open",
            "action_is_allowlisted",
            "live_execution_disabled",
        ),
        postconditions=(
            "simulation_recorded",
            "no_external_side_effect",
        ),
        approval_required=False,
        live_execution_enabled=False,
    )
