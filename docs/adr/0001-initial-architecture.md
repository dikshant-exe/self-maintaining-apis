# ADR 0001: Initial architecture

- Status: Accepted for prototype; subject to review after customer validation.
- Date: 2026-12-23

## Context
The project needs a small, understandable vertical slice that proves event ingestion, deterministic API-health detection and incident lifecycle before adding broader collectors, AI or infrastructure credentials.

## Decision
Use a Python/FastAPI control-plane prototype with Pydantic validation and SQLite persistence. Ingest normalized request metadata and OTLP/HTTP JSON server traces. Detect rolling-window 5xx-rate and p95 latency regressions with deterministic thresholds. Expose incident recommendations and dry-run-only actions.

## Why
- Python aligns with the existing development experience and lowers prototype friction.
- FastAPI provides typed HTTP contracts and an OpenAPI surface.
- SQLite enables zero-cost local development without a database service.
- Deterministic rules are testable and explainable.
- Dry-run-only action handling prevents an early prototype from changing production.

## Consequences
- This prototype is not suitable for high-volume or multi-tenant production use.
- SQLite needs a retention policy and may need PostgreSQL for concurrent hosted workloads.
- The first version demonstrates telemetry, detection and workflow, not autonomous repair.
- The Collector is used as a compatibility boundary; this implementation accepts trace JSON, not all OTLP signals or protobuf.
