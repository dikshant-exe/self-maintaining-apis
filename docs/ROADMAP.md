# Roadmap

Milestones are acceptance-based, not calendar promises. A milestone is complete only when code, tests, documentation and runtime evidence agree.

## M0 — Research and product foundation
- [x] Product thesis and initial customer hypothesis.
- [x] Desk-research pass and competitor map.
- [x] First architecture, threat and safety boundaries.
- [x] Initial work plan and repository scaffold.
- [ ] Validate problem with 5–10 small API developers/operators.
- [ ] Choose project name and license.
Exit: focused problem, target user and no unsupported novelty claims.

## M1 — Deterministic reliability core
Status: core implemented through v0.7.0; per-service SLO overrides and burn-rate alerts remain open.
- [x] Normalize and persist request events.
- [x] Idempotent event ingestion.
- [x] Rolling-window 5xx and p95 latency detection.
- [x] Incident open/update/resolve lifecycle.
- [x] Recommendation-only and dry-run action routes.
- [x] Environment-configurable 5xx SLO estimate and error-budget calculation.
- [x] Route-level request breakdown and structured incident evidence.
- [ ] Per-service SLO configuration and multi-window burn-rate alerts.
- [x] Configurable event, dependency-span, resolved-incident and dry-run retention with startup and periodic cleanup.
- [x] Versioned SQLite migrations through schema v7, including dependency evidence, login throttling, operator accounts and account-bound sessions.
Exit: reproducible detection with complete evidence and tests.

## M2 — Real telemetry integration
Status: first trace-ingestion vertical slice implemented.
- [x] OTLP/HTTP JSON trace ingestion and Collector pipeline.
- [x] FastAPI instrumentation and local Collector setup guide.
- [x] Map HTTP server-span semantic attributes to internal events.
- [x] Synthetic auto-instrumented FastAPI demo authored.
- [x] Deterministic OTLP synthetic span sender.
- [x] Correlate SERVER request spans with CLIENT dependency spans using trace and parent-span identity.
- [x] Add dependency redaction, route-cardinality caps and atomic per-service ingestion quotas.
- [ ] Add explicit telemetry sampling controls.
- [x] Configure bounded Collector exporter queues with a persistent file-backed Compose queue and retry/backoff; exercise delivery after a brief receiver outage and Collector restart in Compose CI.
- [x] Build and run the three-service Compose stack in CI; send real instrumented requests through the Collector and verify persisted request/5xx events through authenticated API reads.
Exit: a developer can instrument a local FastAPI app with minimal application changes.

## M3 — Developer experience and operator UI
Status: local operator dashboard implemented; onboarding and contract workflows remain open.
- [x] Service health and route overview.
- [x] Incident detail with evidence and recommendation guidance.
- [x] Local Docker Compose files authored.
- [ ] Service onboarding and API inventory.
- [ ] OpenAPI contract import and safe schema checks.
- [ ] Runbook templates and recommendation explanations.
Exit: a new user can install, onboard one API and understand a simulated incident.

## M4 — Safe remediation simulator
Status: first simulation-only policy slice implemented; approval and verification workflow remains open.
- [x] Typed action policy with an explicit allowlist and simulation-only decision.
- [x] Dry-run plans persist explicit preconditions, expected postconditions and policy version.
- [ ] Human approval workflow and expiring approvals.
- [x] Idempotency keys, duplicate detection, conflict rejection and durable audit attribution.
- [ ] Timeout, concurrency lock and action rate limit.
- [ ] Abort switch and durable audit history.
- [ ] Failure injection for timeout, partial success and control-plane outage.
- [ ] Verification window and explicit "not fixed" outcome.
Exit: actions can be simulated end-to-end; unsafe actions are denied by tests.

## M5 — First real, reversible adapter
- [ ] Select one integration based on user evidence.
- [ ] Least-privilege credentials and scoped permissions.
- [ ] Manual approval mode first.
- [ ] Canary/limited-scope execution and bounded concurrency.
- [ ] Automatic postcondition checks and explicit failure state.
- [ ] Document recovery and credential revocation.
Exit: one narrowly scoped action works in a test environment and can be disabled immediately.

## M6 — AI-assisted investigation, never AI-authorized execution
- [ ] Evidence packet with trace, metric and deployment context.
- [ ] Optional local/provider LLM behind an interface.
- [ ] Strict redaction and secret exclusion.
- [ ] Structured hypotheses with confidence and supporting evidence.
- [ ] Human feedback and evaluation set.
- [ ] References to telemetry records for every claim.
- [ ] Policy engine remains deterministic and separate.
Exit: AI improves investigation speed without changing authorization decisions.

## M7 — Hardening and release candidate
- [x] Multi-user authentication and role-based access: one-time first-admin bootstrap, PBKDF2-SHA256 password login, account-bound sessions, viewer/operator/admin route permissions, admin account management and session revocation tests.
- [ ] Tenant isolation if hosted/multi-tenant use is validated; design gate and required invariants are documented in [TENANT_ISOLATION_DESIGN.md](TENANT_ISOLATION_DESIGN.md).
- [x] Local dotenv service-token rotation helper and operator guidance; remote secret-manager integration remains open.
- [ ] Threat-model review and security testing.
- [x] SQLite online backup helper with WAL-aware backup, integrity verification, atomic publication and no-overwrite default.
- [x] Upgrade regression tests from every supported starting schema version v1-v6 to schema v7.
- [x] Restore-to-new-path command and round-trip integrity/safety tests.
- [x] Compose CI backs up the live SQLite database, restores to a separate path and verifies schema, integrity and retained telemetry.
- [x] Bounded concurrent API regression probe (120 requests, up to 8 workers) in Compose CI; reports p50/p95/p99 and throughput.
- [x] Persistent file-backed Collector queue in Compose with restart-recovery regression; [ ] queue saturation/soak testing.
- [ ] Production-like stop/swap/rollback drill, scheduled backup/retention policy and sustained load/soak tests. A non-destructive recovery rehearsal runbook and opt-in bounded local soak probe are implemented; the actual deployment drill and sustained benchmark evidence are still outstanding.
- [x] Scheduled/push/PR dependency vulnerability audit and full-history secret scanning in CI; [ ] SBOM and release workflow.
- [ ] Documentation, demo environment and reproducible benchmarks.
Exit: documented, testable self-hosted release candidate with no unsafe default action path.

## Explicit non-goals for early releases
- Fully autonomous arbitrary production repairs.
- Automatically editing, committing, merging or deploying application code.
- Running arbitrary shell commands from AI output.
- Replacing Kubernetes, Prometheus, Grafana, Sentry or Datadog.
- Supporting every language, cloud and deployment platform at once.
