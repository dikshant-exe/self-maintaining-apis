# Research notes: Self-Maintaining APIs

Research snapshot: 23 December 2026. This is desk research, not customer validation or a complete market-sizing exercise. Product capabilities change; revisit vendor docs before making competitive claims.

## 1. Market landscape

### Observability and API performance
- Datadog documents metrics, events, synthetic monitoring, tracing, monitors, service checks and SLO management. "Dashboard + alert" is not a defensible differentiator.
- OpenTelemetry provides vendor-neutral collection and processing pipelines. The Collector receives telemetry, processes it and exports it to one or more destinations. It is an interoperability foundation, not a complete remediation product.
- OpenTelemetry HTTP semantic conventions define standard dimensions and metrics, including http.server.request.duration. Reuse stable conventions rather than inventing route and latency names.

### AI incident investigation and code fixes
- Sentry Seer uses issue context, traces, logs and profiles to investigate errors and performance problems. Autofix can identify root causes, propose fixes and optionally create pull requests or hand off to coding agents. AI debugging and PR generation alone are not novel.
- Better Stack combines uptime monitoring, incident management, escalation, runbooks, telemetry, AI SRE and an MCP interface. Monitoring plus AI-assisted diagnosis is already in the market.

### Runtime recovery and resilience primitives
- Kubernetes probes distinguish startup, liveness and readiness. Kubernetes can restart a container when a liveness probe fails or stop routing traffic to an unready container. The documentation warns that bad liveness checks can cause cascading failures.
- Resilience4j provides circuit breakers, rate limiters, retries and bulkheads. These are established resilience primitives; the project's value should be orchestration, evidence, policy and verification rather than reimplementation.
- AWS Well-Architected recommends tested, observable and repeatable recovery, correcting low-risk problems automatically, and preserving an abort mechanism. It warns against recovery automation that can cause data loss or unavailability.

### Contracts and security
- OpenAPI supplies a language-neutral API description and schemas. It can anchor endpoint inventory and response validation, but schema validation alone cannot detect all runtime or business-logic failures.
- Pact performs consumer-driven contract testing using concrete request/response expectations. It complements OpenAPI.
- OWASP API Security Top 10 (2023) highlights authorization failures, unrestricted resource consumption, SSRF, security misconfiguration, inventory management and unsafe consumption of third-party APIs. These risks must inform any probe runner and control plane.

## 2. Competitive implication
A feature checklist of uptime checks + metrics + AI summaries + tickets would place this project directly against established platforms. A more promising hypothesis is a small-team, self-hosted reliability control loop:
1. Open standards for ingesting telemetry.
2. Deterministic, explainable incident signals.
3. An explicit action-policy engine independent of AI.
4. Reversible and scoped action adapters.
5. Post-action verification, stop conditions and audit evidence.
6. A simpler installation and cost profile for small API projects.

This is a hypothesis to test, not proof that no competitor offers similar functionality. Better Stack and other incident/automation platforms overlap with parts of it.

## 3. Initial segment hypothesis
Start with solo developers and small teams operating Python APIs, particularly FastAPI. They may not need the breadth or cost of an enterprise observability suite but still need more than a basic ping monitor. Validate this with interviews and a prototype before committing to a hosted business model.

## 4. Technical choices supported by research
| Area | Initial choice | Reason |
|---|---|---|
| Telemetry | OpenTelemetry-compatible | Vendor-neutral ecosystem and standard HTTP metrics/traces |
| API inventory | OpenAPI parsing | Existing machine-readable interface description |
| Detection | SLI/SLO rules and rolling windows | Explainable, testable before AI |
| Resilience primitives | Integrate existing libraries/adapters | Avoid reimplementing circuit breakers/retries/bulkheads |
| Recovery | Policy engine + adapters + verification | Aligns with safe-recovery guidance |
| Contracts | Optional Pact integration | Catches consumer/provider integration regressions |
| Security | OWASP-informed threat model | Probe execution and remediation create privileged attack surfaces |

