# Initial threat model

## Assets
- API telemetry and service metadata.
- Service credentials and integration tokens.
- Action policies and approvals.
- Incident and action audit history.
- Customer availability and data integrity.

## Trust boundaries
1. Customer service to telemetry collector/control plane.
2. External telemetry or LLM provider to evidence processor.
3. Human operator to approval API/UI.
4. Control plane to infrastructure adapter.
5. Probe runner to configured API target.

## Main threats and controls
| Threat | Potential impact | Initial control / future requirement |
|---|---|---|
| SSRF through user-supplied monitor URL | Access to internal metadata/private services | No arbitrary URL probing in prototype; future strict target registration, DNS/IP validation, redirect restrictions and egress policy |
| Credential leakage in telemetry | Account compromise | Never accept/store credentials or auth headers; redact before persistence/export |
| Malicious or malformed telemetry | Resource exhaustion or false incidents | Strict schema, payload limits, rate limits, event-size caps and per-service quotas |
| High-cardinality route labels | Storage and memory exhaustion | Require normalized route templates, enforce a per-service distinct-route cap (default 500) over the event-retention window and reject additions atomically; enforce per-service request/event budgets; telemetry sampling remains future work |
| Duplicate/replayed events | Incorrect SLI and repeated action | Idempotency keys, time-window checks and action locks |
| Prompt injection in logs/error text | LLM follows hostile instructions | Treat telemetry as untrusted data; no direct tool execution; strict typed outputs |
| Compromised integration token | Unauthorized infrastructure changes | Least privilege, scoped service accounts, rotation and adapter-specific permissions |
| False-positive remediation | Outage or data loss | Dry-run, risk class, approval, rate limits, verification and stop switch; no production action in MVP |
| Control plane outage | Loss of monitoring visibility | Customer API remains independent; fail closed for actions and preserve telemetry where possible |
| Cross-tenant data exposure | Confidentiality breach | Tenant-scoped queries, authorization tests, database isolation and audit review before hosted multi-tenancy |

## Security baseline
- Individual operator accounts use PBKDF2-SHA256 password hashes and short-lived HttpOnly sessions bound to account IDs; service-ingestion tokens are not accepted for operator access.
- State-changing cookie-authenticated actions require a session-bound CSRF header.
- Operator sessions store only a SHA-256 token hash; each request reloads the account role and active state. Password changes and account deactivation revoke that account's sessions.
- Account and legacy operator login failures are counted in SQLite by a keyed client-address fingerprint; raw IP addresses are not persisted. The default is eight failures per 15-minute window with HTTP 429 / Retry-After.
- Retain reverse-proxy rate limiting for shared deployments; a per-client app-level limit is not a defense against distributed credential guessing.
- Viewer/operator/admin permissions and admin account management are implemented. Tenant isolation and tamper-evident/immutable audit retention remain future requirements; dry-run records currently capture the requesting account ID and policy evidence.
- TLS for network transport; HSTS is emitted when HTTPS is used or `API_STEWARD_COOKIE_SECURE=true` is configured for a TLS-terminating reverse proxy.
- Browser responses include `nosniff`, frame-denial, restrictive referrer and permissions policies; authenticated API and metrics responses are marked `Cache-Control: no-store`.
- No secrets in logs or event schemas.
- Explicit CORS policy for browser UI.
- Weekly Dependabot update checks are configured for Python dependencies and GitHub Actions. A separate scheduled and push/PR security workflow runs `pip-audit` against the declared runtime/development dependency set, Bandit static analysis over application Python, and Gitleaks across full Git history. Bandit suppressions are limited to documented false positives for the password-hash format identifier and parameterized SQL assembled only from fixed fragments/generated placeholders; the scanner still runs with its default rules otherwise. The exact fingerprints of eight deterministic test-only credential fixtures are recorded in `.gitleaksignore`; this is not a broad test-directory or rule suppression. The first successful audit on 2026-12-26 reported no unresolved dependency advisories and no unallowlisted secret findings. Keep these checks required for release candidates and review new findings rather than adding broad ignores.
- Dry-run action records capture the requesting account and policy evidence; human approvals, live-action audit records and tamper-evident retention are not implemented.
- Separate read and write credentials. Health/readiness probes are intentionally public; apply network controls and avoid exposing detailed metrics without operator authentication.
- Safe defaults: no action adapter installed or enabled by default.

