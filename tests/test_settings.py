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



def test_operator_access_token_requires_a_long_ascii_secret():
    with pytest.raises(ValueError, match="at least 32 ASCII characters"):
        Settings(operator_access_token="short")

    with pytest.raises(ValueError, match="at least 32 ASCII characters"):
        Settings(operator_access_token="é" * 40)

    config = Settings(operator_access_token="operator-secret-0123456789abcdef-012345")
    assert config.operator_access_token.startswith("operator-secret")

def test_operator_access_token_must_differ_from_service_ingestion_tokens():
    shared_token = "shared-secret-0123456789abcdef-012345"
    with pytest.raises(ValueError, match="distinct from all service-ingestion"):
        Settings(
            operator_access_token=shared_token,
            service_ingest_tokens={"orders-api": shared_token},
        )



@pytest.mark.parametrize("ttl", [0, 299, 86401])
def test_operator_session_ttl_rejects_out_of_range_values(ttl):
    with pytest.raises(ValueError, match="SESSION_TTL_SECONDS"):
        Settings(operator_session_ttl_seconds=ttl)



@pytest.mark.parametrize("value", [0, -1, 101])
def test_operator_login_max_failures_rejects_out_of_range_values(value):
    with pytest.raises(ValueError, match="OPERATOR_LOGIN_MAX_FAILURES"):
        Settings(operator_login_max_failures=value)


@pytest.mark.parametrize("value", [0, 59, 86401])
def test_operator_login_window_rejects_out_of_range_values(value):
    with pytest.raises(ValueError, match="OPERATOR_LOGIN_WINDOW_SECONDS"):
        Settings(operator_login_window_seconds=value)



def test_operator_cookie_secure_setting_can_be_enabled_explicitly():
    config = Settings(operator_cookie_secure=True)
    assert config.operator_cookie_secure is True


def test_bootstrap_username_can_remain_after_removing_password():
    config = Settings(
        bootstrap_admin_username="first.admin",
        bootstrap_admin_password="",
    )
    assert config.bootstrap_admin_username == "first.admin"
    assert config.bootstrap_admin_password == ""


def test_bootstrap_password_requires_a_valid_username_and_minimum_length():
    with pytest.raises(ValueError, match="USERNAME is required"):
        Settings(bootstrap_admin_username="", bootstrap_admin_password="long-enough-password")
    with pytest.raises(ValueError, match="12-1024 characters"):
        Settings(bootstrap_admin_username="first.admin", bootstrap_admin_password="short")
