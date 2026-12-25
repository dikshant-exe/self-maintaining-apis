const state = {
  page: 'overview',
  windowHours: 24,
  overview: null,
  config: null,
  incidents: [],
  actions: [],
  actionQuery: '',
  actionStatusFilter: 'all',
  selectedIncident: null,
  incidentQuery: '',
  incidentStatusFilter: 'all',
  incidentSeverityFilter: 'all',
  selectedService: null,
  selectedServiceRoutes: null,
  selectedServiceEvents: null,
  selectedRequestEvidence: null,
  selectedRequestEvidenceEventId: null,
  search: '',
  healthFilter: 'all',
  recommendation: null,
  loading: true,
  refreshing: false,
  refreshPromise: null,
  seeding: false,
  lastUpdated: null,
  connectionError: '',
  notice: '',
  operatorUser: null,
  operatorUsers: [],
}

let authenticated = false
let operatorCsrfToken = ''

const $ = (selector) => document.querySelector(selector)
const root = $('#page-content')

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (character) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  })[character])
}

function number(value) {
  return new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 }).format(Number(value || 0))
}

function percent(value, digits = 2) {
  return value == null ? '—' : `${(Number(value) * 100).toFixed(digits)}%`
}

function latency(value) {
  return value == null ? '—' : `${Math.round(Number(value)).toLocaleString()} ms`
}

function dateTime(value) {
  if (!value) return 'No signal yet'
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? '—' : parsed.toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}

function relativeTime(value) {
  if (!value) return 'Never'
  const age = Math.max(0, Date.now() - new Date(value).getTime())
  if (age < 60_000) return 'Just now'
  if (age < 3_600_000) return `${Math.floor(age / 60_000)}m ago`
  if (age < 86_400_000) return `${Math.floor(age / 3_600_000)}h ago`
  return `${Math.floor(age / 86_400_000)}d ago`
}

function healthPill(health) {
  const labels = { healthy: 'Operational', degraded: 'Degraded', insufficient_data: 'Awaiting data' }
  return `<span class="health-pill ${escapeHtml(health)}"><i class="health-dot"></i>${labels[health] || 'Unknown'}</span>`
}

function severityClass(severity) {
  return severity === 'critical' ? 'critical' : 'warning'
}

function showNotice(message) {
  state.notice = message
  renderNotice()
}

function renderNotice() {
  const current = $('#toast')
  if (!state.notice) {
    current.hidden = true
    current.innerHTML = ''
    return
  }
  current.hidden = false
  current.innerHTML = `<span>${escapeHtml(state.notice)}</span><button aria-label="Dismiss notice" id="dismiss-notice">×</button>`
  $('#dismiss-notice')?.addEventListener('click', () => { state.notice = ''; renderNotice() })
}

async function apiRequest(path, options = {}) {
  const method = (options.method || 'GET').toUpperCase()
  const headers = { 'Content-Type': 'application/json', ...(options.headers || {}) }
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method) && operatorCsrfToken) {
    headers['X-CSRF-Token'] = operatorCsrfToken
  }
  const response = await fetch(path, {
    ...options,
    credentials: 'same-origin',
    headers,
  })
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith('/v1/auth/')) {
      showLoginScreen(true)
    }
    let detail = `Request failed (${response.status})`
    try { detail = (await response.json()).detail || detail } catch { /* no JSON error body */ }
    throw new Error(detail)
  }
  if (response.status === 204) return null
  return response.json()
}

const api = {
  health: () => apiRequest('/ready'),
  overview: (hours) => apiRequest(`/v1/overview?window_hours=${hours}`),
  config: () => apiRequest('/v1/config'),
  incidents: () => apiRequest('/v1/incidents'),
  actions: () => apiRequest('/v1/actions'),
  routes: (service, hours) => apiRequest(`/v1/services/${encodeURIComponent(service)}/routes?window_hours=${hours}`),
  events: (service, limit = 20) => apiRequest(`/v1/events?service=${encodeURIComponent(service)}&limit=${limit}`),
  requestDependencies: (eventId) => apiRequest(`/v1/events/${encodeURIComponent(eventId)}/dependencies`),
  recommendation: (id) => apiRequest(`/v1/incidents/${id}/recommendation`),
  dryRun: (id) => apiRequest(`/v1/incidents/${id}/actions/dry-run`, { method: 'POST', headers: { 'Idempotency-Key': crypto.randomUUID() } }),
  seedDemo: () => apiRequest('/v1/demo/seed', { method: 'POST' }),
  users: () => apiRequest('/v1/admin/users'),
  createUser: (payload) => apiRequest('/v1/admin/users', { method: 'POST', body: JSON.stringify(payload) }),
  updateUser: (id, payload) => apiRequest(`/v1/admin/users/${id}`, { method: 'PATCH', body: JSON.stringify(payload) }),
}

async function refresh({ quiet = false } = {}) {
  if (state.refreshPromise) return state.refreshPromise
  if (quiet) state.refreshing = true
  else state.loading = true
  state.refreshPromise = (async () => {
    try {
    const [overview, incidents, actions, config] = await Promise.all([
      api.overview(state.windowHours), api.incidents(), api.actions(), api.config(),
    ])
    state.overview = overview
    state.config = config
    state.incidents = incidents
    if (state.operatorUser?.role === 'admin') {
      try { state.operatorUsers = await api.users() } catch { state.operatorUsers = [] }
    } else {
      state.operatorUsers = []
    }
    state.actions = actions
    state.lastUpdated = new Date().toISOString()
    state.connectionError = ''
    $('#connection-alert').hidden = true
    $('#connection-indicator').className = 'connection-indicator online'
    $('#connection-label').textContent = 'Control plane online'
    $('#connection-detail').textContent = 'Local instance'
    } catch (error) {
      state.connectionError = error instanceof Error ? error.message : 'Could not reach the API control plane.'
    $('#connection-alert').hidden = false
    $('#connection-error').textContent = `${state.connectionError}. Start the local server, then retry.`
    $('#connection-indicator').className = 'connection-indicator offline'
    $('#connection-label').textContent = 'API disconnected'
    $('#connection-detail').textContent = 'Check local server'
    } finally {
      state.loading = false
      state.refreshing = false
      render()
    }
  })()
  try {
    await state.refreshPromise
  } finally {
    state.refreshPromise = null
  }
}

function navTo(page) {
  state.page = page
  state.selectedService = null
  document.querySelectorAll('.nav-link').forEach((button) => button.classList.toggle('active', button.dataset.page === page))
  $('#breadcrumb-page').textContent = ({ overview: 'Overview', services: 'Services', incidents: 'Incidents', actions: 'Action center', settings: 'Configuration' })[page]
  render()
}

document.querySelectorAll('.nav-link').forEach((button) => button.addEventListener('click', () => navTo(button.dataset.page)))
$('#retry-button').addEventListener('click', () => void refresh())

function pageHeading(eyebrow, title, description, actions = '') {
  return `<div class="page-heading"><div><div class="eyebrow">${eyebrow}</div><h1>${title}</h1><p>${description}</p></div>${actions ? `<div class="heading-actions">${actions}</div>` : ''}</div>`
}

function metricCard(label, value, detail, symbol, tone = '') {
  return `<article class="metric-card ${tone}"><div class="metric-head"><span>${label}</span><span class="metric-icon">${symbol}</span></div><div class="metric-value">${value}</div><div class="metric-detail">${detail}</div></article>`
}

function chartMarkup(points) {
  const hasData = points.some((point) => point.requests > 0)
  if (!hasData) return `<div class="chart-empty"><strong>No telemetry in this window</strong><span>Connect an instrumented API or load the local demo scenario.</span></div>`
  const width = 760, height = 178, top = 12, bottom = 155
  const max = Math.max(5, ...points.map((point) => point.requests))
  const x = (index) => index / Math.max(1, points.length - 1) * width
  const y = (value) => bottom - (Math.min(value, max) / max) * (bottom - top)
  const requestPath = points.map((point, index) => `${index ? 'L' : 'M'}${x(index).toFixed(2)},${y(point.requests).toFixed(2)}`).join(' ')
  const errorPath = points.map((point, index) => `${index ? 'L' : 'M'}${x(index).toFixed(2)},${y(point.errors_5xx).toFixed(2)}`).join(' ')
  const fillPath = `${requestPath} L${width},${bottom} L0,${bottom} Z`
  const grid = [0.25, 0.5, 0.75, 1].map((ratio) => `<line class="chart-grid" x1="0" x2="${width}" y1="${bottom - ratio * (bottom - top)}" y2="${bottom - ratio * (bottom - top)}"/>`).join('')
  const dots = points.map((point, index) => point.errors_5xx ? `<circle cx="${x(index)}" cy="${y(point.errors_5xx)}" r="3.3" fill="#df8180" stroke="#15212a" stroke-width="2"/>` : '').join('')
  const first = dateTime(points[0]?.timestamp), last = dateTime(points[points.length - 1]?.timestamp)
  return `<svg class="activity-chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="Request and server error volume over time"><defs><linearGradient id="requestFade" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stop-color="#7de3c2" stop-opacity=".17"/><stop offset="100%" stop-color="#7de3c2" stop-opacity="0"/></linearGradient></defs>${grid}<path class="chart-fill" d="${fillPath}"/><path class="chart-line requests" d="${requestPath}"/><path class="chart-line errors" d="${errorPath}"/>${dots}</svg><div class="chart-axis"><span>${escapeHtml(first)}</span><span>Request activity</span><span>${escapeHtml(last)}</span></div>`
}

