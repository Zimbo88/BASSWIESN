// Passive status reads are separate from discovery and health checks, which
// require an explicit click. Never infer a successful action from a summary.
const endpoints = {
  health: "/api/health/center/latest",
  events: "/api/events?limit=10",
  webhooks: "/api/webhooks",
  media: "/api/media/library/status",
  dlna: "/api/dlna/status",
  announcements: "/api/announcements/status",
  lab: "/api/lab/status",
};

export function createLocalDiagnostics({getJson, postJson, renderOverview, renderMedia, renderEvents, showToast}) {
  let overviewRevision = 0;
  let mediaRevision = 0;
  let eventsRevision = 0;

  async function refreshOverview(revision, extra = {}) {
    // Reserve a revision before the first request, including an explicit
    // action's POST. A slow discovery must not win over a later status click.
    if (revision !== overviewRevision) return false;
    const entries = await Promise.all(Object.entries(endpoints).map(async ([key, url]) => {
      try { return [key, await getJson(url)]; }
      catch (error) { return [key, {error: String(error)}]; }
    }));
    if (revision !== overviewRevision) return false;
    const data = {...Object.fromEntries(entries), ...extra};
    renderOverview(data);
    // Share the first valid media snapshot with the library panel, unless
    // that panel has already been refreshed separately.
    if (!mediaRevision && data.media && !data.media.error) {
      mediaRevision++;
      renderMedia(data.media);
    }
    return true;
  }

  return {
    loadInitial() {
      if (!overviewRevision) return refreshOverview(++overviewRevision);
    },
    refreshOverview: () => refreshOverview(++overviewRevision),
    async runHealthcheck() {
      const revision = ++overviewRevision;
      const healthRun = await postJson("/api/health/center", {});
      if (await refreshOverview(revision, {healthRun})) showToast("Healthcheck abgeschlossen.");
    },
    async runSsdpTest() {
      const revision = ++overviewRevision;
      const ssdp = await postJson("/api/discovery/ssdp", {});
      if (await refreshOverview(revision, {ssdp})) {
        showToast(`SSDP-Test abgeschlossen: ${ssdp.devices?.length || 0} Gerät(e).`);
      }
    },
    async previewDiagnostic() {
      const revision = ++overviewRevision;
      const diagnosticPreview = await getJson("/api/diagnostics/system/preview");
      if (await refreshOverview(revision, {diagnosticPreview})) showToast("Diagnosevorschau geladen.");
    },
    async refreshEvents() {
      const revision = ++eventsRevision;
      const [events, webhooks] = await Promise.all([getJson("/api/events?limit=25"), getJson(endpoints.webhooks)]);
      if (revision === eventsRevision) renderEvents(events, webhooks);
    },
    async refreshMedia() {
      const revision = ++mediaRevision;
      const media = await getJson(endpoints.media);
      if (revision === mediaRevision) renderMedia(media);
    },
  };
}

function renderCards(target, cards, metric = false) {
  if (!target) return;
  target.replaceChildren(...cards.map(([label, value]) => {
    const article = document.createElement("article");
    if (metric) article.className = "metric mini-metric";
    const title = document.createElement(metric ? "span" : "strong");
    const detail = document.createElement(metric ? "strong" : "span");
    title.textContent = label;
    detail.textContent = value;
    article.append(title, detail);
    return article;
  }));
}

export function labStatusCards(status, uiCopy) {
  const state = flag => flag === true ? uiCopy("Aktiv", "Active")
    : flag === false ? uiCopy("Deaktiviert", "Disabled") : uiCopy("Unbekannt", "Unknown");
  return [
    [uiCopy("LAB-Ansicht", "LAB view"), state(status?.ui_lab_active)],
    [uiCopy("Optionale Diagnose", "Optional diagnostics"), state(status?.enabled)],
  ];
}

function renderOverview(data, uiCopy) {
  const cards = [
    ["Health", data.health?.items?.[0]?.status || data.healthRun?.status || "nicht geprüft"],
    ["Events", String(data.events?.items?.length ?? 0)],
    ["Webhooks", data.webhooks?.enabled_globally ? "aktiviert" : "deaktiviert"],
    ["Medien", data.media?.enabled ? "aktiv" : "deaktiviert"],
    ["DLNA", data.dlna?.implementation_status === "NOT_IMPLEMENTED"
      ? uiCopy("Noch nicht implementiert", "Not implemented yet")
      : uiCopy("Nicht verifiziert", "Not verified")],
    [uiCopy("Durchsagen", "Announcements"), data.announcements?.enabled
      ? uiCopy("Nur Planung (LAB)", "Planning only (LAB)") : uiCopy("Deaktiviert", "Disabled")],
    ...labStatusCards(data.lab, uiCopy),
  ];
  renderCards(document.getElementById("local-test-summary"), cards, true);
  const output = document.getElementById("local-test-output");
  if (output) output.textContent = JSON.stringify(data, null, 2);
}

function renderEvents(events, webhooks) {
  renderCards(document.getElementById("events-webhooks-summary"), [
    ["Events", `${events.items?.length || 0} geladen`],
    ["Webhooks", `${webhooks.enabled_globally ? "global aktiv" : "global deaktiviert"} · ${webhooks.items?.length || 0} Endpoint(s)`],
  ]);
  const output = document.getElementById("events-output");
  if (output) output.textContent = JSON.stringify({events, webhooks}, null, 2);
}

function renderMedia(media) {
  renderCards(document.getElementById("media-library-local-status"), [
    ["Status", media.enabled ? "aktiv" : "deaktiviert"],
    ["Formate", (media.supported_formats || []).join(", ")],
    ["Wurzeln", media.roots?.length || 0],
  ]);
}

export function bindLocalDiagnostics({getJson, postJson, uiCopy, showToast, showApiError}) {
  const panel = createLocalDiagnostics({
    getJson, postJson, showToast, renderEvents, renderMedia, renderOverview: data => renderOverview(data, uiCopy),
  });
  const actions = [
    ["local-test-refresh", panel.refreshOverview, "Local-Test-Status konnte nicht geladen werden"],
    ["local-health-run", panel.runHealthcheck, "Healthcheck fehlgeschlagen"],
    ["local-ssdp-test", panel.runSsdpTest, "SSDP-Test fehlgeschlagen"],
    ["local-diagnostic-preview", panel.previewDiagnostic, "Diagnosevorschau fehlgeschlagen"],
    ["events-refresh", panel.refreshEvents, "Events konnten nicht geladen werden"],
    ["media-library-status-refresh", panel.refreshMedia, "Medienstatus konnte nicht geladen werden"],
  ];
  for (const [id, action, failure] of actions) {
    const button = document.getElementById(id);
    if (!button) continue;
    button.addEventListener("click", () => action().catch(error => showApiError(error, failure)));
    // Never queue a discovery click while the module is still loading.
    button.disabled = false;
  }
  return panel;
}
