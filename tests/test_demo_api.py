from fastapi.testclient import TestClient

from examples.demo_api import app as demo_app


def test_demo_api_health_is_separate_from_test_endpoints():
    client = TestClient(demo_app)
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_demo_api_fault_mode_returns_controlled_503():
    client = TestClient(demo_app)
    response = client.get("/v1/payments?fail=true")
    assert response.status_code == 503
    assert response.json()["detail"] == "Synthetic demo failure"


def test_demo_api_caps_injected_latency():
    client = TestClient(demo_app)
    response = client.get("/v1/payments?delay_ms=2501")
    assert response.status_code == 422