function serviceRows(services, limit = 8) {
  if (!services.length) return `<tr><td colspan="6"><div class="empty-state"><strong>No services discovered</strong><p>Send request telemetry or load the local demo scenario to populate your service inventory.</p></div></td></tr>`
  return services.slice(0, limit).map((service) => {
    const budget = service.slo?.error_budget_remaining_percent
    return `<tr>
      <td><button class="table-row-button" data-open-service="${escapeHtml(service.service)}"><span class="service-symbol">${escapeHtml(service.service.slice(0, 1).toUpperCase())}</span><span class="service-name-text">${escapeHtml(service.service)}</span></button></td>
      <td>${healthPill(service.health)}</td>
      <td class="mono">${percent(service.error_rate_5xx)}</td>
      <td class="mono">${latency(service.p95_latency_ms)}</td>
      <td>${budget == null ? '—' : `<span class="slo-track"><i style="width:${Math.max(0, Math.min(100, budget))}%"></i></span><span class="mono">${budget.toFixed(0)}%</span>`}</td>
      <td class="muted">${relativeTime(service.latest_event_at)}</td>
    </tr>`
  }).join('')
}

function incidentRows(incidents, limit = 5) {
  if (!incidents.length) return `<div class="empty-state"><span class="empty-icon">✓</span><strong>Nothing needs attention</strong><p>When a reliability signal crosses its configured threshold, the incident and its evidence will appear here.</p></div>`
  return incidents.slice(0, limit).map((incident) => `<div class="signal-row"><i class="signal-mark ${severityClass(incident.severity)}"></i><div class="signal-copy"><strong>${escapeHtml(incident.title)}</strong><small>${escapeHtml(incident.service)} · ${escapeHtml(incident.kind.replaceAll('_', ' '))}</small></div><span class="signal-time">${relativeTime(incident.last_seen_at)}</span></div>`).join('')
}

function dependencyRows(dependencies, limit = 8) {
  if (!dependencies.length) {
    return '<tr><td colspan="6"><div class="empty-state"><strong>No dependency spans yet</strong><p>Instrument outbound HTTP, database, RPC or messaging calls and export OTLP traces through the Collector.</p></div></td></tr>'
  }
  return dependencies.slice(0, limit).map((edge) => `<tr>
    <td><span class="service-name-text">${escapeHtml(edge.source_service)}</span></td>
    <td><strong>${escapeHtml(edge.dependency)}</strong><div class="muted">${escapeHtml(edge.dependency_type)} · ${escapeHtml(edge.operation)}</div></td>
    <td class="mono">${number(edge.call_count)}</td>
    <td class="mono">${percent(edge.error_rate)}</td>
    <td class="mono">${latency(edge.average_latency_ms)}</td>
    <td class="muted">${relativeTime(edge.latest_call_at)}</td>
  </tr>`).join('')
}

function renderOverview() {
  const overview = state.overview;
  const summary = overview?.summary;
  const services = overview?.services || [];
  const incidents = overview?.incidents || [];
  const range = state.windowHours === 1 ? 'Last hour' : state.windowHours === 24 ? 'Last 24 hours' : 'Last 7 days';
  const latestEventAt = summary?.latest_event_at ? new Date(summary.latest_event_at).getTime() : 0;
  const telemetryAge = latestEventAt ? Math.max(0, Date.now() - latestEventAt) : Number.POSITIVE_INFINITY;
  const telemetryState = state.connectionError
    ? { label: 'Data may be stale', className: 'stale' }
    : !latestEventAt
      ? { label: 'Waiting for first event', className: 'unknown' }
      : telemetryAge <= 120_000
        ? { label: 'Receiving telemetry', className: 'fresh' }
        : { label: `Last event ${relativeTime(summary.latest_event_at)}`, className: 'stale' };
  const actions = `<select id="window-select" class="select-control" aria-label="Time range"><option value="1" ${state.windowHours === 1 ? 'selected' : ''}>1 hour</option><option value="24" ${state.windowHours === 24 ? 'selected' : ''}>24 hours</option><option value="168" ${state.windowHours === 168 ? 'selected' : ''}>7 days</option></select><button class="button button-secondary" id="seed-demo" ${state.seeding ? 'disabled' : ''}>${state.seeding ? 'Loading…' : 'Load demo data'}</button>`;
  const activeCount = incidents.filter((incident) => incident.status !== 'resolved').length;
  const degradedCount = summary?.degraded_services || 0;
  root.innerHTML = `${pageHeading('WORKSPACE', 'System health', 'A clear view of the services reporting into this control plane.', actions)}
    <div class="overview-meta"><span><i class="telemetry-state ${telemetryState.className}"></i>${telemetryState.label}</span><span>${range}</span><span>Updated ${state.lastUpdated ? relativeTime(state.lastUpdated) : '—'}</span>${state.refreshing ? '<span>Refreshing</span>' : ''}</div>
    <section class="overview-stats" aria-label="Workspace summary">
      <div><span>Requests</span><strong>${summary ? number(summary.request_count) : '—'}</strong></div>
      <div><span>5xx rate</span><strong class="${summary?.error_rate_5xx > .02 ? 'value-warning' : ''}">${percent(summary?.error_rate_5xx ?? null)}</strong></div>
      <div><span>Services</span><strong>${summary?.service_count ?? '—'}</strong></div>
      <div><span>Degraded</span><strong class="${degradedCount ? 'value-warning' : ''}">${summary ? degradedCount : '—'}</strong></div>
      <div><span>Open incidents</span><strong class="${activeCount ? 'value-warning' : ''}">${summary ? activeCount : '—'}</strong></div>
      <div><span>Avg. latency</span><strong>${latency(summary?.average_latency_ms)}</strong></div>
    </section>
    <div class="overview-layout">
      <div class="overview-primary">
        <section class="panel service-panel overview-service-panel">
          <div class="panel-heading"><div><div class="panel-title">Services</div><div class="panel-subtitle">Current health and five-minute detector signals</div></div><button class="text-action" data-nav="services">View inventory →</button></div>
          <div class="table-wrap"><table class="service-table"><thead><tr><th>SERVICE</th><th>STATUS</th><th>REQUESTS</th><th>5XX</th><th>P95</th><th>LAST SEEN</th></tr></thead><tbody>${services.length ? services.slice(0, 10).map((service) => `<tr>
            <td><button class="table-row-button" data-open-service="${escapeHtml(service.service)}"><span class="service-name-text">${escapeHtml(service.service)}</span></button></td>
            <td>${healthPill(service.health)}</td><td class="mono">${number(service.request_count)}</td><td class="mono">${percent(service.error_rate_5xx)}</td><td class="mono">${latency(service.p95_latency_ms)}</td><td class="muted">${relativeTime(service.latest_event_at)}</td>
          </tr>`).join('') : '<tr><td colspan="6"><div class="empty-state"><strong>No services reporting</strong><p>Connect an instrumented API or load the local demo data to see services here.</p></div></td></tr>'}</tbody></table></div>
          <div class="panel-footer"><span>${services.length} service${services.length === 1 ? '' : 's'} discovered</span><span>Health is based on configured detectors</span></div>
        </section>
        <section class="panel overview-traffic-panel">
          <div class="panel-heading"><div><div class="panel-title">Request activity</div><div class="panel-subtitle">Observed requests and 5xx responses over time</div></div><div class="legend"><span><i></i>Requests</span><span><i class="error"></i>5xx</span></div></div>
          <div class="chart-area">${chartMarkup(overview?.timeline || [])}</div>
        </section>
      </div>
      <aside class="overview-aside">
        <section class="panel attention-panel">
          <div class="panel-heading"><div><div class="panel-title">Open incidents</div><div class="panel-subtitle">Signals that need investigation</div></div><button class="text-action" data-nav="incidents">All incidents →</button></div>
          <div class="signal-list">${incidentRows(incidents.filter((incident) => incident.status !== 'resolved'), 8)}</div>
          <div class="panel-footer"><span>${activeCount} currently open</span><button class="text-action" data-nav="incidents">Incident desk</button></div>
        </section>
        <section class="panel overview-context-panel">
          <div class="panel-heading"><div><div class="panel-title">Reliability context</div><div class="panel-subtitle">How to read this workspace</div></div></div>
          <div class="context-list">
            <div><span>Detection window</span><strong>5 minutes</strong></div>
            <div><span>Availability signal</span><strong>5xx-based proxy</strong></div>
            <div><span>Telemetry source</span><strong>OpenTelemetry / Events</strong></div>
            <div><span>Remediation</span><strong>Simulation only</strong></div>
          </div>
          <div class="context-note">A healthy service means no configured detector is firing. It is not a guarantee of end-user availability.</div>
        </section>
      </aside>
    </div>
    <div class="footer-note">Request counts and detector signals reflect received telemetry in the selected window. SLO budget calculations use their own configured rolling window.</div>`;
  bindShared();
  $('#window-select').addEventListener('change', (event) => { state.windowHours = Number(event.target.value); void refresh(); });
  $('#seed-demo').addEventListener('click', () => void seedDemo());
}

