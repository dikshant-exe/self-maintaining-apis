# Architecture

## Target architecture (not all implemented)

Customer APIs and services
  -> OpenTelemetry SDK / normalized events / API contracts
  -> Collector and ingestion boundary
  -> Validation, redaction, quotas and sampling
  -> Control plane: service registry, SLI/SLO engine, detection, incident graph, context and policy
  -> Action plane: approvals, adapter allowlist, idempotency, leases, timeouts, audit, verification and abort switch
  -> Verified outcome

## Initial implementation

The current code is deliberately smaller:
- FastAPI receives normalized request events at POST /v1/events and /v1/events/batch.
- Pydantic rejects unknown fields; request/response bodies and credentials are not accepted.
- SQLite persists normalized request events, redacted dependency spans, incidents, dry-run actions and ingestion quotas.
- Startup and periodic retention cleanup prune old events, expired dry-run records and eligible resolved incidents.
- Per-service route cardinality is bounded over the same event-retention window; event insertion and limit evaluation share a SQLite write transaction.
- OTLP/HTTP JSON trace intake maps HTTP SERVER spans to normalized request events and redacted CLIENT spans to dependency evidence.
- A deterministic detector evaluates the latest five-minute window.
- Service status is healthy, degraded or insufficient_data.
- Incidents open, update and resolve based on 5xx error-rate and p95-latency thresholds.
- Recommendations are advisory. The dry-run endpoint writes a simulated action record and performs no external side effect.

## Service boundaries for later phases

1. Instrumentation: language-specific SDKs emit standard OpenTelemetry spans and metrics.
2. Collector/ingestion: handles OTLP, resource identity, sampling, redaction and limits.
3. Detection engine: calculates SLIs, SLO burn rates, route anomalies and dependency correlation.
4. Incident engine: deduplicates related signals and maintains lifecycle state.
5. Context engine: joins traces, deployment changes, contract versions and runbooks.
6. Policy engine: deterministic authorization decision; AI cannot override it.
7. Action adapters: individually scoped provider interfaces with explicit permissions and reversibility.
8. Verification engine: evaluates a predeclared postcondition over a defined window.
9. UI: service map, incident timeline, evidence, approvals, audit and kill switch.

## Technology direction
- Backend: Python 3.11+, FastAPI and Pydantic.
- Persistence: SQLite for local prototype; consider PostgreSQL only when concurrency or multi-user needs justify it.
- Telemetry: OpenTelemetry OTLP and semantic conventions.
- API contracts: OpenAPI parser and JSON Schema validation.
- Testing: pytest, httpx, contract tests and fault injection.
- UI: plain HTML/CSS/JavaScript for the initial self-hosted console; no Node build chain required.
- Deployment: Docker Compose for local testing. Kubernetes support is a later adapter, not a first-release requirement.

## Initial data model
- events: event ID, service, route template, method, status code, latency and timestamp.
- incidents: service, signal type, severity, status, evidence and lifecycle timestamps.
- action_dry_runs: incident, action name, simulation status and timestamp.
- ingest_usage: per-service fixed-minute request and event quota counters.
- SQLite `PRAGMA user_version`: current schema version (2), with a transactional v1-to-v2 migration that creates dependency-span storage; initialization rejects a database created by a newer unsupported schema.

Future entities may include users, service registrations, API contracts, SLOs, deployments, traces, runbooks, policies, approvals, action attempts and audit events.

## Reliability requirements
- Ingestion is idempotent.
- Event time must be timezone-aware; late and out-of-order events must be handled explicitly.
- Missing telemetry is unknown, never healthy.
- Detection windows and minimum sample sizes are configurable.
- Detector decisions include evidence and policy versions.
- The control plane is not a runtime dependency for customer request serving.
- Telemetry backpressure must not block customer traffic.
- Future actions run asynchronously with bounded concurrency, leases, timeouts and durable audit records.

