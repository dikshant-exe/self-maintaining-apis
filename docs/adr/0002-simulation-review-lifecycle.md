# ADR 0002: Approval and verification boundary for action simulations

- Status: Proposed; implementation and security review required.
- Date: 2026-12-31
- Supersedes: None
- Related: ADR 0001, `docs/SAFETY_MODEL.md`, `docs/WORK_PLAN.md`

## Context

The current control plane persists an allowlisted `notify_owner` dry-run. It records the policy version, requesting operator, idempotency key, preconditions and expected postconditions. It does not execute an external notification or change infrastructure.

The current record is intentionally simple: `action_dry_runs.status` is `simulated`. Approval expiry, concurrency leases, an abort switch and postcondition verification are not implemented. These gaps must not be filled by quietly turning a dry-run into an execution path.

## Decision

Keep the current dry-run record as an immutable description of a proposed simulation. Add a separate, durable review lifecycle around it. Approval means only that an authorized operator reviewed the exact simulation record; it never grants permission to execute an external action.

The lifecycle is:

```text
created -> pending_review
pending_review -> approved | rejected | expired | aborted
approved -> expired | aborted
```

Terminal states are immutable. A new review requires a new simulation record and idempotency key. No transition in this lifecycle invokes an adapter, sends a notification, or mutates a service.

### Approval binding

An approval/rejection must be bound to:
- the immutable simulation ID;
- a digest of the canonical action name, incident ID, policy version and declared scope;
- the authenticated operator account ID and role at decision time;
- creation and expiry timestamps;
- a unique idempotency key.

A changed action payload, policy version, incident identity or scope invalidates the approval. Approval must not be reusable across simulations. Viewer accounts cannot approve or reject. The policy engine, not an LLM, enforces all checks.

### Persistence and concurrency

Use a schema migration that preserves all existing `action_dry_runs` rows. Store review state and audit events in dedicated tables rather than overloading the legacy `simulated` status.

Every state transition must execute in one SQLite write transaction (use `BEGIN IMMEDIATE` or an equivalent compare-and-swap update), check the current state and expiry against a timezone-aware server clock, and append its audit event atomically. Concurrent requests must result in at most one successful transition. Repeated requests with the same idempotency key and identical intent return the original result; conflicting reuse returns a conflict.

Do not rely on process-local locks: they do not protect multiple workers or restarts. Do not hold a database transaction open while waiting for a human.

### Expiry and abort

Expiry is checked during every read or transition that could treat an approval as current; background cleanup is not the security boundary. An expired approval can never be revived.

A durable global simulation-disable flag must fail closed when missing, malformed or unreadable. When disabled, no new simulation/review can be created and pending reviews are marked aborted in a transaction. The flag does not claim to cancel an external operation because no external operation exists. A future per-service control may be added only with equivalent persistence and audit semantics.

### Verification semantics

Record verification as a separate evidence object with:
- the simulation ID and policy version;
- the verifier identity (operator or system component);
- the check name and bounded, redacted evidence reference;
- outcome: `not_applicable`, `passed`, `failed` or `inconclusive`;
- observation time and verification window.

For the current no-side-effect simulation, the only valid result is `not_applicable` or an explicitly scoped internal invariant check such as `no_external_side_effect`. Never label a notification as delivered, an incident as fixed, or a service as recovered based on a simulation. A future real adapter requires a separate ADR and security review before it can produce customer-impacting postcondition claims.

## Security and privacy constraints

- No shell, arbitrary HTTP, plugin, cloud, deployment or database-write adapter is introduced.
- No secrets or raw telemetry payloads are copied into approval/audit records.
- Approval endpoints require an active authenticated operator; admin-only controls remain admin-only.
- Audit events record actor IDs and safe metadata, not passwords, cookies, bearer tokens or request bodies.
- Retention must preserve enough review/audit history for the documented policy; deletion must not silently erase unresolved reviews.
- Any unknown state, missing record, stale policy digest, invalid clock or database error fails closed.

## Acceptance criteria

1. Existing schema versions migrate without losing current dry-run records.
2. Review state transitions and terminal-state immutability are covered by unit and API tests.
3. Viewer/operator/admin authorization boundaries are tested.
4. Expiry is enforced at transition time and after process restart.
5. Same-key retries are idempotent; conflicting key reuse is rejected.
6. Concurrent approve/reject/abort attempts cannot produce multiple winning transitions.
7. The durable disable flag blocks new records and aborts pending reviews atomically.
8. Verification outcomes cannot imply real-world recovery for simulation-only actions.
9. Tests prove that no network, shell or external adapter is called.
10. Migration, backup/restore, retention and full CI remain green.

## Rollout boundary

Implement schema and domain logic first, then API endpoints, then dashboard presentation. Keep the existing `notify_owner` simulation as the only allowlisted action. Do not add live execution, change the PR out of draft, merge `main`, or publish a release as part of this milestone.