function renderServices() {
  const services = (state.overview?.services || []).filter((service) => {
    const matchesSearch = service.service.toLowerCase().includes(state.search.toLowerCase())
    const matchesHealth = state.healthFilter === 'all' || service.health === state.healthFilter
    return matchesSearch && matchesHealth
  })
  const filters = `<input class="search-control" id="service-search" placeholder="Search services…" value="${escapeHtml(state.search)}" aria-label="Search services"><select class="select-control" id="health-filter" aria-label="Filter by health"><option value="all">All health states</option><option value="healthy">Operational</option><option value="degraded">Degraded</option><option value="insufficient_data">Awaiting data</option></select>`
  root.innerHTML = `${pageHeading('SERVICE INVENTORY', 'Every service, one view.', 'Health signals, latency and error-budget context for each instrumented API.', '<button class="button button-secondary" data-refresh>↻ Refresh inventory</button>')}
    <div class="page-toolbar">${filters}<span class="muted">${services.length} of ${(state.overview?.services || []).length} services</span></div>
    <section class="panel"><div class="table-wrap"><table class="service-table"><thead><tr><th>SERVICE</th><th>HEALTH</th><th>REQUESTS</th><th>5XX (5M)</th><th>P95 (5M)</th><th>OPEN INCIDENTS</th><th>LAST SIGNAL</th></tr></thead><tbody>${services.length ? services.map((service) => `<tr><td><button class="table-row-button" data-open-service="${escapeHtml(service.service)}"><span class="service-symbol">${escapeHtml(service.service[0].toUpperCase())}</span><span class="service-name-text">${escapeHtml(service.service)}</span></button></td><td>${healthPill(service.health)}</td><td class="mono">${number(service.request_count)}</td><td class="mono">${percent(service.error_rate_5xx)}</td><td class="mono">${latency(service.p95_latency_ms)}</td><td class="mono">${service.active_incidents}</td><td class="muted">${relativeTime(service.latest_event_at)}</td></tr>`).join('') : '<tr><td colspan="7"><div class="empty-state"><strong>No matching services</strong><p>Try a different filter, or load demo telemetry to populate the inventory.</p></div></td></tr>'}</tbody></table></div></section>
    <div class="footer-note">Route names come from normalized OpenTelemetry <code>http.route</code> attributes. Use route templates such as <code>/users/{user_id}</code>, never raw URLs or request identifiers.</div>`
  bindShared()
  $('#service-search').addEventListener('input', (event) => { state.search = event.target.value; const start = event.target.selectionStart; renderServices(); const field = $('#service-search'); field.focus(); field.setSelectionRange(start, start) })
  $('#health-filter').value = state.healthFilter
  $('#health-filter').addEventListener('change', (event) => { state.healthFilter = event.target.value; renderServices() })
}

async function openService(serviceName) {
  state.selectedService = serviceName
  state.selectedServiceRoutes = null
  state.selectedServiceEvents = null
  state.selectedRequestEvidence = null
  state.selectedRequestEvidenceEventId = null
  renderServiceDetail(serviceName, null, null)
  try {
    const [routes, events] = await Promise.all([
      api.routes(serviceName, state.windowHours),
      api.events(serviceName, 20),
    ])
    if (state.selectedService === serviceName) {
      state.selectedServiceRoutes = routes
      state.selectedServiceEvents = events
      renderServiceDetail(serviceName, routes, events)
    }
  } catch (error) {
    showNotice(error.message)
  }
}

async function openRequestEvidence(eventId) {
  const serviceName = state.selectedService
  if (!serviceName) return
  state.selectedRequestEvidence = null
  state.selectedRequestEvidenceEventId = eventId
  try {
    const evidence = await api.requestDependencies(eventId)
    if (
      state.selectedService === serviceName
      && state.selectedRequestEvidenceEventId === eventId
    ) {
      state.selectedRequestEvidence = evidence
      renderServiceDetail(
        serviceName,
        state.selectedServiceRoutes,
        state.selectedServiceEvents,
      )
    }
  } catch (error) {
    if (state.selectedRequestEvidenceEventId === eventId) {
      showNotice(error.message)
    }
  }
}

function requestDependencyRows(dependencies) {
  if (!dependencies.length) {
    return '<tr><td colspan="5" class="muted">No child dependency spans were found for this request.</td></tr>'
  }
  return dependencies.map((edge) => `<tr>
    <td><strong>${escapeHtml(edge.dependency)}</strong><div class="muted">${escapeHtml(edge.dependency_type)}</div></td>
    <td>${escapeHtml(edge.operation)}</td>
    <td class="mono">${edge.status_code ?? '—'}</td>
    <td class="mono">${edge.is_error ? '<span class="health-pill degraded">Error</span>' : '<span class="health-pill healthy">OK</span>'}</td>
    <td class="mono">${latency(edge.latency_ms)}</td>
  </tr>`).join('')
}

