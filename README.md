# Self-Maintaining APIs

> Working implementation name: API Steward. Product name and trademark checks are not final.

API Steward is an early, self-hosted API reliability control plane. It ingests normalized request events and OpenTelemetry server/client spans, evaluates deterministic reliability signals, tracks incident evidence and exposes a restricted action simulator.

**This is an engineering prototype, not a production self-healing system.** It does not execute infrastructure changes, deploy or roll back code, send notifications, or modify customer data.

## What works in v0.7.0

- FastAPI control plane with liveness and database-readiness endpoints.
- SQLite persistence in WAL mode for normalized events, redacted dependency spans, incidents and dry-run records.
- Single-event and single-service batched event ingestion with idempotency.
- Separate service-scoped ingestion credentials and per-user operator-console authentication; service tokens cannot unlock reads or simulations.
- Persistent SQLite login throttling: eight failed operator logins per 15-minute window by default, followed by HTTP 429 / Retry-After; successful authentication clears the client bucket.
- Login throttling persists only a keyed client-address fingerprint and counters, never a raw IP address.
- Short-lived server-side per-user sessions stored by SHA-256 session hash and bound to account IDs; sessions are delivered in HttpOnly, SameSite=Strict cookies.
- PBKDF2-SHA256 password hashes with per-password salts, one-time first-admin bootstrap, viewer/operator/admin permissions, account management and deactivation/password-change session revocation.
- Session-bound CSRF protection on state-changing operator actions; legacy shared-token login remains temporarily available for migration.
- Atomic fixed-minute per-service request and event quotas with HTTP 429 / Retry-After.
- Per-service normalized route-template cardinality caps, evaluated within the event-retention window.
- Configurable event, resolved-incident and dry-run retention with startup and periodic cleanup.
- Versioned SQLite schema upgrades through v7 using `PRAGMA user_version`, adding dependency-span storage, hashed operator sessions, bounded login-attempt state, operator accounts and account-bound sessions while preserving existing telemetry and incidents.
- OTLP/HTTP JSON ingestion for HTTP SERVER and CLIENT spans through an OpenTelemetry Collector.
- Whitelisted server-span mapping for request events, plus redacted client-span dependency edges. Logical service or technology labels, bounded operation, error outcome and latency are retained; raw URLs, network hosts, SQL text, headers and span status messages are discarded.
- Five-minute rolling detection for 5xx error rate and p95 latency.
- Deterministic dependency error-rate incidents, grouped by downstream target and operation, using the configured minimum sample count and error-rate threshold.
- Incident open/update/resolve lifecycle with structured evidence, including dependency call counts, failures, error rate and detection window.
- Rolling 5xx-based availability SLO and error-budget calculations.
- Route-level request summaries, dependency aggregates at `/v1/dependencies` and `/v1/services/{service}/dependencies`, request-to-dependency drill-down at `/v1/events/{event_id}/dependencies`, and Prometheus-compatible /metrics.
- Responsive local dashboard for overview, services, route evidence, request-level downstream-call drill-down, incidents, simulations and configuration, with an operator login gate and session lock/logout.
- Deterministic simulation-only policy for the allowlisted owner-notification action, with explicit preconditions/postconditions, policy version, idempotency keys and user-attributed audit records. No external side effect occurs.
- Automated API, ingestion, configuration and demo-service tests.

## Quick start

Requires Python 3.11 or newer.

1. Create and activate a virtual environment.
2. Copy `.env.example` to `.env`. Set a unique `API_STEWARD_BOOTSTRAP_ADMIN_USERNAME` and `API_STEWARD_BOOTSTRAP_ADMIN_PASSWORD` (12+ characters), plus each service-ingestion token to a different cryptographically random secret of at least 32 ASCII characters. Keep `.env` out of Git.
3. Export the environment variables from `.env` in your shell, then run: `python -m pip install -e ".[dev]"`.
4. Run: `uvicorn api_steward.main:app --reload --app-dir src`.
5. Open http://127.0.0.1:8000/ and sign in with the bootstrapped username and password. The API reference is at http://127.0.0.1:8000/docs. Remove the bootstrap password from the runtime environment after the first successful startup; it will not reset or replace existing accounts.

