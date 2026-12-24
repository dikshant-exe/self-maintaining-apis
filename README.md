# Self-Maintaining APIs

> Working implementation name: API Steward. Product name and trademark checks are not final.

API Steward is an early, self-hosted API reliability control plane. It ingests normalized request events and OpenTelemetry server/client spans, evaluates deterministic reliability signals, tracks incident evidence and exposes a restricted action simulator.

**This is an engineering prototype, not a production self-healing system.** It does not execute infrastructure changes, deploy or roll back code, send notifications, or modify customer data.

## What works in v0.7.0

- FastAPI control plane with liveness and database-readiness endpoints.
- SQLite persistence in WAL mode for normalized events, redacted dependency spans, incidents and dry-run records.
- Single-event and single-service batched event ingestion with idempotency.
- Separate service-scoped ingestion credentials and operator-console authentication; service tokens cannot unlock reads or simulations.
- Persistent SQLite login throttling: eight failed operator logins per 15-minute window by default, followed by HTTP 429 / Retry-After; successful authentication clears the client bucket.
- Login throttling persists only a keyed client-address fingerprint and counters, never a raw IP address.
- Short-lived server-side operator sessions stored by SHA-256 session hash, delivered in HttpOnly, SameSite=Strict cookies.
- Session-bound CSRF protection on state-changing operator actions; rotating the operator secret invalidates existing sessions immediately.
- Atomic fixed-minute per-service request and event quotas with HTTP 429 / Retry-After.
- Per-service normalized route-template cardinality caps, evaluated within the event-retention window.
- Configurable event, resolved-incident and dry-run retention with startup and periodic cleanup.
- Versioned SQLite schema upgrades from v1 to v4 using `PRAGMA user_version`, adding dependency-span storage, hashed operator sessions and bounded login-attempt state while preserving existing telemetry and incidents.
- OTLP/HTTP JSON ingestion for HTTP SERVER and CLIENT spans through an OpenTelemetry Collector.
- Whitelisted server-span mapping for request events, plus redacted client-span dependency edges. Logical service or technology labels, bounded operation, error outcome and latency are retained; raw URLs, network hosts, SQL text, headers and span status messages are discarded.
- Five-minute rolling detection for 5xx error rate and p95 latency.
- Deterministic dependency error-rate incidents, grouped by downstream target and operation, using the configured minimum sample count and error-rate threshold.
- Incident open/update/resolve lifecycle with structured evidence, including dependency call counts, failures, error rate and detection window.
- Rolling 5xx-based availability SLO and error-budget calculations.
- Route-level request summaries, dependency aggregates at `/v1/dependencies` and `/v1/services/{service}/dependencies`, request-to-dependency drill-down at `/v1/events/{event_id}/dependencies`, and Prometheus-compatible /metrics.
- Responsive local dashboard for overview, services, route evidence, request-level downstream-call drill-down, incidents, simulations and configuration, with an operator login gate and session lock/logout.
- A dry-run owner-notification action. No external side effect occurs.
- Automated API, ingestion, configuration and demo-service tests.

## Quick start

Requires Python 3.11 or newer.

1. Create and activate a virtual environment.
2. Copy `.env.example` to `.env`. Set `API_STEWARD_OPERATOR_ACCESS_TOKEN` and each service-ingestion token to different cryptographically random secrets of at least 32 ASCII characters. Keep `.env` out of Git.
3. Export the environment variables from `.env` in your shell, then run: `python -m pip install -e ".[dev]"`.
4. Run: `uvicorn api_steward.main:app --reload --app-dir src`.
5. Open http://127.0.0.1:8000/, then unlock the console with the operator token. The API reference is at http://127.0.0.1:8000/docs.

The operator token protects dashboard reads, metrics and control-plane actions. It is separate from service-ingestion tokens and cannot be disabled by setting `API_STEWARD_INGEST_AUTH_REQUIRED=false`. Sessions expire after eight hours by default. Operator login is limited by a hashed client-address bucket (eight failures in 15 minutes by default), configurable with `API_STEWARD_OPERATOR_LOGIN_MAX_FAILURES` and `API_STEWARD_OPERATOR_LOGIN_WINDOW_SECONDS`. The cookie is marked Secure when the application sees an HTTPS request. If TLS terminates at a reverse proxy and the app receives internal HTTP, set `API_STEWARD_COOKIE_SECURE=true`; do not trust arbitrary forwarded headers to decide cookie security. Leave it false for local plain-HTTP development. Apply login rate limiting at the reverse proxy before any shared deployment. Health and readiness probes remain public for orchestration. This is one shared operator identity, not multi-user RBAC or tenant isolation.

### Data retention

By default, the control plane retains request events and redacted dependency spans for 30 days, resolved incidents for 90 days, and dry-run action records for 180 days. It runs a cleanup pass on startup and then every hour. Open incidents are never removed. A resolved incident is retained while a non-expired action record still references it. Retention periods and the cleanup interval are configurable with the `API_STEWARD_*_RETENTION_*` variables in `.env.example`. The route-template cap defaults to 500 distinct route paths per service and can be changed with `API_STEWARD_MAX_ROUTES_PER_SERVICE`. HTTP methods do not consume separate route slots. Route counts use the same event-retention window. Redacted dependency spans share the request-event retention period.