## Implemented telemetry vertical slice
FastAPI app using OTel SDK
  -> OTLP/HTTP protobuf
  -> OpenTelemetry Collector
  -> OTLP/HTTP JSON (traces only)
  -> POST /v1/otlp/v1/traces
  -> whitelist service.name / http.route / method / status / duration
  -> normalize SERVER spans into request events and CLIENT spans into redacted dependency evidence
  -> discard URLs, host addresses, query text, headers, span events and status messages
  -> idempotently persist request and dependency records in SQLite schema v2
  -> five-minute detector, incident evidence and dependency aggregation
  -> dashboard, SLO estimate, dependency map, Prometheus gauges and simulated action ledger

The receiver returns OTLP-compatible ExportTraceServiceResponse JSON. It accepts trace exports only and requires the Collector exporter to use JSON encoding. SERVER spans become request events; CLIENT spans become redacted dependency records when a safe logical target can be derived. Logical `server.service.name` and legacy `peer.service` labels are preferred; otherwise only technology categories such as `db:postgresql` or `http:remote` are stored. Raw `server.address`, `url.full`, SQL/query text, headers, span events and status messages are not persisted. Unrecognized span attributes are discarded.

The dashboard is served as static HTML/CSS/JavaScript from FastAPI. It polls read-only endpoints every 30 seconds, pauses when the document is hidden, escapes telemetry-derived strings and labels detector and SLO windows separately.

## Current trust assumptions
The prototype assumes one trusted local operator. Service-scoped bearer credentials protect ingestion writes only. Read/dashboard endpoints still have no user authentication, tenant boundaries or role model. Keep the API and Collector on localhost or a trusted private network. The default retention worker is single-node SQLite housekeeping, not a compliance archive or distributed lifecycle service.


## Dependency evidence (v0.4)
The OTLP parser processes HTTP CLIENT spans separately from HTTP SERVER request spans. It uses the resource service.name as the source service and derives a safe logical target from server.service.name or the legacy peer.service attribute where available. When no service identity exists, it groups by a technology category (database system, RPC service, messaging system or http:remote).

Dependency records contain trace/span IDs, optional parent span ID, source service, logical dependency, dependency type, a bounded operation label, response/status outcome, latency and end time. They intentionally exclude server.address, network.peer.address, url.full, URL query, SQL text, headers, span events and span status messages.

Aggregations are available through GET /v1/dependencies and GET /v1/services/{service}/dependencies, and are shown on the overview dashboard. Request-level drill-down is available through GET /v1/events/{event_id}/dependencies: the event ID identifies the SERVER span, and child CLIENT spans are matched by trace ID, parent span ID and source service. The service profile lets an operator inspect recent requests and their redacted downstream calls. These are sampled telemetry edges, not a complete distributed trace store or proof that a dependency caused an incident.

The deterministic dependency detector evaluates each source-service/dependency/operation group over the same rolling detection window as request signals. It reuses minimum_samples and error_rate_threshold, opens or updates a dependency incident only after enough calls exist, and resolves the incident when the measured error rate drops below threshold or the edge leaves the window. If a small number of calls remains, the current alert is preserved as unknown rather than prematurely marked recovered. Incident details explicitly state that correlation is evidence, not causality.

SQLite schema v2 adds dependency_spans and its source/target time indexes. Existing v1 databases are upgraded transactionally on startup; existing event, incident and action records are retained. Dependency evidence uses the same event-retention window.


## Request-to-dependency correlation (v0.4.1)
The request detail endpoint resolves an OTLP SERVER event ID into its trace ID and server span ID, then selects CLIENT spans with the same trace ID, matching parent_span_id and source service. This prevents unrelated CLIENT spans from being attributed to the request. The response contains only normalized request metadata and redacted child-call fields. Non-OTLP events return an empty dependency list; unknown event IDs return 404.


## Dependency error-rate incidents (v0.5)
For each source-service/dependency/operation group, the detector calculates the observed CLIENT-span error rate over the rolling detection window. It reuses the configured minimum sample count and error-rate threshold, so the policy stays consistent with request-level 5xx detection.

A dependency incident is opened or updated only after the minimum call count is met. Evidence includes the downstream label/type, operation, call count, error count, observed error rate, threshold and window. The alert is resolved when the rate drops below threshold or the edge disappears from the active window. When an edge remains but has too few fresh samples, its previous incident is preserved as unknown rather than assumed healthy.

This is a deterministic signal based on telemetry correlation, not a causal diagnosis. It does not authorize or execute remediation.
