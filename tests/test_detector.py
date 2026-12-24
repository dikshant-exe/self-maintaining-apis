from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from api_steward.detector import Detector
from api_steward.models import DependencySpan
from api_steward.settings import Settings
from api_steward.store import Store


def make_dependency_span(
    index: int,
    *,
    is_error: bool,
    observed_at: datetime,
) -> DependencySpan:
    return DependencySpan(
        trace_id=f"{index:032x}",
        span_id=f"{index:016x}",
        parent_span_id=f"{index + 1000:016x}",
        source_service="orders-api",
        dependency="payments-api",
        dependency_type="service",
        operation="POST",
        status_code=503 if is_error else 200,
        is_error=is_error,
        latency_ms=42.0,
        observed_at=observed_at,
    )


def create_detector(tmp_path) -> tuple[Store, Detector]:
    database = str(tmp_path / "dependency-detector.sqlite3")
    store = Store(database)
    config = Settings(
        database_path=database,
        detection_window_seconds=300,
        minimum_samples=3,
        error_rate_threshold=0.50,
    )
    return store, Detector(store, config)


def test_dependency_error_rate_opens_and_resolves_incident_on_recovery(tmp_path):
    store, detector = create_detector(tmp_path)
    now = datetime.now(timezone.utc)
    failed_calls = [
        make_dependency_span(index, is_error=index <= 2, observed_at=now)
        for index in range(1, 4)
    ]
    assert store.insert_dependency_spans(failed_calls) == 3

    result = detector.evaluate("orders-api", now=now)
    assert result["active_incidents"] == 1

    incident = store.list_incidents("orders-api")[0]
    assert incident["kind"] == "dependency_error_rate:service:payments-api:POST"
    assert incident["severity"] == "critical"
    details = json.loads(incident["details"])
    assert details["evidence_type"] == "outbound_dependency"
    assert details["call_count"] == 3
    assert details["error_count"] == 2
    assert details["error_rate"] == 0.6667
    assert "does not establish" in details["interpretation"]

    recovery_calls = [
        make_dependency_span(index, is_error=False, observed_at=now)
        for index in range(10, 16)
    ]
    assert store.insert_dependency_spans(recovery_calls) == 6

    recovered = detector.evaluate("orders-api", now=now + timedelta(seconds=1))
    assert recovered["active_incidents"] == 0
    assert store.get_incident(int(incident["id"]))["status"] == "resolved"


def test_dependency_signal_waits_for_minimum_samples(tmp_path):
    store, detector = create_detector(tmp_path)
    now = datetime.now(timezone.utc)
    two_calls = [
        make_dependency_span(index, is_error=True, observed_at=now)
        for index in range(20, 22)
    ]
    store.insert_dependency_spans(two_calls)

    first = detector.evaluate("orders-api", now=now)
    assert first["active_incidents"] == 0
    assert store.list_incidents("orders-api") == []

    final_call = make_dependency_span(22, is_error=True, observed_at=now)
    store.insert_dependency_spans([final_call])
    second = detector.evaluate("orders-api", now=now + timedelta(seconds=1))
    assert second["active_incidents"] == 1


def test_dependency_incident_resolves_when_edge_leaves_detection_window(tmp_path):
    store, detector = create_detector(tmp_path)
    now = datetime.now(timezone.utc)
    calls = [
        make_dependency_span(index, is_error=True, observed_at=now)
        for index in range(30, 33)
    ]
    store.insert_dependency_spans(calls)
    detector.evaluate("orders-api", now=now)

    incident = store.list_incidents("orders-api")[0]
    assert incident["status"] == "open"

    after_window = detector.evaluate("orders-api", now=now + timedelta(minutes=6))
    assert after_window["active_incidents"] == 0
    assert store.get_incident(int(incident["id"]))["status"] == "resolved"



def test_dependency_incident_is_preserved_when_fresh_sample_count_falls_below_minimum(tmp_path):
    store, detector = create_detector(tmp_path)
    now = datetime.now(timezone.utc)
    calls = [
        make_dependency_span(index, is_error=True, observed_at=now - timedelta(seconds=250))
        for index in range(40, 42)
    ]
    calls.append(make_dependency_span(42, is_error=True, observed_at=now))
    store.insert_dependency_spans(calls)

    detector.evaluate("orders-api", now=now)
    incident = store.list_incidents("orders-api")[0]
    assert incident["status"] == "open"

    # Only one recent call remains in the five-minute window. There is not
    # enough evidence to call this dependency healthy or to open a new alert.
    sparse = detector.evaluate("orders-api", now=now + timedelta(seconds=60))
    assert sparse["active_incidents"] == 1
    assert store.get_incident(int(incident["id"]))["status"] == "open"
