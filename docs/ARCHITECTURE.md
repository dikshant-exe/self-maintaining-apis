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
- SQLite persists events, incidents, dry-run actions, ingestion quotas and a schema version.
- Startup and periodic retention cleanup prune old events, expired dry-run records and eligible resolved incidents.
- Per-service route cardinality is bounded over the same event-retention window; event insertion and limit evaluation share a SQLite write transaction.
- OTLP/HTTP JSON trace intake maps HTTP SERVER spans to normalized request events.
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
- SQLite `PRAGMA user_version`: current schema version (1); initialization rejects a database created by a newer unsupported schema.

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
  -> ignore CLIENT spans and validate time, route and field bounds
  -> normalized events in SQLite with idempotent event IDs
  -> five-minute detector and incident evidence
  -> dashboard, SLO estimate, Prometheus gauges and simulated action ledger

The receiver returns OTLP-compatible ExportTraceServiceResponse JSON. It accepts trace exports only and requires the Collector exporter to use JSON encoding. Only normalized fields are persisted; unrecognized span attributes are discarded.

The dashboard is served as static HTML/CSS/JavaScript from FastAPI. It polls read-only endpoints every 30 seconds, pauses when the document is hidden, escapes telemetry-derived strings and labels detector and SLO windows separately.

## Current trust assumptions
The prototype assumes one trusted local operator. Service-scoped bearer credentials protect ingestion writes only. Read/dashboard endpoints still have no user authentication, tenant boundaries or role model. Keep the API and Collector on localhost or a trusted private network. The default retention worker is single-node SQLite housekeeping, not a compliance archive or distributed lifecycle service.