function renderServiceDetail(serviceName, routes, events) {
  const service = (state.overview?.services || []).find((item) => item.service === serviceName);
  const slo = service?.slo;
  const selected = state.selectedRequestEvidence?.event?.service === serviceName ? state.selectedRequestEvidence : null;
  const serviceIncidents = state.incidents.filter((incident) => incident.service === serviceName && incident.status !== 'resolved');
  const eventRows = events === null
    ? '<tr><td colspan="6" class="muted">Loading recent request evidence…</td></tr>'
    : events?.length
      ? events.map((event) => `<tr class="${event.is_error || event.status_code >= 500 ? 'request-error-row' : ''}">
          <td class="muted">${relativeTime(event.observed_at)}</td>
          <td><span class="route-method">${escapeHtml(event.method)}</span></td>
          <td><code>${escapeHtml(event.route)}</code></td>
          <td><span class="http-status ${event.status_code >= 500 ? 'is-error' : event.status_code >= 400 ? 'is-warning' : ''}">${event.status_code}</span></td>
          <td class="mono">${latency(event.latency_ms)}</td>
          <td><button class="text-action" data-open-request="${escapeHtml(event.event_id)}">Inspect trace →</button></td>
        </tr>`).join('')
      : '<tr><td colspan="6" class="muted">No recent request events in this service.</td></tr>';
  const routeRows = routes === null
    ? '<tr><td colspan="6" class="muted">Loading route evidence…</td></tr>'
    : routes.length
      ? routes.map((route) => `<tr>
          <td><span class="route-method">${escapeHtml(route.method)}</span></td>
          <td><code>${escapeHtml(route.route)}</code></td>
          <td class="mono">${number(route.request_count)}</td>
          <td class="mono ${route.error_rate_5xx > .02 ? 'value-warning' : ''}">${percent(route.error_rate_5xx)}</td>
          <td class="mono">${latency(route.average_latency_ms)}</td>
          <td class="muted">${relativeTime(route.latest_event_at)}</td>
        </tr>`).join('')
      : '<tr><td colspan="6" class="muted">No route samples in this time range.</td></tr>';
  const evidencePanel = selected
    ? `<section class="panel service-evidence-panel"><div class="panel-heading"><div><div class="panel-title">Trace inspection</div><div class="panel-subtitle">${escapeHtml(selected.event.method)} ${escapeHtml(selected.event.route)} · HTTP ${selected.event.status_code} · ${relativeTime(selected.event.observed_at)}</div></div><button class="text-action" id="clear-request-evidence">Close trace</button></div><div class="table-wrap"><table class="route-table"><thead><tr><th>DEPENDENCY</th><th>OPERATION</th><th>STATUS</th><th>RESULT</th><th>LATENCY</th></tr></thead><tbody>${requestDependencyRows(selected.dependencies || [])}</tbody></table></div><div class="panel-footer"><span>${(selected.dependencies || []).length} child calls correlated by trace and parent span.</span><span class="muted">Redacted evidence only</span></div></section>`
    : '';
  const availability = slo?.observed_availability;
  const budget = slo?.error_budget_remaining_percent;
  root.innerHTML = `<div class="service-detail-header"><button class="back-button" id="back-services">← Services</button><span class="muted">/</span><span class="mono">${escapeHtml(serviceName)}</span><span class="service-header-spacer"></span>${service ? healthPill(service.health) : ''}<span class="service-last-seen">Last signal ${relativeTime(service?.latest_event_at)}</span></div>
    ${pageHeading('SERVICE', escapeHtml(serviceName), 'Observed traffic, route performance and trace-level dependency evidence.', `<button class="button button-secondary" data-nav="incidents">Incident desk · ${serviceIncidents.length}</button>`)}
    <section class="service-kpis" aria-label="Service reliability indicators">
      <div><span>Requests</span><strong>${service ? number(service.request_count) : '—'}</strong><small>Selected overview window</small></div>
      <div><span>5xx rate</span><strong class="${service?.error_rate_5xx > .02 ? 'value-warning' : ''}">${percent(service?.error_rate_5xx ?? null)}</strong><small>Server errors observed</small></div>
      <div><span>P95 latency</span><strong>${latency(service?.p95_latency_ms)}</strong><small>Service-level percentile</small></div>
      <div><span>Availability</span><strong>${percent(availability)}</strong><small>${slo?.window_days ?? 30}-day rolling estimate</small></div>
      <div><span>Error budget</span><strong>${budget == null ? '—' : `${budget.toFixed(1)}%`}</strong><small>Remaining in SLO window</small></div>
      <div><span>Burn rate</span><strong>${slo?.burn_rate == null ? '—' : `${slo.burn_rate.toFixed(2)}×`}</strong><small>Against target budget</small></div>
    </section>
    <div class="service-detail-grid">
      <section class="panel service-routes-panel"><div class="panel-heading"><div><div class="panel-title">Route performance</div><div class="panel-subtitle">Normalized route and method aggregates · ${state.windowHours}h</div></div><span class="planned-tag">${routes ? routes.length : '…'} routes</span></div><div class="table-wrap"><table class="route-table"><thead><tr><th>METHOD</th><th>ROUTE</th><th>REQUESTS</th><th>5XX RATE</th><th>AVG LATENCY</th><th>LAST SEEN</th></tr></thead><tbody>${routeRows}</tbody></table></div></section>
      <aside class="service-side-column">
        <section class="panel service-incidents-panel"><div class="panel-heading"><div><div class="panel-title">Active incidents</div><div class="panel-subtitle">Open signals for this service</div></div><span class="planned-tag">${serviceIncidents.length}</span></div>
          ${serviceIncidents.length ? serviceIncidents.map((incident) => `<button class="service-incident-row" data-service-incident="${incident.id}"><i class="incident-severity ${severityClass(incident.severity)}"></i><span><strong>${escapeHtml(incident.title)}</strong><small>${escapeHtml(incident.severity)} · ${relativeTime(incident.last_seen_at)}</small></span><b>→</b></button>`).join('') : '<div class="service-side-empty">No open incidents for this service.</div>'}
          <div class="panel-footer"><button class="text-action" data-nav="incidents">Open incident desk →</button></div>
        </section>
        <section class="panel service-slo-panel"><div class="panel-heading"><div><div class="panel-title">SLO interpretation</div><div class="panel-subtitle">Configured rolling objective</div></div></div>
          <div class="service-slo-lines"><div><span>Target</span><strong>${percent(slo?.availability_target)}</strong></div><div><span>Observed</span><strong>${percent(availability)}</strong></div><div><span>Window</span><strong>${slo?.window_days ?? 30} days</strong></div></div>
          <p>Availability is currently estimated from observed 5xx responses. It is a proxy, not a complete business-level availability indicator.</p>
        </section>
      </aside>
    </div>
    <section class="panel service-requests-panel"><div class="panel-heading"><div><div class="panel-title">Recent requests</div><div class="panel-subtitle">Latest stored server events · inspect a trace to view linked downstream calls</div></div><span class="planned-tag">${events?.length ?? '…'} events</span></div><div class="table-wrap"><table class="route-table"><thead><tr><th>OBSERVED</th><th>METHOD</th><th>ROUTE</th><th>STATUS</th><th>LATENCY</th><th>TRACE</th></tr></thead><tbody>${eventRows}</tbody></table></div><div class="panel-footer"><span>Only normalized route templates are displayed.</span><span>Request bodies, headers and raw URLs are not shown.</span></div></section>
    ${evidencePanel}
    <div class="footer-note">Trace correlation requires the CLIENT span to reference the SERVER span as parentSpanId in the same trace. Missing dependency rows mean no matching child spans were ingested.</div>`;
  $('#back-services').addEventListener('click', () => {
    state.selectedService = null; state.selectedServiceRoutes = null; state.selectedServiceEvents = null;
    state.selectedRequestEvidence = null; state.selectedRequestEvidenceEventId = null; renderServices();
  });
  $('#clear-request-evidence')?.addEventListener('click', () => {
    state.selectedRequestEvidence = null; state.selectedRequestEvidenceEventId = null;
    renderServiceDetail(serviceName, routes, events);
  });
  document.querySelectorAll('[data-open-request]').forEach((button) => button.addEventListener('click', () => void openRequestEvidence(button.dataset.openRequest)));
  document.querySelectorAll('[data-service-incident]').forEach((button) => button.addEventListener('click', () => {
    state.selectedIncident = Number(button.dataset.serviceIncident); state.recommendation = null; navTo('incidents');
  }));
  bindShared();
}

