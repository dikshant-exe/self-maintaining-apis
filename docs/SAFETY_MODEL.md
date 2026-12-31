# Safety model for remediation

## Fundamental rule
An AI model may summarize evidence and propose hypotheses. It must never grant itself permission, choose a credential, bypass an approval or directly invoke an unrestricted production action.

## Action risk classes
| Class | Examples | Default behavior |
|---|---|---|
| R0 — Read-only | Read metrics, inspect deployment metadata, query health | May run automatically with scoped read permissions |
| R1 — Non-mutating coordination | Create an incident note, notify an owner | Only after destination allowlist and rate limits |
| R2 — Reversible runtime mitigation | Shift a small traffic percentage, toggle a preapproved feature flag | Human approval initially; canary constraints later |
| R3 — Capacity/deployment changes | Scale a service, restart workloads, roll back a release | Human approval and strict scope/postcondition checks |
| R4 — Destructive or data-changing | Delete data, alter schema, change access policies | Never autonomous; outside initial scope |

## Required controls before any R2/R3 action
- Explicit action allowlist and exact target scope.
- Least-privilege credential for one adapter and environment.
- Preconditions: service identity, environment, current state, evidence and policy version.
- Approval bound to exact action payload, scope and expiry.
- Idempotency key and concurrency lease.
- Rate limit, cooldown and maximum attempts.
- Execution timeout and bounded resource use.
- Durable audit record before and after execution.
- Predeclared postcondition and verification window.
- Abort/kill switch independent of the failing application where possible.
- Fail closed and notify a human when conditions are unknown.

## Verification
An action is not successful merely because an API call returned 200. The system must check customer-impacting SLIs after the action, compare against a defined baseline and ensure no guardrail worsened. If verification is inconclusive, mark the result unknown or needs_human; never report "fixed".

## LLM isolation
- LLM inputs are redacted evidence packets, not secrets or raw user payloads.
- Outputs use a strict typed schema: hypothesis, evidence references, confidence and suggested runbook.
- Output is untrusted input and must be validated.
- The policy engine independently evaluates every action request.
- Tool access stays read-only in early releases.

## Kill switch
A global disable and per-service disable must prevent new action execution. In-flight operations need defined cancellation/stop behavior. The switch must not depend solely on the application currently being remediated.


## Operator boundary
The console supports individual viewer, operator and administrator accounts. The first administrator is bootstrapped once from environment credentials when the database has no operator users; subsequent access uses per-user PBKDF2 password hashes and short-lived server-side sessions. The browser receives an HttpOnly, SameSite=Strict cookie, while SQLite stores only the session-token hash and account binding. State-changing requests require a session-bound CSRF header, and role/active state is reloaded on each request. A legacy shared-token login remains optional for migration and should be disabled after individual accounts are established. These controls provide per-user RBAC, not tenant isolation; keep the prototype on localhost or a trusted private network. Human approval flows, MFA, account recovery, immutable audit retention and independent security review remain outstanding.
