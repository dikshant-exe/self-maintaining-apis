# Product brief

## Working name
API Steward is a working title; repository slug: self-maintaining-apis. Naming and trademark checks are not complete.

## Problem
Small teams can monitor an endpoint and receive an alert, but responding still requires joining signals, determining whether a failure is customer-impacting, locating the likely cause, choosing a safe mitigation, and checking whether that mitigation worked. Poorly designed automation can make outages worse.

## Primary user
An independent developer or small engineering team running one or more APIs without a dedicated site-reliability engineering team. Initial technical focus: Python/FastAPI services; architecture should remain language- and vendor-neutral.

## Product promise
Help a small team move from "the API is failing" to "we understand the likely cause, know which actions are safe, and can verify the outcome" with less manual operational work.

## Product principles
1. Local-first and self-hostable before hosted SaaS.
2. OpenTelemetry-first; do not invent a proprietary telemetry format.
3. Deterministic detection before probabilistic or LLM interpretation.
4. Human approval before consequential changes.
5. Every action has preconditions, scope, timeout, audit record, postcondition and stop condition.
6. The system degrades safely if the control plane, AI provider or telemetry source is unavailable.
7. No raw request bodies, credentials, cookies or authorization headers by default.
8. Explain uncertainty; never claim that a problem is fixed until verification passes.

## Core jobs to be done
- See which API/service is degraded and what changed.
- Detect a meaningful incident from customer-impacting signals rather than noisy host metrics alone.
- Correlate route failures with dependency latency and recent deployments.
- Get evidence-backed recommendations and a tested runbook.
- Approve a reversible, bounded mitigation and verify whether it helped.
- Understand what the system did, why it did it and how to stop it.

## Not the product
- Not a generic uptime checker or status-page builder.
- Not a general-purpose AI agent with production credentials.
- Not a vulnerability scanner or arbitrary internet crawler.
- Not a replacement for application tests, SLO ownership, incident command or human judgment.
- Not an automatic code editor or merger.

## MVP success criteria
- An operator can ingest safe, normalized request events.
- The engine detects configured 5xx-rate and latency conditions deterministically.
- Each incident contains its time window, measured values, threshold and evidence count.
- Duplicate telemetry does not inflate counts.
- An action can be simulated, but no real production action can run in MVP.
- Tests demonstrate safe behavior for invalid inputs, duplicates, insufficient samples and action restrictions.

## Validation still required
The target segment and problem intensity are hypotheses, not validated market facts. Interview small API operators about their last real incident, current tools, response process, recurring toil and acceptable operational risk before expanding the product.