function renderIncidents() {
  const incidents = [...state.incidents].sort((a, b) => new Date(b.last_seen_at) - new Date(a.last_seen_at))
  const openCount = incidents.filter((incident) => incident.status === 'open').length
  const criticalCount = incidents.filter((incident) => incident.status === 'open' && incident.severity === 'critical').length
  const resolvedCount = incidents.length - openCount
  const query = state.incidentQuery.trim().toLocaleLowerCase()
  const filtered = incidents.filter((incident) => {
    const matchesQuery = !query || [incident.title, incident.service, incident.kind, String(incident.id)].some((value) => String(value ?? '').toLocaleLowerCase().includes(query))
    const matchesStatus = state.incidentStatusFilter === 'all' || incident.status === state.incidentStatusFilter
    const matchesSeverity = state.incidentSeverityFilter === 'all' || incident.severity === state.incidentSeverityFilter
    return matchesQuery && matchesStatus && matchesSeverity
  })
  if (!filtered.some((incident) => incident.id === state.selectedIncident)) {
    state.selectedIncident = filtered[0]?.id ?? null
    state.recommendation = null
  }
  const selected = filtered.find((incident) => incident.id === state.selectedIncident) || null
  const detail = selected
    ? '<div class="incident-detail"><div class="incident-detail-heading">' + healthPill(selected.status === 'open' ? 'degraded' : 'healthy') +
      '<span class="signal-time">INCIDENT #' + selected.id + '</span><span class="incident-status ' + escapeHtml(selected.status) + '">' + escapeHtml(selected.status) + '</span></div>' +
      '<h2>' + escapeHtml(selected.title) + '</h2><div class="detail-meta"><span>' + escapeHtml(selected.service) + '</span><span>·</span><span>' + escapeHtml(selected.kind.replaceAll('_', ' ')) + '</span></div>' +
      '<div class="incident-facts"><div><small>SEVERITY</small><strong class="severity-text ' + severityClass(selected.severity) + '">' + escapeHtml(selected.severity.toUpperCase()) + '</strong></div>' +
      '<div><small>OPENED</small><strong>' + dateTime(selected.opened_at) + '</strong></div><div><small>LAST SIGNAL</small><strong>' + relativeTime(selected.last_seen_at) + '</strong></div>' +
      '<div><small>RESOLVED</small><strong>' + (selected.resolved_at ? dateTime(selected.resolved_at) : '—') + '</strong></div></div>' +
      '<div class="incident-timeline"><div class="incident-timeline-item"><i class="timeline-marker ' + severityClass(selected.severity) + '"></i><div><strong>Signal first detected</strong><small>' + dateTime(selected.opened_at) + '</small></div></div>' +
      '<div class="incident-timeline-item"><i class="timeline-marker ' + (selected.status === 'open' ? 'active' : 'resolved') + '"></i><div><strong>' + (selected.status === 'open' ? 'Most recent signal' : 'Incident resolved') + '</strong><small>' + dateTime(selected.status === 'open' ? selected.last_seen_at : (selected.resolved_at || selected.last_seen_at)) + '</small></div></div></div>' +
      '<div class="detail-section"><div class="panel-kicker">DETECTION EVIDENCE</div><p class="incident-section-copy">Structured evidence recorded by the detector.</p><pre class="evidence">' + escapeHtml(JSON.stringify(selected.details, null, 2)) + '</pre></div>' +
      '<div class="detail-section"><div class="panel-kicker">INVESTIGATION GUIDANCE</div><p id="recommendation-copy">' +
      (state.recommendation?.incident_id === selected.id ? escapeHtml(state.recommendation.recommendation) : (selected.status === 'open' ? 'Loading evidence-based investigation guidance…' : 'This incident is resolved. Review the recorded evidence above for its detection context.')) +
      '</p></div><div class="safety-note"><span>⌑</span><span>Recommendations are advisory. The action center does not execute changes to services or production infrastructure.</span></div>' +
      (selected.status === 'open' ? '<button class="button button-primary" id="dry-run-action">Simulate owner notification</button>' : '') + '</div>'
    : '<div class="incident-detail-empty"><span class="empty-icon">' + (filtered.length ? '↖' : '✓') + '</span><strong>' +
      (filtered.length ? 'Select an incident' : (incidents.length ? 'No matching incidents' : 'No incidents recorded')) + '</strong><p>' +
      (filtered.length ? 'Choose a signal from the list to inspect its evidence and current status.' : (incidents.length ? 'Try another search term or clear one of the filters.' : 'Incidents appear when enough telemetry is received to evaluate a signal.')) +
      '</p>' + (incidents.length && !filtered.length ? '<button class="button button-quiet" id="clear-incident-filters">Clear filters</button>' : '') + '</div>'
  const statusOptions = '<option value="all"' + (state.incidentStatusFilter === 'all' ? ' selected' : '') + '>All statuses</option><option value="open"' + (state.incidentStatusFilter === 'open' ? ' selected' : '') + '>Open</option><option value="resolved"' + (state.incidentStatusFilter === 'resolved' ? ' selected' : '') + '>Resolved</option>'
  const severityOptions = '<option value="all"' + (state.incidentSeverityFilter === 'all' ? ' selected' : '') + '>All severities</option><option value="critical"' + (state.incidentSeverityFilter === 'critical' ? ' selected' : '') + '>Critical</option><option value="warning"' + (state.incidentSeverityFilter === 'warning' ? ' selected' : '') + '>Warning</option>'
  const rows = filtered.map((incident) => '<button class="incident-select ' + (selected?.id === incident.id ? 'selected' : '') + '" data-select-incident="' + incident.id + '" aria-pressed="' + (selected?.id === incident.id ? 'true' : 'false') + '">' +
    '<i class="incident-severity ' + severityClass(incident.severity) + '"></i><span class="incident-main"><strong>' + escapeHtml(incident.title) + '</strong><small>' + escapeHtml(incident.service) + ' · ' + escapeHtml(incident.kind.replaceAll('_', ' ')) + '</small>' +
    '<small class="incident-row-time">Opened ' + relativeTime(incident.opened_at) + ' · Seen ' + relativeTime(incident.last_seen_at) + '</small></span><span class="incident-row-state"><span class="incident-status ' + escapeHtml(incident.status) + '">' +
    escapeHtml(incident.status) + '</span><small class="severity-text ' + severityClass(incident.severity) + '">' + escapeHtml(incident.severity) + '</small></span></button>').join('')
  root.innerHTML = pageHeading('INCIDENT MANAGEMENT', 'Investigate the signal.', 'Filter the incident stream, inspect detector evidence and understand what changed.', '<span class="planned-tag">' + openCount + ' open</span>') +
    '<div class="incident-summary-strip"><div><span>OPEN INCIDENTS</span><strong>' + number(openCount) + '</strong></div><div><span>CRITICAL OPEN</span><strong class="' + (criticalCount ? 'value-warning' : '') + '">' + number(criticalCount) + '</strong></div>' +
    '<div><span>RESOLVED</span><strong>' + number(resolvedCount) + '</strong></div><div><span>ALL RECORDS</span><strong>' + number(incidents.length) + '</strong></div></div>' +
    '<section class="panel incident-workspace"><div class="incident-toolbar"><label class="incident-search"><span aria-hidden="true">⌕</span><input id="incident-search" type="search" placeholder="Search incidents, services or IDs…" value="' + escapeHtml(state.incidentQuery) + '" aria-label="Search incidents"></label>' +
    '<label class="incident-filter"><span>STATUS</span><select id="incident-status-filter" aria-label="Filter by status">' + statusOptions + '</select></label><label class="incident-filter"><span>SEVERITY</span><select id="incident-severity-filter" aria-label="Filter by severity">' + severityOptions + '</select></label>' +
    '<span class="incident-result-count">' + number(filtered.length) + ' of ' + number(incidents.length) + '</span></div><div class="incident-workspace-grid"><section class="incident-stream" aria-label="Incident results"><div class="incident-stream-heading"><strong>Incident stream</strong><span>Latest signal first</span></div>' +
    (rows || '<div class="incident-list-empty">No incidents match the current filters.</div>') + '</section><aside class="incident-inspector" aria-label="Selected incident details">' + detail + '</aside></div></section>'
  root.querySelectorAll('[data-select-incident]').forEach((button) => button.addEventListener('click', () => {
    state.selectedIncident = Number(button.dataset.selectIncident)
    state.recommendation = null
    renderIncidents()
  }))
  $('#incident-search')?.addEventListener('input', (event) => {
    state.incidentQuery = event.currentTarget.value
    const cursor = event.currentTarget.selectionStart
    renderIncidents()
    const next = $('#incident-search')
    next?.focus()
    next?.setSelectionRange(cursor, cursor)
  })
  $('#incident-status-filter')?.addEventListener('change', (event) => { state.incidentStatusFilter = event.currentTarget.value; renderIncidents() })
  $('#incident-severity-filter')?.addEventListener('change', (event) => { state.incidentSeverityFilter = event.currentTarget.value; renderIncidents() })
  $('#clear-incident-filters')?.addEventListener('click', () => {
    state.incidentQuery = ''
    state.incidentStatusFilter = 'all'
    state.incidentSeverityFilter = 'all'
    renderIncidents()
  })
  if (selected && selected.status === 'open' && state.recommendation?.incident_id !== selected.id) void loadRecommendation(selected.id)
  $('#dry-run-action')?.addEventListener('click', () => void runDryRun(selected.id))
  bindShared()
}

async function loadRecommendation(id) {
  try {
    state.recommendation = await api.recommendation(id)
    if (state.page === 'incidents' && state.selectedIncident === id) renderIncidents()
  } catch (error) {
    state.recommendation = null
    showNotice(`Could not load recommendation: ${error.message}`)
  }
}

async function runDryRun(id) {
  const button = $('#dry-run-action')
  if (button) { button.disabled = true; button.textContent = 'Recording simulation…' }
  try {
    const result = await api.dryRun(id)
    state.actions = await api.actions()
    showNotice(result.message)
    navTo('actions')
  } catch (error) {
    showNotice(error.message)
    renderIncidents()
  }
}

