# Test strategy

## Unit tests
- Event validation, timezone handling and strict field rejection.
- Percentile calculation and rolling-window boundaries.
- Error-rate and latency threshold crossings.
- Insufficient-data behavior.
- Incident deduplication, updates and resolution.
- Policy decisions and risk classification (future).

## API integration tests
- Event ingest and idempotency.
- Service status and incident lifecycle.
- Recommendation response.
- Dry-run action records executed=false.
- Unknown actions are rejected.
- Unknown incident IDs return 404.

## Security tests
- Extra fields such as authorization headers and request bodies are rejected.
- Oversized event values are rejected.
- Future URL probes reject private, loopback, link-local and metadata destinations.
- Future redirect and DNS-rebinding cases are tested.
- LLM prompt-injection strings remain data and cannot trigger tools.
- Action execution requires valid policy and approval; expired or altered approvals fail.

## Failure and chaos tests (later milestones)
- SQLite unavailable or locked.
- Telemetry delayed, duplicated, out of order or dropped.
- Detector restarts while incidents are open.
- Action adapter timeout, partial success and repeated invocation.
- Verification fails after an action.
- Kill switch during a queued action.
- Control plane unavailable while customer API remains online.

## Release gates
- All tests pass in CI.
- No critical/high security findings remain unexplained.
- No production-write action is enabled by default.
- Installation and rollback are reproducible.
- README accurately describes implemented vs planned features.

## Core reliability and API regression coverage
- Batch ingestion counts accepted and duplicate event IDs correctly.
- Raw query strings and far-future timestamps are rejected.
- OTLP/HTTP JSON maps HTTP SERVER spans to request events and CLIENT spans to redacted dependency edges; arbitrary headers are not persisted.
- Invalid JSON and non-array resourceSpans are rejected.
- SLO endpoint calculates observed 5xx-based availability, remaining budget and burn rate.
- Prometheus scrape endpoint exposes windowed per-service gauges.
- Readiness checks database availability; FastAPI serves the dashboard root.
- Controlled demo service returns synthetic 503s and enforces a hard delay cap.
- Future-clock-skew events are excluded from current dashboards and SLO windows.
- Incident last-seen time tracks telemetry evidence, not control-plane polling.
- OTLP body limits are enforced while streaming.
- NaN and infinite p95 latency thresholds are rejected.

Still missing: sustained large-volume/soak tests, a production-like restore stop/swap/rollback drill, deployment setup/monitoring for the documented host backup schedule, off-host backup replication, queue saturation testing and any live action adapter. A local dotenv token rotation helper and bounded Collector retry queue are implemented; the Compose queue is file-backed and tested across a Collector restart. A bounded 120-request concurrent API probe now runs in Compose CI; it reports latency percentiles and throughput but is not a sustained performance benchmark. An opt-in fixed-concurrency soak probe (`scripts/soak_demo_api.py`) is available for local Compose runs, capped at five minutes and 16 workers; it reports status counts, transport errors, latency percentiles and throughput without asserting machine-specific latency targets. User authentication/read-side authorization and parent-span-to-server-request correlation are implemented and covered by tests. Route-cardinality caps, event/dependency retention and versioned SQLite migrations through schema v7 are implemented. The three-service Compose stack is built and exercised in CI with real instrumented traffic and authenticated API verification.


## v0.3 ingestion security regressions
- Missing, malformed and unknown bearer tokens return 401.
- A valid service token cannot ingest under another service identity (403).
- Mixed-service batches and OTLP exports are rejected.
- Event and request quotas return 429 with Retry-After and no partial event insertion.
- OTLP parser stops constructing normalized events after its 5,000-span cap while reporting the received span total for quota accounting.


## v0.3 retention regressions
- Expired event rows are removed at the configured age; recent events remain.
- Old dry-run action records are pruned before resolved incidents.
- Open incidents are never deleted by retention.
- A resolved incident remains while a retained action record references it.
- A naive cleanup clock is rejected.
- The FastAPI lifespan runs one cleanup pass at startup and cancels its periodic task on shutdown.
- New route templates beyond the per-service cap are rejected with HTTP 409 and no partial event insert.
- HTTP method variants share a route slot; duplicate event IDs with a different route do not consume a slot.
- Routes outside the event-retention window do not count against the active route cap.

- SQLite upgrades schema v1 to v2 with dependency storage, preserves existing rows and refuses a database with an unknown future version.
- Retention settings cannot be shorter than the configured SLO evidence window.


## v0.4 dependency evidence regressions
- A CLIENT span with a logical service target becomes one aggregated dependency edge and does not inflate SERVER request counts.
- Database CLIENT spans group by database system and use a bounded operation label.
- Raw hostnames, URLs, query strings, SQL text, authorization headers and span status messages do not appear in stored dependency output.
- Duplicate trace/span IDs are idempotent.
- A route-cap failure rolls back server request rows and dependency rows in the same telemetry transaction.
- The overview API returns the same safe dependency aggregates exposed by the dedicated endpoints.
- Request-level dependency drill-down matches CLIENT spans by trace ID, parent span ID and source service; ordinary events return an empty dependency list and unknown events return 404.
- Expired dependency spans are pruned by the event-retention job.
- A schema-v1 database upgrades to schema v2 without deleting existing event, incident or action tables.


