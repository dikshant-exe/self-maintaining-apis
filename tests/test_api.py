from __future__ import annotations

from datetime import datetime, timezone

from tests.conftest import event_payload


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_service_starts_with_insufficient_data(client):
    response = client.get("/v1/services/checkout-api/status")
    assert response.status_code == 200
    assert response.json()["health"] == "insufficient_data"


def test_5xx_rate_opens_incident(client):
    for index in range(10):
        payload = event_payload(index, status_code=503 if index < 3 else 200)
        response = client.post("/v1/events", json=payload)
        assert response.status_code == 202
    incidents = client.get("/v1/incidents?service=checkout-api").json()
    assert any(item["kind"] == "high_5xx_rate" and item["status"] == "open" for item in incidents)


def test_duplicate_event_is_idempotent(client):
    payload = event_payload(1)
    first = client.post("/v1/events", json=payload).json()
    second = client.post("/v1/events", json=payload).json()
    assert first["duplicate"] is False
    assert second["duplicate"] is True


def test_payload_fields_are_strict(client):
    payload = event_payload(1)
    payload["authorization"] = "must-not-be-accepted"
    response = client.post("/v1/events", json=payload)
    assert response.status_code == 422


def test_event_requires_timezone(client):
    payload = event_payload(1)
    payload["observed_at"] = "2026-12-23T12:00:00"
    response = client.post("/v1/events", json=payload)
    assert response.status_code == 422


def test_dry_run_never_executes_action(client):
    for index in range(10):
        client.post("/v1/events", json=event_payload(index, status_code=500))
    incident = client.get("/v1/incidents?service=checkout-api").json()[0]
    headers = {"Idempotency-Key": "dry-run-checkout-incident-0001"}
    response = client.post(
        f"/v1/incidents/{incident['id']}/actions/dry-run",
        headers=headers,
    )
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "simulated"
    assert body["decision"] == "simulate_only"
    assert body["policy_version"] == "policy-v1"
    assert body["executed"] is False
    assert body["live_execution_enabled"] is False
    assert "incident_is_open" in body["preconditions"]
    assert "no_external_side_effect" in body["postconditions"]

    repeated = client.post(
        f"/v1/incidents/{incident['id']}/actions/dry-run",
        headers=headers,
    )
    assert repeated.status_code == 202
    assert repeated.json()["duplicate"] is True
    assert repeated.json()["action_id"] == body["action_id"]


def test_unknown_dry_run_action_is_rejected(client):
    for index in range(10):
        client.post("/v1/events", json=event_payload(index, status_code=500))
    incident = client.get("/v1/incidents?service=checkout-api").json()[0]
    response = client.post(
        f"/v1/incidents/{incident['id']}/actions/dry-run?action_name=restart_service"
    )
    assert response.status_code == 400


def test_batch_ingestion_is_idempotent_and_evaluates_once(client):
    events = [event_payload(index, status_code=500 if index < 3 else 200) for index in range(10)]
    first = client.post("/v1/events/batch", json={"events": events})
    assert first.status_code == 202
    assert first.json()["accepted"] == 10
    assert first.json()["duplicates"] == 0
    second = client.post("/v1/events/batch", json={"events": events})
    assert second.status_code == 202
    assert second.json()["accepted"] == 0
    assert second.json()["duplicates"] == 10
    assert second.json()["active_incidents"] == 1


def test_event_route_rejects_query_strings_and_non_templates(client):
    payload = event_payload(1)
    payload["route"] = "/v1/users/123?email=private@example.com"
    response = client.post("/v1/events", json=payload)
    assert response.status_code == 422


def test_event_timestamp_rejects_far_future(client):
    from datetime import timedelta

    payload = event_payload(1)
    payload["observed_at"] = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    response = client.post("/v1/events", json=payload)
    assert response.status_code == 422


def test_otlp_json_ingestion_maps_server_spans_and_ignores_client_spans(client):
    from datetime import timedelta

    end = datetime.now(timezone.utc)
    start = end - timedelta(milliseconds=125)
    start_ns = str(int(start.timestamp() * 1_000_000_000))
    end_ns = str(int(end.timestamp() * 1_000_000_000))
    payload = {
        "resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "orders-api"}}]},
            "scopeSpans": [{"spans": [
                {
                    "traceId": "0af7651916cd43dd8448eb211c80319c",
                    "spanId": "b7ad6b7169203331",
                    "kind": "SPAN_KIND_SERVER",
                    "startTimeUnixNano": start_ns,
                    "endTimeUnixNano": end_ns,
                    "attributes": [
                        {"key": "http.request.method", "value": {"stringValue": "GET"}},
                        {"key": "http.response.status_code", "value": {"intValue": "503"}},
                        {"key": "http.route", "value": {"stringValue": "/v1/orders/{order_id}"}},
                        {"key": "http.request.header.authorization", "value": {"stringValue": "must-not-be-stored"}},
                    ],
                },
                {
                    "traceId": "0af7651916cd43dd8448eb211c80319c",
                    "spanId": "b7ad6b7169203332",
                    "kind": "SPAN_KIND_CLIENT",
                    "startTimeUnixNano": start_ns,
                    "endTimeUnixNano": end_ns,
                    "attributes": [],
                },
            ]}],
        }],
    }
    response = client.post(
        "/v1/otlp/v1/traces",
        json=payload,
        headers={"Authorization": "Bearer orders-test-token-0123456789abcdef-012345"},
    )
    assert response.status_code == 200
    assert response.json() == {}
    events = client.get("/v1/events?service=orders-api").json()
    assert len(events) == 1
    assert events[0]["route"] == "/v1/orders/{order_id}"
    assert events[0]["status_code"] == 503
    assert "authorization" not in str(events[0]).lower()


def test_otlp_receiver_rejects_invalid_json(client):
    response = client.post("/v1/otlp/v1/traces", content="not-json", headers={"content-type": "application/json"})
    assert response.status_code == 400


def test_slo_reports_observed_error_budget_and_burn_rate(client):
    for index in range(10):
        client.post("/v1/events", json=event_payload(index, status_code=503 if index < 2 else 200))
    response = client.get("/v1/services/checkout-api/slo")
    assert response.status_code == 200
    result = response.json()
    assert result["request_count"] == 10
    assert result["observed_availability"] == 0.8
    assert result["error_budget_remaining_percent"] == 0
    assert result["burn_rate"] == 200