function renderActions() {
  const incidentMap = new Map(state.incidents.map((incident) => [incident.id, incident]))
  const actions = [...state.actions].sort((a, b) => new Date(b.created_at) - new Date(a.created_at))
  const simulatedCount = actions.filter((action) => action.status === 'simulated').length
  const actorBoundCount = actions.filter((action) => action.requested_by_user_id != null).length
  const filtered = actions.filter((action) => {
    const incident = incidentMap.get(action.incident_id)
    const query = state.actionQuery.trim().toLowerCase()
    const searchable = [
      action.action_name, action.policy_version, action.id, action.incident_id,
      incident?.title, incident?.service, action.requested_by_user_id,
    ].join(' ').toLowerCase()
    const matchesQuery = !query || searchable.includes(query)
    const matchesStatus = state.actionStatusFilter === 'all' || action.status === state.actionStatusFilter
    return matchesQuery && matchesStatus
  })
  const rows = filtered.length ? filtered.map((action) => {
    const incident = incidentMap.get(action.incident_id)
    const preconditions = Array.isArray(action.preconditions) ? action.preconditions : []
    const postconditions = Array.isArray(action.postconditions) ? action.postconditions : []
    const status = action.status || 'unknown'
    const actor = action.requested_by_user_id != null ? `User #${action.requested_by_user_id}` : 'Legacy / unbound'
    const incidentLabel = incident?.title || `Incident #${action.incident_id}`
    const evidence = [
      ['Policy version', action.policy_version || 'legacy'],
      ['Record ID', `#${action.id}`],
      ['Actor', actor],
      ['Idempotency key', action.idempotency_key || 'Not recorded (legacy record)'],
      ['Recorded at', dateTime(action.created_at)],
    ]
    return `<tr>
      <td><strong class="action-name">${escapeHtml(action.action_name.replaceAll('_', ' '))}</strong><small class="action-record-id">Record #${escapeHtml(action.id)}</small></td>
      <td><button class="action-incident-link" data-open-action-incident="${Number(action.incident_id)}">${escapeHtml(incidentLabel)}</button><small class="action-record-id">${escapeHtml(incident?.service || 'Incident no longer available')}</small></td>
      <td><span class="action-pill">${escapeHtml(status === 'simulated' ? 'Simulated · not executed' : status)}</span><small class="action-record-id">${escapeHtml(actor)}</small></td>
      <td><details class="action-evidence"><summary>${preconditions.length} preconditions · ${postconditions.length} postconditions</summary>
        <div class="action-evidence-body"><div class="action-evidence-facts">${evidence.map(([label, value]) => `<div><small>${escapeHtml(label)}</small><strong>${escapeHtml(value)}</strong></div>`).join('')}</div>
        <div class="action-condition-columns"><div><strong>Required before</strong>${preconditions.length ? `<ul>${preconditions.map((item) => `<li>${escapeHtml(item)}</li>`).join('')}</ul>` : '<p>No preconditions recorded.</p>'}</div>
        <div><strong>Expected after</strong>${postconditions.length ? `<ul>${postconditions.map((item) => `<li>${escapeHtml(item)}</li>`).join('')}</ul>` : '<p>No postconditions recorded.</p>'}</div></div>
        <p class="action-evidence-note">This record documents a policy simulation. It does not prove that an external notification or infrastructure change occurred.</p>
      </div></details></td>
      <td class="muted">${dateTime(action.created_at)}</td>
    </tr>`
  }).join('') : `<tr><td colspan="5"><div class="empty-state"><strong>${actions.length ? 'No matching records' : 'No action records yet'}</strong><p>${actions.length ? 'Try a different search term or status filter.' : 'Select an open incident and record a dry-run to create the first auditable simulation.'}</p>${actions.length ? '<button class="button button-quiet" id="clear-action-filters">Clear filters</button>' : ''}</div></td></tr>`
  root.innerHTML = `${pageHeading('GOVERNED AUTOMATION', 'Action center', 'Inspect policy decisions and the evidence retained for every recorded simulation.')}
    <div class="action-banner"><div class="action-banner-icon">⌑</div><div><strong>Live execution is disabled.</strong><p>Only the allowlisted owner-notification simulation can be recorded. No notification is sent and no production system is changed. Real execution remains blocked pending approval, scoped credentials, expiry, concurrency controls, an abort mechanism and verified postconditions.</p></div></div>
    <div class="action-summary-strip">
      <div><span>TOTAL RECORDS</span><strong>${number(actions.length)}</strong></div>
      <div><span>SIMULATIONS</span><strong>${number(simulatedCount)}</strong></div>
      <div><span>ACTOR ATTRIBUTED</span><strong>${number(actorBoundCount)}</strong></div>
      <div><span>LIVE ACTIONS</span><strong>0</strong></div>
    </div>
    <section class="panel action-history-panel"><div class="panel-heading"><div><div class="panel-title">Simulation audit log</div><div class="panel-subtitle">Newest first · up to 100 retained records from the control plane</div></div><span class="planned-tag">${filtered.length} / ${actions.length}</span></div>
      <div class="action-toolbar"><label class="action-search"><span aria-hidden="true">⌕</span><input id="action-search" type="search" placeholder="Search action, incident, actor or policy…" value="${escapeHtml(state.actionQuery)}" aria-label="Search action records"></label>
      <label class="action-filter"><span>RECORD TYPE</span><select id="action-status-filter" aria-label="Filter action records"><option value="all"${state.actionStatusFilter === 'all' ? ' selected' : ''}>All records</option><option value="simulated"${state.actionStatusFilter === 'simulated' ? ' selected' : ''}>Simulations</option></select></label>
      <span class="action-result-count">Showing ${number(filtered.length)} of ${number(actions.length)}</span></div>
      <div class="table-wrap"><table class="action-table"><thead><tr><th>ACTION</th><th>RELATED INCIDENT</th><th>OUTCOME / ACTOR</th><th>POLICY EVIDENCE</th><th>RECORDED</th></tr></thead><tbody>${rows}</tbody></table></div>
    </section>
    <section class="panel action-boundaries-panel"><div class="panel-heading"><div><div class="panel-title">Policy boundaries</div><div class="panel-subtitle">What this build permits, rejects and still requires</div></div></div><div class="policy-grid"><div class="policy-item"><span style="color:var(--mint)">✓</span><strong>Available</strong><p>Read service health, inspect incident evidence and persist an idempotent owner-notification simulation.</p></div><div class="policy-item"><span style="color:var(--red)">⊘</span><strong>Rejected</strong><p>Restart workloads, scale services, deploy code, alter traffic or mutate customer data.</p></div><div class="policy-item"><span style="color:var(--blue)">↗</span><strong>Required before execution</strong><p>Explicit approval, least-privilege credentials, expiry, concurrency limits, abort controls and post-action verification.</p></div></div></section>`
  $('#action-search')?.addEventListener('input', (event) => {
    state.actionQuery = event.currentTarget.value
    const cursor = event.currentTarget.selectionStart
    renderActions()
    const next = $('#action-search')
    next?.focus()
    next?.setSelectionRange(cursor, cursor)
  })
  $('#action-status-filter')?.addEventListener('change', (event) => {
    state.actionStatusFilter = event.currentTarget.value
    renderActions()
  })
  $('#clear-action-filters')?.addEventListener('click', () => {
    state.actionQuery = ''
    state.actionStatusFilter = 'all'
    renderActions()
  })
  root.querySelectorAll('[data-open-action-incident]').forEach((button) => button.addEventListener('click', () => {
    state.selectedIncident = Number(button.dataset.openActionIncident)
    state.recommendation = null
    navTo('incidents')
  }))
  bindShared()
}

async function createOperatorUser(event) {
  event.preventDefault()
  const form = event.currentTarget
  const data = new FormData(form)
  const button = form.querySelector('button[type="submit"]')
  button.disabled = true
  try {
    await api.createUser({
      username: String(data.get('username')).trim(),
      password: String(data.get('password')),
      role: String(data.get('role')),
    })
    form.reset()
    state.operatorUsers = await api.users()
    showNotice('Operator account created.')
    renderSettings()
  } catch (error) {
    showNotice(error instanceof Error ? error.message : 'Could not create account.')
  } finally {
    button.disabled = false
  }
}

async function refreshOperatorAccountContext() {
  const session = await apiRequest('/v1/auth/session')
  if (!session.authenticated) {
    showLoginScreen(true)
    return false
  }
  state.operatorUser = session.user || null
  state.operatorUsers = state.operatorUser?.role === 'admin' ? await api.users() : []
  return true
}

async function saveOperatorUser(button) {
  const userId = Number(button.dataset.saveUser)
  const role = root.querySelector(`[data-role-for="${userId}"]`)?.value
  const passwordInput = root.querySelector(`[data-password-for="${userId}"]`)
  const password = passwordInput?.value || ''
  button.disabled = true
  try {
    await api.updateUser(userId, { role, ...(password ? { password } : {}) })
    if (!await refreshOperatorAccountContext()) return
    showNotice('Operator account updated.')
    renderSettings()
  } catch (error) {
    showNotice(error instanceof Error ? error.message : 'Could not update account.')
    button.disabled = false
  }
}

async function toggleOperatorUser(button) {
  const userId = Number(button.dataset.toggleUser)
  const currentlyActive = button.dataset.active === 'true'
  button.disabled = true
  try {
    await api.updateUser(userId, { is_active: !currentlyActive })
    if (!await refreshOperatorAccountContext()) return
    showNotice('Operator account status updated.')
    renderSettings()
  } catch (error) {
    showNotice(error instanceof Error ? error.message : 'Could not update account status.')
    button.disabled = false
  }
}

