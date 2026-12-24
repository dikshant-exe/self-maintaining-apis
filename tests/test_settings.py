from __future__ import annotations

import math

import pytest

from api_steward.settings import Settings


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, 0, -1])
def test_p95_latency_threshold_must_be_finite_and_positive(value):
    with pytest.raises(ValueError, match="finite positive"):
        Settings(p95_latency_threshold_ms=value)


def test_p95_latency_threshold_accepts_finite_positive_value():
    config = Settings(p95_latency_threshold_ms=1250.5)
    assert config.p95_latency_threshold_ms == 1250.5


@pytest.mark.parametrize(
    "field,value",
    [
        ("event_retention_days", 0),
        ("resolved_incident_retention_days", 0),
        ("dry_run_retention_days", 0),
        ("retention_cleanup_interval_seconds", 59),
        ("retention_cleanup_interval_seconds", 86401),
    ],
)
def test_retention_settings_reject_out_of_range_values(field, value):
    with pytest.raises(ValueError):
        Settings(**{field: value})


def test_retention_settings_accept_valid_defaults():
    config = Settings(
        event_retention_days=30,
        resolved_incident_retention_days=90,
        dry_run_retention_days=180,
        retention_cleanup_interval_seconds=3600,
    )
    assert config.event_retention_days == 30
    assert config.resolved_incident_retention_days == 90
    assert config.dry_run_retention_days == 180



def test_event_retention_must_cover_the_configured_slo_window():
    with pytest.raises(ValueError, match="at least SLO_WINDOW_DAYS"):
        Settings(slo_window_days=90, event_retention_days=30)

    config = Settings(slo_window_days=90, event_retention_days=90)
    assert config.event_retention_days >= config.slo_window_days



@pytest.mark.parametrize("value", [0, -1, 50_001])
def test_route_cardinality_setting_rejects_out_of_range_values(value):
    with pytest.raises(ValueError, match="MAX_ROUTES_PER_SERVICE"):
        Settings(max_routes_per_service=value)



@pytest.mark.parametrize("value", [0, -1, 50_001])
def test_route_cardinality_setting_rejects_out_of_range_values(value):
    with pytest.raises(ValueError, match="MAX_ROUTES_PER_SERVICE"):
        Settings(max_routes_per_service=value)