def test_prometheus_metrics_endpoint_returns_windowed_gauges(client):
    for index in range(10):
        client.post("/v1/events", json=event_payload(index, status_code=500 if index < 1 else 200))
    response = client.get("/metrics")
    assert response.status_code == 200
    assert 'api_steward_window_requests{service="checkout-api"} 10' in response.text
    assert "api_steward_window_5xx_ratio" in response.text


def test_readiness_and_dashboard_are_served(client):
    assert client.get("/ready").json()["status"] == "ready"
    config = client.get("/v1/config").json()
    assert config["database_schema_version"] == 7
    assert config["max_routes_per_service"] == 500
    dashboard = client.get("/")
    assert dashboard.status_code == 200
    assert "API Steward" in dashboard.text


def test_future_within_clock_skew_is_accepted_but_not_counted_in_current_windows(client):
    from datetime import timedelta

    payload = event_payload(901)
    payload["service"] = "future-clock-api"
    payload["observed_at"] = (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat()
    response = client.post(
        "/v1/events",
        json=payload,
        headers={"Authorization": "Bearer future-clock-test-token-0123456789abcdef"},
    )
    assert response.status_code == 202

    overview = client.get("/v1/overview?window_hours=24").json()
    assert overview["summary"]["request_count"] == 0
    assert all(item["service"] != "future-clock-api" for item in overview["services"])
    assert client.get("/v1/events?service=future-clock-api").json() == []


def test_slo_and_route_summaries_exclude_future_clock_skew(client):
    from datetime import timedelta

    current = event_payload(902)
    current["service"] = "clock-api"
    future = {**current, "event_id": "future-clock-event", "observed_at": (
        datetime.now(timezone.utc) + timedelta(minutes=1)
    ).isoformat()}
    clock_headers = {"Authorization": "Bearer clock-api-test-token-0123456789abcdef-012345"}
    assert client.post("/v1/events", json=current, headers=clock_headers).status_code == 202
    assert client.post("/v1/events", json=future, headers=clock_headers).status_code == 202

    slo = client.get("/v1/services/clock-api/slo").json()
    routes = client.get("/v1/services/clock-api/routes?window_hours=24").json()
    assert slo["request_count"] == 1
    assert len(routes) == 1
    assert routes[0]["request_count"] == 1


def test_incident_last_seen_tracks_latest_telemetry_not_dashboard_poll(client):
    for index in range(10):
        client.post("/v1/events", json=event_payload(index, status_code=503))
    incident = client.get("/v1/incidents?service=checkout-api").json()[0]
    last_seen_before = incident["last_seen_at"]

    # Overview re-evaluates the detector, but no new telemetry arrived.
    assert client.get("/v1/overview").status_code == 200
    incident_after = client.get(f"/v1/incidents/{incident['id']}").json()
    assert incident_after["last_seen_at"] == last_seen_before


def test_otlp_receiver_rejects_oversized_body(client):
    response = client.post("/v1/otlp/v1/traces", content=b"{" + (b" " * (2 * 1024 * 1024)))
    assert response.status_code == 413


def test_otlp_receiver_rejects_non_array_resource_spans(client):
    response = client.post("/v1/otlp/v1/traces", json={"resourceSpans": {"invalid": True}})
    assert response.status_code == 400
    assert response.json()["detail"] == "OTLP resourceSpans must be an array"



def test_ingestion_requires_a_valid_bearer_token(client):
    payload = event_payload(700)
    missing = client.post(
        "/v1/events",
        json=payload,
        headers={"Authorization": ""},
    )
    invalid = client.post(
        "/v1/events",
        json=payload,
        headers={"Authorization": "Bearer invalid-token"},
    )
    assert missing.status_code == 401
    assert invalid.status_code == 401
    assert missing.headers["www-authenticate"] == "Bearer"


def test_ingest_token_cannot_write_as_another_service(client):
    payload = event_payload(701)
    payload["service"] = "orders-api"
    response = client.post("/v1/events", json=payload)
    assert response.status_code == 403
    assert response.json()["detail"] == "Credential is not authorized for this service"


def test_batch_ingestion_rejects_mixed_service_payloads(client):
    first = event_payload(702)
    second = {**event_payload(703), "service": "orders-api"}
    response = client.post("/v1/events/batch", json={"events": [first, second]})
    assert response.status_code == 400
    assert response.json()["detail"] == "A batch may contain events for exactly one service"


def test_otlp_credential_is_bound_to_resource_service_name(client):
    from datetime import timedelta

    end = datetime.now(timezone.utc)
    start = end - timedelta(milliseconds=50)
    payload = {
        "resourceSpans": [{
            "resource": {
                "attributes": [{"key": "service.name", "value": {"stringValue": "orders-api"}}]
            },
            "scopeSpans": [{"spans": [{
                "traceId": "0af7651916cd43dd8448eb211c80319d",
                "spanId": "b7ad6b7169203333",
                "kind": "SPAN_KIND_SERVER",
                "startTimeUnixNano": str(int(start.timestamp() * 1_000_000_000)),
                "endTimeUnixNano": str(int(end.timestamp() * 1_000_000_000)),
                "attributes": [
                    {"key": "http.request.method", "value": {"stringValue": "GET"}},
                    {"key": "http.response.status_code", "value": {"intValue": "200"}},
                    {"key": "http.route", "value": {"stringValue": "/v1/orders"}},
                ],
            }]}],
        }],
    }
    response = client.post(
        "/v1/otlp/v1/traces",
        json=payload,
        headers={"Authorization": "Bearer checkout-test-token-0123456789abcdef-012345"},
    )
    assert response.status_code == 403


def test_event_quota_returns_429_without_persisting_over_limit_batch(client, monkeypatch):
    from dataclasses import replace

    config = __import__("api_steward.main", fromlist=["settings"]).settings
    monkeypatch.setattr(
        "api_steward.main.settings",
        replace(config, max_ingest_events_per_minute=10),
    )
    events = [event_payload(800 + index) for index in range(10)]
    accepted = client.post("/v1/events/batch", json={"events": events})
    assert accepted.status_code == 202
    rejected = client.post("/v1/events", json=event_payload(811))
    assert rejected.status_code == 429
    assert "retry-after" in rejected.headers
    assert len(client.get("/v1/events?service=checkout-api&limit=100").json()) == 10


def test_request_quota_limits_repeated_ingest_calls(client, monkeypatch):
    from dataclasses import replace

    config = __import__("api_steward.main", fromlist=["settings"]).settings
    monkeypatch.setattr(
        "api_steward.main.settings",
        replace(config, max_ingest_requests_per_minute=1),
    )
    first = client.post("/v1/events", json=event_payload(820))
    second = client.post("/v1/events", json=event_payload(821))
    assert first.status_code == 202
    assert second.status_code == 429



def test_otlp_parser_caps_processed_spans_and_reports_received_count():
    from datetime import timedelta

    from api_steward.otlp import parse_otlp_traces

    end = datetime.now(timezone.utc)
    start = end - timedelta(milliseconds=25)
    start_ns = str(int(start.timestamp() * 1_000_000_000))
    end_ns = str(int(end.timestamp() * 1_000_000_000))
    spans = [
        {
            "traceId": "0af7651916cd43dd8448eb211c80319c",
            "spanId": f"{index:016x}",
            "kind": "SPAN_KIND_SERVER",
            "startTimeUnixNano": start_ns,
            "endTimeUnixNano": end_ns,
            "attributes": [
                {"key": "http.request.method", "value": {"stringValue": "GET"}},
                {"key": "http.response.status_code", "value": {"intValue": "200"}},
                {"key": "http.route", "value": {"stringValue": "/health"}},
            ],
        }
        for index in range(5001)
    ]
    parsed = parse_otlp_traces({
        "resourceSpans": [{
            "resource": {
                "attributes": [{"key": "service.name", "value": {"stringValue": "bounded-api"}}]
            },
            "scopeSpans": [{"spans": spans}],
        }]
    })
    assert len(parsed.events) == 5000
    assert parsed.received_spans == 5001
    assert parsed.rejected_spans == 1


def test_retention_cleanup_prunes_expired_data_without_deleting_open_or_referenced_incidents(tmp_path):
    from datetime import timedelta

    from api_steward.models import RequestEvent
    from api_steward.store import Store

    store = Store(str(tmp_path / "retention.sqlite3"))
    now = datetime.now(timezone.utc)

    old_event = RequestEvent(
        event_id="old-event",
        service="retention-api",
        route="/v1/old",
        method="GET",
        status_code=200,
        latency_ms=50,
        observed_at=now - timedelta(days=10),
    )
    recent_event = RequestEvent(
        event_id="recent-event",
        service="retention-api",
        route="/v1/recent",
        method="GET",
        status_code=200,
        latency_ms=55,
        observed_at=now - timedelta(days=1),
    )
    assert store.insert_events([old_event, recent_event]) == 2

    def create_resolved_incident(service: str, kind: str) -> int:
        opened_at = now - timedelta(days=180)
        incident_id = store.open_or_update_incident(
            service=service,
            kind=kind,
            severity="warning",
            title=f"old {kind}",
            details={"source": "retention-test"},
            now=opened_at,
            last_seen_at=opened_at,
        )
        store.resolve_incident(incident_id, now - timedelta(days=100))
        return incident_id

    old_unreferenced = create_resolved_incident("retention-api", "old_unreferenced")
    old_with_expired_action = create_resolved_incident("retention-api", "old_action")
    old_with_recent_action = create_resolved_incident("retention-api", "recent_action")

    with store.connect() as db:
        db.execute(
            """INSERT INTO action_dry_runs
               (incident_id, action_name, status, created_at)
               VALUES (?, 'notify_owner', 'simulated', ?)""",
            (old_with_expired_action, (now - timedelta(days=40)).isoformat()),
        )
    with store.connect() as db:
        db.execute(
            """INSERT INTO action_dry_runs
               (incident_id, action_name, status, created_at)
               VALUES (?, 'notify_owner', 'simulated', ?)""",
            (old_with_recent_action, (now - timedelta(days=10)).isoformat()),
        )

    active_opened_at = now - timedelta(days=200)
    active_incident = store.open_or_update_incident(
        service="retention-api",
        kind="still_open",
        severity="critical",
        title="still active",
        details={"source": "retention-test"},
        now=active_opened_at,
        last_seen_at=active_opened_at,
    )

    counts = store.cleanup_retention(
        now=now,
        event_retention_days=7,
        resolved_incident_retention_days=90,
        dry_run_retention_days=30,
    )

    assert counts == {
        "events": 1,
        "dependency_spans": 0,
        "actions": 1,
        "incidents": 2,
        "quota_buckets": 0,
    }
    assert [row["event_id"] for row in store.list_recent_events(limit=100, until=now)] == ["recent-event"]
    assert store.get_incident(old_unreferenced) is None
    assert store.get_incident(old_with_expired_action) is None
    assert store.get_incident(old_with_recent_action) is not None
    assert store.get_incident(active_incident)["status"] == "open"
    assert len(store.list_dry_runs()) == 1


def test_retention_cleanup_rejects_naive_clock(tmp_path):
    from datetime import datetime

    import pytest

    from api_steward.store import Store

    store = Store(str(tmp_path / "retention-naive.sqlite3"))
    with pytest.raises(ValueError, match="timezone-aware"):
        store.cleanup_retention(
            now=datetime(2026, 12, 24, 12, 0, 0),
            event_retention_days=30,
            resolved_incident_retention_days=90,
            dry_run_retention_days=180,
        )


def test_app_lifespan_runs_retention_cleanup_on_startup(tmp_path, monkeypatch):
    from datetime import timedelta

    from fastapi.testclient import TestClient

    import api_steward.main as main_module
    from api_steward.settings import Settings
    from api_steward.store import Store

    store = Store(str(tmp_path / "retention-lifespan.sqlite3"))
    expired = datetime.now(timezone.utc) - timedelta(days=10)
    with store.connect() as db:
        db.execute(
            """INSERT INTO events
               (event_id, service, route, method, status_code, latency_ms, observed_at)
               VALUES ('expired-startup-event', 'startup-api', '/old', 'GET', 200, 10, ?)""",
            (expired.isoformat(),),
        )

    config = Settings(
        database_path=str(tmp_path / "retention-lifespan.sqlite3"),
        ingest_auth_required=True,
        service_ingest_tokens={"startup-api": "startup-test-token-0123456789abcdef-012345"},
        slo_window_days=7,
        event_retention_days=7,
        resolved_incident_retention_days=90,
        dry_run_retention_days=180,
        retention_cleanup_interval_seconds=3600,
    )
    monkeypatch.setattr(main_module, "store", store)
    monkeypatch.setattr(main_module, "settings", config)

    with TestClient(main_module.app):
        assert store.list_recent_events(limit=10) == []



def test_sqlite_schema_version_is_recorded_and_future_versions_are_rejected(tmp_path):
    import sqlite3

    import pytest

    from api_steward.store import Store

    database_path = str(tmp_path / "schema-version.sqlite3")
    store = Store(database_path)
    from api_steward.models import RequestEvent

    preserved_event = RequestEvent(
        event_id="pre-migration-event",
        service="migration-api",
        route="/v1/migration",
        method="GET",
        status_code=200,
        latency_ms=12,
        observed_at=datetime.now(timezone.utc),
    )
    assert store.insert_event(preserved_event)
    with store.connect() as db:
        assert int(db.execute("PRAGMA user_version").fetchone()[0]) == 7
        assert db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='dependency_spans'"
        ).fetchone() is not None
        assert db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='operator_sessions'"
        ).fetchone() is not None
        assert db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='operator_login_attempts'"
        ).fetchone() is not None

    # Simulate a database created by v0.3 (schema v1) and verify the v0.4
    # migration creates dependency storage before advancing the schema version.
    with sqlite3.connect(database_path) as db:
        db.execute("DROP TABLE dependency_spans")
        db.execute("DROP TABLE operator_sessions")
        db.execute("DROP TABLE operator_login_attempts")
        db.execute("PRAGMA user_version = 1")

    upgraded = Store(database_path)
    with upgraded.connect() as db:
        assert int(db.execute("PRAGMA user_version").fetchone()[0]) == 7
        assert db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='dependency_spans'"
        ).fetchone() is not None
        assert db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='operator_sessions'"
        ).fetchone() is not None
        assert db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='operator_login_attempts'"
        ).fetchone() is not None
    assert [
        row["event_id"]
        for row in upgraded.list_recent_events(limit=10, until=datetime.now(timezone.utc))
    ] == ["pre-migration-event"]

    with sqlite3.connect(database_path) as db:
        db.execute("PRAGMA user_version = 99")

    with pytest.raises(RuntimeError, match="newer than this application supports"):
        Store(database_path)



