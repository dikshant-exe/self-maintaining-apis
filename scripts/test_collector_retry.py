#!/usr/bin/env python3
"""Exercise persistent Collector queue recovery across an API outage and restart."""

from __future__ import annotations  # noqa: I001

import http.cookiejar
import json
import os
import subprocess
import time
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


def read_events(opener: urllib.request.OpenerDirector) -> list[dict[str, object]]:
    query = urllib.parse.urlencode({"service": SERVICE, "limit": 500})
    result = request_json(opener, f"/v1/events?{query}")
    if not isinstance(result, list):
        raise RuntimeError("Authenticated events endpoint returned an unexpected payload")
    return [item for item in result if isinstance(item, dict)]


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
        raise RuntimeError("Could not authenticate before Collector outage test")

    before = read_events(opener)
    before_ids = {str(event.get("event_id")) for event in before}
    paused = False
    try:
        subprocess.run(["docker", "compose", "pause", "api-steward"], check=True, timeout=30)
        paused = True
        subprocess.run(
            ["python", "scripts/drive_demo_api.py", "--count", "10"],
            check=True,
            timeout=60,
        )
        # Allow the Collector to persist failed-export batches before restarting it.
        time.sleep(5)
        subprocess.run(
            ["docker", "compose", "restart", "--timeout", "10", "otel-collector"],
            check=True,
            timeout=45,
        )
        # Give the restarted Collector a moment to reopen its on-disk queue.
        time.sleep(3)
    finally:
        if paused:
            subprocess.run(["docker", "compose", "unpause", "api-steward"], check=True, timeout=30)

    deadline = time.monotonic() + 60
    new_events: list[dict[str, object]] = []
    while time.monotonic() < deadline:
        new_events = [
            event for event in read_events(opener)
            if str(event.get("event_id")) not in before_ids
        ]
        if len(new_events) >= 5:
            break
        time.sleep(2)

    if len(new_events) < 5:
        raise RuntimeError(
            "Collector did not recover its queued events after API and Collector restart: "
            f"expected at least 5 new events, received {len(new_events)}"
        )

    failures = sum(500 <= int(event.get("status_code", 0)) <= 599 for event in new_events)
    print(
        "Persistent Collector queue verified: "
        f"{len(new_events)} new {SERVICE} events arrived after the API recovered; "
        f"{failures} were synthetic HTTP 5xx events."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
