# Tenant isolation design gate

Status: **not implemented**. This document records the minimum design and verification required before API Steward is used as a hosted or shared multi-tenant service. It is not a claim that the current SQLite prototype is tenant-safe.

## Current deployment boundary

The current data model has operator accounts and roles, but no tenant identity on telemetry, incidents, dependency evidence, action simulations, service credentials or queries. Per-user RBAC is not tenant isolation. Until this design gate is completed, run one trusted deployment per organization, bind the console and read APIs to localhost or a private network, and do not expose a shared instance to mutually untrusted customers.

## Required invariants

1. Every tenant-owned row has a non-null immutable tenant identifier, including events, dependency spans, incidents, simulation/audit records, service registrations, ingestion credentials and idempotency records.
2. Every authenticated human session is bound to exactly one tenant and a role within that tenant. A user may belong to multiple tenants only through explicit membership records and an explicit active-tenant selection.
3. Every service-ingestion credential is scoped to exactly one tenant and one registered service. Credential lookup derives tenant identity server-side; callers cannot choose or override it in payload fields.
4. Every read, write, aggregate, export, retention cleanup, backup/restore operation and background job is tenant-scoped. No route may query tenant-owned data using an unscoped identifier alone.
5. Unique constraints and idempotency keys include tenant scope. Cross-tenant collisions must not leak whether another tenant owns a record.
6. Audit events include tenant, actor, action, target and outcome. Tenant administrators cannot read or mutate another tenant's membership or audit history.
7. Tenant deletion/export is explicit, auditable and tested; retention and backup policies define how deleted data ages out of snapshots.

## Architecture decision required before implementation

Choose and document one deployment model before changing the schema:

- **Single-tenant self-hosted:** retain the current SQLite model; isolate organizations by separate deployments, credentials, storage and network boundaries. Do not introduce tenant IDs solely as a cosmetic label.
- **Shared hosted control plane:** migrate to a database and authorization model suitable for concurrent tenant isolation. Prefer database-enforced row-level policies where supported, backed by application-level authorization. SQLite with application-only tenant filters is not an acceptable hosted isolation boundary.

The choice affects database technology, migrations, account membership, service-token issuance, backups, observability and operational support. It must be based on validated customer requirements rather than assumed demand.

## Implementation sequence if shared hosting is selected

1. Write an ADR selecting the database, tenant identity model, membership semantics and migration strategy.
2. Add tenant and membership tables; make tenant ownership explicit for every tenant-owned entity. Backfill existing data into one clearly identified migration tenant without guessing ownership.
3. Replace global service-token maps with hashed, revocable credentials scoped to tenant and service. Never accept tenant identity from telemetry payloads.
4. Introduce a request-scoped authorization context. Require it in store/repository APIs so unscoped access is difficult to express.
5. Add tenant-aware unique indexes, foreign keys, idempotency, quotas, retention, backups and audit records.
6. Add isolation tests for every read/write route and background job, including guessed IDs, cross-tenant idempotency reuse, exports, metrics, deletion and restore.
7. Run migration tests from every supported schema version, adversarial integration tests and an independent security review before any hosted beta.

## Release-blocking acceptance tests

- Tenant A cannot list, fetch, aggregate, update, delete or infer Tenant B's events, incidents, dependencies, users, credentials or simulations.
- Tenant A's ingestion token cannot submit telemetry for Tenant B, even if the payload names Tenant B's service.
- Reusing an identifier or idempotency key across tenants cannot return or mutate another tenant's result.
- Retention, scheduled tasks, exports, backups and restore verification cannot cross tenant boundaries.
- Tenant membership removal revokes sessions and outstanding access immediately.
- Metrics and operational logs do not expose customer labels or high-cardinality tenant identifiers unintentionally.
- Tests prove isolation at the persistence boundary, not only at HTTP route handlers.

## Explicit non-goals

Do not add a tenant_id column and declare the product multi-tenant without enforcing the invariants above. Do not rely on UI filtering, opaque IDs, route naming or operator roles as isolation controls. Do not migrate to hosted multi-tenancy before the product and support model justify the operational complexity.