def test_route_cardinality_cap_rejects_new_template_without_partial_insert(client, monkeypatch):
    from dataclasses import replace

    config = __import__("api_steward.main", fromlist=["settings"]).settings
    monkeypatch.setattr(
        "api_steward.main.settings",
        replace(config, max_routes_per_service=1),
    )
    first = event_payload(830)
    first["route"] = "/v1/items/{item_id}"
    accepted = client.post("/v1/events", json=first)
    assert accepted.status_code == 202

    second = event_payload(831)
    second["route"] = "/v1/users/{user_id}"
    rejected = client.post("/v1/events", json=second)
    assert rejected.status_code == 409
    assert "normalized route templates" in rejected.json()["detail"]

    stored = client.get("/v1/events?service=checkout-api&limit=100").json()
    assert [item["event_id"] for item in stored] == ["event-830"]


def test_route_cardinality_counts_templates_not_methods_or_duplicate_events(client, monkeypatch):
    from dataclasses import replace

    config = __import__("api_steward.main", fromlist=["settings"]).settings
    monkeypatch.setattr(
        "api_steward.main.settings",
        replace(config, max_routes_per_service=1),
    )
    first = event_payload(840)
    first["route"] = "/v1/items/{item_id}"
    first["method"] = "GET"
    assert client.post("/v1/events", json=first).status_code == 202

    second = event_payload(841)
    second["route"] = "/v1/items/{item_id}"
    second["method"] = "POST"
    assert client.post("/v1/events", json=second).status_code == 202

    duplicate_with_different_route = {**first, "route": "/v1/unseen"}
    duplicate = client.post("/v1/events", json=duplicate_with_different_route)
    assert duplicate.status_code == 202
    assert duplicate.json()["duplicate"] is True

    third = event_payload(842)
    third["route"] = "/v1/users/{user_id}"
    assert client.post("/v1/events", json=third).status_code == 409


