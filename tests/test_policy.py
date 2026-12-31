from __future__ import annotations

import pytest

from api_steward.policy import POLICY_VERSION, PolicyDenied, evaluate_simulation


def test_allowlisted_action_is_simulation_only_with_explicit_preconditions():
    decision = evaluate_simulation({"status": "open"}, "notify_owner")

    assert decision.allowed is True
    assert decision.policy_version == POLICY_VERSION
    assert decision.decision == "simulate_only"
    assert decision.live_execution_enabled is False
    assert decision.approval_required is False
    assert "incident_is_open" in decision.preconditions
    assert "no_external_side_effect" in decision.postconditions


def test_unknown_action_is_not_allowlisted():
    with pytest.raises(PolicyDenied, match="allowlisted"):
        evaluate_simulation({"status": "open"}, "restart_service")


def test_closed_incident_cannot_receive_a_simulation():
    with pytest.raises(PolicyDenied, match="open incident"):
        evaluate_simulation({"status": "resolved"}, "notify_owner")