function renderSettings() {
  const adminPanel = state.operatorUser?.role === 'admin' ? `
    <section class="panel settings-panel admin-users-panel">
      <div class="panel-kicker">ACCESS CONTROL</div><h2>Operator accounts</h2>
      <p class="note-copy">Manage individual identities. Passwords are hashed before storage; role changes take effect on the next request.</p>
      <form id="create-user-form" class="account-create-form">
        <label>Username<input name="username" minlength="3" maxlength="64" pattern="[A-Za-z0-9_.-]+" required></label>
        <label>Temporary password<input name="password" type="password" minlength="12" maxlength="1024" required></label>
        <label>Role<select name="role"><option value="viewer">Viewer</option><option value="operator" selected>Operator</option><option value="admin">Admin</option></select></label>
        <button class="button button-primary" type="submit">Create account</button>
      </form>
      <div class="account-list">
        ${state.operatorUsers.map((user) => `
          <div class="account-row">
            <div><strong>${escapeHtml(user.username)}</strong><small>${user.is_active ? 'Active' : 'Disabled'} · Created ${escapeHtml(dateTime(user.created_at))}</small></div>
            <select data-role-for="${user.id}" aria-label="Role for ${escapeHtml(user.username)}">
              <option value="viewer" ${user.role === 'viewer' ? 'selected' : ''}>Viewer</option>
              <option value="operator" ${user.role === 'operator' ? 'selected' : ''}>Operator</option>
              <option value="admin" ${user.role === 'admin' ? 'selected' : ''}>Admin</option>
            </select>
            <input data-password-for="${user.id}" type="password" minlength="12" maxlength="1024" placeholder="New password (optional)" aria-label="New password for ${escapeHtml(user.username)}">
            <button class="button button-quiet" data-save-user="${user.id}">Save</button>
            <button class="button button-quiet" data-toggle-user="${user.id}" data-active="${user.is_active ? 'true' : 'false'}">${user.is_active ? 'Disable' : 'Enable'}</button>
          </div>`).join('')}
      </div>
    </section>` : ''
  const setupSnippets = {
    token: 'python -c "import secrets; print(secrets.token_urlsafe(32))"',
    env: 'API_STEWARD_SERVICE_INGEST_TOKENS=\'{"orders-api":"replace-with-a-unique-random-token-at-least-32-characters"}\'',
    collector: 'exporters:\n  otlp_http/api_steward:\n    endpoint: http://<api-steward-host>:8000/v1/otlp\n    encoding: json\n    compression: none\n    headers:\n      Authorization: "Bearer <service-ingest-token>"\n\nservice:\n  pipelines:\n    traces:\n      receivers: [otlp]\n      processors: [memory_limiter, batch]\n      exporters: [otlp_http/api_steward]',
  }
  const telemetrySetupPanel = `
    <section class="panel telemetry-setup-panel">
      <div class="telemetry-setup-head"><div><div class="panel-kicker">GETTING DATA IN</div><h2>Connect a service</h2><p>Send OpenTelemetry traces through a Collector. Credentials stay in your environment; the dashboard never reads or displays token values.</p></div><div class="telemetry-setup-status"><i class="telemetry-state ${state.config?.configured_service_credentials ? 'fresh' : 'unknown'}"></i><span>${state.config?.configured_service_credentials ? 'Ingestion credentials configured' : 'No ingestion credentials configured'}</span></div></div>
      <div class="telemetry-setup-stats">
        <div><span>INGEST AUTH</span><strong>${state.config?.ingest_authentication_required ? 'Required' : 'Optional'}</strong></div>
        <div><span>SERVICE TOKENS</span><strong>${number(state.config?.configured_service_credentials ?? 0)} configured</strong></div>
        <div><span>OTLP BODY LIMIT</span><strong>${state.config?.max_otlp_body_bytes ? (state.config.max_otlp_body_bytes / 1024 / 1024).toFixed(0) + ' MB' : '—'}</strong></div>
        <div><span>EVENT RATE LIMIT</span><strong>${state.config?.max_ingest_events_per_minute ? number(state.config.max_ingest_events_per_minute) + ' / min' : '—'}</strong></div>
      </div>
      <div class="telemetry-setup-steps">
        <article><div class="setup-step-number">01</div><div><strong>Create a service token</strong><p>Generate a unique random secret for each service. Keep it in a secret manager or environment variable, never in source control.</p><pre class="setup-code">${escapeHtml(setupSnippets.token)}</pre><button class="text-action setup-copy" data-copy-snippet="token">Copy command</button></div></article>
        <article><div class="setup-step-number">02</div><div><strong>Register the service credential</strong><p>Add the service name and token to the API Steward environment. The service name must match the telemetry resource's <code>service.name</code>.</p><pre class="setup-code">${escapeHtml(setupSnippets.env)}</pre><button class="text-action setup-copy" data-copy-snippet="env">Copy environment line</button></div></article>
        <article><div class="setup-step-number">03</div><div><strong>Export OTLP/HTTP JSON</strong><p>Configure your Collector exporter to send JSON-encoded traces to the ingestion endpoint with the service token as a Bearer credential.</p><pre class="setup-code">${escapeHtml(setupSnippets.collector)}</pre><button class="text-action setup-copy" data-copy-snippet="collector">Copy Collector exporter</button></div></article>
        <article><div class="setup-step-number">04</div><div><strong>Verify incoming traffic</strong><p>Restart API Steward after changing environment values, then send traces. A service appears in the overview after valid SERVER spans are accepted.</p><span class="setup-endpoint">POST <code>/v1/otlp</code> · <code>Authorization: Bearer …</code></span></div></article>
      </div>
      <div class="telemetry-setup-footer"><span>Local end-to-end example</span><code>docker compose up --build</code><span>Then run</span><code>python scripts/drive_demo_api.py</code></div>
      <p class="telemetry-setup-warning">The receiver accepts OTLP/HTTP JSON, not binary protobuf. CLIENT spans become redacted dependency evidence; SERVER spans become inbound request events. Do not expose the Collector receiver publicly without authentication and TLS.</p>
    </section>`
  root.innerHTML = `${pageHeading('CONFIGURATION', 'A small control plane, intentionally.', 'Runtime policy, telemetry connections and account access for this local instance.')}
    ${telemetrySetupPanel}
    <div class="settings-grid">
      <section class="panel settings-panel"><div class="panel-kicker">CONTROL PLANE</div><h2>Connection</h2><div class="setting-row"><div><strong>API endpoint</strong><small>Same-origin local FastAPI server</small></div><code>127.0.0.1:8000</code></div><div class="setting-row"><div><strong>Dashboard refresh</strong><small>Periodic read-only refresh</small></div><code>30 seconds</code></div><div class="setting-row"><div><strong>Last successful sync</strong><small>Dashboard response</small></div><code>${state.lastUpdated ? dateTime(state.lastUpdated) : 'Not connected'}</code></div><div class="setting-row"><div><strong>Persistence</strong><small>Single-node development store</small></div><code>SQLite · WAL</code></div><div class="setting-row"><div><strong>Readiness endpoint</strong><small>Database connection check</small></div><code>/ready</code></div><div class="setting-row"><div><strong>Operator session</strong><small>Individual account · HttpOnly cookie · session-bound CSRF</small></div><code>${state.config?.operator_authentication_configured ? Math.round((state.config.operator_session_ttl_seconds || 0) / 3600) + 'h expiry' : 'Not configured'}</code></div><div class="setting-row"><div><strong>Login attempt limit</strong><small>Keyed client fingerprint · successful login resets counter</small></div><code>${state.config?.operator_login_max_failures ?? '—'} failures / ${state.config?.operator_login_window_seconds == null ? '—' : Math.round(state.config.operator_login_window_seconds / 60) + ' min'}</code></div></section>
      <section class="panel settings-panel"><div class="panel-kicker">DETECTION POLICY</div><h2>Current signal thresholds</h2><div class="setting-row"><div><strong>Detection window</strong><small>Rolling event window</small></div><code>${state.config?.detection_window_seconds ?? '—'} seconds</code></div><div class="setting-row"><div><strong>Minimum samples</strong><small>Before request or dependency signals evaluate</small></div><code>${state.config?.minimum_samples ?? '—'} requests</code></div><div class="setting-row"><div><strong>5xx error-rate threshold</strong><small>Request and dependency error-rate threshold</small></div><code>${state.config ? percent(state.config.error_rate_threshold) : '—'}</code></div><div class="setting-row"><div><strong>p95 latency threshold</strong><small>Warning threshold</small></div><code>${state.config ? latency(state.config.p95_latency_threshold_ms) : '—'}</code></div><div class="setting-row"><div><strong>Availability SLO</strong><small>Rolling service budget window</small></div><code>${state.config ? percent(state.config.availability_slo, 1) : '—'} · ${state.config?.slo_window_days ?? '—'} days</code></div></section>
      <section class="panel settings-panel"><div class="panel-kicker">DATA LIFECYCLE</div><h2>Retention policy</h2><div class="setting-row"><div><strong>Request telemetry</strong><small>Time-series event history</small></div><code>${state.config?.event_retention_days ?? '—'} days</code></div><div class="setting-row"><div><strong>Resolved incidents</strong><small>Open incidents are always retained</small></div><code>${state.config?.resolved_incident_retention_days ?? '—'} days</code></div><div class="setting-row"><div><strong>Simulation records</strong><small>Dry-run action history</small></div><code>${state.config?.dry_run_retention_days ?? '—'} days</code></div><div class="setting-row"><div><strong>Cleanup interval</strong><small>Runs on startup and periodically</small></div><code>${state.config?.retention_cleanup_interval_seconds == null ? '—' : Math.round(state.config.retention_cleanup_interval_seconds / 60) + ' min'}</code></div><div class="setting-row"><div><strong>Storage schema</strong><small>SQLite user_version</small></div><code>v${state.config?.database_schema_version ?? '—'}</code></div><div class="setting-row"><div><strong>Route templates per service</strong><small>Distinct paths inside the event-retention window</small></div><code>${state.config?.max_routes_per_service ?? '—'}</code></div></section>
      <section class="panel settings-panel"><div class="panel-kicker">TELEMETRY</div><h2>Open standards</h2><div class="integration-row"><span class="integration-mark">OT</span><div><strong>OpenTelemetry traces</strong><small>OTLP/HTTP JSON SERVER and CLIENT span ingestion</small></div><span class="setting-badge">Available</span></div><div class="integration-row"><span class="integration-mark">API</span><div><strong>Normalized event API</strong><small>Single and batched event ingestion</small></div><span class="setting-badge">Available</span></div><div class="integration-row"><span class="integration-mark">P</span><div><strong>Prometheus scrape endpoint</strong><small>Windowed service gauges at /metrics</small></div><span class="setting-badge">Available</span></div><div class="integration-row"><span class="integration-mark">OAS</span><div><strong>OpenAPI contract inventory</strong><small>Spec import and schema drift checks</small></div><span class="planned-tag">Planned</span></div></section>
      <section class="panel settings-panel"><div class="panel-kicker">LOCAL DEMO</div><h2>Controlled traffic generator</h2><p class="note-copy">Generate sample request events for four local services: a payment API with elevated 5xx responses, a catalog API with high latency, and two healthy APIs. The generator writes only to this development database.</p><button class="button button-primary" id="seed-settings" ${state.seeding ? 'disabled' : ''}>＋  ${state.seeding ? 'Generating…' : 'Generate demo telemetry'}</button><div class="setting-row" style="margin-top:14px"><div><strong>External notifications</strong><small>Not configured</small></div><span class="setting-badge disabled">Disabled</span></div><div class="setting-row"><div><strong>Live remediation</strong><small>No execution adapter available</small></div><span class="setting-badge disabled">Disabled</span></div></section>
      ${adminPanel}
    </div><div class="footer-note">Individual accounts now support viewer, operator and administrator permissions. Legacy shared-token login remains temporarily available for compatibility; tenant isolation is not implemented. Keep the console on localhost or a trusted private network.</div>`
  root.querySelectorAll('[data-copy-snippet]').forEach((button) => {
    button.addEventListener('click', async () => {
      const value = setupSnippets[button.dataset.copySnippet]
      if (!value) return
      try {
        await navigator.clipboard.writeText(value)
        showNotice('Setup snippet copied to clipboard.')
      } catch {
        showNotice('Clipboard access was blocked. Select and copy the snippet manually.')
      }
    })
  })
  $('#seed-settings').addEventListener('click', () => void seedDemo())
  $('#create-user-form')?.addEventListener('submit', (event) => void createOperatorUser(event))
  root.querySelectorAll('[data-save-user]').forEach((button) => {
    button.addEventListener('click', () => void saveOperatorUser(button))
  })
  root.querySelectorAll('[data-toggle-user]').forEach((button) => {
    button.addEventListener('click', () => void toggleOperatorUser(button))
  })
}