def test_route_cardinality_uses_the_event_retention_window(client, monkeypatch):
    from dataclasses import replace
    from datetime import timedelta

    config = __import__("api_steward.main", fromlist=["settings"]).settings
    monkeypatch.setattr(
        "api_steward.main.settings",
        replace(config, max_routes_per_service=1, event_retention_days=7, slo_window_days=7),
    )
    expired_route = event_payload(850)
    expired_route["route"] = "/v1/old/{resource_id}"
    expired_route["observed_at"] = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    expired_response = client.post("/v1/events", json=expired_route)
    assert expired_response.status_code == 422
    assert "event-retention window" in expired_response.json()["detail"]

    current_route = event_payload(851)
    current_route["route"] = "/v1/current/{resource_id}"
    assert client.post("/v1/events", json=current_route).status_code == 202



def test_event_older_than_configured_retention_window_is_rejected(client, monkeypatch):
    from dataclasses import replace
    from datetime import timedelta

    config = __import__("api_steward.main", fromlist=["settings"]).settings
    monkeypatch.setattr(
        "api_steward.main.settings",
        replace(config, event_retention_days=7, slo_window_days=7),
    )
    payload = event_payload(860)
    payload["observed_at"] = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    response = client.post("/v1/events", json=payload)
    assert response.status_code == 422
    assert "event-retention window" in response.json()["detail"]



def test_route_cardinality_rejects_whole_batch_without_partial_insert(client, monkeypatch):
    from dataclasses import replace

    config = __import__("api_steward.main", fromlist=["settings"]).settings
    monkeypatch.setattr(
        "api_steward.main.settings",
        replace(config, max_routes_per_service=1),
    )
    first = event_payload(870)
    first["route"] = "/v1/items/{item_id}"
    assert client.post("/v1/events", json=first).status_code == 202

    allowed_route = event_payload(871)
    allowed_route["route"] = "/v1/items/{item_id}"
    new_route = event_payload(872)
    new_route["route"] = "/v1/orders/{order_id}"
    response = client.post(
        "/v1/events/batch",
        json={"events": [allowed_route, new_route]},
    )
    assert response.status_code == 409

    stored = client.get("/v1/events?service=checkout-api&limit=100").json()
    assert [item["event_id"] for item in stored] == ["event-870"]



