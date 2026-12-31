#!/usr/bin/env python3
"""Run a bounded, fixed-concurrency soak probe against the local demo API.

This is a repeatable regression exercise, not a capacity benchmark. It stops
starting requests at the deadline and caps duration, workers and request timeouts.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import math
import statistics
import threading
import time
import urllib.error
import urllib.request
from collections import Counter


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
    parser.add_argument("--duration-seconds", type=int, default=60, help="Run duration (10–300 seconds)")
    parser.add_argument("--concurrency", type=int, default=4, help="Fixed worker count (1–16)")
    parser.add_argument("--timeout", type=float, default=10.0, help="Per-request timeout, at most 10 seconds")
    args = parser.parse_args()
    if not 10 <= args.duration_seconds <= 300:
        parser.error("--duration-seconds must be between 10 and 300")
    if not 1 <= args.concurrency <= 16:
        parser.error("--concurrency must be between 1 and 16")
    if not 0 < args.timeout <= 10:
        parser.error("--timeout must be greater than 0 and no more than 10 seconds")

    deadline = time.monotonic() + args.duration_seconds
    results: list[tuple[float, int | None, str | None]] = []
    lock = threading.Lock()

    def worker() -> None:
        while time.monotonic() < deadline:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            result = request_once(args.url, min(args.timeout, max(0.1, remaining)))
            with lock:
                results.append(result)

    started = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        futures = [pool.submit(worker) for _ in range(args.concurrency)]
        for future in futures:
            future.result()
    elapsed = time.perf_counter() - started

    if not results:
        print("No requests completed before the deadline.")
        return 1

    latencies = [duration * 1000 for duration, _, _ in results]
    statuses = [status for _, status, _ in results if status is not None]
    transport_errors = [error for _, status, error in results if status is None]
    non_2xx = sum(not 200 <= status <= 299 for status in statuses)

    print(
        f"Duration: {args.duration_seconds}s; concurrency: {args.concurrency}; "
        f"completed: {len(results)}; elapsed: {elapsed:.2f}s"
    )
    print(
        f"HTTP 2xx: {len(statuses) - non_2xx}; non-2xx: {non_2xx}; "
        f"transport errors: {len(transport_errors)}"
    )
    print(
        f"Latency ms: p50={statistics.median(latencies):.1f}, "
        f"p95={percentile(latencies, 0.95):.1f}, "
        f"p99={percentile(latencies, 0.99):.1f}; "
        f"throughput={len(results) / elapsed:.1f} req/s"
    )
    if statuses:
        print(
            "HTTP status counts: "
            + ", ".join(
                f"{status}={count}" for status, count in sorted(Counter(statuses).items())
            )
        )
    if transport_errors:
        print(f"First transport error: {transport_errors[0]}")
    return 1 if non_2xx or transport_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
