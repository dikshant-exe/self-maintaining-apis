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

        return {
            "service": service,
            "sample_count": sample_count,
            "error_rate_5xx": round(error_rate, 4) if error_rate is not None else None,
            "p95_latency_ms": round(p95, 2) if p95 is not None else None,
            "active_incidents": self.store.active_incident_count(service),
        }