def test_otlp_client_spans_create_redacted_dependency_edges(client):
    from datetime import timedelta

    end = datetime.now(timezone.utc)
    server_start = end - timedelta(milliseconds=80)
    client_start = end - timedelta(milliseconds=35)
    trace_id = "0af7651916cd43dd8448eb211c80319e"
    server_span_id = "b7ad6b7169203331"
    sibling_server_span_id = "b7ad6b7169203333"
    client_span_id = "b7ad6b7169203332"
    payload = {
        "resourceSpans": [{
            "resource": {
                "attributes": [{"key": "service.name", "value": {"stringValue": "orders-api"}}]
            },
            "scopeSpans": [{"spans": [
                {
                    "traceId": trace_id,
                    "spanId": server_span_id,
                    "kind": "SPAN_KIND_SERVER",
                    "startTimeUnixNano": str(int(server_start.timestamp() * 1_000_000_000)),
                    "endTimeUnixNano": str(int(end.timestamp() * 1_000_000_000)),
                    "attributes": [
                        {"key": "http.request.method", "value": {"stringValue": "POST"}},
                        {"key": "http.response.status_code", "value": {"intValue": "200"}},
                        {"key": "http.route", "value": {"stringValue": "/v1/orders"}},
                    ],
                },
                {
                    "traceId": trace_id,
                    "spanId": sibling_server_span_id,
                    "kind": "SPAN_KIND_SERVER",
                    "startTimeUnixNano": str(int(server_start.timestamp() * 1_000_000_000)),
                    "endTimeUnixNano": str(int(end.timestamp() * 1_000_000_000)),
                    "attributes": [
                        {"key": "http.request.method", "value": {"stringValue": "GET"}},
                        {"key": "http.response.status_code", "value": {"intValue": "200"}},
                        {"key": "http.route", "value": {"stringValue": "/v1/inventory"}},
                    ],
                },
                {
                    "traceId": trace_id,
                    "spanId": client_span_id,
                    "parentSpanId": server_span_id,
                    "kind": "SPAN_KIND_CLIENT",
                    "startTimeUnixNano": str(int(client_start.timestamp() * 1_000_000_000)),
                    "endTimeUnixNano": str(
                        int((client_start + timedelta(milliseconds=30)).timestamp() * 1_000_000_000)
                    ),
                    "status": {"code": 2, "message": "private exception text must not persist"},
                    "attributes": [
                        {"key": "http.request.method", "value": {"stringValue": "POST"}},
                        {"key": "http.response.status_code", "value": {"intValue": "503"}},
                        {"key": "server.service.name", "value": {"stringValue": "payments-api"}},
                        {"key": "server.address", "value": {"stringValue": "payments.internal.cluster"}},
                        {
                            "key": "url.full",
                            "value": {"stringValue": "https://payments.internal/charge?customer=private"},
                        },
                        {
                            "key": "http.request.header.authorization",
                            "value": {"stringValue": "Bearer never-store-this"},
                        },
                        {"key": "db.query.text", "value": {"stringValue": "SELECT * FROM private_customer_table"}},
                    ],
                },
            ]}],
        }],
    }

    response = client.post(
        "/v1/otlp/v1/traces",
        json=payload,
        headers={"Authorization": "Bearer orders-test-token-0123456789abcdef-012345"},
    )
    assert response.status_code == 200
    assert response.json() == {}

    # CLIENT spans are dependency evidence, not inbound API request samples.
    request_events = client.get("/v1/events?service=orders-api").json()
    assert len(request_events) == 2
    assert {event["route"] for event in request_events} == {"/v1/orders", "/v1/inventory"}
    overview = client.get("/v1/overview?window_hours=24").json()
    assert overview["summary"]["request_count"] == 2

    request_detail = client.get(
        f"/v1/events/otlp-{trace_id}-{server_span_id}/dependencies"
    )
    assert request_detail.status_code == 200
    request_evidence = request_detail.json()
    assert request_evidence["event"]["event_id"] == f"otlp-{trace_id}-{server_span_id}"
    assert len(request_evidence["dependencies"]) == 1
    child_call = request_evidence["dependencies"][0]
    assert child_call["span_id"] == client_span_id
    assert child_call["dependency"] == "payments-api"
    assert child_call["is_error"] is True
    assert "payments.internal" not in str(request_evidence)

    sibling_detail = client.get(
        f"/v1/events/otlp-{trace_id}-{sibling_server_span_id}/dependencies"
    )
    assert sibling_detail.status_code == 200
    assert sibling_detail.json()["dependencies"] == []

    dependencies = client.get("/v1/dependencies?service=orders-api").json()
    assert len(dependencies) == 1
    edge = dependencies[0]
    assert edge["source_service"] == "orders-api"
    assert edge["dependency"] == "payments-api"
    assert edge["dependency_type"] == "service"
    assert edge["operation"] == "POST"
    assert edge["call_count"] == 1
    assert edge["error_count"] == 1
    assert edge["error_rate"] == 1.0

    serialized = str(dependencies)
    assert "payments.internal" not in serialized
    assert "customer=private" not in serialized
    assert "Bearer never-store-this" not in serialized
    assert "private_customer_table" not in serialized
    assert "private exception text" not in serialized

    service_edges = client.get("/v1/services/orders-api/dependencies").json()
    assert service_edges == dependencies
    overview_edges = client.get("/v1/overview?window_hours=24").json()["dependencies"]
    assert overview_edges == dependencies


def test_otlp_database_client_span_is_grouped_by_database_system_without_query_text(client):
    from datetime import timedelta

    from api_steward.otlp import parse_otlp_traces

    end = datetime.now(timezone.utc)
    start = end - timedelta(milliseconds=24)
    payload = {
        "resourceSpans": [{
            "resource": {
                "attributes": [{"key": "service.name", "value": {"stringValue": "checkout-api"}}]
            },
            "scopeSpans": [{"spans": [{
                "traceId": "0af7651916cd43dd8448eb211c80319f",
                "spanId": "b7ad6b7169203334",
                "kind": "SPAN_KIND_CLIENT",
                "startTimeUnixNano": str(int(start.timestamp() * 1_000_000_000)),
                "endTimeUnixNano": str(int(end.timestamp() * 1_000_000_000)),
                "attributes": [
                    {"key": "db.system.name", "value": {"stringValue": "PostgreSQL"}},
                    {"key": "db.operation.name", "value": {"stringValue": "SELECT"}},
                    {"key": "db.query.text", "value": {"stringValue": "SELECT secret_column FROM secret_table"}},
                    {"key": "server.address", "value": {"stringValue": "10.0.0.9"}},
                ],
            }]}],
        }],
    }
    parsed = parse_otlp_traces(payload)
    assert len(parsed.dependencies) == 1
    dependency = parsed.dependencies[0]
    assert dependency.dependency == "db:postgresql"
    assert dependency.dependency_type == "database"
    assert dependency.operation == "SELECT"
    assert "secret_table" not in dependency.model_dump_json()
    assert "10.0.0.9" not in dependency.model_dump_json()


