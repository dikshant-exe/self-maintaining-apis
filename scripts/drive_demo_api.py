#!/usr/bin/env python3
"""Generate real HTTP requests against the Compose demo API.

The demo API is auto-instrumented; spans travel through the local Collector to API Steward.
"""

from __future__ import annotations

import argparse
import time
import urllib.error
import urllib.parse
import urllib.request


def wait_for(url: str, label: str, timeout_seconds: int = 45) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2):
                print(f"{label} is ready")
                return True
        except (OSError, urllib.error.URLError, TimeoutError, urllib.error.HTTPError):
            time.sleep(0.5)
    print(f"Timed out waiting for {label} at {url}")
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8080/v1/payments")
    parser.add_argument("--health-url", default="http://127.0.0.1:8080/healthz")
    parser.add_argument("--collector-health-url", default="http://127.0.0.1:13133/")
    parser.add_argument("--dashboard-url", default="http://127.0.0.1:8000/")
    parser.add_argument("--count", type=int, default=15, choices=range(10, 101))
    args = parser.parse_args()

    if not wait_for(args.health_url, "Demo API"):
        return 1
    if not wait_for(args.collector_health_url, "OpenTelemetry Collector"):
        return 1

    error_count = max(1, round(args.count / 3))
    slow_index = args.count - 1
    results: list[int] = []
    for index in range(args.count):
        query: dict[str, str] = {}
        if index < error_count:
            query["fail"] = "true"
        if index == slow_index:
            query["delay_ms"] = "1400"
        separator = "&" if "?" in args.url else "?"
        url = args.url + (separator + urllib.parse.urlencode(query) if query else "")
        request = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                results.append(response.status)
        except urllib.error.HTTPError as exc:
            results.append(exc.code)
        except (urllib.error.URLError, TimeoutError) as exc:
            print(f"Could not reach demo API: {exc}")
            return 1
        time.sleep(0.1)

    # The Compose demo configures a one-second BatchSpanProcessor schedule delay.
    time.sleep(2)
    print(f"Completed {len(results)} instrumented requests against {args.url}")
    print(f"HTTP 5xx responses: {sum(500 <= status <= 599 for status in results)}")
    print(f"Open {args.dashboard_url} and select payments-api.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
