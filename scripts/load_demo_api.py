#!/usr/bin/env python3
"""Run a bounded concurrent request burst against the local Compose demo API.

This is a repeatable smoke/load probe, not a sustained production benchmark.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import math
import statistics
import time
import urllib.error
import urllib.request


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    index = max(0, math.ceil(fraction * len(ordered)) - 1)
    return ordered[index]


def request_once(url: str, timeout: float) -> tuple[float, int | None, str | None]:
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            response.read()
            return time.perf_counter() - started, response.status, None
    except urllib.error.HTTPError as exc:
        return time.perf_counter() - started, exc.code, None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return time.perf_counter() - started, None, str(exc)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8080/v1/payments")
    parser.add_argument("--requests", type=int, default=120, choices=range(20, 1001))
    parser.add_argument("--concurrency", type=int, default=8, choices=range(1, 33))
    parser.add_argument("--timeout", type=float, default=10.0)
    args = parser.parse_args()

    started = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        results = list(
            pool.map(lambda _: request_once(args.url, args.timeout), range(args.requests))
        )
    elapsed = time.perf_counter() - started

    latencies = [duration * 1000 for duration, _, _ in results]
    statuses = [status for _, status, _ in results if status is not None]
    transport_errors = [error for _, status, error in results if status is None]
    http_5xx = sum(500 <= status <= 599 for status in statuses)
    success = sum(200 <= status <= 299 for status in statuses)

    print(f"Requests: {args.requests}; concurrency: {args.concurrency}; elapsed: {elapsed:.2f}s")
    print(
        f"HTTP 2xx: {success}; HTTP 5xx: {http_5xx}; "
        f"other HTTP: {len(statuses) - success - http_5xx}; transport errors: {len(transport_errors)}"
    )
    print(
        f"Latency ms: p50={statistics.median(latencies):.1f}, "
        f"p95={percentile(latencies, 0.95):.1f}, "
        f"p99={percentile(latencies, 0.99):.1f}; "
        f"throughput={len(results) / elapsed:.1f} req/s"
    )
    if transport_errors:
        print(f"First transport error: {transport_errors[0]}")
        return 1
    if success != args.requests:
        print("Expected every non-failure demo request to return HTTP 2xx.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