## OTLP ingestion risks and current controls
| Threat | Risk | Current handling / remaining work |
|---|---|---|
| Oversized OTLP export | Memory/CPU exhaustion | Request body cap via MAX_OTLP_BODY_BYTES; bounded parser (5,000 spans/request); per-service request/event quota; gateway rate limits still needed before shared deployment |
| Sensitive span attributes | Credentials or user data enter storage | Strict allowlist; discard headers, query strings, events, exception text and arbitrary attributes |
| Raw path cardinality | Storage/metrics explosion and possible personal data | Prefer http.route; missing route maps to /__unmatched__; normalized API rejects query strings; per-service request/event budgets and route caps are enforced |
| Non-server span double counting | Misleading request/error SLIs | SERVER spans feed request SLIs; CLIENT spans are stored separately as redacted dependency evidence and never counted as inbound requests |
| Forged service identity | False attribution and noisy incidents | Service-scoped bearer token mapping, constant-time token comparison and one-service export boundary; local dotenv rotation helper exists; use TLS outside loopback development |
| Malformed timestamps | False time-window evaluation | Require timezone-aware times and reject too-future or too-old event times |

Body-size limits do not replace authentication, rate limiting or network isolation. The OTLP endpoint must not be exposed publicly.


## v0.3 ingestion controls
- Service-scoped bearer credentials are resolved against an environment-provided service-to-token map. Comparisons use `hmac.compare_digest`; token values are not written to SQLite or exposed by `/v1/config`.
- A credential grants ingestion only for its configured service. Single-event writes must match that identity; batches and OTLP exports are restricted to one service per request.
- Per-service fixed one-minute request and event budgets are incremented in one SQLite `BEGIN IMMEDIATE` transaction. A rejected request returns HTTP 429 with `Retry-After` and does not persist the over-limit events.
- Authentication defaults to required. An empty token map causes ingestion to fail closed with HTTP 503 rather than silently accept unauthenticated events.
- The quotas are a local single-node first guardrail. They do not replace TLS, reverse-proxy limits, distributed quotas, tenant isolation or credential rotation tooling.


## v0.7 login-attempt control
The login endpoint applies a persistent fixed-window attempt reservation using a keyed digest of the direct client address. A reservation is written under `BEGIN IMMEDIATE` before account password verification, so a locked-out client is rejected before the PBKDF2 work factor is paid; successful authentication clears the bucket. Raw client addresses are not written to SQLite. Buckets expire after the configured window. The initial policy is eight attempts per 15 minutes, with the request that reaches the threshold rejected. This is a local first control: concurrent/distributed traffic and clients rotating source addresses still require proxy-level rate limiting, and deployments should not trust arbitrary forwarded-address headers.


The login-throttle table has a 10,000-fingerprint ceiling. At capacity, new unknown failed-login fingerprints are rejected without allocating a row; valid operator credentials are still allowed. This bounds persistent state but is not a substitute for upstream request-rate limiting.


## v0.8 multi-user account controls
- The first administrator is created once from bootstrap environment variables only when no operator accounts exist. Removing the bootstrap password after initial setup does not disable existing accounts or reset credentials.
- Passwords are stored as PBKDF2-HMAC-SHA256 hashes with unique random salts; unknown usernames use a dummy verification hash to reduce timing-based account enumeration.
- Viewer sessions are read-only for operator-console routes; operator/admin sessions can perform control-plane mutations; only admins can create, update, reset passwords, enable or disable accounts.
- The last active administrator cannot be demoted or disabled through the account API. Password resets and deactivation revoke active sessions; role changes are checked on each request.
- The optional legacy shared-token login remains an administrator-compatible migration path. Remove the legacy token after creating individual accounts; it should not be used as the long-term identity model.
- Tenant isolation, MFA, account recovery, user-attributed immutable audit records and independent security review remain release-hardening requirements.


## Service-token rotation procedure
- For deployments using a local dotenv file, `scripts/rotate_ingest_token.py <service.name> --env-file .env` creates a fresh 256-bit URL-safe token, updates only that service entry in `API_STEWARD_SERVICE_INGEST_TOKENS`, preserves other service credentials, writes atomically and restricts the file to owner-only permissions.
- The helper prints the new token once for installation in the matching Collector secret. It does not call the running API, update a remote secret manager, or restart processes.
- Coordinate Collector secret/config and API environment updates, then restart both processes. The currently running API continues accepting the old token until it reloads the updated map; after restart, the new token is required.
- Never commit dotenv files or put generated credentials in CI output, tickets or source control. Compose demo rotation uses `API_STEWARD_DEMO_INGEST_TOKEN`, not the generic service-token map helper.


## Collector delivery limits
The Compose Collector uses a bounded file-backed sending queue on a dedicated named volume and retries transient failures for up to five minutes. CI verifies that queued telemetry survives a Collector container restart during a brief API receiver outage. The standalone example remains memory-backed unless persistent storage is configured. Disk failure/exhaustion, queue saturation and outages beyond the retry window can still lose telemetry; queue monitoring, saturation testing and operational alerting remain release-hardening work.
