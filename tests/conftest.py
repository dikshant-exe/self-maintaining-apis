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
    config = Settings(
        database_path=database_path,
        detection_window_seconds=300,
        minimum_samples=10,
        error_rate_threshold=0.2,
        p95_latency_threshold_ms=1000,
    )
    detector = Detector(store, config)
    monkeypatch.setattr("api_steward.main.store", store)
    monkeypatch.setattr("api_steward.main.detector", detector)
    monkeypatch.setattr("api_steward.main.settings", config)
    return TestClient(app)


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
