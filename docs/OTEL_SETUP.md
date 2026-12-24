# OpenTelemetry setup: trace ingestion

API Steward accepts one service's OpenTelemetry Protocol (OTLP) HTTP JSON trace export at POST /v1/otlp/v1/traces. HTTP SERVER spans become normalized request events; CLIENT spans become redacted outbound dependency evidence.

Ingestion authentication is required by default. Configure a unique, random bearer token for each service using `API_STEWARD_SERVICE_INGEST_TOKENS`, a JSON object mapping service.name to token. Tokens must contain at least 32 ASCII characters. The configured service identity is derived from the credential; a client cannot use one service's token to write events for another service.

Example environment configuration:

```text
API_STEWARD_INGEST_AUTH_REQUIRED=true
API_STEWARD_SERVICE_INGEST_TOKENS={"orders-api":"<random-token-at-least-32-characters>"}
API_STEWARD_MAX_INGEST_REQUESTS_PER_MINUTE=120
API_STEWARD_MAX_INGEST_EVENTS_PER_MINUTE=6000
```

Generate a fresh token with a cryptographically secure random generator. Do not reuse the repository's local Compose demo token outside loopback-only development. Rotate a service token by updating the environment mapping and restarting the control plane/Collector. Tokens are not written to the database or returned by configuration endpoints.

Each single-event, batch or OTLP ingest request must use `Authorization: Bearer <service-token>`. A batch must contain one service only. An OTLP export must contain one resource service only. These boundaries keep a credential scoped to one service.

Required resource identity: service.name.
Useful span attributes: http.request.method, http.response.status_code and http.route. If http.route is absent, events are grouped under /__unmatched__ rather than storing a raw URL that may contain identifiers.

Only service name, route template, HTTP method, response status, duration, span identity and span end time are retained. Bodies, headers, query strings, exception messages, span events and arbitrary attributes are discarded. CLIENT spans are not counted as inbound requests. They are summarized separately as dependency calls so downstream traffic does not inflate the service request rate.

## 1. Start the control plane
Create a virtual environment, install the project with its dev dependencies and launch:
- python -m pip install -e ".[dev]"
- uvicorn api_steward.main:app --reload --app-dir src

Dashboard: http://127.0.0.1:8000/
API docs: http://127.0.0.1:8000/docs

## 2. Start an OpenTelemetry Collector
Use examples/otel-collector.yaml. It listens for OTLP/HTTP on port 4318 and exports traces to API Steward using JSON encoding.

The exporter appends /v1/traces to its configured base endpoint. With the sample config, the final receiver path is /v1/otlp/v1/traces.

When running the Collector in a container while the API runs on the host, host.docker.internal may not resolve on every Linux distribution. Replace it with a host address reachable from the Collector, or run both services on the same Docker network and use the API service name.

## 3. Instrument FastAPI
Install the OpenTelemetry Python distribution and OTLP exporter:
- python -m pip install opentelemetry-distro opentelemetry-exporter-otlp
- opentelemetry-bootstrap -a install

Set the service identity and exporter endpoint:
- OTEL_SERVICE_NAME=orders-api
- OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318
- OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf

Launch the service through opentelemetry-instrument. The app sends standard OTLP to the Collector; the Collector translates it into JSON before forwarding it to API Steward. Keep http.route enabled so route templates, not customer-specific URLs, are used for grouping.

## 4. Verify ingestion
Inspect GET /v1/overview, GET /v1/services/orders-api/routes, GET /v1/services/orders-api/slo and GET /v1/services/orders-api/dependencies. GET /v1/dependencies aggregates redacted outbound edges across services. To inspect downstream calls for a specific SERVER event, use GET /v1/events/{event_id}/dependencies with its returned OTLP event_id.

The Prometheus-compatible /metrics endpoint exposes windowed gauges for requests, 5xx ratio, mean latency and active incidents.

## Current limitations
- The receiver accepts traces only. OTLP metrics and logs are not ingested.
- JSON encoding is required on the Collector-to-API-Steward hop; binary protobuf is not implemented.
- HTTP SERVER spans with a usable status are converted to request events.
- CLIENT spans are summarized as redacted dependency edges; request-level child-call correlation is available at GET /v1/events/{event_id}/dependencies. Full trace storage is not implemented.
- The receiver enforces service-scoped bearer credentials and fixed one-minute per-service request/event quotas. The dashboard/read APIs and dry-run controls separately require the shared operator session configured with `API_STEWARD_OPERATOR_ACCESS_TOKEN`. It still has no per-user tenant model, credential management UI, TLS termination or distributed rate-limit store. Keep it behind a trusted private network or TLS-terminating reverse proxy; do not expose it directly to the public internet. The fixed-window quota can permit a burst at a minute boundary and is a first self-hosted guardrail, not a distributed abuse-control system.


## Dependency edge semantics
A CLIENT span is not treated as an inbound request. If a safe logical target can be identified, it contributes an edge from the resource service.name to:
- a logical service from server.service.name or peer.service;
- a database technology category such as db:postgresql;
- a bounded RPC service label;
- a messaging-system category; or
- http:remote when the outbound HTTP method is known but the peer identity is not.

The initial release never stores server.address, network.peer.address, url.full, URL query strings, SQL text, HTTP headers, span events or span status messages. This intentionally trades exact network topology for a safer coarse dependency view.

OpenTelemetry's current HTTP client span conventions define CLIENT spans and recommend fields including http.request.method and server.address; database client span conventions describe CLIENT spans and database system/operation attributes. API Steward uses only the non-sensitive logical subset for aggregation:
- https://opentelemetry.io/docs/specs/semconv/http/http-spans/
- https://opentelemetry.io/docs/specs/semconv/db/database-spans/