Cleanup is transactional in SQLite. It is a single-node local-storage policy, not a legal/compliance retention guarantee or a substitute for backups. If you change retention values, restart the application to apply the new schedule.

Run tests with: python -m pytest

## Local telemetry demo

The Compose stack includes the control plane, a pinned OpenTelemetry Collector and an auto-instrumented FastAPI demo service. Before starting, copy `.env.example` to `.env` and replace `API_STEWARD_OPERATOR_ACCESS_TOKEN` with a unique random secret of at least 32 ASCII characters; Compose requires this value and passes it only to the control-plane container.

1. Run: docker compose up --build
2. In another terminal, run: python scripts/drive_demo_api.py
3. Open http://127.0.0.1:8000/

The driver calls the local demo API. Some requests return a controlled 503 and one request incurs a bounded delay. Traces pass through the Collector into the actual receiver. The demo service never contacts a payment provider. Published host ports bind to 127.0.0.1 only.

Stop with docker compose down. Use docker compose down -v only when you intentionally want to delete the local SQLite volume.

For an isolated deterministic trace batch, start the API and run: python scripts/send_demo_otlp.py

## Telemetry model

The recommended path is an instrumented service -> OpenTelemetry SDK -> Collector -> API Steward. Configure the Collector exporter with JSON encoding; this first receiver does not accept binary protobuf. HTTP SERVER spans with a usable status are mapped into request events. HTTP CLIENT spans are stored separately as redacted dependency evidence and never increase inbound request volume.

The parser retains bounded service/route/method/status/duration and span identity fields. Dependency evidence keeps logical target/type and bounded operation labels, error outcome and latency. It discards raw URLs, network hosts, SQL text, headers, query strings, request/response bodies, exception messages, span events and arbitrary attributes.

## Useful endpoints

| Endpoint | Purpose |
|---|---|
| GET /health | Process liveness |
| GET /ready | Database readiness |
| GET /v1/config | Non-secret runtime policy values |
| POST /v1/events | Single normalized event |
| POST /v1/events/batch | Batch normalized events |
| POST /v1/otlp/v1/traces | OTLP/HTTP JSON server spans |
| GET /v1/overview | Dashboard aggregates |
| GET /v1/services/{service}/routes | Route/method summaries |
| GET /v1/services/{service}/slo | Observed 5xx-based SLO budget |
| GET /v1/incidents | Incident records |
| GET /metrics | Prometheus text exposition |

## Product thesis

The proposed differentiator is not another uptime dashboard or an AI chatbot. It is an explicit reliability loop:

1. Observe through open telemetry standards.
2. Detect and explain with deterministic rules and evidence.
3. Decide through a policy engine independent of any AI model.
4. Execute only through bounded, authorized and auditable adapters.
5. Verify the expected postcondition and stop when recovery is not demonstrated.

The current release implements the initial observation and deterministic detection path. The later policy, real-action and AI-investigation phases are not complete.

## Safety and deployment limitations

- Operator access currently uses one shared operator secret, not individual accounts, RBAC or tenant isolation. Keep the console and read APIs on localhost or a trusted private network; do not expose them to the public internet.
- Service ingestion uses separate service-scoped bearer tokens, atomic per-service quotas and normalized route-cardinality caps. These are single-node SQLite controls, not distributed abuse protection.
- Login attempts are throttled using keyed client-address fingerprints. Apply an additional trusted reverse-proxy rate limit before any shared deployment, and configure trusted proxy headers correctly behind TLS termination.
- Health and readiness probes are public for orchestration. Operator reads and mutations require a session; state-changing requests also require session-bound CSRF protection.
- The control plane does not probe arbitrary URLs or execute commands. Remediation remains simulation-only; no live infrastructure changes occur.
- Request/response bodies, credentials, cookies, authorization headers, raw network hosts, SQL text and arbitrary span attributes are not accepted or persisted.
- The SLO is a 5xx-based availability proxy, not a complete business-transaction availability SLI.
- Configurable retention runs at startup and periodically. SQLite row deletion is not a backup, legal/compliance retention guarantee, or automatic full-file compaction.
- Docker Compose runtime verification, load/soak testing, backup/restore testing and multi-user authorization remain outstanding.

## Repository map

- src/api_steward: FastAPI app, models, detector, OTLP parser and SQLite store.
- frontend: plain HTML, CSS and JavaScript served by FastAPI; no npm build step.
- compose.yaml: local three-service telemetry demo.
- examples: demo API, event payloads and Collector configurations.
- scripts: local OTLP and HTTP demo drivers.
- docs: product, market, architecture, UX, security, setup, work plan and roadmap.
- tests: API and ingestion integration tests.
- .github/workflows: test and syntax-check workflow.

## Project documents

- docs/PRODUCT_BRIEF.md
- docs/RESEARCH.md
- docs/ARCHITECTURE.md
- docs/UX_SYSTEM.md
- docs/OTEL_SETUP.md
- docs/THREAT_MODEL.md
- docs/SAFETY_MODEL.md
- docs/WORK_PLAN.md
- docs/ROADMAP.md
- docs/TEST_STRATEGY.md

No license has been selected. Decide before representing the repository as an open-source release.