## v0.4.1 request correlation regressions
- CLIENT spans are returned only for their exact SERVER parent span in the same trace and source service.
- The request detail endpoint does not expose raw span attributes or network identifiers.
- Non-OTLP events return valid request details with an empty dependency list.
- Unknown event IDs return 404.


## v0.5 dependency incident regressions
- Dependency error incidents open only after the configured minimum call count.
- The configured error-rate threshold and detection window are reused for dependency signals.
- Dependency evidence records call count, error count, rate, threshold, operation and a non-causality interpretation.
- Dependency incidents resolve after measured recovery or when the edge leaves the rolling window.
- A CLIENT-only OTLP export can trigger dependency evaluation without creating inbound request events.
- Low-sample edges are not treated as healthy or as sufficient evidence for a new alert.


## v0.6 operator access regressions
- The environment-held operator secret must be at least 32 ASCII characters and differ from every service-ingestion token.
- Login creates a short-lived HttpOnly/SameSite=Strict cookie and stores only a SHA-256 session hash plus credential fingerprint.
- Dashboard, service, incident, configuration, dependency and metrics reads reject requests without an operator session, even when a valid service-ingestion bearer token is present.
- Health and readiness probes remain public.
- Logout revokes the server-side session; expired sessions are deleted and rejected.
- Rotating the configured operator credential invalidates old sessions immediately.
- State-changing operator endpoints reject missing or invalid session-bound CSRF headers.
- SQLite v1 databases migrate through v2, v3 and v4, creating dependency, operator-session and login-throttle tables while preserving existing event records.
- Operator authentication fails closed when no operator secret is configured.


## v0.7 operator login-throttle regressions
- Failed logins are counted atomically in the configured SQLite time window.
- The configured failure threshold triggers HTTP 429 with a positive Retry-After value.
- Correct credentials are also throttled while the client bucket is blocked.
- A successful login clears prior failed attempts for that client fingerprint.
- Only a 64-character keyed fingerprint and counters are stored; raw client addresses are not stored.
- Login-throttle limits reject invalid configuration values.
- A v1 database upgrades through schema versions v2, v3 and v4 while retaining existing request events.
- The login-fingerprint table refuses new failed-login buckets at its configured hard capacity while continuing to permit a correct operator credential.


## Docker Compose smoke verification
The CI `compose-smoke` job builds and starts the API Steward, Collector and auto-instrumented demo API. It generates isolated per-run ingestion and bootstrap credentials, drives real HTTP requests through the demo API, then authenticates to the operator API and asserts that the expected service, request events and synthetic 5xx responses were persisted. Failure output includes Compose service logs; the stack and its ephemeral database volume are removed at job end.

This verifies the local three-container telemetry path and authenticated read surface. It is not a substitute for production TLS/reverse-proxy testing, sustained load/soak testing, backup/restore drills or multi-host deployment validation.


## SQLite backup and migration hardening
- Online backup uses `sqlite3.Connection.backup()` against a read-only source connection, including committed WAL data from a live database.
- Backup output is checked with `PRAGMA integrity_check` before atomic publication.
- Existing destinations are refused by default; explicit overwrite is separately tested.
- Backup tests cover invalid/missing sources, same-path rejection, WAL consistency and owner-only file permissions on POSIX systems.
- Upgrade tests exercise each supported starting schema version v1 through v6 to current schema v7 and assert preservation of representative event, incident and dry-run records.
- Restore-to-new-path round-trip tests verify source and restored integrity and preserve records; existing destination and corrupt backup cases are rejected. A production-like stop/swap/rollback drill, deployment installation and monitoring of the documented host schedule, off-host backup replication and sustained load/soak testing remain release gaps. The timestamped snapshot helper and bounded local retention pruning have unit coverage.


## Bounded concurrent API load probe
The Compose CI stack runs `scripts/load_demo_api.py` with 120 concurrent requests at a maximum of eight workers. It reports p50/p95/p99 latency, throughput, HTTP status classes and transport errors. The probe fails on transport errors or unexpected non-2xx responses. It is a short regression probe on the demo API, not a capacity claim, soak test or production benchmark.


## Service-token rotation helper
Tests cover replacing one service token while preserving other services, adding a missing service entry, malformed/duplicate mappings, duplicate dotenv keys, unsafe service names, symlink refusal and owner-only output permissions. The helper is a local dotenv editor only; remote secret-manager updates and coordinated process restarts remain operator responsibilities.


## Collector retry and short-outage regression
The Compose Collector uses a bounded 500-batch file-backed sending queue on a dedicated named volume with two consumers and retries transient failures for up to five minutes. CI pauses API Steward while the demo API generates instrumented requests, restarts the Collector while the receiver is unavailable, resumes the receiver, and verifies queued events arrive through the authenticated API. This tests recovery across a Collector restart during a brief outage; disk failure/exhaustion, queue saturation and outages beyond the retry window remain untested. The standalone example remains memory-backed unless persistent storage is configured.


## Live Compose backup/restore regression
After real telemetry and the bounded load probe, CI runs the online backup helper against the running API Steward SQLite database, restores that backup to a separate path inside the container, and verifies `PRAGMA integrity_check`, schema version 7 and preservation of at least ten request events. The active database is never replaced. This is a live-database round trip, not a stop/swap/rollback or host-volume disaster-recovery drill.