## 5. Open research questions
- Which customer segment has the strongest unmet need: solo developers, agencies, indie SaaS, or small teams?
- Would users install an SDK, sidecar/agent, or hosted endpoint monitor first?
- Which one or two actions are both safe and valuable enough to automate initially?
- How much configuration can be removed without making the system unsafe?
- What is the smallest meaningful integration surface: FastAPI middleware, OTLP ingestion, OpenAPI monitor, or deployment provider?
- Which existing tools (Prometheus, Grafana, Sentry, Better Stack, Datadog) must we integrate with rather than replace?
- What telemetry storage and retention model is affordable for a self-hosted small installation?
- How do we quantify value: minutes to detect, minutes to recover, alert noise, operator actions avoided, or avoided regressions?

## 6. Sources
- OpenTelemetry Collector architecture: https://opentelemetry.io/docs/collector/architecture/
- OpenTelemetry HTTP semantic conventions: https://opentelemetry.io/docs/specs/semconv/http/
- OpenTelemetry Python instrumentation: https://opentelemetry.io/docs/languages/python/instrumentation/
- OpenAPI specification: https://spec.openapis.org/oas/
- Pact documentation: https://docs.pact.io/
- Google SRE Workbook, alerting on SLOs: https://sre.google/workbook/alerting-on-slos/
- Google SRE Workbook, eliminating toil: https://sre.google/workbook/eliminating-toil/
- AWS Well-Architected, automate recovery: https://docs.aws.amazon.com/wellarchitected/latest/framework/rel13-bp05.html
- Kubernetes probes: https://kubernetes.io/docs/concepts/workloads/pods/probes/
- Resilience4j: https://resilience4j.readme.io/docs/getting-started
- OWASP API Security Top 10: https://api-security.owasp.org/editions/2023/en/0x11-t10/
- Sentry Seer: https://docs.sentry.io/product/ai-in-sentry/seer/
- Better Stack incidents and AI SRE: https://betterstack.com/docs/uptime/start/
- Better Stack runbooks: https://betterstack.com/docs/uptime/runbooks/
- Datadog API: https://docs.datadoghq.com/api/latest/using-the-api/

## 7. Confidence and caveats
High confidence: OpenTelemetry, OpenAPI, SLOs, contract testing and controlled recovery are relevant foundations. High confidence: major vendors already offer substantial observability and AI-assisted incident workflows. Medium confidence: small API teams are an attractive first segment. Low confidence: there is a commercially meaningful market gap specifically for this product; interviews, comparative trials and willingness-to-adopt validation are required.

## 8. Implementation implications
The Collector separates receivers, processors and exporters into signal-specific pipelines. This supports using a Collector as the compatibility boundary rather than embedding many vendor protocols in API Steward. The initial integration accepts normalized OTLP/HTTP JSON trace exports from a Collector. The OTLP HTTP exporter supports JSON encoding as well as protobuf; the local sample selects JSON because the prototype does not yet implement protobuf decoding.

Sentry Seer documentation describes root-cause analysis using issues, trace data, logs and profiles; Autofix can produce fixes, open pull requests and iterate based on CI results. Better Stack AI SRE documentation describes automated incident investigation across logs, metrics, traces and errors, and allowed-tool controls. These capabilities mean the project must not claim uniqueness for AI investigation, telemetry summarization or PR creation.

The narrower product hypothesis is a self-hosted control loop for small API teams that keeps telemetry ingestion, deterministic reliability policy, action permission checks, simulation and post-action verification explicit and inspectable. This is not evidence of an uncontested market gap.

Google's SRE workbook defines burn rate in relation to error budget. The first prototype's endpoint reports a simple rolling-window 5xx-based budget calculation. It is not multi-window alerting and does not model business-success SLIs, scheduled maintenance exclusions or request eligibility. The dashboard labels it as an observed 5xx-based estimate, not an availability guarantee.

### Sources for follow-up
- OpenTelemetry Collector architecture: https://opentelemetry.io/docs/collector/architecture/
- OTLP HTTP exporter configuration: https://github.com/open-telemetry/opentelemetry-collector/tree/main/exporter/otlphttpexporter
- OpenTelemetry trace data model: https://opentelemetry.io/docs/specs/otel/trace/data-model/
- OpenTelemetry HTTP semantic conventions: https://opentelemetry.io/docs/specs/semconv/http/
- Sentry Seer: https://docs.sentry.io/product/ai-in-sentry/seer/
- Sentry Autofix: https://docs.sentry.io/product/ai-in-sentry/seer/autofix/
- Better Stack AI SRE: https://betterstack.com/docs/uptime/incidents/ai-sre/
- Google SRE Workbook: https://sre.google/workbook/alerting-on-slos/