Viewer accounts can read the console; operator and admin accounts can perform control-plane changes; only admins can create, update, enable and disable accounts. The first admin is created once when the database has no operator users and both bootstrap variables are configured. Existing databases are never reset by bootstrap. The legacy `API_STEWARD_OPERATOR_ACCESS_TOKEN` login is optional and remains only for compatibility; unset it after migrating existing operators to individual accounts. Sessions expire after eight hours by default. Operator login is limited by a hashed client-address bucket (eight failures in 15 minutes by default), configurable with `API_STEWARD_OPERATOR_LOGIN_MAX_FAILURES` and `API_STEWARD_OPERATOR_LOGIN_WINDOW_SECONDS`. The cookie is marked Secure when the application sees an HTTPS request. If TLS terminates at a reverse proxy and the app receives internal HTTP, set `API_STEWARD_COOKIE_SECURE=true`; do not trust arbitrary forwarded headers to decide cookie security. Leave it false for local plain-HTTP development. Apply login rate limiting at the reverse proxy before any shared deployment. Health and readiness probes remain public for orchestration. This is per-user RBAC, but not tenant isolation.

### Data retention

By default, the control plane retains request events and redacted dependency spans for 30 days, resolved incidents for 90 days, and dry-run action records for 180 days. It runs a cleanup pass on startup and then every hour. Open incidents are never removed. A resolved incident is retained while a non-expired action record still references it. Retention periods and the cleanup interval are configurable with the `API_STEWARD_*_RETENTION_*` variables in `.env.example`. The route-template cap defaults to 500 distinct route paths per service and can be changed with `API_STEWARD_MAX_ROUTES_PER_SERVICE`. HTTP methods do not consume separate route slots. Route counts use the same event-retention window. Redacted dependency spans share the request-event retention period.

Cleanup is transactional in SQLite. It is a single-node local-storage policy, not a legal/compliance retention guarantee or a substitute for backups. If you change retention values, restart the application to apply the new schedule.

Run tests with: python -m pytest

## Local telemetry demo

The Compose stack includes the control plane, a pinned OpenTelemetry Collector and an auto-instrumented FastAPI demo service. Before starting, copy `.env.example` to `.env`, generate a unique `API_STEWARD_DEMO_INGEST_TOKEN` with `python -c "import secrets; print(secrets.token_urlsafe(32))"`, and set it in `.env`. Set `API_STEWARD_BOOTSTRAP_ADMIN_USERNAME` and a unique `API_STEWARD_BOOTSTRAP_ADMIN_PASSWORD` of at least 12 characters; Compose creates the first administrator only when the database is empty. After the first successful startup, remove the bootstrap password from `.env` (Compose accepts it blank on later starts). Never reuse the demo token for a network-accessible deployment.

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
| POST /v1/auth/login | Account or temporary legacy-token login |
| GET /v1/auth/session | Current account identity and session state |
| GET /v1/admin/users | Admin-only account listing |
| POST /v1/admin/users | Admin-only account creation |
| PATCH /v1/admin/users/{user_id} | Admin-only role, password and activation updates |
| POST /v1/incidents/{incident_id}/actions/dry-run | Policy-evaluated, idempotent simulation; accepts `Idempotency-Key` |
| GET /v1/actions | Policy simulation audit history |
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

- Individual operator accounts and viewer/operator/admin route permissions are implemented. Tenant isolation is not implemented; keep the console and read APIs on localhost or a trusted private network, not the public internet.
- Service ingestion uses separate service-scoped bearer tokens, atomic per-service quotas and normalized route-cardinality caps. These are single-node SQLite controls, not distributed abuse protection.
- Login attempts are throttled using keyed client-address fingerprints. Apply an additional trusted reverse-proxy rate limit before any shared deployment, and configure trusted proxy headers correctly behind TLS termination.
- Health and readiness probes are public for orchestration. Operator reads and mutations require a session; state-changing requests also require session-bound CSRF protection.
- The control plane does not probe arbitrary URLs or execute commands. Remediation remains simulation-only; no live infrastructure changes occur.
- Request/response bodies, credentials, cookies, authorization headers, raw network hosts, SQL text and arbitrary span attributes are not accepted or persisted.
- The SLO is a 5xx-based availability proxy, not a complete business-transaction availability SLI.
- Configurable retention runs at startup and periodically. SQLite row deletion is not a backup, legal/compliance retention guarantee, or automatic full-file compaction.
- Docker Compose verification in CI builds and starts the API, demo service and Collector; exercises authenticated telemetry ingestion, 5xx detection, Collector queue recovery across a receiver outage and Collector restart, a bounded concurrent request probe, and a live SQLite backup/restore-to-new-path check. Production stop/swap/rollback rehearsal and sustained load/soak testing remain outstanding.

