# UX system and dashboard interaction model

## Design intent
The console is an operational instrument, not a marketing site or AI chat surface. It uses a dense-but-readable dark interface with restrained mint status accents, neutral data surfaces, compact metadata and clear separation between observation and action.

## Information architecture
- Overview: request activity, 5xx rate, service health, active incidents and error-budget context.
- Services: filterable inventory; selecting a service opens route-level evidence and its rolling SLO summary.
- Incidents: chronological list with measured evidence, severity and investigation guidance.
- Action center: simulations and audit history, plus allowed/blocked policy boundaries.
- Configuration: detector thresholds, telemetry integrations and local environment details.

## Interaction rules
- Every view distinguishes no data, stale data, healthy data and degraded data. No data is never rendered as healthy.
- The overview labels telemetry as awaiting, receiving or stale based on the latest event; API reachability is not equivalent to fresh telemetry.
- A chart range only changes the display window. The SLO budget uses its own configured window and is labelled separately.
- Every incident detail shows the detector evidence that caused it.
- Action buttons describe their outcome. The current action is a persisted simulation and explicitly says it was not executed.
- The dashboard polls every 30 seconds and pauses polling while the document is hidden.
- Empty states explain how to get real data without inventing sample values.
- All telemetry-derived strings are escaped before insertion into the DOM.

## Visual tokens
| Token | Value | Use |
|---|---|---|
| App background | #0d141a | Main canvas |
| Sidebar | #101920 | Navigation rail |
| Panel | #15212a | Data surfaces |
| Border | #293943 | Separation and structure |
| Primary text | #edf4f2 | Headings and important values |
| Muted text | #91a3a9 | Context and metadata |
| Mint | #7de3c2 | Healthy state and primary action |
| Amber | #e8bd73 | Warning state |
| Red | #ff8d8b | Critical state |

The initial UI is plain HTML, CSS and JavaScript served by FastAPI. This removes a frontend build toolchain from the first self-hosted release. The visual tokens and screen map are documented for future transfer into a design system or interactive prototype without changing backend contracts.


## Overview redesign (December 2026)
The overview is organized around an operational scan rather than a generic KPI-card dashboard:
- A compact six-field summary strip replaces oversized metric cards.
- The service inventory is the primary work surface, with each service name opening its existing detail view.
- Open incidents sit in a dedicated secondary column, with a direct route to the incident desk.
- Request activity is secondary to the service inventory and uses the existing telemetry timeline.
- Reliability context is explicit: five-minute detector window, 5xx-based availability proxy, telemetry source and simulation-only remediation.
- Dependency aggregates are not repeated on the overview; they belong with service investigation where they can be interpreted in context.
Design references reviewed: Grafana's observability homepage, Datadog's service page, Sentry's issue triage/details and Linear's compact list/navigation patterns. The implementation borrows workflow principles, not their branding or visual assets.


## Service profile redesign (December 2026)
The service page is an investigation workspace rather than a second overview dashboard:
- A compact service header keeps identity, current health and last observed signal together.
- Six concise indicators expose traffic, 5xx rate, p95 latency and the configured SLO estimate.
- Normalized route performance is the primary table; route aggregates remain distinct from service-level p95.
- Active incidents are scoped to the selected service and link into the existing incident desk.
- Recent request rows expose only normalized routes and safe metadata; trace inspection reveals redacted child dependency spans.
- SLO copy explicitly describes 5xx-based availability as a proxy rather than a complete business SLI.


## Incident investigation redesign (December 2026)
The incident desk uses a two-part investigation workspace:
- A searchable incident stream supports filtering by status and severity; result counts update from the full incident collection.
- Open, critical-open, resolved and total counts stay visible independently of the active filters.
- Selecting a row opens an evidence inspector without leaving the incident list.
- The inspector groups lifecycle timestamps, detector evidence and advisory guidance; resolved records do not request open-incident recommendations or offer a simulation action.
- The timeline uses only recorded incident timestamps. It does not imply unrecorded state transitions or fabricate intermediate events.
- Filters are client-side over the authenticated incident response; no new backend endpoint or query contract is introduced.


## Configuration and telemetry onboarding (December 2026)
The configuration page opens with a practical service-connection workflow rather than a catalogue of integrations:
- Runtime facts come from the authenticated `/v1/config` response: auth requirement, configured credential count, OTLP body limit and event quota. Secret values are never returned or rendered.
- The onboarding sequence covers unique service-token generation, environment registration, OTLP/HTTP JSON Collector export and first-signal verification.
- Snippets use placeholders for secrets and hostnames. Copy controls copy only the visible snippet; no credentials are generated or transmitted by the dashboard.
- The setup distinguishes SERVER request events from redacted CLIENT dependency evidence and warns that this receiver does not accept binary protobuf.
- The existing local Compose demo remains a separate end-to-end path, not evidence that an external service has been connected.


## Action center audit workflow (December 2026)
The action center presents the persisted simulation log as an investigation surface:
- Summary counts distinguish total records, simulation records, actor-attributed records and live actions (always zero in this build).
- Search covers action name, incident title/service/ID, record ID, policy version and actor ID; the record-type filter is applied locally to the fetched audit log.
- Each row links back to its related incident and can expand to inspect the stored record ID, policy version, actor attribution, idempotency key, timestamp, preconditions and postconditions.
- Legacy records without actor attribution or idempotency metadata are labelled as such rather than assigned invented values.
- The evidence panel explicitly states that a simulation record is not proof of an external notification or infrastructure change. No execution adapter or new backend capability is introduced.
