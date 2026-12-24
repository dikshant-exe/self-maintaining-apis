from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError

from api_steward.models import RequestEvent


class OtlpParseResult:
    def __init__(
        self,
        events: list[RequestEvent],
        rejected_spans: int,
        ignored_spans: int,
        received_spans: int = 0,
        service_names: set[str] | None = None,
    ) -> None:
        self.events = events
        self.rejected_spans = rejected_spans
        self.ignored_spans = ignored_spans
        self.received_spans = received_spans
        self.service_names = service_names or set()


def _attribute_map(attributes: Any) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if not isinstance(attributes, list):
        return result
    for item in attributes:
        if not isinstance(item, dict) or not isinstance(item.get("key"), str):
            continue
        raw = item.get("value")
        if not isinstance(raw, dict):
            continue
        for field in ("stringValue", "intValue", "doubleValue", "boolValue"):
            if field in raw:
                result[item["key"]] = raw[field]
                break
    return result


def _integer(value: Any) -> int | None:
    try:
        if value is None or isinstance(value, bool):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _timestamp(value: Any) -> datetime | None:
    raw = _integer(value)
    if raw is None or raw <= 0:
        return None
    try:
        return datetime.fromtimestamp(raw / 1_000_000_000, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def parse_otlp_traces(payload: dict[str, Any], max_spans: int = 5000) -> OtlpParseResult:
    """Convert OTLP/HTTP JSON SERVER spans into the deliberately small event schema.

    Only a whitelist of attributes is retained. Bodies, query strings, headers,
    exception messages, span events and arbitrary span attributes are discarded.
    """
    resource_spans = payload.get("resourceSpans", [])
    if not isinstance(resource_spans, list):
        return OtlpParseResult([], 0, 0)

    events: list[RequestEvent] = []
    rejected = 0
    ignored = 0
    seen = 0
    received_spans = 0
    service_names: set[str] = set()

    for resource_span in resource_spans:
        if not isinstance(resource_span, dict):
            continue
        resource = resource_span.get("resource")
        resource_attributes = _attribute_map(resource.get("attributes") if isinstance(resource, dict) else [])
        service = resource_attributes.get("service.name")
        if isinstance(service, str):
            service_names.add(service)
        scopes = resource_span.get("scopeSpans", [])
        if not isinstance(scopes, list):
            continue
        for scope in scopes:
            if not isinstance(scope, dict):
                continue
            spans = scope.get("spans", [])
            if not isinstance(spans, list):
                continue
            received_spans += len(spans)
            if seen >= max_spans:
                rejected += len(spans)
                continue
            for span_index, span in enumerate(spans):
                if seen >= max_spans:
                    rejected += len(spans) - span_index
                    break
                seen += 1
                if not isinstance(span, dict):
                    rejected += 1
                    continue
                kind = span.get("kind")
                if kind not in (2, "2", "SPAN_KIND_SERVER"):
                    ignored += 1
                    continue

                attributes = _attribute_map(span.get("attributes"))
                status_code = _integer(
                    attributes.get("http.response.status_code", attributes.get("http.status_code"))
                )
                method = attributes.get("http.request.method", attributes.get("http.method", "GET"))
                route = attributes.get("http.route") or "/__unmatched__"
                start = _timestamp(span.get("startTimeUnixNano"))
                end = _timestamp(span.get("endTimeUnixNano"))
                trace_id = span.get("traceId")
                span_id = span.get("spanId")

                if (
                    not isinstance(service, str)
                    or not isinstance(trace_id, str)
                    or not isinstance(span_id, str)
                    or status_code is None
                    or start is None
                    or end is None
                    or end < start
                    or not isinstance(method, str)
                ):
                    rejected += 1
                    continue

                try:
                    events.append(
                        RequestEvent(
                            event_id=f"otlp-{trace_id}-{span_id}",
                            service=service,
                            route=route,
                            method=method.upper(),
                            status_code=status_code,
                            latency_ms=(end - start).total_seconds() * 1000,
                            observed_at=end,
                        )
                    )
                except (ValidationError, ValueError):
                    rejected += 1

    return OtlpParseResult(events, rejected, ignored, received_spans=received_spans, service_names=service_names)