## Repository map

- src/api_steward: FastAPI app, models, detector, OTLP parser and SQLite store.
- frontend: plain HTML, CSS and JavaScript served by FastAPI; no npm build step.
- compose.yaml: local three-service telemetry demo.
- examples: demo API, event payloads and Collector configurations.
- scripts: local OTLP/HTTP demo drivers, telemetry verification and bounded concurrent load probe.
- docs: product, market, architecture, UX, security, setup, work plan and roadmap.
- tests: API and ingestion integration tests.
- .github/workflows: test/syntax checks plus dependency, secret-history and Python static-security scans.

## Project documents

- docs/PRODUCT_BRIEF.md
- docs/RESEARCH.md
- docs/ARCHITECTURE.md
- docs/UX_SYSTEM.md
- docs/OTEL_SETUP.md
- docs/THREAT_MODEL.md
- docs/TENANT_ISOLATION_DESIGN.md
- docs/SAFETY_MODEL.md
- docs/WORK_PLAN.md
- docs/ROADMAP.md
- docs/TEST_STRATEGY.md
- docs/SQLITE_BACKUP.md

No license has been selected. Decide before representing the repository as an open-source release.


### Connecting another service

The dashboard's Configuration page shows non-secret ingestion status and copyable setup snippets. For each service, generate a distinct random token (for example, `python -c "import secrets; print(secrets.token_urlsafe(32))"`) and add it to `API_STEWARD_SERVICE_INGEST_TOKENS` as a JSON object mapping the exact `service.name` to its token. Restart API Steward after changing the environment. Configure an OpenTelemetry Collector exporter to send OTLP/HTTP JSON to `/v1/otlp` with `Authorization: Bearer <service-token>`. Do not commit tokens or expose the Collector receiver publicly without authentication and TLS.

The OTLP receiver accepts JSON encoding, not binary protobuf. SERVER spans with supported HTTP status metadata become request events; CLIENT spans are stored separately as redacted dependency evidence. The dashboard reports only the configured credential count, never token values.


## SQLite backups

Use `python -m api_steward.backup <database-path> <backup-path>` to create an integrity-checked online backup, including committed WAL data. The destination directory must exist and existing files are not overwritten unless `--overwrite` is supplied. Use `python -m api_steward.backup --restore <backup-path> <new-database-path>` to restore and verify a separate database copy without replacing a live database. See [SQLite backup operations](docs/SQLITE_BACKUP.md) for a timestamped snapshot helper, bounded local retention and a host-cron example. Scheduler installation/monitoring and off-host replication remain deployment responsibilities; production cutover/rollback drills are not implemented.


The Compose OpenTelemetry Collector uses a bounded file-backed exporter queue (500 batches) on a dedicated named volume and retries transient export failures for up to five minutes. CI verifies queued telemetry survives a Collector container restart during a brief receiver outage. The standalone example remains memory-backed unless persistent storage is configured; disk failure/exhaustion, queue saturation and outages beyond the retry window can still lose telemetry. See [test strategy](docs/TEST_STRATEGY.md).


## Rotating a service ingestion token

For deployments that configure `API_STEWARD_SERVICE_INGEST_TOKENS` in a local `.env` file, generate and replace one service token without printing the existing token map:

```bash
python scripts/rotate_ingest_token.py payments-api --env-file .env
```

The helper validates the JSON map, preserves other services, writes the dotenv file atomically with owner-only permissions, and prints only the newly generated token. Install the new token in the matching Collector secret/configuration, then restart the API and Collector as a coordinated change. The old token remains active in the running API process until it restarts; avoid committing `.env` or copying tokens into logs. The Compose demo uses its separate `API_STEWARD_DEMO_INGEST_TOKEN` variable and should be rotated through that variable instead.


The Compose Collector exporter uses a bounded file-backed queue (500 batches, two consumers) on a named volume and retries transient delivery failures for up to five minutes. Compose CI pauses the API receiver, generates instrumented traffic, restarts the Collector while the receiver is unavailable, then resumes the API and verifies queued events arrive. This does not guarantee delivery after disk failure/exhaustion, queue saturation or outages beyond the retry window. The standalone example remains memory-backed unless persistent storage is configured.


The Compose CI suite also performs an online backup of the running SQLite database, restores it to a separate path, and verifies integrity, schema version and retained telemetry. It does not replace the active database or substitute for a deployment-specific rollback drill.
