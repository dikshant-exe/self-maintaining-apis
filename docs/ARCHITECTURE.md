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
- Recommendations are advisory. The dry-run endpoint evaluates a deterministic policy, verifies the incident remains open in the insert transaction, persists preconditions/postconditions and performs no external side effect.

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
- action_dry_runs: incident, allowlisted action, simulation status, idempotency key, policy version, preconditions, postconditions and optional requesting user ID.
- operator_users: case-insensitive username, PBKDF2 password hash, admin/operator/viewer role and active state.
- operator_sessions: hashed opaque session token, credential fingerprint, expiry and optional operator user ID for account-bound sessions.
- operator_login_attempts: keyed client fingerprint, time window and failed-attempt counter.
- ingest_usage: per-service fixed-minute request and event quota counters.
- SQLite `PRAGMA user_version`: current schema version 7. Ordered migrations add dependency spans, operator sessions, login throttling, operator accounts, account-bound sessions and policy-audited idempotent simulations while preserving existing telemetry and legacy sessions.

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
The operator console supports individual accounts with PBKDF2-SHA256 password hashes, per-password random salts and account-bound server-side sessions. The browser receives an HttpOnly, SameSite=Strict cookie; SQLite stores only the SHA-256 hash of the opaque session token and the account ID. Each request reloads the account's current role and active state, so role changes apply immediately and deactivation/password changes revoke sessions. Viewer accounts can read; operator/admin accounts can perform control-plane changes; only admins can manage accounts. The last active administrator cannot be demoted or disabled.

The first administrator is created once from bootstrap environment variables only when the database contains no operator accounts. Bootstrap does not reset existing users; remove the bootstrap password from the runtime environment after first setup. The optional legacy shared-token login remains temporarily available and maps to administrator permissions for migration; unset it after moving operators to individual accounts. Tenant isolation is not implemented. Keep the API and Collector on localhost or a trusted private network. Apply login rate limiting at the reverse proxy before any shared deployment. The retention worker remains single-node SQLite housekeeping, not a compliance archive or distributed lifecycle service.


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


## Operator session model (v0.6)
The operator console uses a single configured shared secret, `API_STEWARD_OPERATOR_ACCESS_TOKEN`, distinct from service-ingestion credentials. POST /v1/auth/login compares the supplied secret with `hmac.compare_digest`, generates a random opaque session ID and stores only its SHA-256 hash plus a fingerprint of the configured operator secret. The raw session ID is delivered in an HttpOnly, SameSite=Strict cookie; Secure is set when the application sees HTTPS.

GET /v1/auth/session reports whether the cookie maps to a non-expired session and provides a CSRF token derived from the session ID and operator secret. State-changing operator routes require that token in `X-CSRF-Token`. POST /v1/auth/logout revokes the server-side session. The session query checks the current operator-secret fingerprint, so changing the configured secret immediately invalidates old sessions.

Operator sessions use SQLite schema v3. Schema v4 adds `operator_login_attempts`, which stores a keyed client-address fingerprint, window start and failure count; it never stores raw client addresses. The default policy allows eight failed logins in 15 minutes, then returns HTTP 429 with Retry-After. Successful authentication clears that fingerprint's counter. Schema v1, v2 and v3 databases advance through the ordered v2 dependency, v3 session and v4 throttle migrations. Service-ingestion routes continue to use their own bearer credentials and do not accept operator sessions as ingestion credentials.


## Operator login throttling (v0.7+)
Login attempts use the direct network peer address from the ASGI request, keyed with HMAC-SHA256 under a configured operator/bootstrap/service secret, or a process-random fallback when no stable secret is configured. Only the digest is stored. The SQLite transaction checks the active time window and increments failures atomically. The default threshold is eight failed attempts per 900 seconds. At the threshold the endpoint returns HTTP 429 with Retry-After; a successful login clears the bucket. A blocked bucket also blocks a correct credential until the window expires. This limit reduces repeated guessing from a single network peer; it does not replace reverse-proxy limits, MFA or distributed attack detection.


The login-attempt table is capped at 10,000 active client fingerprints. At capacity, a new unknown fingerprint with an invalid credential is rejected with the configured Retry-After window rather than creating another row. A valid operator credential can still establish a session. Expired buckets are pruned during login attempts. This bounds SQLite state under address spraying; reverse-proxy limits are still required for public/shared instances.


## Multi-user authentication and authorization (schema v5-v6)
Schema v5 adds case-insensitive unique operator usernames, password hashes, admin/operator/viewer roles, active-state flags and account timestamps. Passwords are hashed with PBKDF2-HMAC-SHA256, a random 16-byte salt and 310,000 iterations. Login verifies with constant-time digest comparison and uses a dummy hash for unknown usernames to reduce account-enumeration timing differences.

Schema v6 adds an optional user ID to server-side operator sessions and an index for account session lookup. Account sessions use a fixed account-session credential fingerprint plus a random 256-bit opaque cookie token; the database stores only its SHA-256 hash. On each request, the current account and role are loaded from SQLite rather than trusting a role embedded in the cookie. Disabling an account or changing its password deletes its active sessions. Role changes take effect on the next request.

The route policy is method-sensitive for the operator console: viewers can use read-only GET routes and log out; operators and admins can perform control-plane mutations; account administration routes require the admin role. Service-ingestion endpoints remain independently authorized by service-scoped bearer credentials. The optional legacy shared-token session is a temporary administrator-compatible migration path and should be removed after account migration. No live infrastructure actions are enabled by this authentication milestone.