def test_dependency_span_insert_is_idempotent_and_retention_prunes_old_spans(tmp_path):
    from datetime import timedelta

    from api_steward.models import DependencySpan
    from api_steward.store import Store

    store = Store(str(tmp_path / "dependency-retention.sqlite3"))
    now = datetime.now(timezone.utc)

    def span(span_id: str, observed_at: datetime) -> DependencySpan:
        return DependencySpan(
            trace_id="0af7651916cd43dd8448eb211c80319f",
            span_id=span_id,
            source_service="orders-api",
            dependency="payments-api",
            dependency_type="service",
            operation="POST",
            status_code=200,
            is_error=False,
            latency_ms=15,
            observed_at=observed_at,
        )

    old = span("b7ad6b7169203335", now - timedelta(days=10))
    recent = span("b7ad6b7169203336", now - timedelta(days=1))
    assert store.insert_dependency_spans([old, recent]) == 2
    assert store.insert_dependency_spans([old, recent]) == 0

    counts = store.cleanup_retention(
        now=now,
        event_retention_days=7,
        resolved_incident_retention_days=90,
        dry_run_retention_days=180,
    )
    assert counts["dependency_spans"] == 1



def test_telemetry_transaction_rolls_back_events_and_dependencies_together_on_route_cap(tmp_path):
    from datetime import datetime, timezone

    import pytest

    from api_steward.models import DependencySpan, RequestEvent
    from api_steward.store import RouteCardinalityExceeded, Store

    store = Store(str(tmp_path / "atomic-telemetry.sqlite3"))
    now = datetime.now(timezone.utc)

    existing = RequestEvent(
        event_id="existing-event",
        service="atomic-api",
        route="/v1/items/{item_id}",
        method="GET",
        status_code=200,
        latency_ms=10,
        observed_at=now,
    )
    assert store.insert_events([existing], max_routes_per_service=1) == 1

    rejected_event = RequestEvent(
        event_id="rejected-event",
        service="atomic-api",
        route="/v1/orders/{order_id}",
        method="POST",
        status_code=503,
        latency_ms=40,
        observed_at=now,
    )
    dependency = DependencySpan(
        trace_id="0af7651916cd43dd8448eb211c80319e",
        span_id="b7ad6b7169203337",
        source_service="atomic-api",
        dependency="payments-api",
        dependency_type="service",
        operation="POST",
        status_code=503,
        is_error=True,
        latency_ms=20,
        observed_at=now,
    )

    with pytest.raises(RouteCardinalityExceeded):
        store.insert_telemetry(
            [rejected_event],
            [dependency],
            max_routes_per_service=1,
        )

    with store.connect() as db:
        event_ids = [
            row["event_id"]
            for row in db.execute(
                "SELECT event_id FROM events WHERE service = 'atomic-api' ORDER BY event_id"
            ).fetchall()
        ]
        dependency_count = int(
            db.execute(
                "SELECT COUNT(*) FROM dependency_spans WHERE source_service = 'atomic-api'"
            ).fetchone()[0]
        )
    assert event_ids == ["existing-event"]
    assert dependency_count == 0



def test_request_dependency_endpoint_returns_empty_for_non_otlp_events_and_404_for_unknown_event(client):
    payload = event_payload(990)
    accepted = client.post("/v1/events", json=payload)
    assert accepted.status_code == 202

    detail = client.get("/v1/events/event-990/dependencies")
    assert detail.status_code == 200
    assert detail.json()["event"]["event_id"] == "event-990"
    assert detail.json()["dependencies"] == []

    missing = client.get(
        "/v1/events/otlp-00000000000000000000000000000000-0000000000000000/dependencies"
    )
    assert missing.status_code == 404



def test_client_only_otlp_export_can_raise_dependency_incident_without_request_samples(client):
    from datetime import timedelta

    now = datetime.now(timezone.utc)
    start = now - timedelta(milliseconds=30)
    trace_id = "0af7651916cd43dd8448eb211c80319e"
    parent_span_id = "b7ad6b7169203331"
    spans = [
        {
            "traceId": trace_id,
            "spanId": f"{index:016x}",
            "parentSpanId": parent_span_id,
            "kind": "SPAN_KIND_CLIENT",
            "startTimeUnixNano": str(int(start.timestamp() * 1_000_000_000)),
            "endTimeUnixNano": str(int(now.timestamp() * 1_000_000_000)),
            "status": {"code": 2},
            "attributes": [
                {"key": "http.request.method", "value": {"stringValue": "POST"}},
                {"key": "http.response.status_code", "value": {"intValue": "503"}},
                {"key": "server.service.name", "value": {"stringValue": "payments-api"}},
            ],
        }
        for index in range(1, 11)
    ]
    response = client.post(
        "/v1/otlp/v1/traces",
        json={
            "resourceSpans": [{
                "resource": {
                    "attributes": [{"key": "service.name", "value": {"stringValue": "orders-api"}}]
                },
                "scopeSpans": [{"spans": spans}],
            }],
        },
        headers={"Authorization": "Bearer orders-test-token-0123456789abcdef-012345"},
    )
    assert response.status_code == 200

    assert client.get("/v1/events?service=orders-api").json() == []
    dependencies = client.get("/v1/dependencies?service=orders-api").json()
    assert len(dependencies) == 1
    assert dependencies[0]["call_count"] == 10
    assert dependencies[0]["error_rate"] == 1.0

    incidents = client.get("/v1/incidents?service=orders-api").json()
    assert len(incidents) == 1
    assert incidents[0]["kind"] == "dependency_error_rate:service:payments-api:POST"
    assert incidents[0]["details"]["error_count"] == 10



def test_operator_read_endpoints_reject_ingestion_token_without_operator_session(client):
    client.cookies.clear()
    protected_gets = [
        "/v1/config",
        "/v1/overview",
        "/v1/services",
        "/v1/services/checkout-api/status",
        "/v1/services/checkout-api/slo",
        "/v1/services/checkout-api/routes",
        "/v1/dependencies",
        "/v1/services/checkout-api/dependencies",
        "/v1/incidents",
        "/v1/actions",
        "/v1/events",
        "/v1/events/example-event/dependencies",
        "/metrics",
    ]
    for path in protected_gets:
        response = client.get(path)
        assert response.status_code == 401, path

    # Health probes intentionally remain unauthenticated for orchestrators.
    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200

    # A valid service-ingestion bearer token is not an operator credential.
    response = client.post(
        "/v1/auth/login",
        json={"access_token": "checkout-test-token-0123456789abcdef-012345"},
    )
    assert response.status_code == 401


