from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError

from api_steward.models import DependencySpan, RequestEvent


class OtlpParseResult:
    def __init__(
        self,
        events: list[RequestEvent],
        rejected_spans: int,
        ignored_spans: int,
        received_spans: int = 0,
        service_names: set[str] | None = None,
        dependencies: list[DependencySpan] | None = None,
    ) -> None:
        self.events = events
        self.rejected_spans = rejected_spans
        self.ignored_spans = ignored_spans
        self.received_spans = received_spans
        self.service_names = service_names or set()
        self.dependencies = dependencies or []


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


def _valid_identifier(value: Any, *, maximum: int = 128) -> str | None:
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate or len(candidate) > maximum:
        return None
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", candidate):
        return None
    return candidate


def _operation(value: Any, fallback: str) -> str:
    candidate = _valid_identifier(value, maximum=64)
    return candidate if candidate else fallback


def _client_dependency(
    span: dict[str, Any],
    attributes: dict[str, Any],
    service: Any,
    trace_id: Any,
    span_id: Any,
    start: datetime | None,
    end: datetime | None,
) -> DependencySpan | None:
    source_service = _valid_identifier(service)
    normalized_trace_id = trace_id.lower() if isinstance(trace_id, str) else ""
    normalized_span_id = span_id.lower() if isinstance(span_id, str) else ""
    parent_span_id = span.get("parentSpanId")
    normalized_parent_id = (
        parent_span_id.lower()
        if isinstance(parent_span_id, str) and re.fullmatch(r"[0-9a-fA-F]{16}", parent_span_id)
        else None
    )

    if (
        source_service is None
        or not re.fullmatch(r"[0-9a-f]{32}", normalized_trace_id)
        or not re.fullmatch(r"[0-9a-f]{16}", normalized_span_id)
        or start is None
        or end is None
        or end < start
    ):
        return None

    dependency_type: str
    dependency: str | None = None
    operation = "request"
    http_method = _valid_identifier(
        attributes.get("http.request.method", attributes.get("http.method")),
        maximum=16,
    )
    http_operation = http_method.upper() if http_method else "request"

    # Prefer logical service identities. Network addresses and full URLs are
    # deliberately never persisted because they may reveal private topology.
    server_service = _valid_identifier(attributes.get("server.service.name"))
    peer_service = _valid_identifier(attributes.get("peer.service"))
    if server_service:
        dependency_type = "service"
        dependency = server_service
        operation = _operation(attributes.get("rpc.method"), http_operation)
    elif peer_service:
        dependency_type = "service"
        dependency = peer_service
        operation = _operation(attributes.get("rpc.method"), http_operation)
    else:
        database_system = _valid_identifier(
            attributes.get("db.system.name", attributes.get("db.system")),
            maximum=48,
        )
        rpc_service = _valid_identifier(attributes.get("rpc.service"))
        messaging_system = _valid_identifier(attributes.get("messaging.system"), maximum=48)

        if database_system:
            dependency_type = "database"
            dependency = f"db:{database_system.lower()}"
            operation = _operation(
                attributes.get("db.operation.name", attributes.get("db.operation")),
                "operation",
            )
        elif rpc_service:
            dependency_type = "rpc"
            dependency = f"rpc:{rpc_service}"
            operation = _operation(attributes.get("rpc.method"), "call")
        elif messaging_system:
            dependency_type = "messaging"
            dependency = f"messaging:{messaging_system.lower()}"
            operation = _operation(attributes.get("messaging.operation.type"), "operation")
        elif http_method:
            dependency_type = "http"
            dependency = "http:remote"
            operation = http_method.upper()
        else:
            return None

    status_code = _integer(
        attributes.get("http.response.status_code", attributes.get("http.status_code"))
    )
    span_status = span.get("status")
    status_code_value = _integer(span_status.get("code")) if isinstance(span_status, dict) else None
    status_label = span_status.get("code") if isinstance(span_status, dict) else None
    status_error = status_code_value == 2 or status_label in ("STATUS_CODE_ERROR", "ERROR")
    is_error = status_error or (status_code is not None and status_code >= 500)

    try:
        return DependencySpan(
            trace_id=normalized_trace_id,
            span_id=normalized_span_id,
            parent_span_id=normalized_parent_id,
            source_service=source_service,
            dependency=dependency,
            dependency_type=dependency_type,
            operation=operation,
            status_code=status_code if status_code is not None and 100 <= status_code <= 599 else None,
            is_error=is_error,
            latency_ms=(end - start).total_seconds() * 1000,
            observed_at=end,
        )
    except ValidationError:
        return None


def parse_otlp_traces(payload: dict[str, Any], max_spans: int = 5000) -> OtlpParseResult:
    """Normalize HTTP SERVER events and redacted CLIENT dependency edges.

    Only allowlisted semantic attributes are retained. Request/response bodies,
    query strings, headers, SQL text, URLs, network addresses, exception messages,
    span events and arbitrary attributes are discarded.
    """
    resource_spans = payload.get("resourceSpans", [])
    if not isinstance(resource_spans, list):
        return OtlpParseResult([], 0, 0)

    events: list[RequestEvent] = []
    dependencies: list[DependencySpan] = []
    rejected = 0
    ignored = 0
    seen = 0
    received_spans = 0
    service_names: set[str] = set()

    for resource_span in resource_spans:
        if not isinstance(resource_span, dict):
            continue
        resource = resource_span.get("resource")
        resource_attributes = _attribute_map(
            resource.get("attributes") if isinstance(resource, dict) else []
        )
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
                attributes = _attribute_map(span.get("attributes"))
                start = _timestamp(span.get("startTimeUnixNano"))
                end = _timestamp(span.get("endTimeUnixNano"))
                trace_id = span.get("traceId")
                span_id = span.get("spanId")

                if kind in (3, "3", "SPAN_KIND_CLIENT"):
                    dependency = _client_dependency(
                        span,
                        attributes,
                        service,
                        trace_id,
                        span_id,
                        start,
                        end,
                    )
                    if dependency is None:
                        ignored += 1
                    else:
                        dependencies.append(dependency)
                    continue

                if kind not in (2, "2", "SPAN_KIND_SERVER"):
                    ignored += 1
                    continue

                status_code = _integer(
                    attributes.get("http.response.status_code", attributes.get("http.status_code"))
                )
                method = attributes.get("http.request.method", attributes.get("http.method", "GET"))
                route = attributes.get("http.route") or "/__unmatched__"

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

    return OtlpParseResult(
        events,
        rejected,
        ignored,
        received_spans=received_spans,
        service_names=service_names,
        dependencies=dependencies,
    )
