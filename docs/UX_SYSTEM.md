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