def test_operator_login_creates_httponly_session_and_logout_revokes_it(client):
    client.cookies.clear()
    login = client.post(
        "/v1/auth/login",
        json={"access_token": "operator-test-secret-0123456789abcdef-012345"},
    )
    assert login.status_code == 200
    assert login.json()["authenticated"] is True
    client.headers.update({"X-CSRF-Token": login.json()["csrf_token"]})
    cookie = login.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    assert "secure" not in cookie
    raw_session = client.cookies.get("api_steward_session")
    assert raw_session
    import hashlib

    from api_steward.main import settings, store

    session_hash = hashlib.sha256(raw_session.encode("utf-8")).hexdigest()
    expected_fingerprint = hashlib.sha256(settings.operator_access_token.encode("ascii")).hexdigest()
    with store.connect() as db:
        row = db.execute(
            "SELECT session_hash, credential_fingerprint FROM operator_sessions WHERE session_hash = ?",
            (session_hash,),
        ).fetchone()
    assert row is not None
    assert row["credential_fingerprint"] == expected_fingerprint
    assert raw_session not in str(dict(row))

    session = client.get("/v1/auth/session")
    assert session.status_code == 200
    assert session.json()["authenticated"] is True
    assert session.json()["user"]["username"] == "legacy"
    assert session.json()["user"]["role"] == "admin"

    protected = client.get("/v1/overview")
    assert protected.status_code == 200

    logout = client.post("/v1/auth/logout")
    assert logout.status_code == 204
    assert client.get("/v1/auth/session").json()["authenticated"] is False
    assert client.get("/v1/overview").status_code == 401



def test_operator_cookie_can_be_forced_secure_behind_tls_terminating_proxy(client, monkeypatch):
    from dataclasses import replace

    from api_steward.main import settings

    client.cookies.clear()
    monkeypatch.setattr(
        "api_steward.main.settings",
        replace(settings, operator_cookie_secure=True),
    )
    login = client.post(
        "/v1/auth/login",
        json={"access_token": settings.operator_access_token},
    )
    assert login.status_code == 200
    assert "secure" in login.headers["set-cookie"].lower()



def test_operator_session_expiry_is_enforced_from_database(client):
    import hashlib
    from datetime import timedelta

    from api_steward.main import settings, store

    client.cookies.clear()
    raw_token = "test-expired-operator-session-token"
    session_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)
    credential_fingerprint = hashlib.sha256(settings.operator_access_token.encode("ascii")).hexdigest()
    store.create_operator_session(
        session_hash,
        credential_fingerprint,
        now - timedelta(hours=2),
        now - timedelta(hours=1),
    )
    client.cookies.set("api_steward_session", raw_token)

    assert client.get("/v1/auth/session").json()["authenticated"] is False
    assert client.get("/v1/overview").status_code == 401
    with store.connect() as db:
        assert db.execute(
            "SELECT 1 FROM operator_sessions WHERE session_hash = ?",
            (session_hash,),
        ).fetchone() is None


def test_operator_reads_fail_closed_when_no_operator_secret_is_configured(client, monkeypatch):
    from dataclasses import replace

    from api_steward.main import settings

    monkeypatch.setattr(
        "api_steward.main.settings",
        replace(settings, operator_access_token=""),
    )
    response = client.get("/v1/overview")
    assert response.status_code == 503



def test_operator_token_rotation_invalidates_existing_sessions_immediately(client, monkeypatch):
    from dataclasses import replace

    from api_steward.main import settings

    assert client.get("/v1/overview").status_code == 200
    monkeypatch.setattr(
        "api_steward.main.settings",
        replace(settings, operator_access_token="rotated-operator-secret-0123456789abcdef"),
    )
    assert client.get("/v1/overview").status_code == 401



def test_operator_mutations_require_session_bound_csrf_token(client):
    csrf_token = client.headers["X-CSRF-Token"]
    del client.headers["X-CSRF-Token"]
    missing = client.post("/v1/auth/logout")
    assert missing.status_code == 403

    client.headers["X-CSRF-Token"] = "not-the-session-token"
    invalid = client.post("/v1/auth/logout")
    assert invalid.status_code == 403

    session = client.get("/v1/auth/session")
    assert session.json()["csrf_token"] == csrf_token
    client.headers["X-CSRF-Token"] = csrf_token
    assert client.post("/v1/auth/logout").status_code == 204



def test_demo_seed_requires_operator_session_and_csrf_protection(client):
    from datetime import timedelta

    from api_steward.main import store

    client.cookies.clear()
    assert client.post("/v1/demo/seed").status_code == 401

    login = client.post(
        "/v1/auth/login",
        json={"access_token": "operator-test-secret-0123456789abcdef-012345"},
    )
    assert login.status_code == 200
    client.headers["X-CSRF-Token"] = login.json()["csrf_token"]

    result = client.post("/v1/demo/seed")
    assert result.status_code == 202
    assert result.json()["accepted"] == 60
    assert result.json()["duplicates"] == 0
    assert store.summary_since(datetime.now(timezone.utc) - timedelta(minutes=5))["request_count"] == 60



def test_operator_login_is_rate_limited_by_keyed_client_fingerprint(client, monkeypatch):
    from dataclasses import replace

    from api_steward.main import settings, store

    client.cookies.clear()
    monkeypatch.setattr(
        "api_steward.main.settings",
        replace(
            settings,
            operator_login_max_failures=3,
            operator_login_window_seconds=600,
        ),
    )
    for _ in range(2):
        response = client.post(
            "/v1/auth/login",
            json={"access_token": "wrong-operator-secret-0123456789abcdef"},
        )
        assert response.status_code == 401

    blocked = client.post(
        "/v1/auth/login",
        json={"access_token": "wrong-operator-secret-0123456789abcdef"},
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) > 0

    valid_while_blocked = client.post(
        "/v1/auth/login",
        json={"access_token": settings.operator_access_token},
    )
    assert valid_while_blocked.status_code == 429

    with store.connect() as db:
        rows = db.execute(
            "SELECT client_fingerprint, failure_count FROM operator_login_attempts"
        ).fetchall()
    assert len(rows) == 1
    assert len(rows[0]["client_fingerprint"]) == 64
    assert rows[0]["client_fingerprint"] != "testclient"
    assert rows[0]["failure_count"] == 3


