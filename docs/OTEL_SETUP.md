# OpenTelemetry setup: trace ingestion

API Steward accepts OpenTelemetry Protocol (OTLP) HTTP JSON trace exports at POST /v1/otlp/v1/traces. The receiver maps HTTP SERVER spans into normalized request events.

Required resource identity: service.name.
Useful span attributes: http.request.method, http.response.status_code and http.route. If http.route is absent, events are grouped under /__unmatched__ rather than storing a raw URL that may contain identifiers.

Only service name, route template, HTTP method, response status, duration, span identity and span end time are retained. Bodies, headers, query strings, exception messages, span events and arbitrary attributes are discarded. CLIENT spans are ignored to avoid double-counting inbound requests and downstream calls.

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
Inspect GET /v1/overview, GET /v1/services/orders-api/routes and GET /v1/services/orders-api/slo.

The Prometheus-compatible /metrics endpoint exposes windowed gauges for requests, 5xx ratio, mean latency and active incidents.

## Current limitations
- The receiver accepts traces only. OTLP metrics and logs are not ingested.
- JSON encoding is required on the Collector-to-API-Steward hop; binary protobuf is not implemented.
- Only HTTP server spans with a usable status are converted to request events.
- Span-to-span dependency correlation and distributed trace storage are not implemented.
- The receiver is not authenticated. Keep it on a trusted local network; do not expose it to the public internet.
