from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from api_steward.detector import Detector
from api_steward.main import app
from api_steward.settings import Settings
from api_steward.store import Store


@pytest.fixture
def client(tmp_path, monkeypatch):
    database_path = str(tmp_path / "test.sqlite3")
    store = Store(database_path)
    tokens = {
        "checkout-api": "checkout-test-token-0123456789abcdef-012345",
        "orders-api": "orders-test-token-0123456789abcdef-012345",
        "future-clock-api": "future-clock-test-token-0123456789abcdef",
        "clock-api": "clock-api-test-token-0123456789abcdef-012345",
    }
    config = Settings(
        database_path=database_path,
        detection_window_seconds=300,
        minimum_samples=10,
        error_rate_threshold=0.2,
        p95_latency_threshold_ms=1000,
        ingest_auth_required=True,
        service_ingest_tokens=tokens,
        operator_access_token="operator-test-secret-0123456789abcdef-012345",
        operator_session_ttl_seconds=3600,
    )
    detector = Detector(store, config)
    monkeypatch.setattr("api_steward.main.store", store)
    monkeypatch.setattr("api_steward.main.detector", detector)
    monkeypatch.setattr("api_steward.main.settings", config)
    test_client = TestClient(
        app,
        headers={"Authorization": f"Bearer {tokens['checkout-api']}"},
    )
    login = test_client.post(
        "/v1/auth/login",
        json={"access_token": config.operator_access_token},
    )
    assert login.status_code == 200, login.text
    test_client.headers.update({"X-CSRF-Token": login.json()["csrf_token"]})
    return test_client


def event_payload(index: int, *, status_code: int = 200, latency_ms: float = 100.0) -> dict:
    return {
        "event_id": f"event-{index}",
        "service": "checkout-api",
        "route": "/v1/checkout",
        "method": "POST",
        "status_code": status_code,
        "latency_ms": latency_ms,
        "observed_at": datetime.now(timezone.utc).isoformat(),
    }
