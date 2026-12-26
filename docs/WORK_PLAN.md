# Work plan

## Operating rules
- Work in small, reviewable milestones. Files existing does not mean a milestone is done.
- Every feature needs acceptance criteria, tests, observability and a rollback/disable path where relevant.
- Keep detection deterministic. AI is an optional investigator, never the policy authority.
- Default to local development and zero paid services. Do not add a paid API dependency to the core.
- Do not add production write permissions until adapter design, threat model and tests are reviewed.

## Workstreams

### A. Product and customer research
1. Interview developers operating small APIs.
2. Ask about the last real API incident, alert sources, response process and recovery actions.
3. Record current tools and costs; do not lead users toward our idea.
4. Test install preference: middleware, sidecar/agent or hosted endpoint.
5. Choose the first integration from evidence.
Deliverables: interview notes, ranked pain points, segment decision and scope revision.

### B. Reliability core
1. Stabilize event schema and time semantics.
2. Initial environment-configured 5xx-based SLO and error-budget estimate implemented.
3. Implement multi-window burn-rate alerts and per-service SLO overrides.
4. Route-template summaries implemented with a bounded top-100 route view.
5. Add event retention and database migrations.
Deliverables: deterministic detector, evidence-rich incidents and unit/property tests.

### C. Telemetry and contracts
1. OTLP/HTTP JSON trace receiver for HTTP server spans implemented.
2. Collector configuration and FastAPI instrumentation setup guide implemented.
3. Parse OpenAPI documents and validate only safe, explicitly configured operations.
4. Add contract drift and response-schema checks.
5. Implement redaction and telemetry sampling controls.
Deliverables: working local demo with real OTel spans and API contract checks.

### D. Incident intelligence
1. Build service/dependency graph from traces.
2. Correlate deployment/change events with incident starts.
3. Group duplicate alerts into one incident.
4. Attach metrics, traces and runbook references.
5. Add optional LLM explanation after the evidence packet is stable.
Deliverables: incident timeline and evidence-backed diagnosis.

### E. Remediation control plane
1. Define typed actions, permissions and risk classes.
2. Build policy evaluation separately from the LLM.
3. Add precondition checks, dry-run, approval, idempotency and locks.
4. Add kill switch and emergency disable.
5. Add action runner with timeouts and durable audit.
6. Require postcondition verification and an abort/rollback procedure.
7. Start with one test-environment integration, never broad admin credentials.
Deliverables: safe simulator first, then one restricted adapter.

### F. Product UX
1. Service overview: status, SLO, traffic, error rate and p95.
2. Incident view: impact, timeline, evidence, likely causes and confidence.
3. Recovery preview: exact action, scope, risk, permissions, expected outcome and abort plan.
4. Approval panel and kill switch.
5. Verification view: before/after signals and final outcome.
Deliverables: a simple interface that makes system state and action risk obvious.

## Immediate next tasks
1. [x] Validate the three-service Compose stack in CI: build all containers, wait for service health, drive real instrumented HTTP requests through the Collector, and verify persisted request/5xx events through an authenticated operator session.
2. [x] Per-user identities and role-based authorization implemented: schema v6 account-bound sessions, one-time first-admin bootstrap, PBKDF2-SHA256 password login, viewer/operator/admin permission checks, admin create/list/update/disable endpoints and dashboard account management. Remaining hardening: test upgrades from every supported schema version, account recovery/password reset workflow, and independent security review. Tenant isolation remains conditional on validated hosted/multi-tenant demand.
3. [IN PROGRESS] Typed simulation-only policy now allowlists `notify_owner`, checks that the incident is open, records policy version plus preconditions/postconditions, attributes actions to the requesting account, and deduplicates requests by `Idempotency-Key`. Remaining: approval workflow and expiry, timeout/concurrency/rate limits, abort switch, and postcondition verification. Live infrastructure changes remain disabled.
4. Add per-service credential rotation and onboarding tooling, plus explicit telemetry sampling controls.
5. [IN PROGRESS] Migration upgrade coverage from v1-v6 to v7, WAL-aware online backup, restore-to-new-path and live-database CI round-trip are implemented. Compose CI exercises Collector queue recovery across a receiver outage and Collector restart, plus a bounded 120-request/eight-worker API probe. Remaining: production-like stop/swap/rollback rehearsal, deployment installation/monitoring of the host backup schedule, off-host replication, queue saturation and sustained load/soak tests. Evaluate PostgreSQL only if multi-user or concurrency needs justify it.
6. Validate the problem with real API operators before expanding the feature surface.

## Definition of done
A task is done only when code, tests, documentation, failure behavior and acceptance evidence agree. A green test suite is necessary but not sufficient for production readiness.


A local dotenv token rotation helper is implemented and tested. It does not integrate with remote secret managers or perform process restarts.


Collector resilience now has a bounded file-backed Compose queue on a dedicated volume, retry/backoff and a CI regression that restarts the Collector during a receiver outage and verifies queued telemetry is delivered after recovery. Remaining: queue saturation/soak testing and disk-failure/volume-recovery validation. The standalone example remains memory-backed unless persistent storage is configured.


Compose CI performs a live WAL-mode SQLite backup and restore-to-new-path check after telemetry/load verification. The restored copy is integrity-checked and checked for schema v7 and retained events. A timestamped backup helper and safe local retention pruning are implemented with a host-cron example; active database cutover remains deliberately manual and untested.
