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
    response = client.post(f"/v1/incidents/{incident['id']}/actions/dry-run")
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "simulated"
    assert body["executed"] is False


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
    assert config["database_schema_version"] == 1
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
    store.create_dry_run(old_with_recent_action, "notify_owner")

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

    assert counts == {"events": 1, "actions": 1, "incidents": 2, "quota_buckets": 0}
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
    with store.connect() as db:
        assert int(db.execute("PRAGMA user_version").fetchone()[0]) == 1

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
