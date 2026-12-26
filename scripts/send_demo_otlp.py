#!/usr/bin/env python3
"""Send deterministic, synthetic OTLP/HTTP JSON server spans to API Steward.

This is a local integration-test helper. It does not contact third-party services.
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any


def build_payload(service: str, count: int = 15) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    spans: list[dict[str, Any]] = []
    for index in range(count):
        ended_at = now - timedelta(seconds=count - index - 1)
        duration_ms = 1350 if index in {3, 11} else 120 + (index * 17 % 90)
        started_at = ended_at - timedelta(milliseconds=duration_ms)
        spans.append(
            {
                "traceId": uuid.uuid4().hex,
                "spanId": uuid.uuid4().hex[:16],
                "kind": 2,
                "startTimeUnixNano": str(int(started_at.timestamp() * 1_000_000_000)),
                "endTimeUnixNano": str(int(ended_at.timestamp() * 1_000_000_000)),
                "attributes": [
                    {"key": "http.request.method", "value": {"stringValue": "POST"}},
                    {
                        "key": "http.response.status_code",
                        "value": {"intValue": str(503 if index < 5 else 200)},
                    },
                    {"key": "http.route", "value": {"stringValue": "/v1/payments"}},
                ],
            }
        )
    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [{"key": "service.name", "value": {"stringValue": service}}]
                },
                "scopeSpans": [{"spans": spans}],
            }
        ]
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--url",
        default="http://127.0.0.1:8000/v1/otlp/v1/traces",
        help="API Steward OTLP/HTTP JSON receiver URL",
    )
    parser.add_argument("--service", default="payments-api", help="OTel service.name value")
    parser.add_argument("--count", type=int, default=15, choices=range(10, 501))
    parser.add_argument(
        "--token",
        default=os.getenv("API_STEWARD_INGEST_TOKEN"),
        help="service-scoped bearer token (or set API_STEWARD_INGEST_TOKEN)",
    )
    args = parser.parse_args()
    if not args.token:
        parser.error("a service-scoped token is required via --token or API_STEWARD_INGEST_TOKEN")

    payload = build_payload(args.service, args.count)
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    request = urllib.request.Request(
        args.url,
        data=encoded,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {args.token}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            result = json.loads(response.read().decode("utf-8") or "{}")
            print(f"OTLP export accepted: HTTP {response.status}")
            print(f"Service: {args.service} | server spans sent: {args.count}")
            if result:
                print(json.dumps(result, indent=2))
            endpoint = urllib.parse.urlsplit(args.url)
            origin = urllib.parse.urlunsplit((endpoint.scheme, endpoint.netloc, "", "", ""))
            service_path = urllib.parse.quote(args.service, safe="")
            print(f"Inspect: {origin}/v1/services/{service_path}/status")
            print(f"Dashboard: {origin}/")
            return 0
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        print(f"OTLP export rejected: HTTP {exc.code}: {detail}")
        return 1
    except (urllib.error.URLError, TimeoutError) as exc:
        print(f"Could not reach API Steward at {args.url}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
