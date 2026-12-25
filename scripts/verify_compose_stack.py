#!/usr/bin/env python3
"""Verify that the Compose demo's real OTLP traffic is visible through API Steward."""

from __future__ import annotations  # noqa: I001

import http.cookiejar
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request


BASE_URL = os.getenv("API_STEWARD_SMOKE_BASE_URL", "http://127.0.0.1:8000")
USERNAME = os.environ["API_STEWARD_BOOTSTRAP_ADMIN_USERNAME"]
PASSWORD = os.environ["API_STEWARD_BOOTSTRAP_ADMIN_PASSWORD"]
SERVICE = "payments-api"


def request_json(
    opener: urllib.request.OpenerDirector,
    path: str,
    *,
    method: str = "GET",
    payload: dict[str, str] | None = None,
) -> object:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        f"{BASE_URL}{path}",
        data=body,
        method=method,
        headers={"Content-Type": "application/json"} if body is not None else {},
    )
    with opener.open(request, timeout=5) as response:
        return json.load(response)


def main() -> int:
    cookies = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookies))

    login = request_json(
        opener,
        "/v1/auth/login",
        method="POST",
        payload={"username": USERNAME, "password": PASSWORD},
    )
    if not isinstance(login, dict) or not login.get("authenticated"):
        raise RuntimeError("Operator login did not establish an authenticated session")

    query = urllib.parse.urlencode({"service": SERVICE, "limit": 100})
    deadline = time.monotonic() + 60
    events: list[dict[str, object]] = []
    while time.monotonic() < deadline:
        result = request_json(opener, f"/v1/events?{query}")
        if not isinstance(result, list):
            raise RuntimeError("The authenticated events endpoint returned an unexpected payload")
        events = [event for event in result if isinstance(event, dict)]
        if len(events) >= 10:
            break
        time.sleep(2)

    if len(events) < 10:
        raise RuntimeError(
            f"Expected at least 10 ingested {SERVICE} request events after real demo traffic; found {len(events)}"
        )

    failures = [event for event in events if 500 <= int(event.get("status_code", 0)) <= 599]
    if not failures:
        raise RuntimeError("Expected the synthetic demo failures to arrive as HTTP 5xx request events")

    services = request_json(opener, "/v1/services")
    if not isinstance(services, list) or not any(
        isinstance(service, dict) and service.get("service") == SERVICE for service in services
    ):
        raise RuntimeError(f"{SERVICE} is missing from the authenticated service inventory")

    print(
        f"Compose telemetry verified: {len(events)} {SERVICE} request events, "
        f"{len(failures)} HTTP 5xx events, authenticated service inventory present."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