async function seedDemo() {
  state.seeding = true
  render()
  try {
    const result = await api.seedDemo()
    showNotice(
      `${result.accepted} sample events accepted; ${result.duplicates} duplicates ignored. `
      + `${result.active_incidents} active incidents now have evidence.`,
    )
    state.page = 'overview'
    await refresh({ quiet: true })
  } catch (error) {
    showNotice(`Demo ingestion failed: ${error.message}`)
  } finally {
    state.seeding = false
    render()
  }
}

function bindShared() {
  root.querySelectorAll('[data-nav]').forEach((button) => button.addEventListener('click', () => navTo(button.dataset.nav)))
  root.querySelectorAll('[data-refresh]').forEach((button) => button.addEventListener('click', () => void refresh({ quiet: true })))
  root.querySelectorAll('[data-open-service]').forEach((button) => button.addEventListener('click', () => void openService(button.dataset.openService)))
}

function render() {
  $('#service-count').textContent = state.overview?.summary?.service_count ?? 0
  $('#incident-count').textContent = state.overview?.summary?.active_incidents ?? 0
  renderNotice()
  if (state.loading && !state.overview) {
    root.innerHTML = '<div class="loading-state"><span class="loader"></span><strong>Connecting to your services</strong><small>Loading reliability signals…</small></div>'
    return
  }
  if (state.page === 'overview') renderOverview()
  else if (state.page === 'services') state.selectedService ? void openService(state.selectedService) : renderServices()
  else if (state.page === 'incidents') renderIncidents()
  else if (state.page === 'actions') renderActions()
  else renderSettings()
}

function showLoginScreen(visible) {
  authenticated = !visible
  if (visible) {
    operatorCsrfToken = ''
    state.operatorUser = null
    state.operatorUsers = []
  }
  $('#login-screen').hidden = !visible
  $('#logout-button').hidden = visible
  $('#page-content').setAttribute('aria-hidden', visible ? 'true' : 'false')
  if (visible) {
    window.setTimeout(() => $('#operator-username')?.focus(), 0)
  }
}

$('#login-form').addEventListener('submit', async (event) => {
  event.preventDefault()
  const button = $('#login-submit')
  const error = $('#login-error')
  button.disabled = true
  button.textContent = 'Verifying…'
  error.hidden = true
  try {
    const legacyToken = $('#operator-access-token').value.trim()
    const credentials = legacyToken
      ? { access_token: legacyToken }
      : {
          username: $('#operator-username').value.trim(),
          password: $('#operator-password').value,
        }
    if (!legacyToken && (!credentials.username || !credentials.password)) {
      throw new Error('Enter your username and password.')
    }
    const loginResult = await apiRequest('/v1/auth/login', {
      method: 'POST',
      body: JSON.stringify(credentials),
    })
    operatorCsrfToken = loginResult.csrf_token || ''
    const sessionInfo = await apiRequest('/v1/auth/session')
    state.operatorUser = sessionInfo.user || null
    $('#operator-access-token').value = ''
    $('#operator-password').value = ''
    showLoginScreen(false)
    await refresh()
  } catch (loginError) {
    error.textContent = loginError instanceof Error ? loginError.message : 'Operator login failed.'
    error.hidden = false
  } finally {
    button.disabled = false
    button.textContent = 'Sign in'
  }
})

$('#logout-button').addEventListener('click', async () => {
  try {
    await apiRequest('/v1/auth/logout', { method: 'POST' })
  } catch (error) {
    showNotice(error instanceof Error ? error.message : 'Could not close the operator session.')
  } finally {
    showLoginScreen(true)
  }
})

async function boot() {
  try {
    const session = await apiRequest('/v1/auth/session')
    operatorCsrfToken = session.csrf_token || ''
    state.operatorUser = session.user || null
    showLoginScreen(!session.authenticated)
    if (session.authenticated) await refresh()
  } catch (error) {
    showLoginScreen(true)
    showNotice(error instanceof Error ? error.message : 'Could not check operator session.')
  }
}

void boot()
window.setInterval(() => {
  if (authenticated && !document.hidden) void refresh({ quiet: true })
}, 30_000)
