from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

from api_steward.settings import Settings
from api_steward.store import Store


def percentile(values: list[float], percentile_value: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(percentile_value * len(ordered)) - 1)
    return ordered[index]


class Detector:
    def __init__(self, store: Store, config: Settings) -> None:
        self.store = store
        self.config = config

    def evaluate_dependency_signals(
        self,
        service: str,
        since: datetime,
        current: datetime,
    ) -> None:
        """Open/update/resolve dependency error incidents from sampled CLIENT spans.

        A dependency is evaluated only after minimum_samples calls. The detector
        reuses the configured request 5xx threshold and never describes correlation
        as proof of causality.
        """
        dependency_scan_limit = 5000
        edges = self.store.dependency_summaries_since(
            since,
            until=current,
            service=service,
            limit=dependency_scan_limit,
        )
        # If the bounded query saturates, some groups may have been omitted.
        # Do not interpret omitted groups as recovered in that case.
        dependency_scan_complete = len(edges) < dependency_scan_limit
        observed_kinds: set[str] = set()

        for edge in edges:
            kind = (
                f"dependency_error_rate:{edge['dependency_type']}:"
                f"{edge['dependency']}:{edge['operation']}"
            )
            observed_kinds.add(kind)
            if int(edge["call_count"]) < self.config.minimum_samples:
                continue

            error_rate = float(edge["error_rate"])
            if error_rate >= self.config.error_rate_threshold:
                severity = "critical" if error_rate >= 0.50 else "warning"
                self.store.open_or_update_incident(
                    service,
                    kind,
                    severity,
                    f"Elevated errors on {edge['dependency']} ({edge['operation']})",
                    {
                        "evidence_type": "outbound_dependency",
                        "dependency": edge["dependency"],
                        "dependency_type": edge["dependency_type"],
                        "operation": edge["operation"],
                        "call_count": int(edge["call_count"]),
                        "error_count": int(edge["error_count"]),
                        "error_rate": round(error_rate, 4),
                        "threshold": self.config.error_rate_threshold,
                        "minimum_samples": self.config.minimum_samples,
                        "window_seconds": self.config.detection_window_seconds,
                        "interpretation": (
                            "Correlated CLIENT-span evidence; this signal does not "
                            "establish that the dependency caused a service incident."
                        ),
                    },
                    current,
                    last_seen_at=datetime.fromisoformat(edge["latest_call_at"]),
                )
            else:
                existing = self.store.find_open_incident(service, kind)
                if existing:
                    self.store.resolve_incident(int(existing["id"]), current)

        # A missing edge is no longer represented in the active window. Edges
        # that remain but fall below minimum_samples are retained as unknown.
        if dependency_scan_complete:
            for incident in self.store.list_open_incidents(service):
                kind = str(incident["kind"])
                if kind.startswith("dependency_error_rate:") and kind not in observed_kinds:
                    self.store.resolve_incident(int(incident["id"]), current)

    def evaluate(self, service: str, now: datetime | None = None) -> dict[str, Any]:
        current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        since = current - timedelta(seconds=self.config.detection_window_seconds)
        events = self.store.recent_events(service, since, until=current)
        sample_count = len(events)
        latencies = [float(row["latency_ms"]) for row in events]
        p95 = percentile(latencies, 0.95)
        error_rate = (
            sum(1 for row in events if 500 <= int(row["status_code"]) <= 599) / sample_count
            if sample_count
            else None
        )

        if sample_count >= self.config.minimum_samples:
            # An incident's last-seen timestamp is tied to telemetry evidence, not
            # to a dashboard/API poll that happens to re-evaluate the same window.
            latest_event_at = datetime.fromisoformat(events[-1]["observed_at"])
            if error_rate is not None and error_rate >= self.config.error_rate_threshold:
                severity = "critical" if error_rate >= 0.50 else "warning"
                self.store.open_or_update_incident(
                    service,
                    "high_5xx_rate",
                    severity,
                    f"Elevated 5xx error rate for {service}",
                    {
                        "sample_count": sample_count,
                        "error_rate_5xx": round(error_rate, 4),
                        "threshold": self.config.error_rate_threshold,
                        "window_seconds": self.config.detection_window_seconds,
                    },
                    current,
                    last_seen_at=latest_event_at,
                )
            else:
                existing = self.store.find_open_incident(service, "high_5xx_rate")
                if existing:
                    self.store.resolve_incident(int(existing["id"]), current)

            if p95 is not None and p95 >= self.config.p95_latency_threshold_ms:
                severity = "critical" if p95 >= self.config.p95_latency_threshold_ms * 3 else "warning"
                self.store.open_or_update_incident(
                    service,
                    "high_p95_latency",
                    severity,
                    f"Elevated p95 latency for {service}",
                    {
                        "sample_count": sample_count,
                        "p95_latency_ms": round(p95, 2),
                        "threshold_ms": self.config.p95_latency_threshold_ms,
                        "window_seconds": self.config.detection_window_seconds,
                    },
                    current,
                    last_seen_at=latest_event_at,
                )
            else:
                existing = self.store.find_open_incident(service, "high_p95_latency")
                if existing:
                    self.store.resolve_incident(int(existing["id"]), current)

        self.evaluate_dependency_signals(service, since, current)

        return {
            "service": service,
            "sample_count": sample_count,
            "error_rate_5xx": round(error_rate, 4) if error_rate is not None else None,
            "p95_latency_ms": round(p95, 2) if p95 is not None else None,
            "active_incidents": self.store.active_incident_count(service),
        }