def test_successful_operator_login_clears_prior_failed_attempts(client):
    import hashlib
    import hmac
    import time

    from api_steward.main import settings, store

    client.cookies.clear()
    fingerprint = hmac.new(
        settings.operator_access_token.encode("ascii"),
        b"testclient",
        hashlib.sha256,
    ).hexdigest()
    store.consume_operator_login_attempt(
        fingerprint,
        int(time.time()),
        8,
        900,
        authenticated=False,
    )

    login = client.post(
        "/v1/auth/login",
        json={"access_token": settings.operator_access_token},
    )
    assert login.status_code == 200

    with store.connect() as db:
        row = db.execute(
            "SELECT 1 FROM operator_login_attempts WHERE client_fingerprint = ?",
            (fingerprint,),
        ).fetchone()
    assert row is None



def test_operator_login_failure_window_expires_and_starts_a_fresh_bucket(client):
    from api_steward.main import store

    fingerprint = "a" * 64
    assert store.consume_operator_login_attempt(
        fingerprint,
        1000,
        2,
        60,
        authenticated=False,
    ) == 0
    assert store.consume_operator_login_attempt(
        fingerprint,
        1001,
        2,
        60,
        authenticated=False,
    ) == 59

    # The previous 60-second window expires at 1060; the next failed attempt
    # starts a fresh window instead of carrying the old counter forward.
    assert store.consume_operator_login_attempt(
        fingerprint,
        1061,
        2,
        60,
        authenticated=False,
    ) == 0
    with store.connect() as db:
        row = db.execute(
            """SELECT window_started_at, failure_count FROM operator_login_attempts
               WHERE client_fingerprint = ?""",
            (fingerprint,),
        ).fetchone()
    assert row["window_started_at"] == 1061
    assert row["failure_count"] == 1


def test_operator_login_attempt_buckets_are_isolated_by_fingerprint(client):
    from api_steward.main import store

    first = "1" * 64
    second = "2" * 64
    for fingerprint in (first, second):
        assert store.consume_operator_login_attempt(
            fingerprint,
            2000,
            2,
            60,
            authenticated=False,
        ) == 0

    first_block = store.consume_operator_login_attempt(
        first,
        2001,
        2,
        60,
        authenticated=False,
    )
    second_still_allowed = store.consume_operator_login_attempt(
        second,
        2001,
        2,
        60,
        authenticated=True,
    )
    assert first_block == 59
    assert second_still_allowed == 0



def test_operator_login_fingerprint_table_has_a_hard_capacity_limit(client):
    from api_steward.main import store

    first = "a" * 64
    second = "b" * 64
    overflow = "c" * 64
    store.consume_operator_login_attempt(
        first, 3000, 8, 900, authenticated=False, max_tracked_clients=2
    )
    store.consume_operator_login_attempt(
        second, 3000, 8, 900, authenticated=False, max_tracked_clients=2
    )

    rejected_unknown = store.consume_operator_login_attempt(
        overflow, 3000, 8, 900, authenticated=False, max_tracked_clients=2
    )
    allowed_valid = store.consume_operator_login_attempt(
        overflow, 3000, 8, 900, authenticated=True, max_tracked_clients=2
    )
    assert rejected_unknown == 900
    assert allowed_valid == 0
    with store.connect() as db:
        rows = db.execute(
            "SELECT client_fingerprint FROM operator_login_attempts ORDER BY client_fingerprint"
        ).fetchall()
    assert [row["client_fingerprint"] for row in rows] == [first, second]


def test_dry_run_rejects_incident_that_is_no_longer_open(client):
    from api_steward.main import store

    now = datetime.now(timezone.utc)
    incident_id = store.open_or_update_incident(
        "checkout-api",
        "manual_policy_test",
        "warning",
        "Manual policy test",
        {"sample_count": 10},
        now,
    )
    store.resolve_incident(incident_id, now)

    response = client.post(
        f"/v1/incidents/{incident_id}/actions/dry-run",
        headers={"Idempotency-Key": "closed-incident-key-0001"},
    )
    assert response.status_code == 409


def test_dry_run_idempotency_key_cannot_be_reused_for_another_incident(client):
    from api_steward.main import store

    now = datetime.now(timezone.utc)
    first_incident = store.open_or_update_incident(
        "checkout-api",
        "manual_policy_first",
        "warning",
        "First manual policy test",
        {"sample_count": 10},
        now,
    )
    second_incident = store.open_or_update_incident(
        "checkout-api",
        "manual_policy_second",
        "warning",
        "Second manual policy test",
        {"sample_count": 10},
        now,
    )
    key = "cross-incident-key-0001"
    first = client.post(
        f"/v1/incidents/{first_incident}/actions/dry-run",
        headers={"Idempotency-Key": key},
    )
    second = client.post(
        f"/v1/incidents/{second_incident}/actions/dry-run",
        headers={"Idempotency-Key": key},
    )
    assert first.status_code == 202
    assert second.status_code == 409


def test_dry_run_retry_returns_original_record_after_incident_is_resolved(client):
    from api_steward.main import store

    for index in range(10):
        client.post("/v1/events", json=event_payload(index, status_code=500))
    incident = client.get("/v1/incidents?service=checkout-api").json()[0]
    key = "retry-after-resolution-0001"
    first = client.post(
        f"/v1/incidents/{incident['id']}/actions/dry-run",
        headers={"Idempotency-Key": key},
    )
    assert first.status_code == 202

    store.resolve_incident(incident["id"], datetime.now(timezone.utc))
    retry = client.post(
        f"/v1/incidents/{incident['id']}/actions/dry-run",
        headers={"Idempotency-Key": key},
    )
    assert retry.status_code == 202
    assert retry.json()["duplicate"] is True
    assert retry.json()["action_id"] == first.json()["action_id"]


def test_security_headers_and_api_cache_policy(client, monkeypatch):
    from dataclasses import replace

    from api_steward.main import settings

    response = client.get("/v1/config")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["permissions-policy"] == "camera=(), microphone=(), geolocation=()"
    assert response.headers["cache-control"] == "no-store"

    monkeypatch.setattr(
        "api_steward.main.settings",
        replace(settings, operator_cookie_secure=True),
    )
    secure_response = client.get("/health")
    assert secure_response.headers["strict-transport-security"] == "max-age=31536000; includeSubDomains"
