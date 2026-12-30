const shell = document.querySelector(".app-shell");
const { getJson, postJson, putJson, deleteJson } = window.BasswiesnApi;
const { showToast, showApiError, setFormBusy } = window.BasswiesnUi;

window.addEventListener("unhandledrejection", (event) => {
  showApiError(event.reason, "Unerwarteter UI-Fehler");
});

const state = {
  devices: [],
  deviceStatuses: [],
  deviceCapabilities: [],
  deviceHealth: [],
  stations: [],
  presets: [],
  presetOwner: "",
  presetStatus: null,
  playHistory: [],
  playStats: null,
  telemetry: [],
  telemetrySummary: null,
  telemetryAnalysis: null,
  emulationGaps: null,
  onlineStations: [],
  presetProfiles: [],
  mediaTypes: [],
  systemSettings: null,
  offlineStatus: null,
  featureStatus: null,
  featureFilter: "all",
  offlinePreflight: null,
  multiroomScenarios: [],
  multiroomMethods: [],
  multiroomRecentStations: [],
  multiroomPendingScenario: null,
  lastKnownMultiroomState: { scenarios: [], methods: [], recentStations: [], rendered: false },
  settingsCatalog: [],
  keyCommands: [],
  displayModes: [],
  telnetCommands: [],
  mediaCapabilities: null,
  mediaPlaylists: [],
  serviceCatalog: [],
  referenceSetups: [],
  stereoResearch: null,
  liveComparison: null,
  setupWizardServer: null,
  setupRebuildDevices: [],
  setupRebuildTargets: [],
  setupRebuildPreview: null,
  setupRebuildJob: null,
  systemHealth: null,
  stationFilter: "",
  presetFilter: "",
  applicationVersion: "",
  publication: null,
  researchHealth: {
    deviceId: "", playback: null, provider: null, metadata: null,
    artwork: null, restrictions: null, reporting: null, airplay: null, timeline: null, clock: null,
  },
};

function isLanHost(host) {
  const value = String(host || "").trim().toLowerCase();
  if (!value || value === "content.api.bose.io" || value === "localhost" || value === "127.0.0.1") return false;
  if (/^169\.254\./.test(value)) return false;
  return /^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[0-1])\.)/.test(value);
}

function updateServerIdentity() {
  // An incomplete configuration persists until corrected. It must not hide
  // unrelated controls or replace the outcome of an operator's command.
  const server = state.setupWizardServer;
  const unavailable = server?.observationFailed === true;
  const warning = unavailable
    ? uiCopy("Serveradresse nicht bestätigt. Bitte Status erneut prüfen.", "Server address not confirmed. Refresh the status.")
    : server?.host_safe === false ? window.BasswiesnI18n.formHints().lanAddress : server?.host_warning;
  for (const note of document.querySelectorAll("[data-host-guidance]")) {
    if (note.textContent !== (warning || "")) note.textContent = warning || "";
    note.hidden = !warning;
  }
  const element = document.getElementById("server-identity");
  if (!element) return;
  const version = state.applicationVersion;
  const displayVersion = version ? (String(version).startsWith("v") ? version : `v${version}`) : uiCopy("Version nicht verfügbar", "Version unavailable");
  const configured = server?.host_safe === false ? "" : server?.recommended_host || state.systemSettings?.lan_host || "";
  const host = isLanHost(configured) ? configured : "";
  const released = publicationDate();
  const missing = unavailable ? uiCopy("Host nicht bestätigt", "Host not confirmed") : uiCopy("Host nicht gesetzt", "Host not set");
  element.textContent = `${displayVersion}${released ? ` · ${released}` : ""} · ${host ? `Host ${host}` : missing}`;
  element.title = warning || (host ? uiCopy("Aktive BASSWIESN LAN Host-IP", "Active BASSWIESN LAN host IP") : uiCopy("Keine sichere LAN Host-IP erkannt oder gesetzt.", "No safe LAN host IP detected or configured."));
}

function ensureIntegratedPanels() {
  if (!document.getElementById("preset-checker-grid")) {
    const panel = document.createElement("section");
    panel.className = "panel preset-checker easy-hidden";
    panel.innerHTML = `<div class="panel-title-row"><div><h3 data-i18n="preset_checker">Preset Checker</h3><p class="muted-copy" id="preset-checker-scope"></p></div><button class="command" id="preset-checker-refresh" type="button" data-i18n="refresh">Aktualisieren</button></div><p class="form-message" id="preset-checker-message"></p><div class="preset-checker-grid" id="preset-checker-grid"></div>`;
    const lastResult = document.getElementById("preset-result")?.closest(".panel");
    if (lastResult) lastResult.after(panel);
    else document.querySelector("#view-presets .preset-builder")?.after(panel);
  }
  if (!document.getElementById("provider-status-grid")) {
    const panel = document.createElement("section");
    panel.className = "panel provider-debug";
    panel.innerHTML = `<div class="panel-title-row"><div><h3 data-i18n="provider_status">Provider Status</h3><p class="muted-copy">${uiCopy("Meldungen des ausgewählten Radios", "Reports from the selected radio")}</p></div><button class="command" id="provider-status-load" disabled type="button" data-i18n="load_status">Status laden</button></div><p class="form-message" id="provider-status-message" role="status" data-user-label>Status wird nur auf Klick vom ausgewählten Radio gelesen.</p><div class="provider-status-grid" id="provider-status-grid"></div><details><summary data-i18n="runtime_state">Runtime State</summary><pre id="runtime-state-output">Noch nicht geladen.</pre></details><details><summary data-i18n="capabilities">Capabilities</summary><pre id="capability-state-output">Noch nicht geladen.</pre></details>`;
    document.querySelector("#view-telemetry > .split")?.after(panel);
  }
  if (!document.getElementById("telemetry-analysis-panel")) {
    const panel = document.createElement("section");
    panel.className = "panel";
    panel.id = "telemetry-analysis-panel";
    panel.innerHTML = `<div class="panel-title-row"><div><h3 data-i18n="telemetry_analysis">Telemetry Analyse</h3><p class="muted-copy">Cloud, Radio-Aktivität, Fehlergruppen und Empfehlungen verständlich zusammengefasst.</p></div><label><span data-i18n="time_range">Zeitraum</span><select id="telemetry-range"><option value="1h">1h</option><option value="24h" selected>24h</option><option value="7d">7 Tage</option><option value="all">Alles</option></select></label></div><div class="button-row"><button class="command" id="download-telemetry-json" type="button" data-i18n="download_json">JSON herunterladen</button><button class="command" id="download-telemetry-csv" type="button" data-i18n="download_csv">CSV herunterladen</button><button class="command" id="download-telemetry-report" type="button" data-i18n="download_html_report">HTML Report herunterladen</button></div><div id="telemetry-analysis" class="event-list"></div></section>`;
    document.querySelector("#view-telemetry > .split")?.after(panel);
  }
  if (!document.getElementById("emulation-gaps-panel")) {
    const panel = document.createElement("section");
    panel.className = "panel";
    panel.id = "emulation-gaps-panel";
    panel.innerHTML = `<h3 data-i18n="emulation_gaps">Emulation Gap Report</h3><div id="emulation-gaps" class="event-list"></div>`;
    document.querySelector("#telemetry-analysis-panel")?.after(panel);
  }
  if (!document.getElementById("storage-cleanup-panel")) {
    const panel = document.createElement("section");
    panel.className = "panel";
    panel.id = "storage-cleanup-panel";
    panel.innerHTML = `<h3 data-i18n="storage_cleanup">Speicher & Cleanup</h3><div class="button-row"><button class="command" id="storage-check" type="button" data-i18n="check_storage">Speicher prüfen</button><button class="command" id="cleanup-dry-run" type="button" data-i18n="cleanup_preview">Cleanup Vorschau</button><button class="command danger" id="cleanup-run" disabled type="button" data-i18n="run_cleanup">Cleanup ausführen</button></div><div id="storage-cleanup" role="status" data-authored-copy class="event-list"></div>`;
    document.querySelector("#emulation-gaps-panel")?.after(panel);
  }
  if (!document.getElementById("local-test-center")) {
    const panel = document.createElement("section");
    panel.className = "panel local-test-center lab-only";
    panel.id = "local-test-center";
    panel.innerHTML = `<div class="panel-title-row"><div><h3>BASSWIESN Release-Candidate Center</h3><p class="muted-copy">Health, Discovery, Events, Webhooks, Medien, Diagnose und LAB-Status ohne blockierende Geräteabfragen.</p></div><button class="command" id="local-test-refresh" type="button" disabled>Status laden</button></div><div class="button-row"><button class="command primary" id="local-health-run" type="button" disabled>Healthcheck starten</button><button class="command" id="local-ssdp-test" type="button" disabled>SSDP-Test</button><button class="command" id="local-diagnostic-preview" type="button" disabled>Diagnosevorschau</button><button class="command" id="local-backup-create" type="button">Backup erstellen</button></div><div id="local-test-summary" class="local-test-grid"></div><details><summary>Technische Details</summary><pre id="local-test-output">Noch nicht geladen.</pre></details>`;
    document.getElementById("view-lab")?.append(panel);
  }
  if (!document.getElementById("events-webhooks-panel")) {
    const panel = document.createElement("section");
    panel.className = "panel";
    panel.id = "events-webhooks-panel";
    panel.innerHTML = `<div class="panel-title-row"><div><h3>Events & Webhooks</h3><p class="muted-copy">Interne Ereignisse, Zustellstatus und deaktivierte Webhook-Konfiguration.</p></div><button class="command" id="events-refresh" type="button" disabled>Events laden</button></div><div id="events-webhooks-summary" class="event-list"></div><details><summary>Letzte Events</summary><pre id="events-output">Noch nicht geladen.</pre></details>`;
    document.querySelector("#view-system-settings")?.append(panel);
  }
  if (!document.getElementById("media-library-local-panel")) {
    const panel = document.createElement("section");
    panel.className = "panel feature-limited lab-only";
    panel.id = "media-library-local-panel";
    panel.innerHTML = `<div class="panel-title-row"><div><h3>Lokale Medienbibliothek <span class="status-pill status-warning">experimentell</span></h3><p class="muted-copy">Nur konfigurierte Wurzelordner; Symlink-Ausbruch und Path Traversal werden blockiert.</p></div><button class="command" id="media-library-status-refresh" type="button" disabled>Status laden</button></div><div id="media-library-local-status" class="event-list"></div>`;
    document.querySelector("#media-technical-details")?.append(panel);
  }
  const settingsForm = document.getElementById("system-settings-form");
  if (settingsForm && !document.getElementById("update-manifest-url")) {
    settingsForm.querySelector('button[type="submit"]')?.insertAdjacentHTML("beforebegin", `<label>BASSWIESN Host IP<input id="system-lan-host" name="lan_host" placeholder="LAN-IP des BASSWIESN Hosts"></label>`);
    settingsForm.querySelector('button[type="submit"]')?.insertAdjacentHTML("beforebegin", `<fieldset class="settings-section"><legend>Offline Mode</legend><label>Modus<select id="offline-mode" name="offline_mode"><option value="auto">automatisch</option><option value="strict">strikt lokal</option><option value="off">aus</option></select></label><label>Erlaubte Stream-Hosts<input id="offline-allowed-stream-hosts" name="offline_allowed_stream_hosts" placeholder="stream.example.org, radio.example.net"></label><p class="form-message" id="offline-status">Offline-Status wird geladen.</p><small>strict blockiert optionale externe BASSWIESN-Dienste. Das Radio und lokale Streams bleiben davon getrennt.</small></fieldset>`);
    settingsForm.querySelector('button[type="submit"]')?.insertAdjacentHTML("beforebegin", `<fieldset class="settings-section"><legend data-i18n="updates">Updates</legend><p data-i18n="official_update_hint"></p><button class="command" id="update-check" type="button" data-i18n="check_updates">Nach Update suchen</button><p class="form-message" id="update-status" role="status"></p><a id="official-release-link" target="_blank" rel="noopener noreferrer" hidden></a><p class="muted-copy" data-i18n="update_install_boundary"></p><details class="lab-only"><summary data-i18n="manifest_settings"></summary><label class="toggle-line"><input id="update-check-enabled" name="update_check_enabled" type="checkbox"><span data-i18n="enable_update_check">Updateprüfung aktivieren</span></label><label>Manifest URL<input id="update-manifest-url" name="update_manifest_url" type="url" placeholder="https://…/manifest.json"></label><label>Repository URL<input id="update-repo-url" name="update_repo_url" type="url" placeholder="https://…"></label><label>Kanal<select id="update-channel" name="update_channel"><option value="manual">manual</option><option value="stable">stable</option><option value="beta">beta</option></select></label></details></fieldset>`);
  }
}

function text(value, fallback = "-") {
  return value === undefined || value === null || value === "" ? fallback : value;
}

function formatDuration(seconds) {
  const total = Number(seconds || 0);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (hours) return `${hours}h ${minutes}m`;
  return `${minutes}m`;
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>'"]/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" }[char]));
}

function setStatus(id, ok, label, mode = "") {
  const el = document.getElementById(id);
  if (!el) return;
  el.textContent = label;
  el.className = mode || (ok ? "ok" : "bad");
  el.removeAttribute("title");
  const summary = document.getElementById(id.replace(/-state$/, "-summary"));
  if (summary && summary !== el && (id !== "debug-state" || ok == null)) {
    summary.textContent = ok == null ? uiCopy("Unbekannt", "Unknown") : ok ? "Online" : "Offline";
  }
}

function startOperationOverlay(title, device, seconds = 60) {
  const overlay = document.getElementById("operation-overlay");
  document.getElementById("operation-title").textContent = title;
  document.getElementById("operation-radio").textContent = `Radio: ${device?.name || "-"} / ${device?.ip_address || "-"}`;
  const nodes = [...overlay.querySelectorAll("[data-operation-step]")];
  nodes.forEach((node) => node.className = "");
  nodes[0].classList.add("is-active");
  overlay.hidden = false;
  syncBodyScrollLock();
  let timer;
  return {
    waitForReboot() {
      nodes[0].className = "is-done"; nodes[1].className = "is-active";
      let remaining = seconds;
      document.getElementById("operation-countdown").textContent = `${remaining}s`;
      timer = window.setInterval(() => {
        remaining -= 1;
        document.getElementById("operation-countdown").textContent = remaining > 0 ? `${remaining}s` : "";
        if (remaining <= 0) { window.clearInterval(timer); nodes[1].className = "is-done"; nodes[2].className = "is-active"; window.setTimeout(() => { nodes[2].className = "is-done"; nodes[3].className = "is-done"; document.getElementById("operation-countdown").textContent = "OK"; }, 1000); }
      }, 1000);
    },
    complete() { window.clearInterval(timer); nodes.slice(0, 3).forEach((node) => node.className = "is-done"); nodes[3].className = "is-done"; document.getElementById("operation-countdown").textContent = "OK"; },
    fail(error) { window.clearInterval(timer); document.getElementById("operation-countdown").textContent = String(error); },
  };
}

function syncBodyScrollLock() {
  const modalOpen = Array.from(document.querySelectorAll(".modal-backdrop")).some((modal) => !modal.hidden);
  // A top-layer popover would otherwise cover even a high-z-index modal.
  // Close navigation before presenting confirmations or progress dialogs.
  if (modalOpen) document.querySelector(".advanced-nav")?.removeAttribute("open");
  const drawerOpen = Boolean(document.querySelector(".advanced-nav[open]"));
  document.body.classList.toggle("modal-open", modalOpen);
  document.body.classList.toggle("nav-menu-open", drawerOpen);
  syncNavigationMenu();
}

function syncNavigationMenu() {
  const details = document.querySelector(".advanced-nav");
  const menu = details?.querySelector(":scope > div");
  if (!menu) return;
  // Escape the sticky header's horizontally scrolling clipping context on
  // supporting browsers. No copy of the controls and no second event handler.
  if (typeof menu.showPopover === "function") {
    if (details.open && !menu.matches(":popover-open")) menu.showPopover();
    else if (!details.open && menu.matches(":popover-open")) menu.hidePopover();
  }
  const viewport = window.visualViewport;
  const height = viewport?.height || window.innerHeight;
  const offset = viewport?.offsetTop || 0;
  const top = Math.max(12 + offset, Math.min(details.getBoundingClientRect().bottom + 8,
    offset + height - Math.min(menu.scrollHeight, height - 24) - 12));
  menu.style.setProperty("--nav-menu-top", `${top}px`);
  menu.style.setProperty("--nav-menu-height", `${Math.max(80, offset + height - top - 12)}px`);
}

function closeNavigationMenu(restoreFocus = false) {
  const details = document.querySelector(".advanced-nav");
  if (!details?.open) return;
  details.open = false;
  syncBodyScrollLock();
  if (restoreFocus) details.querySelector("summary")?.focus();
}

document.getElementById("operation-overlay-close")?.addEventListener("click", () => {
  document.getElementById("operation-overlay").hidden = true;
  syncBodyScrollLock();
});

const pendingStationActions = new Set();
const pendingPresetActions = new Set();
const stationPreview = document.querySelector('#station-play-form [name="dry_run"]');
let stationStart, stationCatalogue, presetPanel, presetActions;

const stationPanelsReady = Promise.all([
  import("./js/station-start.mjs"),
  import("./js/station-catalogue.mjs"),
  import("./js/preset-panel.mjs"),
  import("./js/preset-actions.mjs"),
]).then(([start, catalogue, panel, actions]) => {
  const view = { document, state, uiCopy, text, escapeHtml, getJson };
  const commands = { document, state, uiCopy, selectedDeviceId, stationStartVolume, postJson, showToast,
    confirm: message => window.confirm(message) };
  stationStart = start.createStationStart({ ...commands, text, pendingStationActions, stationPreview, refreshReachability });
  stationCatalogue = catalogue.createStationCatalogue({ ...view, refreshWarning, renderMultiroomStationChoices, postJson, refreshStations,
    syncStationActionLabels: stationStart.syncStationActionLabels,
    invalidateStationResult: stationStart.invalidateStationResult });
  presetPanel = panel.createPresetPanel({ ...view, selectedDeviceId, stationName,
    renderStations: stationCatalogue.renderStations, commit: showPresetReadback });
  presetActions = actions.createPresetActions({ ...commands, FormData, pendingPresetActions, showApiError,
    renderPresetProfiles, stationName, markRiskPanels, refreshListening, loadPresetsForSelectedDevice,
    refreshRemotePresets: deviceId => {
      if (document.getElementById("key-device-select")?.value === deviceId) return mainRemote?.refreshOtherRoomPresets();
    },
    getJson, deleteJson, setFormBusy });
  stationStart.syncStationActionLabels();
});

function stationNotReady() {
  showToast(uiCopy("Sender und Presets sind noch nicht bereit.", "Stations and presets are not ready yet."), "warning");
}

// Do not queue a write while importing code: the selected radio, station
// or volume policy could have changed by the time the modules arrive.
function bindPreset(id, type, action) {
  document.getElementById(id)?.addEventListener(type, event => {
    if (type === "submit") event.preventDefault();
    if (!presetActions) return stationNotReady();
    return presetActions[action](event);
  });
}

function selectedDeviceId() {
  const select = document.getElementById("preset-device-select");
  return select ? select.value : "";
}

function stationName(stationId) {
  const station = state.stations.find((item) => String(item.id) === String(stationId));
  return station ? station.name : "Unset";
}

function deviceName(deviceId) {
  const device = state.devices.find((item) => String(item.device_id) === String(deviceId));
  return device ? text(device.name, device.device_id) : text(deviceId);
}

const overviewReady = import("./js/overview-reader.mjs").then(({ createOverviewReader }) => createOverviewReader(getJson));
window.addEventListener("pagehide", () => { overviewReady.then(reader => reader.cancel()); });

function refreshWarning(section, message) {
  const id = `${section}-refresh-warning`;
  let note = document.getElementById(id);
  if (!note && message) {
    note = document.createElement("p");
    note.id = id;
    note.setAttribute("role", "status");
    note.dataset.authoredCopy = "true";
    note.className = "form-message warn";
    document.getElementById(`reload-${section}s`)?.closest(".page-head")?.after(note);
  }
  if (note) {
    note.hidden = !message;
    note.textContent = message || "";
  }
}

async function updateStations(read, selectedStationId = "") {
  await stationPanelsReady;
  const previousSelection = await stationCatalogue.updateStations(read, selectedStationId);
  mainRemote?.renderPresetLabels();
  return previousSelection;
}

// Mutation callers need a confirmed readback; never accept an older cached
// station just because the request following a save failed or was superseded.
async function refreshStations(selectedStationId = "") {
  const read = (await overviewReady).begin("stations");
  const previousSelection = await updateStations(read, selectedStationId);
  if (!read.complete() || (selectedStationId && !state.stations.some(s => s.id === Number(selectedStationId)))) {
    throw new Error(uiCopy("Senderliste nicht bestätigt.", "Station list not confirmed."));
  }
  return previousSelection;
}

function showPresetReadback(presets, status) {
  state.presetOwner = selectedDeviceId();
  state.presets = presets;
  state.presetStatus = status;
  mainRemote?.renderPresetLabels();
  renderPresetSlots();
  renderPresetChecker();
}

const presetReaderReady = stationPanelsReady.then(() => presetPanel);

async function loadPresetsForSelectedDevice(probe = false) {
  const deviceId = selectedDeviceId();
  // A DOM change event is not permission for a live probe.
  await (await presetReaderReady).load(deviceId, probe === true);
}

window.addEventListener("pagehide", () => {
  presetPanel?.cancel();
  stationCatalogue?.cancelSearch();
});

function renderPresetChecker() { presetPanel?.renderPresetChecker(); }
function renderPresetSlots() { presetPanel?.renderPresetSlots(); }
function renderPresetProfiles() { presetPanel?.renderPresetProfiles(); }
function renderStations() { stationCatalogue?.renderStations(); }
// The playlist and reserve panels use the unfiltered array identity as
// their catalogue revision; pending imports must not invent a new list.
function filteredStations(filter) { return stationCatalogue?.filteredStations(filter) ?? state.stations; }
function syncStationActionLabels() { stationStart?.syncStationActionLabels(); }
function resetStationStartChoice() { stationStart?.resetStationStartChoice(); }

function featureFilterMatches(feature) {
  const filter = state.featureFilter || "all";
  if (filter === "active") return feature.enabled && feature.available;
  if (filter === "action_required") return Boolean(feature.blockers?.length) || !feature.configured;
  if (filter === "disabled") return feature.status === "Deaktiviert";
  if (filter === "experimental") return feature.experimental || feature.lab_only;
  if (filter === "hardware_open") return feature.hardware_status === "offen";
  return true;
}

// Used by feature links and the native page picker. After a popover closes
// WebKit can retain the previous mode's computed style for its descendants.
// Check the visible menu and the current mode, not the hidden child's layout.
function navigationTargetAvailable(button) {
  if (!button || button.disabled || button.closest("[hidden],[inert]") || button.style.display === "none") return false;
  if (button.classList.contains("lab-only") && !document.body.classList.contains("lab-mode")) return false;
  if (button.classList.contains("easy-hidden") && document.body.classList.contains("easy-mode")) return false;
  const menu = button.closest(".advanced-nav");
  return getComputedStyle(menu || button).display !== "none";
}

function featureDestination(view) {
  const nav = document.querySelector(`.nav-button[data-view="${CSS.escape(view)}"]`);
  return navigationTargetAvailable(nav) ? nav : null;
}

function featureLink(target, labOnly) {
  if (!target?.view) return "";
  // The media view is shared; LAB tools inside it are not Standard features.
  if (labOnly && target.view === "media" && !document.body.classList.contains("lab-mode")) {
    return `<span class="muted-copy">${escapeHtml(uiCopy("Im LAB-Modus verfügbar", "Available in LAB mode"))}</span>`;
  }
  const nav = featureDestination(target.view);
  if (!nav) {
    const lab = document.querySelector(`.lab-only.nav-button[data-view="${CSS.escape(target.view)}"]`);
    const message = lab && !document.body.classList.contains("lab-mode")
      ? uiCopy("Im LAB-Modus verfügbar", "Available in LAB mode")
      : uiCopy("Ansicht nicht verfügbar", "View unavailable");
    return `<span class="muted-copy">${escapeHtml(message)}</span>`;
  }
  const name = nav.textContent.trim();
  return `<button class="command feature-link" type="button" data-feature-view="${escapeHtml(target.view)}" data-feature-anchor="${escapeHtml(target.anchor || "")}">${escapeHtml(uiCopy("Öffnen", "Open"))}: ${escapeHtml(name)}</button>`;
}

function renderFeatureStatus() {
  const summary = document.getElementById("feature-status-summary");
  const groups = document.getElementById("feature-status-groups");
  if (!summary || !groups) return;
  const payload = state.featureStatus || { features: [], counts: {} };
  const features = Array.isArray(payload.features) ? payload.features.filter(featureFilterMatches) : [];
  const counts = payload.counts || {};
  summary.innerHTML = [
    ["Alle", counts.all ?? 0], ["Aktiv", counts.active ?? 0], ["Aktion erforderlich", counts.action_required ?? 0],
    ["Deaktiviert", counts.disabled ?? 0], ["Experimentell/LAB", counts.experimental ?? 0], ["Hardwaretest offen", counts.hardware_open ?? 0],
  ].map(([label, value]) => `<span class="feature-summary-item"><small>${escapeHtml(label)}</small><strong>${escapeHtml(value)}</strong></span>`).join("");
  const grouped = new Map();
  features.forEach((feature) => { if (!grouped.has(feature.category)) grouped.set(feature.category, []); grouped.get(feature.category).push(feature); });
  groups.innerHTML = grouped.size ? Array.from(grouped.entries()).map(([category, items]) => `<section class="feature-status-group"><h3>${escapeHtml(category)}</h3><div class="feature-status-grid">${items.map((feature) => {
    const blockers = feature.blockers?.length ? `<div class="feature-blockers"><strong>Aktion erforderlich</strong><ul>${feature.blockers.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul></div>` : `<p class="feature-clear">Keine aktuell gemeldete Blockade.</p>`;
    const requirements = feature.requirements?.length ? `<ul>${feature.requirements.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul>` : `<span>Keine zusätzlichen Angaben.</span>`;
    const doc = feature.documentation?.href ? `<a class="feature-doc-link" href="${escapeHtml(feature.documentation.href)}" target="_blank" rel="noopener">${escapeHtml(feature.documentation.title || "Dokumentation")}</a>` : "";
    const flags = feature.feature_flags?.length ? feature.feature_flags.map((item) => `<code>${escapeHtml(item)}</code>`).join(", ") : "keine";
    return `<article class="feature-card"><header><div><h4>${escapeHtml(feature.title)}</h4><p>${escapeHtml(feature.description)}</p></div>${statusPill(feature.status)}</header><div class="feature-badges">${statusPill(feature.enabled ? "aktiviert" : "deaktiviert", feature.enabled ? "ready" : "bad")}${statusPill(feature.available ? "nutzbar" : "nicht nutzbar", feature.available ? "ready" : "bad")}${feature.experimental ? statusPill("experimentell", "pending") : ""}${feature.lab_only ? statusPill("LAB", "pending") : ""}${feature.hardware_status === "offen" ? statusPill("Hardwaretest offen", "pending") : ""}</div>${blockers}<details><summary>Voraussetzungen und technische Details</summary><dl class="feature-detail-list"><div><dt>Aktivierung</dt><dd>${escapeHtml(feature.activation_method || "Laufzeitstatus")}</dd></div><div><dt>Feature Flags</dt><dd>${flags}</dd></div><div><dt>Konfiguration</dt><dd>${escapeHtml(feature.configured ? "vollständig erkannt" : "unvollständig oder nicht gesetzt")}</dd></div><div><dt>Neustart</dt><dd>${escapeHtml(feature.restart_required ? "erforderlich" : "nicht erforderlich")}</dd></div><div><dt>Hardware</dt><dd>${escapeHtml(feature.hardware_status || "nicht erforderlich")}</dd></div><div><dt>Sicherheit</dt><dd>${escapeHtml(feature.security_status || "keine zusätzlichen Angaben")}</dd></div><div><dt>Voraussetzungen</dt><dd>${requirements}</dd></div></dl></details><div class="feature-actions">${featureLink(feature.settings_target, feature.lab_only)}${feature.navigation_target && feature.navigation_target.view !== feature.settings_target?.view ? featureLink(feature.navigation_target, feature.lab_only) : ""}${doc}</div></article>`;
  }).join("")}</div></section>`).join("") : `<div class="empty">Für diesen Filter sind keine Funktionen vorhanden.</div>`;
  document.querySelectorAll("[data-feature-filter]").forEach((button) => button.classList.toggle("is-selected", button.dataset.featureFilter === state.featureFilter));
}

async function loadFeatureStatus(read) {
  read ??= (await overviewReady).begin("features");
  const features = await read.object("/api/features/status", value =>
    Array.isArray(value.features) && value.features.every(row => typeof row?.title === "string"));
  if (!read.current()) return;
  if (!features) throw new Error(uiCopy("Funktionsstatus nicht bestätigt.", "Feature status not confirmed."));
  state.featureStatus = features;
  renderFeatureStatus();
}

function renderOfflinePreflight() {
  const output = document.getElementById("offline-preflight-output");
  if (!output) return;
  const data = state.offlinePreflight;
  if (!data) return;
  const dependencies = (data.dependencies || []).map((item) => `<div class="event-row"><span>${escapeHtml(item.name)}</span><strong>${escapeHtml(item.value)}</strong><small>${escapeHtml(item.basis || "")}</small></div>`).join("");
  const probe = data.probe || {};
  output.innerHTML = `<div class="event-row"><span>Erkennung</span><strong>${escapeHtml(data.source_kind || "unbekannt")} · ${escapeHtml(data.basis || "unbekannt")}</strong><small>${escapeHtml(data.expectation || "")}</small></div>${dependencies}<div class="event-row"><span>Serverprüfung</span><strong>${escapeHtml(probe.status || "nicht ausgeführt")}</strong><small>${escapeHtml(probe.reason || "Keine Prüfung angefordert.")}</small></div><div class="event-row"><span>Radio-autark</span><strong>${escapeHtml(data.radio_autark?.status || "unbestätigt")}</strong><small>Softwareklassifizierung ersetzt keinen Hardwaretest.</small></div>`;
}

let providerPanel;

function statusTone(value) {
  const raw = String(value || "").toLowerCase();
  if (/implemented$|confirmed|online|ready|basswiesn/.test(raw) && !/dry|guarded|partly|candidate/.test(raw)) return "status-ok";
  if (/guarded|candidate|limited|partly|read-only|runtime only|preview|planned|dry-run|dry run|research|plan only|manual only|write-plan|bridge only|lab/.test(raw)) return "status-warning";
  if (/disabled/.test(raw)) return "status-warning";
  if (/blocked|not executed|danger|error|failed/.test(raw)) return "status-risk";
  return "";
}

function rowStatusClass(value) {
  return statusTone(value);
}

function statusPill(value, extra = "") {
  const key = String(value || "unknown").toLowerCase().replace(/[^a-z0-9_-]+/g, "-");
  return `<span class="status-pill config-${escapeHtml(key)} ${statusTone(value)} ${extra}">${escapeHtml(text(value))}</span>`;
}


function markRiskPanels() {
  document.querySelectorAll(".panel").forEach((panel) => {
    if (panel.classList.contains("danger-panel")) {
      panel.classList.add("feature-risk");
      return;
    }
    // Visual risk is explicit state, never a translated substring. "lab"
    // also occurs inside "available" and incorrectly warned on healthy UI.
    if (["limited", "experimental", "planned"].includes(panel.dataset.capabilityStatus)) {
      panel.classList.add("feature-limited");
    }
  });
}

let targetView;
let renderDirectory;
let disarmTarget;
let reachability;
function refreshReachability(device) { void reachability?.refresh(device); }
const deviceViewsReady = Promise.all([
  import("./js/device-targets.mjs"), import("./js/device-directory.mjs"),
]).then(([targets, directory]) => {
  renderDirectory = directory.renderDirectory;
  reachability = directory.createReachabilityRefresh({
    state, getJson, isLeaving: () => pageLeaving,
    commit(previous) {
      mainRemote?.syncReachability(previous);
      renderDeviceDirectory();
    },
  });
  disarmTarget = targets.disarmTarget;
  targetView = targets.createDeviceTargets({
    devices: () => state.devices, uiCopy, text,
    settingsLost: select => deviceSettingsController.then(controller => {
      if (!select.value) controller.prepare(uiCopy("Bitte ein Radio auswählen.", "Select a radio."));
    }),
    presetLost: () => {
      presetReaderReady.then(reader => reader.cancel());
      showPresetReadback([], null);
      document.getElementById("preset-result").textContent = "";
      document.getElementById("preset-form-status").textContent = "";
    },
    resetProvider: () => providerPanel?.reset(),
    refreshBattery: () => batteryPatchView?.refreshTarget(),
    resetStationStartChoice, resetZoneStatus, invalidateRemote: invalidateControlsSelection,
    remoteBindingChanged: () => mainRemote?.bindingChanged(),
  });
}).catch(error => reportPageRequestFailure(error, "Radioliste nicht verfügbar", "Radio list unavailable"));

function renderRadioButtons(select) {
  targetView?.buttons(select);
}

function renderAllRadioButtons() {
  targetView?.allButtons();
}

const roomCardsReady = import("./js/easy-rooms.mjs");
let deviceCatalogLoaded = false;
function renderRoomCards() {
  const host = document.getElementById("dashboard-rooms");
  // The initial empty array is not an observation of an empty installation.
  if (!host || !deviceCatalogLoaded) return;
  roomCardsReady.then(({ renderRooms }) => {
    if (!deviceCatalogLoaded) return;
    const language = state.systemSettings?.web_language || document.documentElement.lang;
    const content = host.querySelector(".room-content");
    // A later stats/settings render must not detach the setup button between
    // pointerdown and click. Room cards still refresh on every inventory change.
    if (!state.devices.length && content.lang === language &&
        content.querySelector('.room-hero [data-view-jump="setup"]')) {
      host.hidden = false;
      return;
    }
    renderRooms(content, state.devices, state.playStats?.room_observations, language);
    host.lang = content.lang;
    host.hidden = false;
  });
}

function renderDeviceDirectory() {
  renderDirectory?.({
    devices: state.devices, deviceHealth: state.deviceHealth, deviceStatuses: state.deviceStatuses,
    deviceCatalogLoaded, uiCopy, text, statusPill, escapeHtml, formatObservedAt,
  });
}

function renderDevices() {
  renderRoomCards();
  renderDeviceDirectory();
  targetView?.refresh(deviceCatalogLoaded);
  renderMultiroomMembers();
  schedulePanel?.renderMembers();
  renderScenarioMembers();
  syncResearchHealthDeviceSelect();
  renderAllRadioButtons();
  // The replacement picker buttons must inherit any in-flight command lock.
  updateControlsAvailability();
  syncSafeStartControl();
  renderFactoryResetIdentity();
  syncCoreView();
}

function renderFactoryResetIdentity() {
  factoryResetView?.refreshTarget();
}

function formatObservedAt(value) {
  if (!value) return uiCopy("noch nicht beobachtet", "not observed yet");
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? String(value) : parsed.toLocaleString(document.documentElement.lang || undefined);
}

let radioHealthPanel;
const healthSection = document.getElementById("view-health");
healthSection.inert = true;
const radioHealthReady = import("./js/radio-health-panel.mjs").then(({ bindRadioHealth }) => {
  radioHealthPanel = bindRadioHealth({
    getHealth: () => state.researchHealth,
    setHealth: value => { state.researchHealth = value; },
    devices: () => state.devices,
    getJson, putJson, postJson, setFormBusy, showApiError, showToast,
    uiCopy, text, escapeHtml, i18nPhraseT, formatObservedAt, noRadioDisplay, syncRadioEntryLinks,
  });
  healthSection.inert = false;
  return radioHealthPanel;
}).catch(error => reportPageRequestFailure(error, "Status nicht verfügbar", "Status unavailable"));

function syncResearchHealthDeviceSelect() {
  radioHealthPanel?.syncSelection();
}

async function loadResearchHealth() {
  const panel = radioHealthPanel ?? await radioHealthReady;
  return panel?.load();
}

function renderResearchHealth() {
  radioHealthPanel?.render();
}

function renderDiagnosticTimeline(value) {
  radioHealthPanel?.timeline(value);
}

function renderMultiroomStationChoices() {
  const multiroomStation = document.getElementById("multiroom-station");
  if (!multiroomStation) return;
  const previous = multiroomStation.value;
  // History is a ranking, not a catalogue. It can arrive after an edit or
  // still mention stations that have since been renamed or removed.
  const byId = new Map(state.stations.map(station => [String(station.id), station]));
  const recent = state.multiroomRecentStations.map(station => byId.get(String(station.id))).filter(Boolean);
  const choices = recent.length ? recent : state.stations.slice(0, 30);
  const selected = byId.get(previous);
  if (selected && !choices.includes(selected)) choices.push(selected);
  multiroomStation.innerHTML = `<option value="">Nur Radios verbinden</option>` + choices.map((s) => `<option data-user-label value="${escapeHtml(String(s.id))}">${escapeHtml(s.name)}</option>`).join("");
  multiroomStation.value = selected ? previous : "";
  if (previous && !selected) resetMultiroomPlan(true);
}

function renderMediaTypes() {
  const box = document.getElementById("media-types-list");
  if (!box) return;
  box.innerHTML = state.mediaTypes.length
    ? state.mediaTypes.map((item) => `<article class="media-card ${escapeHtml(item.status)}"><strong>${escapeHtml(item.label)}</strong><span>${escapeHtml(item.status)}</span><small>${escapeHtml(item.note)}</small><code>${escapeHtml((item.extensions || []).join(", ") || (item.mime_types || []).join(", ") || "no extension rule")}</code></article>`).join("")
    : `<div class="empty">Media type catalog not loaded.</div>`;
}

let multiroom;
function renderMultiroomMembers() { multiroom?.renderMembers(); }
function renderMultiroomMethods() { multiroom?.renderMethods(); }
function renderScenarioMembers() { multiroom?.renderScenarioMembers(); }
function resetZoneStatus() { multiroom?.resetStatus(); }
function resetMultiroomPlan(edited) { multiroom?.resetPlan(edited); }

let schedulePanel;
const alarmForm = document.getElementById("schedule-form");
// A failed module load must not fall through to a native form submission.
alarmForm.inert = true;
alarmForm.addEventListener("submit", event => event.preventDefault());
document.getElementById("clear-schedules").disabled = true;
document.getElementById("reload-schedules").disabled = true;
const scheduleReady = import("./js/schedule-panel.mjs").then(({ mountSchedulePanel }) => {
  schedulePanel = mountSchedulePanel({
    document, confirm: message => window.confirm(message), devices: () => state.devices,
    beginRead: async () => (await overviewReady).begin("schedules"),
    getJson, postJson, deleteJson, uiCopy, i18nT, text, escapeHtml, stationName, deviceName,
    renderRadioButtons, showToast, refreshListening, markRiskPanels,
  });
  document.getElementById("reload-schedules").disabled = false;
}).catch(error => reportPageRequestFailure(error, "Wecker nicht verfügbar", "Alarms unavailable"));

let listeningView;
const listeningReady = import("./js/listening-view.mjs").then(({ bindListeningView }) => {
  listeningView = bindListeningView({
    getHistory: () => state.playHistory, getStats: () => state.playStats,
    formatDuration, uiCopy, escapeHtml, text,
  });
}).catch(error => reportPageRequestFailure(error, "Statistik nicht verfügbar", "Statistics unavailable"));

function renderPlayback() {
  renderRoomCards();
  listeningView?.render();
}

async function updateListening(read) {
  const { readListening } = await overviewReady;
  const snapshot = await readListening(read);
  if (!snapshot) return null;
  await listeningReady;
  if (!read.current()) return null;
  Object.assign(state, snapshot);
  renderPlayback();
  return Boolean(listeningView) && read.complete();
}

async function refreshListening() {
  // A chart failure is not a failed playback action; never repeat that action.
  try { return await updateListening((await overviewReady).begin("listening")); }
  catch { return false; }
}

function renderTelemetry() {
  const summaryBox = document.getElementById("telemetry-summary");
  if (summaryBox) {
    const summary = state.telemetrySummary || { total: 0, by_type: {}, by_device: {} };
    const logPurpose = (key) => key.startsWith("radio_log_http") ? "HTTP/XML-Zustand des Radios – Quellen, Presets, Netzwerk und Einstellungen" : key.startsWith("radio_log_cli17000") ? "Interne CLI-Diagnose – Routing und Systemkonfiguration" : key.startsWith("radio_log_ssh") ? "Erweiterte read-only Systemlogs – nur wenn SSH verfügbar ist" : key === "probe" ? "Gezielte, lesende Abfrage eines einzelnen Endpunkts" : "Geräte- oder BASSWIESN-Ereignis";
    const typeRows = Object.entries(summary.by_type || {}).map(([key, value]) => `<div class="event-row"><span>${value} Einträge</span><strong>${escapeHtml(key)}</strong><small>${escapeHtml(logPurpose(key))}</small></div>`).join("");
    const deviceRows = Object.entries(summary.by_device || {}).map(([key, value]) => `<div class="event-row"><span>Device</span><strong>${escapeHtml(key)}</strong><small>${value} events</small></div>`).join("");
    summaryBox.innerHTML = `<div class="event-row"><span>Zusammenfassung</span><strong>${uiCopy("Diagnoseeinträge", "Diagnostic entries")}: ${escapeHtml(summary.total || 0)}</strong><small>Maximal die letzten 1000 Einträge. HTTP zeigt Radiozustände, CLI interne Werte und SSH Betriebssystemlogs.</small></div>` + typeRows + deviceRows;
  }
  const eventsBox = document.getElementById("telemetry-events");
  if (eventsBox) {
    eventsBox.innerHTML = state.telemetry.length
      ? state.telemetry.map((row) => { const raw = document.getElementById("telemetry-debug-toggle")?.checked ? `<pre>${escapeHtml(row.payload || "")}</pre>` : ""; return `<div class="event-row"><span>${escapeHtml(row.ts)} · ${escapeHtml(text(row.event_type))}</span><strong>${escapeHtml(text(row.device_id))} ${escapeHtml(text(row.endpoint))}</strong><small>${escapeHtml(text(row.parsed_summary))}</small>${raw}</div>`; }).join("")
      : `<div class="empty">No telemetry captured yet.</div>`;
  }
  const analysisBox = document.getElementById("telemetry-analysis");
  if (analysisBox) {
    const analysis = state.telemetryAnalysis;
    if (!analysis) {
      analysisBox.innerHTML = `<div class="empty">Noch keine Analyse geladen.</div>`;
    } else {
      const cloud = analysis.cloud_requests || {};
      const heartbeat = analysis.heartbeat_analysis || {};
      const errors = Object.entries(analysis.error_groups || {}).map(([key, value]) => `<div class="event-row ${value ? "status-warning" : ""}"><span>${escapeHtml(value)}</span><strong>${escapeHtml(key)}</strong></div>`).join("");
      const recs = (analysis.recommendations || []).map((item) => `<div class="event-row status-warning"><span>Empfehlung</span><strong>${escapeHtml(item)}</strong></div>`).join("");
      const volumes = (analysis.volume_safety || []).map((item) => `<div class="event-row ${item.violations ? "status-warning" : "status-ready"}"><span>${escapeHtml(item.device_id)}</span><strong>max ${escapeHtml(text(item.max_volume, "unknown"))}</strong><small>${escapeHtml(item.recommendation)}</small></div>`).join("");
      const protection = (analysis.playback_protection || []).map((item) => `<div class="event-row ${["invalid_source_diagnosis_required", "restriction_expired_observed", "readback_warning"].includes(item.playback_observation_status) ? "status-warning" : item.playback_observation_status === "playing_observed" ? "status-ready" : ""}"><span>${escapeHtml(item.device_id)} · ${item.currently_playing ? "spielt" : "nicht spielend"}</span><strong>${escapeHtml(text(item.playback_observation_status, "unknown"))}</strong><small>letzte Wiedergabe ${escapeHtml(text(item.last_seen_playback, "unbekannt"))} · längste Wiedergabe ${escapeHtml(formatDuration(item.longest_playback_seconds || 0))} · letzter Readback ${escapeHtml(text(item.last_keepalive, "unbekannt"))}<br>${escapeHtml(item.recommendation || "")}</small></div>`).join("");
      analysisBox.innerHTML = `<div class="event-row"><span>${uiCopy("HTTP-Protokoll", "HTTP log")}</span><strong>${escapeHtml(text(cloud.total, 0))} · ${escapeHtml(text(cloud.unknown_requests, 0))} ${uiCopy("unbekannt", "unknown")} · ${escapeHtml(text(cloud.error_requests, 0))} ${uiCopy("Fehler", "errors")}</strong><small>${uiCopy("Häufigste Pfade", "Most frequent paths")}: ${escapeHtml((cloud.top_paths || []).slice(0, 5).map((item) => `${item[0]} (${item[1]})`).join(", ") || "-")}</small></div><div class="event-row ${heartbeat.six_hour_gap_candidate ? "status-warning" : ""}"><span>${uiCopy("6-Stunden-Analyse", "Six-hour analysis")}</span><strong>${uiCopy("Längste Lücke im Protokoll", "Longest gap in the log")}: ${escapeHtml(formatDuration(heartbeat.longest_gap_seconds || 0))}</strong><small>${uiCopy("Letzte erfolgreiche Antwort", "Last successful response")}: ${escapeHtml(text(heartbeat.last_successful_response, "unbekannt"))} · power_on ${escapeHtml(text(heartbeat.power_on_events, 0))} · account full ${escapeHtml(text(heartbeat.account_sync_events, 0))} · provider_settings ${escapeHtml(text(heartbeat.provider_settings_requests, 0))}</small></div><div class="event-row"><span>${uiCopy("6-Stunden-Schutz", "6h Protection")}</span><strong>${(analysis.playback_protection || []).length} Radios</strong></div>${protection}${errors}${recs}<div class="event-row"><span>${uiCopy("Lautstärkeschutz", "Volume safety")}</span><strong>${(analysis.volume_safety || []).length} Radios</strong></div>${volumes}`;
    }
  }
  const gapsBox = document.getElementById("emulation-gaps");
  if (gapsBox) {
    const gaps = state.emulationGaps;
    gapsBox.innerHTML = gaps
      ? `<div class="event-row ${gaps.status === "ok" ? "status-ready" : "status-warning"}"><span>Status</span><strong>${escapeHtml(gaps.status)}</strong><small>${escapeHtml((gaps.unknown_routes || []).length)} unknown · ${escapeHtml((gaps.frequent_404 || []).length)} 404</small></div>` + (gaps.recommendations || []).map((item) => `<div class="event-row"><span>${escapeHtml(item.path || "")}</span><strong>${escapeHtml(item.recommendation || item)}</strong></div>`).join("")
      : `<div class="empty">Noch keine Gap-Analyse geladen.</div>`;
  }
}

let displayedPreferences = null;
function editablePreferences(form) {
  const entries = new FormData(form);
  // ui_mode is authoritative; lab_mode is only a mirror for old clients.
  entries.delete("lab_mode");
  entries.delete("latest_supported_firmware_family");
  for (const field of form.querySelectorAll('input[type="checkbox"][name]:enabled')) {
    if (field.name !== "lab_mode") entries.set(field.name, String(field.checked));
  }
  return Object.fromEntries(entries);
}

// A full refresh or the separate mode switch may return while the form
// contains unsaved edits. Keep the new server values as the save baseline,
// then put only the edited controls back, without changing applied settings.
function receiveSystemSettings(settings, { modeConfirmed = false } = {}) {
  const form = document.getElementById("system-settings-form");
  const previous = displayedPreferences;
  const current = form && previous ? editablePreferences(form) : {};
  const focused = document.activeElement;
  const selection = focused?.form === form && focused.selectionStart != null
    ? [focused.selectionStart, focused.selectionEnd, focused.selectionDirection] : null;
  state.systemSettings = settings;
  renderSystemSettings();
  for (const [name, value] of Object.entries(current)) {
    if (modeConfirmed && name === "ui_mode") continue;
    if (!Object.hasOwn(previous, name) || previous[name] === value) continue;
    const field = form.elements.namedItem(name);
    if (!field || field.disabled) continue;
    if (field.type === "checkbox") field.checked = value === "true";
    else if (!field.options || Array.from(field.options).some(option => option.value === value)) field.value = value;
  }
  if (selection && focused === document.activeElement) focused.setSelectionRange(...selection);
}

function renderSystemSettings() {
  const settings = state.systemSettings;
  if (!settings) return;
  const lanHost = document.getElementById("system-lan-host");
  if (lanHost) lanHost.value = settings.lan_host || "";
  const tzSelects = [document.getElementById("system-timezone-select"), document.getElementById("device-timezone-select")];
  tzSelects.forEach((select) => {
    if (!select) return;
    const previous = select.id === "system-timezone-select"
      ? settings.default_timezone : select.value || settings.default_timezone;
    select.innerHTML = (settings.timezones || []).map((tz) => `<option value="${escapeHtml(tz)}">${escapeHtml(tz)}</option>`).join("");
    select.value = previous;
  });
  const defaultLang = document.getElementById("default-device-language-select");
  if (defaultLang) {
    defaultLang.innerHTML = (settings.device_languages || []).map((lang) => `<option value="${escapeHtml(lang.code)}">${escapeHtml(lang.label)}</option>`).join("");
    defaultLang.value = settings.device_language_default || "en";
  }
  const webLang = document.getElementById("web-language-select");
  if (webLang) {
    webLang.innerHTML = (settings.web_languages || []).map((lang) => `<option value="${escapeHtml(lang.code)}">${escapeHtml(lang.label)}</option>`).join("");
    webLang.value = settings.web_language || "en";
    let notice = document.getElementById("web-language-coverage-note");
    if (!notice) {
      notice = document.createElement("small");
      notice.id = "web-language-coverage-note";
      notice.dataset.authoredCopy = "";
      webLang.insertAdjacentElement("afterend", notice);
    }
    notice.textContent = window.BasswiesnI18n.languageNotice(settings.web_language);
    notice.hidden = !notice.textContent;
  }
  const deviceLangSelect = document.getElementById("device-language-select");
  if (deviceLangSelect) {
    const previous = deviceLangSelect.value || settings.device_language_default || "en";
    deviceLangSelect.innerHTML = (settings.device_languages || []).map((lang) => `<option value="${escapeHtml(lang.code)}">${escapeHtml(lang.label)}</option>`).join("");
    deviceLangSelect.value = previous;
  }
  const displayMode = document.getElementById("display-metadata-mode");
  if (displayMode) displayMode.value = settings.display_metadata_mode || "station_clock";
  const firstRunWarning = document.getElementById("first-run-warning-required");
  if (firstRunWarning) firstRunWarning.value = settings.first_run_warning_required || "true";
  const systemForm = document.getElementById("system-settings-form");
  const firmwarePolicy = systemForm?.elements.namedItem("support_latest_firmware_only");
  if (firmwarePolicy) {
    firmwarePolicy.value = settings.support_latest_firmware_only ?? "true";
    firmwarePolicy.disabled = settings.ui_mode !== "lab";
  }
  const firmwareFamily = systemForm?.elements.namedItem("latest_supported_firmware_family");
  if (firmwareFamily) firmwareFamily.value = settings.latest_supported_firmware_family ?? "";
  const mode = ["easy", "standard", "lab"].includes(settings.ui_mode) ? settings.ui_mode : (settings.lab_mode === "true" ? "lab" : "standard");
  const modeSetting = document.getElementById("ui-mode-setting");
  const modeSwitch = document.getElementById("ui-mode-switch");
  if (modeSetting) modeSetting.value = mode;
  if (modeSwitch) modeSwitch.value = mode;
  document.getElementById("lab-mode").checked = mode === "lab";
  document.getElementById("guided-hints").checked = settings.guided_hints !== "false";
  document.getElementById("show-startup-warning").checked = settings.show_startup_warning !== "false";
  document.getElementById("ip-write-guard").checked = settings.ip_write_guard === "true";
  let allowedIps = document.getElementById("ip-write-allowed-ips");
  if (!allowedIps) {
    const label = document.createElement("label");
    label.innerHTML = 'Erlaubte Radio-IPs<input id="ip-write-allowed-ips" name="ip_write_allowed_ips" placeholder="Radio-IP, weitere Radio-IP"><small>Nur aktiv, wenn IP Write Guard eingeschaltet ist.</small>';
    document.getElementById("ip-write-guard")?.closest("label")?.after(label);
    allowedIps = label.querySelector("input");
  }
  if (allowedIps) allowedIps.value = settings.ip_write_allowed_ips || "";
  const protectedIps = document.getElementById("protected-device-ips");
  if (protectedIps) protectedIps.value = settings.protected_device_ips || settings.effective_protected_device_ips || "";
  const protectedIds = document.getElementById("protected-device-ids");
  if (protectedIds) protectedIds.value = settings.protected_device_ids || settings.effective_protected_device_ids || "";
  const updateEnabled = document.getElementById("update-check-enabled");
  if (updateEnabled) updateEnabled.checked = settings.update_check_enabled === "true";
  const manifestUrl = document.getElementById("update-manifest-url");
  if (manifestUrl) manifestUrl.value = settings.update_manifest_url || "";
  const repoUrl = document.getElementById("update-repo-url");
  if (repoUrl) repoUrl.value = settings.update_repo_url || "";
  const updateChannel = document.getElementById("update-channel");
  if (updateChannel) updateChannel.value = settings.update_channel || "manual";
  const offlineMode = document.getElementById("offline-mode");
  if (offlineMode) offlineMode.value = settings.offline_mode || "auto";
  const offlineHosts = document.getElementById("offline-allowed-stream-hosts");
  if (offlineHosts) offlineHosts.value = settings.offline_allowed_stream_hosts || "";
  renderOfflineStatus();
  document.getElementById("safe-startup-volume").value = settings.safe_startup_volume ?? 30;
  startPreference?.sync();
  const recoveryVolume = document.getElementById("recovery-safe-volume");
  if (recoveryVolume) recoveryVolume.value = settings.safe_startup_volume ?? 30;
  updateServerIdentity();
  applyUiPreferences();
  if (systemForm) displayedPreferences = editablePreferences(systemForm);
}

function renderOfflineStatus() {
  const offlineStatus = document.getElementById("offline-status");
  if (offlineStatus) {
    const status = state.offlineStatus || {};
    const modeLabel = {
      "vollstaendig lokal": uiCopy("Vollständig lokal", "Fully local"),
      "teilweise extern": uiCopy("Teilweise extern", "Partly external"),
      "lokal mit blockierten optionalen Diensten": uiCopy("Optionale Dienste gesperrt", "Optional services blocked"),
    }[status.status];
    offlineStatus.textContent = modeLabel && Array.isArray(status.dependencies)
      ? `${modeLabel} · ${uiCopy("Externe Abhängigkeiten", "External dependencies")}: ${status.dependencies.length}`
      : uiCopy("Offline-Status unbekannt", "Offline status unknown");
  }
}

function i18nT(key) { return window.BasswiesnI18n?.t(key) || key; }
function i18nPhraseT(value) { return window.BasswiesnI18n?.phrase(value) || value; }
function i18nLangT(language, key) { return window.BasswiesnI18n?.catalogs?.[language]?.[key] || window.BasswiesnI18n?.catalogs?.en?.[key] || key; }
function uiCopy(de, en) {
  const language = state.systemSettings?.web_language || document.documentElement.lang || "en";
  return language === "de" ? de : (window.BasswiesnI18n?.localize(en) || en);
}

const ABOUT_COPY = window.BasswiesnAbout.labels;

const FIRST_RUN_COPY = {
  de: {
    title: "Nutzung auf eigenes Risiko",
    paragraphs: [
      "BASSWIESN kann SoundTouch-Geräte umkonfigurieren und unter ungünstigen Umständen beschädigen.",
      "Radio-Setup, Presets, Telnet-Neustart und Recovery können Neustarts oder dauerhafte Änderungen auslösen. Echte Schreiboperationen erfolgen nur nach expliziter Benutzerfreigabe.",
      "Diese Software ist privat entwickelt und nicht fertig. Nutzung auf eigenes Risiko.",
      "Grüße aus Bayern"
    ],
    read: "Ich habe den Hinweis gelesen",
    never: "Nicht erneut anzeigen",
    ack: "Bestätigen"
  },
  en: {
    title: "Use at your own risk",
    paragraphs: [
      "BASSWIESN can reconfigure SoundTouch devices and may damage them under unfavorable circumstances.",
      "Radio setup, presets, Telnet reboot and recovery can trigger restarts or permanent changes. Real write operations happen only after explicit user approval.",
      "This software is privately developed and not finished. Use it at your own risk.",
      "Greetings from Bavaria"
    ],
    read: "I have read the warning",
    never: "Do not show again",
    ack: "Confirm"
  }
};

for (const lang of window.BasswiesnI18n?.languages || []) {
  if (!FIRST_RUN_COPY[lang]) {
    FIRST_RUN_COPY[lang] = {
      title: i18nLangT(lang, "first_run_title"),
      paragraphs: ["first_run_p1", "first_run_p2", "first_run_p3", "first_run_p4"].map((key) => i18nLangT(lang, key)),
      read: i18nLangT(lang, "first_run_read"),
      never: i18nLangT(lang, "first_run_never"),
      ack: i18nLangT(lang, "first_run_ack"),
    };
  }
}

function renderAboutContent() {
  const box = document.querySelector(".about-release-copy");
  if (!box) return;
  const lang = aboutLanguage();
  const copy = ABOUT_COPY[lang];
  const thanks = window.BasswiesnAbout.acknowledgements;
  const thanksCopy = thanks.locales[lang];
  const version = state.applicationVersion;
  const displayVersion = version ? (String(version).startsWith("v") ? version : `v${version}`) : "—";
  const metadata = version && state.publication?.version === version ? state.publication : {};
  const channel = metadata.build_type;
  const snapshot = metadata.version_date;
  const snapshotDate = snapshot && formatAboutDate(`${snapshot}T00:00:00Z`, "long");
  const channelLabel = channel === "Release Candidate" ? copy.candidate : channel === "Stable Release" ? copy.stable : "—";
  const storyChoice = box.lang === lang && box.querySelector("#about-story-language")?.value;
  document.querySelector("#view-about .section-kicker").textContent = `BASSWIESN · ${displayVersion}`;
  document.querySelector("#view-about h2").textContent = copy.title;
  box.lang = lang;
  box.setAttribute("data-authored-copy", "");
  box.innerHTML = `
    <p class="about-intro">${escapeHtml(copy.intro)}</p>
    <div class="about-fact-grid">
      <article><span>${escapeHtml(copy.version)}</span><strong>${escapeHtml(displayVersion)}</strong>
        ${snapshotDate ? `<span>${escapeHtml(thanksCopy.dateLabel)}: <time id="about-snapshot-date" datetime="${escapeHtml(snapshot)}">${escapeHtml(snapshotDate)}</time></span>` : ""}
      </article>
      <article><span>${escapeHtml(copy.channel)}</span><strong id="about-build">${escapeHtml(channelLabel)}</strong></article>
      <article><span>${escapeHtml(copy.published)}</span><strong id="about-release-date">${escapeHtml(publicationDate() || copy.dateUnknown)}</strong></article>
      <article><span>${escapeHtml(copy.license)}</span><strong><a href="https://github.com/Zimbo88/BASSWIESN/blob/main/LICENSE" target="_blank" rel="noopener noreferrer">MIT</a></strong></article>
    </div>
    <div class="button-row about-links">
      <a class="command" href="https://github.com/Zimbo88/BASSWIESN" target="_blank" rel="noopener noreferrer">${escapeHtml(copy.project)} · GitHub</a>
      <a class="command" href="https://github.com/Zimbo88/BASSWIESN/releases" target="_blank" rel="noopener noreferrer">${escapeHtml(copy.releases)}</a>
      <button class="command" id="about-publication-refresh" type="button">${escapeHtml(copy.checkDate)}</button>
    </div>
    <p class="form-message" id="about-publication-message" role="status"></p>
    <aside class="about-technical-note">
      <h3>${escapeHtml(copy.today)}</h3>
      <p>${escapeHtml(copy.scope)}</p>
      <p>${escapeHtml(copy.lab)}</p>
    </aside>
    <section class="about-thanks" lang="${escapeHtml(lang)}" aria-labelledby="about-thanks-title">
      <h3 id="about-thanks-title">${escapeHtml(thanksCopy.heading)}</h3>
      <p>${escapeHtml(thanksCopy.text)}</p>
      <a class="command" href="${escapeHtml(thanks.projectUrl)}" target="_blank" rel="noopener noreferrer">OpenCloudTouch · GitHub</a>
    </section>
    <div class="about-story-header">
      <h3>${escapeHtml(copy.story)}</h3>
      <label>${escapeHtml(copy.storyLanguage)}
        <select id="about-story-language"></select>
      </label>
    </div>
    <article class="about-story"></article>
    <p class="about-disclaimer">${escapeHtml(copy.disclaimer)}</p>`;
  window.BasswiesnAboutStory(box, state.systemSettings?.web_languages, storyChoice || lang);
  document.getElementById("about-publication-refresh").addEventListener("click", refreshPublication);
}

function aboutLanguage() {
  const language = state.systemSettings?.web_language || document.documentElement.lang;
  return Object.hasOwn(ABOUT_COPY, language) ? language : "en";
}

function publicationDate(publication = state.publication) {
  if (!state.applicationVersion || publication?.version !== state.applicationVersion || publication?.publication_status !== "PUBLISHED") return "";
  return formatAboutDate(publication.published_at, "medium");
}

function formatAboutDate(stamp, dateStyle) {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/.test(stamp || "")) return "";
  const date = new Date(stamp);
  if (!Number.isFinite(date.getTime()) || date.toISOString().replace(".000Z", "Z") !== stamp) return "";
  // Neither date should shift by a day in the browser's timezone.
  return new Intl.DateTimeFormat(aboutLanguage(), {dateStyle, timeZone: "UTC"}).format(date);
}

async function refreshPublication(event) {
  const button = event.currentTarget;
  const version = state.applicationVersion;
  const copy = ABOUT_COPY[aboutLanguage()];
  button.disabled = true;
  const message = document.getElementById("about-publication-message");
  message.textContent = copy.checking;
  try {
    const result = await postJson("/api/version/publication-refresh", {});
    // A settings change can replace the panel while GitHub is responding.
    // Never let an older lookup or another version replace a confirmed date.
    if (!button.isConnected || version !== state.applicationVersion) return;
    const date = result?.refresh_status === "OK" && publicationDate(result);
    if (!date) {
      message.textContent = copy.dateFailure;
      return;
    }
    const prior = state.publication?.version === version ? state.publication : {};
    state.publication = { ...prior, ...result };
    document.getElementById("about-release-date").textContent = date;
    updateServerIdentity();
    message.textContent = copy.dateSuccess;
  } catch {
    message.textContent = copy.dateFailure;
  } finally { button.disabled = false; }
}

function renderFirstRunWarning() {
  const lang = state.systemSettings?.web_language || document.documentElement.lang || "en";
  const copy = FIRST_RUN_COPY[lang] || FIRST_RUN_COPY.en;
  const title = document.getElementById("first-run-warning-title");
  const body = document.getElementById("first-run-warning-copy");
  const read = document.getElementById("first-run-warning-read-label");
  const never = document.getElementById("first-run-warning-never-label");
  const ack = document.getElementById("first-run-warning-ack");
  if (title) title.textContent = copy.title;
  if (body) body.innerHTML = copy.paragraphs.map((item) => `<p>${escapeHtml(item)}</p>`).join("");
  if (read) read.textContent = copy.read;
  if (never) never.textContent = copy.never;
  if (ack) ack.textContent = copy.ack;
}

function renderSetupPreparationCopy() {
  document.querySelectorAll("[data-setup-prep-title]").forEach((node) => {
    node.textContent = i18nT("setup_prep_title");
  });
  const steps = ["setup_prep_step1", "setup_prep_step2", "setup_prep_step3", "setup_prep_step4", "setup_prep_step5", "setup_prep_step6"];
  document.querySelectorAll("[data-setup-prep-steps]").forEach((list) => {
    list.innerHTML = steps.map((key) => `<li>${escapeHtml(i18nT(key))}</li>`).join("");
  });
  document.querySelectorAll("[data-setup-warning-title]").forEach((node) => {
    node.textContent = i18nT("setup_ssh_warning_title");
  });
  document.querySelectorAll("[data-setup-warning-body]").forEach((node) => {
    node.textContent = i18nT("setup_ssh_warning_body");
  });
}

function translateCoreUi() {
  const scheduleName = document.querySelector('#schedule-form [name="name"]');
  if (scheduleName) scheduleName.placeholder = window.BasswiesnI18n.formHints().scheduleName;
  document.querySelectorAll("[data-i18n]").forEach((element) => { element.textContent = i18nT(element.dataset.i18n); });
  const textMap = {
    "#view-system-settings .panel:has(> #system-settings-form) > h3": "webgui_defaults",
    "#download-support-bundle": "support_bundle", "#setup-finish": "complete", "[data-setup-flow-action='verify']": "verify", "[data-setup-flow-action='apply']": "apply",
  };
  for (const [selector, key] of Object.entries(textMap)) document.querySelectorAll(selector).forEach((element) => { element.textContent = i18nT(key); });
  document.querySelectorAll("[data-i18n-static]").forEach((element) => {
    const translated = i18nPhraseT(element.textContent);
    if (translated !== element.textContent) element.textContent = translated;
  });
  const navMap = {
    dashboard: "start",
    setup: "setup",
    devices: "radios",
    health: "status",
    controls: "remote_control",
    stations: "stations",
    presets: "presets",
    multiroom: "multiroom",
    schedules: "alarms",
    backup: "backup_title",
    debug: "logs",
    telemetry: "diagnostics",
    lab: "lab",
    "device-settings": "device_settings",
    about: "about_basswiesn",
    "system-settings": "settings",
  };
  const navigation = window.BasswiesnI18n.navigation(document.documentElement.lang);
  const choice = document.getElementById("setup-presentation-choice");
  if (choice) {
    const labels = window.BasswiesnI18n.setupPresentation();
    const legend = choice.querySelector("legend");
    const label = choice.querySelector("label");
    legend.dataset.authoredCopy = label.dataset.authoredCopy = "";
    legend.textContent = labels.title;
    label.querySelector("span").textContent = labels.mode;
    const modes = {normal: labels.modeNormal, patched: labels.modePatched, original: labels.modeOriginal};
    for (const option of label.querySelectorAll("option")) {
      if (Object.hasOwn(modes, option.value)) option.textContent = modes[option.value] || labels[option.value];
    }
    const help = choice.querySelector("#setup-patch-help");
    help.querySelector("summary").textContent = labels.details;
    for (const paragraph of help.querySelectorAll("[data-setup-help]")) {
      const localized = labels[paragraph.dataset.setupHelp];
      if (localized) {
        paragraph.dataset.authoredCopy = "true";
        paragraph.textContent = localized;
      }
    }
    if (choice.dataset.locale !== document.documentElement.lang) {
      choice.dataset.locale = document.documentElement.lang;
      setupController?.refreshLocale();
    } else setupController?.updateChoice();
  }
  const nav = document.querySelector(".topnav");
  nav.dataset.authoredCopy = "true";
  nav.setAttribute("aria-label", navigation.menu);
  for (const control of document.querySelectorAll("#ui-mode-switch, #ui-mode-setting")) {
    const label = control.closest("label");
    // Keep the hint in the settings form translatable independently of the label.
    let caption = label.querySelector("[data-mode-caption]");
    if (!caption) {
      caption = document.createElement("span");
      caption.dataset.modeCaption = "";
      caption.dataset.authoredCopy = "";
      label.firstChild.replaceWith(caption);
    }
    caption.textContent = navigation.mode;
    control.dataset.authoredCopy = "";
    control.setAttribute("aria-label", navigation.mode);
    for (const option of control.options) {
      option.textContent = {easy: "Easy", standard: "Standard", lab: "LAB"}[option.value] ?? option.textContent;
    }
  }
  nav.querySelectorAll(".nav-button").forEach((button) => {
    const view = button.dataset.view;
    const key = navMap[view];
    const title = key ? i18nT(key) : navigation[view];
    if (title && title !== button.textContent) button.textContent = title;
    // Rebuild from the key every time. Reverse-translating the previous
    // language loses context for ambiguous labels such as log vs. logs.
    const heading = document.getElementById("view-" + view)?.querySelector(".page-head h2");
    if (heading && view !== "dashboard") {
      heading.dataset.authoredCopy = "";
      heading.textContent = button.textContent;
    }
  });
  const more = document.querySelector(".advanced-nav > summary");
  if (more && more.textContent !== i18nT("more")) more.textContent = i18nT("more");
  const labelMap = { "web-language-select": "language", "guided-hints": "guided_hints", "ip-write-guard": "write_guard" };
  for (const [id, key] of Object.entries(labelMap)) {
    const label = document.getElementById(id)?.closest("label");
    const node = label ? [...label.childNodes].find((item) => item.nodeType === Node.TEXT_NODE && item.textContent.trim()) : null;
    if (node) node.nodeValue = `${i18nT(key)} `;
  }
  const aliases = { setup:"setup", radios:"radios", favoriten:"presets", favorites:"presets", einstellungen:"settings", settings:"settings", diagnose:"diagnostics", diagnostics:"diagnostics", labor:"lab", lab:"lab", scan:"scan", scannen:"scan", verify:"verify", prüfen:"verify", apply:"apply", anwenden:"apply", complete:"complete", abschließen:"complete", presets:"presets", sources:"sources", quellen:"sources", volume:"volume", lautstärke:"volume", playing:"playing", wiedergabe:"playing", capabilities:"capabilities", "runtime state":"runtime_state", "support bundle":"support_bundle", logs:"logs", protokolle:"logs", status:"status", cloud:"cloud", ssh:"ssh", "remote services":"remote_services", sprache:"language", language:"language", "guided hints":"guided_hints", "ip write guard":"write_guard", theme:"theme", design:"theme" };
  document.querySelectorAll("h2,h3,h4,button,summary,label,legend,span,b").forEach((element) => {
    if (element.closest("[data-authored-copy]")) return;
    [...element.childNodes].filter((node) => node.nodeType === Node.TEXT_NODE).forEach((node) => {
      const raw = node.nodeValue.trim();
      const key = aliases[raw.toLowerCase()];
      if (key) node.nodeValue = node.nodeValue.replace(raw, i18nT(key));
    });
  });
  translateExactUiPhrases();
  renderSetupPreparationCopy();
  renderAboutContent();
  renderFirstRunWarning();
  document.querySelectorAll("[data-radio-reboot-link]").forEach((node) => { node.textContent = uiCopy("Radios neu starten", "Radio restarts"); });
  const rebootHelp = document.getElementById("legacy-reboot-help");
  if (rebootHelp) rebootHelp.textContent = uiCopy("Die alte LAB-Recovery bleibt manuell. Unter Radios neu starten gibt es geprüfte Gruppen und ausdrücklich aktivierte Zeitpläne.", "Legacy recovery is manual only. Use Radio restarts for verified batches and explicitly enabled schedules.");
}

// Dynamic labels may be added after a language switch. Never translate user
// strings (including room names), technical output or editable field values.
const TRANSLATION_SKIP = "script,style,code,pre,textarea,[data-authored-copy],option[data-user-label]";
const TRANSLATION_ATTRIBUTES = ["placeholder", "aria-label", "value"];

function translatePhraseText(node) {
  const parent = node.parentElement;
  if (!parent || parent.closest(TRANSLATION_SKIP)) return;
  const raw = node.nodeValue.trim();
  if (!raw || /^[\d\s%:./<>()+-]+$/.test(raw) || /^[A-Z][A-Z0-9_:-]*$/.test(raw)) return;
  const translated = window.BasswiesnI18n.dynamic(raw);
  if (translated !== raw) node.nodeValue = node.nodeValue.replace(raw, () => translated);
}

function translatePhraseAttributes(element) {
  if (element.closest(TRANSLATION_SKIP)) return;
  for (const attribute of TRANSLATION_ATTRIBUTES) {
    if (!element.hasAttribute(attribute)) continue;
    if (attribute === "value" && !element.matches("input[type=button],input[type=submit],input[type=reset]")) continue;
    const value = element.getAttribute(attribute);
    const translated = window.BasswiesnI18n.dynamic(value);
    if (translated !== value) element.setAttribute(attribute, translated);
  }
}

function translateExactUiPhrases(root = document.body) {
  if (!window.BasswiesnI18n?.dynamic || !root) return;
  if (root.nodeType === Node.TEXT_NODE) return translatePhraseText(root);
  if (root.nodeType !== Node.ELEMENT_NODE || root.closest(TRANSLATION_SKIP)) return;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) translatePhraseText(node);
  translatePhraseAttributes(root);
  root.querySelectorAll("[placeholder],[aria-label],input[value]").forEach(translatePhraseAttributes);
}

// The observer already delivers a batch. Visiting only the outermost additions
// keeps a clock tick or a single changed field independent of dashboard size.
// An explicit language switch still translates the whole page.
const translationObserver = new MutationObserver(records => {
  if (!window.BasswiesnI18n?.dynamic) return;
  const roots = new Set();
  const attributes = new Set();
  for (const record of records) {
    if (record.type === "attributes") attributes.add(record.target);
    else if (record.type === "characterData") roots.add(record.target);
    else for (const node of record.addedNodes) roots.add(node);
  }
  function included(node) {
    for (let parent = node.parentNode; parent; parent = parent.parentNode) {
      if (roots.has(parent)) return true;
    }
    return false;
  }
  for (const root of roots) {
    if (root.isConnected && !included(root)) translateExactUiPhrases(root);
  }
  for (const node of attributes) {
    if (node.isConnected && !roots.has(node) && !included(node)) translatePhraseAttributes(node);
  }
});
translationObserver.observe(document.body, {
  childList: true, subtree: true, characterData: true, attributeFilter: TRANSLATION_ATTRIBUTES,
});

function applyUiPreferences() {
  if (!state.systemSettings) return;
  // An identical lang assignment wakes the mobile navigation observer and
  // can reposition a tab while a user is tapping it during startup.
  const language = state.systemSettings.web_language || "de";
  const languageChanged = document.documentElement.lang !== language;
  if (languageChanged) document.documentElement.lang = language;
  window.BasswiesnI18n?.setLanguage(document.documentElement.lang);
  batteryPatchView?.localize();
  if (languageChanged && state.playStats) listeningView?.statistics();
  updateServerIdentity();
  const mode = ["easy", "standard", "lab"].includes(state.systemSettings.ui_mode)
    ? state.systemSettings.ui_mode
    : (state.systemSettings.lab_mode === "true" ? "lab" : "standard");
  const hints = state.systemSettings.guided_hints !== "false";
  document.body.classList.toggle("easy-mode", mode === "easy");
  document.body.classList.toggle("standard-mode", mode === "standard");
  document.body.classList.toggle("lab-mode", mode === "lab");
  syncStationActionLabels();
  document.getElementById("station-start-label").textContent = uiCopy("Startlautstärke (optional)", "Start volume (optional)");
  syncEveningLimit?.();
  if (mode !== "lab" && document.querySelector(".nav-button.is-active.lab-only")) {
    document.querySelector('.nav-button[data-view="controls"]')?.click();
  }
  document.body.classList.remove("normal-mode");
  document.body.classList.toggle("guided-hints", hints);
  const modeSetting = document.getElementById("ui-mode-setting");
  const modeSwitch = document.getElementById("ui-mode-switch");
  if (modeSetting) modeSetting.value = mode;
  if (modeSwitch) modeSwitch.value = mode;
  if (mode === "easy") {
    document.querySelector(".advanced-nav")?.removeAttribute("open");
    const active = document.querySelector(".nav-button.is-active")?.dataset.view;
    const easyViews = new Set(["dashboard", "setup", "devices", "controls", "presets", "multiroom", "schedules", "device-settings", "radio-problems", "about"]);
    if (!easyViews.has(active)) document.querySelector('.nav-button[data-view="setup"]')?.click();
  }
  renderRoomCards();
  const save = document.querySelector("#system-settings-form button[type=submit]");
  if (save) save.textContent = i18nT("save_settings");
  renderKeyCommands();
  syncRadioEntryLinks();
  renderPresetChecker();
  translateCoreUi();
  renderFeatureStatus();
  syncCoreView();
}

function syncSafeStartControl() {
  syncRadioEntryLinks();
  syncEveningLimit?.();
  startPreference?.sync();
}

function noRadioDisplay(device, evidence) {
  return String(device?.model ?? "").trim() === "SoundTouch 10" || device?.presentation_unavailable_reason === "NO_DISPLAY"
    || evidence?.state === "unavailable";
}

function syncRadioEntryLinks() {
  for (const [selectId, linkId, fragment, de, en] of [
    ["key-device-select", "controls-remote-link", "", "Kompakte Fernbedienung öffnen", "Open compact remote"],
    ["key-device-select", "controls-display-link", "#remote-display-panel", "Radioanzeige", "Radio display"],
    ["settings-device-select", "settings-display-link", "#remote-display-panel", "Radioanzeige", "Radio display"],
  ]) {
    const link = document.getElementById(linkId);
    if (!link) continue;
    const selected = document.getElementById(selectId)?.value;
    const device = state.devices.find(item => item.device_id === selected);
    const evidence = (state.researchHealth.deviceId === selected
      ? state.researchHealth.clock?.display_evidence : null) || device?.display_evidence;
    link.textContent = !fragment ? uiCopy(de, en)
      : evidence?.source === "invalid" ? uiCopy("Anzeigestatus prüfen", "Check display status")
      : evidence?.state === "patched" ? uiCopy("BASSWIESN-Anzeige", "BASSWIESN display")
      : uiCopy(de, en);
    link.hidden = !device || Boolean(device.protected) || Boolean(fragment && noRadioDisplay(device, evidence));
    if (!link.hidden) link.href = `/remote/${encodeURIComponent(selected)}${fragment}`;
    else link.removeAttribute("href");
  }
}

function stationStartVolume(deviceId, station = false) {
  if (!startPreference) throw new Error(uiCopy("Fernbedienung lädt noch.", "Remote is still loading."));
  const selected = document.getElementById("key-device-select")?.value;
  const lab = document.body.classList.contains("lab-mode");
  // Never apply the remote's current controls to another room.
  let exact = null;
  if (selected === deviceId) exact = startPreference.exact(deviceId);
  else if (startPreference.enabled(deviceId)) {
    throw new Error(uiCopy("Bitte zuerst dieses Radio in der Fernbedienung auswählen.", "Select this radio on the remote first."));
  }
  if (station) {
    const field = document.getElementById("station-play-safe-volume");
    if (field && field.value !== "") {
      if (!Number.isInteger(field.valueAsNumber) || field.valueAsNumber < 0 || field.valueAsNumber > 5)
        throw new Error(uiCopy("Startlautstärke: 0 bis 5.", "Start volume: 0 to 5."));
      exact = Math.min(field.valueAsNumber, exact ?? 5);
    }
  }
  return controlsModule.startVolume(deviceId, exact, lab);
}

function applyCapabilityUi() {
  syncRadioEntryLinks();
  const activeDeviceId = document.querySelector('.view.is-active select[name="device_id"]')?.value || "";
  const relevant = state.deviceCapabilities.filter((item) => !activeDeviceId || item.device_id === activeDeviceId);
  const supported = (feature) => relevant.some((item) => item.features?.[feature]);
  document.querySelectorAll("[data-capability]").forEach((element) => {
    if (element.closest(".topnav")) {
      element.hidden = false;
      return;
    }
    const alternatives = element.dataset.capability.split(/\s+/).filter(Boolean);
    element.hidden = !alternatives.some(supported);
  });
  const fieldCapabilities = { bass: "dsp", clockDisplay: "clockDisplay", rebroadcastlatencymode: "rebroadcastlatencymode" };
  for (const [name, feature] of Object.entries(fieldCapabilities)) {
    document.querySelectorAll(`[name="${name}"]`).forEach((control) => { const label = control.closest("label"); if (label) label.hidden = !supported(feature); });
  }
  document.querySelectorAll(".portable-only-setting").forEach((element) => { element.hidden = true; });
}

document.addEventListener("change", (event) => { if (event.target.matches('select[name="device_id"]')) applyCapabilityUi(); });

function renderMultiroomScenarios() {
  state.lastKnownMultiroomState.rendered = true;
  multiroom?.renderScenarios();
}

let setupController;
for (const action of ["start", "preview", "cancel", "rollback", "refresh"]) {
  document.getElementById("setup-rebuild-" + action).disabled = true;
}
const setupReady = import("./js/setup-controller.mjs").then(({ mountSetup }) => {
  setupController = mountSetup({
    document, state, clock: window, confirm: message => window.confirm(message),
    discovery: () => discoveryPanel, getLabels: () => window.BasswiesnI18n.setupPresentation(),
    uiCopy, escapeHtml, statusPill, getJson, postJson, showToast, showApiError,
  });
  setupController.updateChoice();
  document.getElementById("setup-rebuild-refresh").disabled = false;
}).catch(error => reportPageRequestFailure(error, "Setup nicht verfügbar", "Setup unavailable"));

async function updateDeviceState(read, live) {
  const { readDevices } = await overviewReady;
  await deviceViewsReady;
  await readDevices(read, live, devices => {
    state.devices = devices ?? [];
    deviceCatalogLoaded = devices !== null;
    if (!deviceCatalogLoaded) document.getElementById("dashboard-rooms").hidden = true;
    // Replace targets immediately: a protected or removed radio must not
    // remain selectable while the optional diagnostic reads are in flight.
    Object.assign(state, { deviceStatuses: [], deviceHealth: [], deviceCapabilities: [], liveComparison: null });
    renderDevices();
    applyCapabilityUi();
    renderLiveComparison();
  }, diagnostics => {
    if (reachability) diagnostics.deviceHealth = reachability.applyHealth(diagnostics.deviceHealth);
    Object.assign(state, diagnostics);
    refreshWarning("device", read.complete() ? "" : uiCopy("Radiostatus unvollständig.", "Radio status incomplete."));
    // Diagnostics do not own form selections, focus or acknowledgements.
    renderDeviceDirectory();
    applyCapabilityUi();
    renderLiveComparison();
  });
}

async function refreshDeviceState({ live = true } = {}) {
  const read = (await overviewReady).begin("devices");
  await updateDeviceState(read, live);
  if (!read.current() || !deviceCatalogLoaded) {
    throw new Error(uiCopy("Radioliste nicht bestätigt.", "Radio list not confirmed."));
  }
  return read.complete();
}

let hostRead = 0;
async function detectSetupWizardServer(read) {
  const sequence = ++hostRead;
  const url = "/api/setup/wizard/server-info";
  const result = read ? await read.object(url) : await getJson(url).catch(() => null);
  if (sequence !== hostRead || (read && !read.current())) return;
  const valid = result && typeof result.host_safe === "boolean";
  state.setupWizardServer = valid ? result : {
    host_safe: false, observationFailed: true,
  };
  // Never leave an old destination clickable after the server disowns it.
  for (const service of ["cloud", "debug"]) {
    const link = document.querySelector(`[data-service-link="${service}"]`);
    if (!link) continue;
    const base = state.setupWizardServer[service + "_base_url"];
    if (state.setupWizardServer.host_safe && typeof base === "string" && base) {
      link.href = base.replace(/\/$/, "") + (service === "cloud" ? "/about" : "/");
      link.removeAttribute("aria-disabled");
    } else {
      link.removeAttribute("href");
      link.setAttribute("aria-disabled", "true");
    }
  }
  updateServerIdentity();
  if (!valid) throw new Error("SERVER_INFO_MISSING");
}

function renderSettingsCatalog() {
  const box = document.getElementById("settings-catalog");
  if (!box) return;
  box.innerHTML = state.settingsCatalog.length
    ? state.settingsCatalog.map((item) => `<div class="event-row ${rowStatusClass(item.status)}"><span>${escapeHtml(item.area)} · ${statusPill(item.status)}</span><strong>${escapeHtml(item.endpoint)}</strong><small>${escapeHtml(item.note)}</small></div>`).join("")
    : `<div class="empty">No settings catalog loaded.</div>`;
}


function renderTelnet() {
  const list = document.getElementById("telnet-command-list");
  if (list) {
    list.innerHTML = state.telnetCommands.length
      ? state.telnetCommands.map((cmd) => {
          const note = cmd.key === "sys_reboot" ? `${cmd.note} · Ausführung nur über das Telnet-Reboot-Formular.` : cmd.note;
          return `<div class="event-row ${rowStatusClass(cmd.mode)}"><span>${statusPill(cmd.mode)}</span><strong>${escapeHtml(cmd.label)}</strong><small><code>${escapeHtml(cmd.command)}</code><br>${escapeHtml(note)}</small></div>`;
        }).join("")
      : `<div class="empty">No Telnet commands loaded.</div>`;
  }
}

function renderMediaLibrary() {
  const caps = document.getElementById("media-capabilities-output");
  if (caps) caps.textContent = JSON.stringify(state.mediaCapabilities || {}, null, 2);
  const playlists = document.getElementById("media-playlists");
  if (playlists) {
    playlists.innerHTML = state.mediaPlaylists.length
      ? state.mediaPlaylists.map((item) => `<div class="event-row"><span>${escapeHtml(item.source_type)} · ${escapeHtml(text(item.updated_at))}</span><strong>${escapeHtml(item.name)}</strong><small>${escapeHtml(text(item.uri))}<br>${escapeHtml(text(item.notes))}</small></div>`).join("")
      : `<div class="empty">No NAS/media collections saved.</div>`;
  }
  const services = document.getElementById("service-catalog");
  if (services) {
    services.innerHTML = state.serviceCatalog.length
      ? state.serviceCatalog.map((item) => `<div class="event-row ${rowStatusClass(item.status)}"><span>${statusPill(item.status)}</span><strong>${escapeHtml(item.label)}</strong><small>${escapeHtml(item.path)} · ${escapeHtml(item.note)}</small></div>`).join("")
      : `<div class="empty">Service catalog not loaded.</div>`;
  }
}

function renderReferenceSetups() {
  const select = document.getElementById("reference-setup-select");
  if (select) {
    const previous = select.value;
    select.innerHTML = state.referenceSetups.length
      ? state.referenceSetups.map((setup) => `<option data-user-label value="${setup.id}">${escapeHtml(setup.name)}</option>`).join("")
      : `<option value="">No reference setups</option>`;
    if (previous) select.value = previous;
  }
  const list = document.getElementById("reference-setups");
  if (list) {
    list.innerHTML = state.referenceSetups.length
      ? state.referenceSetups.map((setup) => `<div class="event-row"><span>${escapeHtml(text(setup.model_family))} · ${escapeHtml(text(setup.updated_at))}</span><strong>${escapeHtml(setup.name)}</strong><small>Source ${escapeHtml(text(setup.source_device_id))} · ${(setup.presets || []).length} preset slots · ${escapeHtml(text(setup.notes))}</small></div>`).join("")
      : `<div class="empty">No reference setup saved yet.</div>`;
  }
}

function renderStereoResearch() {
  const box = document.getElementById("stereo-research-output");
  if (box) box.textContent = JSON.stringify(state.stereoResearch || {}, null, 2);
}

function renderKeyCommands() {
  const select = document.getElementById("key-command-select");
  if (select) {
    select.innerHTML = state.keyCommands.map((cmd) => `<option value="${escapeHtml(cmd.key)}">${escapeHtml(cmd.label)}</option>`).join("");
  }
  const grid = document.getElementById("key-command-grid");
  if (grid) {
    const first = ["PREV_TRACK", "PLAY_PAUSE", "NEXT_TRACK", "STOP", "MUTE", "POWER", "PRESET_1", "PRESET_2", "PRESET_3", "PRESET_4", "PRESET_5", "PRESET_6"];
    const byKey = new Map(state.keyCommands.map((cmd) => [cmd.key, cmd]));
    const ordered = first.map((key) => byKey.get(key)).filter(Boolean);
    const iconFor = (key, label) => ({ POWER: "⏻", SOURCE: "SRC", TV: "TV", AUX_INPUT: "AUX", BLUETOOTH: "BT", PLAY_PAUSE: "▶/Ⅱ", PREVIOUS: "⏮", PREV_TRACK: "⏮", SKIP_BACK: "⏪", NEXT: "⏭", NEXT_TRACK: "⏭", SKIP_FORWARD: "⏩", PLAY: "▶", PAUSE: "Ⅱ", STOP: "■", VOLUME_UP: "+", VOLUME_DOWN: "−", MUTE: "M", SHUFFLE: "S", REPEAT: "R" }[key] || (key.startsWith("PRESET_") ? key.replace("PRESET_", "") : label));
    const classFor = (key) => key === "POWER" ? "remote-power" : key === "PLAY_PAUSE" ? "remote-play-pause" : key.startsWith("PRESET_") ? "remote-preset" : key.includes("VOLUME") || key === "MUTE" ? "remote-volume" : "";
    const labels = { PREV_TRACK: uiCopy("Zurück", "Previous"), PLAY_PAUSE: uiCopy("Wiedergabe / Pause", "Play / pause"), NEXT_TRACK: uiCopy("Weiter", "Next"), STOP: uiCopy("Stopp", "Stop"), MUTE: uiCopy("Stumm", "Mute"), POWER: uiCopy("Ein / Standby", "On / standby") };
    const render = (commands) => commands.map((cmd) => { const label = labels[cmd.key] || cmd.label; return `<button class="command ${classFor(cmd.key)}" data-key-command="${escapeHtml(cmd.key)}" title="${escapeHtml(label)}" type="button"><span class="remote-icon">${escapeHtml(iconFor(cmd.key, label))}</span><small>${escapeHtml(label)}</small></button>`; }).join("");
    grid.innerHTML = render(ordered);
    mainRemote?.renderPresetLabels();
    document.getElementById("key-extra-grid").innerHTML = render(state.keyCommands.filter((cmd) => !first.includes(cmd.key) && !["VOLUME_UP", "VOLUME_DOWN"].includes(cmd.key)));
    document.querySelector("#key-extra-commands summary").textContent = uiCopy("Weitere Tasten", "More buttons");
    document.getElementById("key-volume-slider").setAttribute("aria-label", uiCopy("Lautstärke", "Volume"));
    document.querySelector('#view-controls [data-key-command="VOLUME_DOWN"]').setAttribute("aria-label", uiCopy("Leiser", "Volume down"));
    document.querySelector('#view-controls [data-key-command="VOLUME_UP"]').setAttribute("aria-label", uiCopy("Lauter", "Volume up"));
    updateControlsAvailability();
  }
}

function renderDisplayModes() {
  const select = document.getElementById("display-mode-select");
  if (select) {
    select.innerHTML = state.displayModes.map((mode) => `<option value="${escapeHtml(mode.key)}">${escapeHtml(mode.label)}</option>`).join("");
    if (state.systemSettings?.display_metadata_mode) select.value = state.systemSettings.display_metadata_mode;
  }
  const list = document.getElementById("display-mode-list");
  if (list) {
    list.innerHTML = state.displayModes.length
      ? state.displayModes.map((mode) => `<div class="event-row ${mode.writes_radio ? "status-warning" : "status-risk"}"><span>${statusPill(mode.writes_radio ? "writes radio" : "runtime only")}</span><strong>${escapeHtml(mode.label)}</strong><small>${escapeHtml((mode.fields || []).join(" + ") || "disabled")}</small></div>`).join("")
      : `<div class="empty">No display modes loaded.</div>`;
  }
}


function renderLiveComparison() {
  const box = document.getElementById("device-live-comparison");
  const output = document.getElementById("device-live-comparison-output");
  if (!box || !output) return;
  const data = state.liveComparison;
  output.textContent = data ? JSON.stringify(data, null, 2) : "";
  if (!data?.devices.length) {
    const message = data
      ? uiCopy("Noch keine Geräteantworten gespeichert.", "No device responses saved yet.")
      : uiCopy("Vergleich nicht geladen.", "Comparison not loaded.");
    box.replaceChildren(Object.assign(document.createElement("div"), { className: "empty", textContent: message }));
    return;
  }
  const labels = {
    MATCH: uiCopy("ID bestätigt", "ID matches"),
    MISMATCH: uiCopy("ID weicht ab", "ID mismatch"),
    UNKNOWN: uiCopy("ID nicht bestätigt", "ID unconfirmed"),
  };
  const display = value => escapeHtml(text(value));
  let mismatches = 0;
  let unknown = 0;
  const rows = data.devices.map(item => {
    const status = item.identity_status;
    if (status === "MISMATCH") mismatches++;
    else if (status !== "MATCH") unknown++;
    const label = Object.hasOwn(labels, status) ? labels[status] : labels.UNKNOWN;
    const cli = item.captures.cli17000_readonly ? "OK" : uiCopy("fehlt", "missing");
    return `<div class="event-row ${status === "MATCH" ? "" : "status-warning"}">
      <span>${display(item.ip_address)}</span><strong>${display(item.name)}</strong>
      <small>${display(label)} · Radio-ID ${display(item.radio_device_id)} · ${uiCopy("lokal", "local")} ${display(item.device_id)}
      <br>${display(item.model)} · ${display(item.marge_url)}
      <br>${display(item.endpoint_counts.read_or_probe)} Read/Probe · ${display(item.endpoint_counts.write_or_control)} Write/Control
      · HTTP ${display(item.captures.http_capture_count)} · CLI17000 ${display(cli)}</small></div>`;
  }).join("");
  const common = data.comparison?.common_write_or_control;
  const summary = uiCopy(
    `Abweichende IDs: ${mismatches} · Nicht bestätigt: ${unknown}`,
    `ID mismatches: ${mismatches} · Unconfirmed: ${unknown}`,
  );
  box.innerHTML = `<div class="event-row ${mismatches || unknown ? "status-warning" : ""}">
    <span>${statusPill(uiCopy("Nur lesen", "Read only"))}</span>
    <strong>${uiCopy("Radios", "Radios")}: ${data.devices.length}</strong><small>${display(summary)}
    <br>${uiCopy("Gemeinsame Steuerbefehle", "Shared control endpoints")}: ${Array.isArray(common) ? common.length : "–"}</small></div>` + rows;
}

function renderDeviceInfoCleartext(result) {
  const box = document.getElementById("device-info-cleartext");
  if (!box || !result) return;
  const device = result.device || result;
  const nonSsh = result.non_ssh || {};
  box.innerHTML = `<div class="event-row"><span>Name</span><strong>${escapeHtml(text(device.name))}</strong><small>Model ${escapeHtml(text(device.model))} · Firmware ${escapeHtml(text(device.firmware))}</small></div>`
    + `<div class="event-row"><span>Network</span><strong>${escapeHtml(text(device.ip_address))}</strong><small>Config ${escapeHtml(text(device.configured_for))} · Ready means: local record has enough reachable/probed data, not final setup complete.</small></div>`
    + `<div class="event-row"><span>Cloud target</span><strong>${escapeHtml(text(nonSsh.target_cloud_host || device.marge_url))}</strong><small>Port ${escapeHtml(text(nonSsh.target_cloud_port || "unknown"))}</small></div>`;
}

let pageLeaving = false;
let dashboardHealth;
const dashboardHealthReady = import("./js/dashboard-health-view.mjs")
  .then(({ bindDashboardHealth }) => {
    dashboardHealth = bindDashboardHealth({
      shell, getJson, postJson, uiCopy, setStatus, text, escapeHtml,
      getServer: () => state.setupWizardServer,
      setSystemHealth: health => { state.systemHealth = health; },
    });
  })
  .catch(error => reportPageRequestFailure(error, "Statusanzeige nicht verfügbar", "Status display unavailable"));

function cancelDepartingPageReads() {
  pageLeaving = true;
  syncCoreView();
  multiroom?.leave();
  dashboardHealth?.cancel();
  invalidateControlsSelection();
}
// Abort our GET explicitly before WebKit tears down the document's origin.
// Never cancel/replay a mutation as if navigation proved it did not happen.
window.addEventListener("beforeunload", cancelDepartingPageReads);
window.addEventListener("pagehide", cancelDepartingPageReads);
window.addEventListener("pageshow", event => {
  pageLeaving = false;
  if (event.persisted) invalidateControlsSelection(true);
  syncCoreView();
});
function reportPageRequestFailure(error, de, en) {
  // Reload/navigation cancels outstanding reads. Handle the rejection without
  // displaying an error on the departing page or replaying any write.
  if (!pageLeaving) showApiError(error, uiCopy(de, en));
}
async function refreshSystemHealth() {
  await dashboardHealthReady;
  if (!pageLeaving) return dashboardHealth?.refreshSystemHealth();
}

async function refreshServiceStatus({ passive = false } = {}) {
  await dashboardHealthReady;
  if (pageLeaving || document.hidden) return null;
  return dashboardHealth ? dashboardHealth.refreshServiceStatus({ passive }) : false;
}

async function updateTelemetry(read) {
  const { readTelemetry } = await overviewReady;
  const range = document.getElementById("telemetry-range")?.value || "24h";
  const values = await readTelemetry(read, range);
  if (!read.current()) return;
  Object.assign(state, values);
  renderTelemetry();
}

async function updateMultiroom(read) {
  const [scenarios, methods, recentStations] = await Promise.all([
    read.list("/api/multiroom/scenarios"),
    read.list("/api/multiroom/methods"),
    read.list("/api/multiroom/recent-stations"),
  ]);
  if (!read.current()) return;
  if (scenarios) state.multiroomScenarios = state.lastKnownMultiroomState.scenarios = scenarios;
  if (methods) state.multiroomMethods = state.lastKnownMultiroomState.methods = methods;
  if (recentStations) state.multiroomRecentStations = state.lastKnownMultiroomState.recentStations = recentStations;
  renderMultiroomScenarios();
  renderMultiroomMethods();
  // Avoid rebuilding profile slots or resetting an unrelated station edit.
  renderMultiroomStationChoices();
}

async function updateReferences(read) {
  const setups = await read.list("/api/reference-setups");
  if (!read.current()) return;
  state.referenceSetups = setups ?? [];
  renderReferenceSetups();
}

async function updateSchedules(read) {
  await scheduleReady;
  if (!schedulePanel || !read.current()) return null;
  return schedulePanel.update(read);
}

async function loadServerOverview(overview) {
  const [health, publication] = await Promise.all([
    overview.object("/api/health"), overview.object("/api/version"),
  ]);
  if (!overview.current()) return null;
  let partial = false;
  if (health?.ok === true) {
    state.applicationVersion = typeof health.version === "string" ? health.version : "";
    setStatus("web-state", true, uiCopy("Web-API antwortet", "Web API responding"));
  } else {
    partial = true;
    state.applicationVersion = "";
    setStatus("web-state", null, uiCopy("nicht bestätigt", "not confirmed"), "warn");
  }
  state.publication = publication;
  updateServerIdentity();
  renderAboutContent();
  try { await detectSetupWizardServer(overview); } catch { partial = true; }
  if (!overview.current()) return null;
  await setupReady;
  if (!overview.current()) return null;
  if (!await setupController?.load(overview)) partial = true;
  return !partial;
}

async function updateKeyCommands(overview) {
  const commands = await overview.list("/api/keys");
  if (!overview.current()) return;
  state.keyCommands = commands ?? [];
  renderKeyCommands();
}

async function loadAll({ live = false } = {}) {
  const batch = (await overviewReady).beginOverview();
  const { overview, devices, stations, features, multiroom, references, schedules, telemetry, listening } = batch.sections;

  // A stale startup GET must not replace a more recent settings save.
  const previousSettings = state.systemSettings;
  const settings = await overview.object("/api/system/settings");
  if (!overview.current()) return null;
  if (settings && previousSettings === state.systemSettings) {
    receiveSystemSettings(settings);
  }
  if (!previousSettings && state.systemSettings) maybeShowFirstRunWarning();
  // Populate the command grid, room targets and stations independently of
  // service health. Each result still belongs to the original batch.
  const [serverComplete] = await Promise.all([
    loadServerOverview(overview), updateDeviceState(devices, live),
    updateKeyCommands(overview), updateStations(stations),
  ]);
  let partial = !serverComplete;
  if (!overview.current()) return null;
  const profiles = await overview.list("/api/preset-profiles");
  if (!overview.current()) return null;
  state.presetProfiles = profiles ?? [];
  renderPresetProfiles();

  // Limit concurrent requests so the user can still operate the page.
  const [mediaTypes, displayModes, telnetCommands] = await Promise.all([
    overview.list("/api/media-types"),
    overview.list("/api/display/metadata-modes"), overview.list("/api/telnet/commands"),
  ]);
  if (!overview.current()) return null;
  Object.assign(state, { mediaTypes: mediaTypes ?? [],
    displayModes: displayModes ?? [], telnetCommands: telnetCommands ?? [] });
  renderMediaTypes();
  renderDisplayModes();
  renderTelnet();
  const [mediaCapabilities, serviceCatalog, stereoResearch, settingsCatalog] = await Promise.all([
    overview.object("/api/media-library/capabilities"), overview.list("/api/services/catalog"),
    overview.object("/api/stereo-pairing/research"), overview.list("/api/settings/catalog"),
  ]);
  const mediaPlaylists = await overview.list("/api/media-playlists");
  if (!overview.current()) return null;
  Object.assign(state, { mediaCapabilities, serviceCatalog: serviceCatalog ?? [],
    stereoResearch, settingsCatalog: settingsCatalog ?? [], mediaPlaylists: mediaPlaylists ?? [] });
  renderMediaLibrary();
  await updateReferences(references);
  if (!overview.current()) return null;
  renderStereoResearch();
  const offlineStatus = await overview.object("/api/offline/status");
  if (!overview.current()) return null;
  state.offlineStatus = offlineStatus;
  // The user may already be editing settings. Only update the observation.
  renderOfflineStatus();
  try { await loadFeatureStatus(features); } catch { partial = true; }
  await updateMultiroom(multiroom);
  if (!overview.current()) return null;
  await loadPresetsForSelectedDevice();
  if (overview.current()) void mainRemote?.refreshOtherRoomPresets();
  if (await updateListening(listening) === false) partial = true;
  if (!overview.current()) return null;
  if (!await updateSchedules(schedules) && schedules.current()) partial = true;
  if (!overview.current()) return null;
  renderSettingsCatalog();
  await updateTelemetry(telemetry);
  if (!overview.current()) return null;
  // Large diagnostic counts must not block setup or navigation.
  void storageMonitorReady.then(monitor => monitor?.refresh())
    .catch(error => showApiError(error, uiCopy("Speicheranzeige nicht verfügbar", "Storage monitor unavailable")));
  void refreshSystemHealth();
  if (await refreshServiceStatus() === false) partial = true;
  await finishInitialView(overview);
  return batch.result(partial);
}

async function saveDeviceForm(event) {
  event.preventDefault();
  const formElement = event.currentTarget;
  const output = document.getElementById("device-form-output");
  try {
    const result = await postJson("/api/devices", Object.fromEntries(new FormData(formElement).entries()));
    if (output) output.textContent = JSON.stringify(result, null, 2);
    formElement?.reset?.();
    await refreshDeviceState({ live: true });
    markRiskPanels();
    showToast("Radio gespeichert.");
  } catch (error) {
    if (output) output.textContent = String(error);
    showApiError(error, "Radio konnte nicht hinzugefügt werden");
  }
}

let discoveryPanel;
const setupScanButton = document.getElementById("setup-rebuild-discover");
const radiosScanButton = document.getElementById("scan-radios-now");
for (const button of [setupScanButton, radiosScanButton]) {
  if (button) button.disabled = true;
}
import("./js/radio-discovery.mjs").then(async ({ bindRadioDiscovery }) => {
  await setupReady;
  discoveryPanel = bindRadioDiscovery({
    setupButton: setupScanButton, radiosButton: radiosScanButton,
    setupBox: document.getElementById("setup-rebuild-discovery-status"),
    radiosBox: document.getElementById("device-scan-results"),
    setupHost: () => setupController?.host() || "",
    defaultHost: () => state.systemSettings?.lan_host ||
      (state.setupWizardServer?.host_safe ? state.setupWizardServer.recommended_host : "") || "",
    // The server derives the subnet. A stale browser CIDR would override the selected host.
    scan: host => postJson("/api/devices/scan", { host, timeout: 0.7, save: true }),
    refreshDevices: () => refreshDeviceState({ live: true }),
    refreshInventory: current => setupController?.refreshInventory(current),
    forgetPreview: () => setupController?.forgetPreview(),
    copy: uiCopy, toast: showToast, report: showApiError,
  });
  for (const button of [setupScanButton, radiosScanButton]) {
    if (button) button.disabled = button === setupScanButton && !setupController;
  }
}).catch(error => showApiError(error, uiCopy("Radiosuche nicht geladen", "Radio search unavailable")));

function showNavigationView(button) {
  if (button.dataset.view !== "multiroom" && document.getElementById("view-multiroom").classList.contains("is-active")) multiroom?.leave();
  if (button.dataset.view !== "setup" && document.getElementById("view-setup").classList.contains("is-active")) setupController?.forgetPreview();
  if (button.dataset.view !== "controls" && document.getElementById("view-controls").classList.contains("is-active")) invalidateControlsSelection();
  document.querySelectorAll(".nav-button").forEach((item) => item.classList.remove("is-active"));
  document.querySelectorAll(".view").forEach((view) => view.classList.remove("is-active"));
  button.classList.add("is-active");
  document.getElementById(`view-${button.dataset.view}`).classList.add("is-active");
  document.querySelector(".advanced-nav")?.removeAttribute("open");
  syncBodyScrollLock();
  window.scrollTo({ top: 0, behavior: "instant" });
}

document.querySelectorAll(".nav-button").forEach((button) => {
  button.addEventListener("click", () => {
    showNavigationView(button);
    if (button.dataset.view === "health") loadResearchHealth().catch((error) => showApiError(error, "Status konnte nicht geladen werden"));
    if (button.dataset.view === "device-settings") loadDeviceSettings().catch((error) => showToast(String(error), "error"));
    if (button.dataset.view === "features") loadFeatureStatus().catch((error) => showApiError(error, "Funktionsstatus konnte nicht geladen werden"));
  });
});

document.querySelectorAll("[data-feature-filter]").forEach((button) => {
  button.addEventListener("click", () => {
    state.featureFilter = button.dataset.featureFilter || "all";
    renderFeatureStatus();
  });
});

document.addEventListener("click", (event) => {
  const link = event.target.closest?.("[data-feature-view]");
  if (!link) return;
  event.preventDefault();
  const nav = featureDestination(link.dataset.featureView);
  if (!nav) return renderFeatureStatus();
  nav.click();
  if (link.dataset.featureAnchor) requestAnimationFrame(() => {
    const field = document.getElementById(link.dataset.featureAnchor);
    if (!nav.classList.contains("is-active") || !field?.closest(".view.is-active") || field.closest("[hidden]")) return;
    for (let parent = field.parentElement; parent; parent = parent.parentElement) {
      if (parent.tagName === "DETAILS") parent.open = true;
    }
    if (field.getClientRects().length) {
      field.scrollIntoView({ block: "center" });
      field.focus({ preventScroll: true });
    }
  });
});

document.querySelectorAll(".advanced-nav").forEach((details) => {
  const menu = details.querySelector(":scope > div");
  if (menu && typeof menu.showPopover === "function") menu.setAttribute("popover", "manual");
  details.addEventListener("toggle", () => {
    syncBodyScrollLock();
  });
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeNavigationMenu(true);
});
document.addEventListener("pointerdown", (event) => {
  if (!event.target.closest?.(".advanced-nav")) closeNavigationMenu();
});
window.addEventListener("resize", syncNavigationMenu);
window.visualViewport?.addEventListener("resize", syncNavigationMenu);
window.visualViewport?.addEventListener("scroll", syncNavigationMenu);

document.getElementById("device-form").addEventListener("submit", saveDeviceForm);
document.getElementById("preset-device-select").addEventListener("change", event => {
  if (event.currentTarget.value) delete event.currentTarget.dataset.reselect;
  return loadPresetsForSelectedDevice();
});
document.getElementById("key-device-select")?.addEventListener("change", () => {
  syncSafeStartControl();
  invalidateControlsSelection();
  mainRemote?.refresh();
});
document.querySelectorAll('input[name="button"]').forEach((input) => input.addEventListener("change", renderPresetSlots));

document.getElementById("maintenance-reboot-now")?.addEventListener("click", async () => {
  const deviceId = document.getElementById("maintenance-reboot-device")?.value;
  if (!deviceId || !window.confirm("LAB: Radiozustand sichern und dieses Radio jetzt kontrolliert neu starten?")) return;
  const result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/maintenance-reboot/run`, { confirmation: "REBOOT RADIO" });
  document.getElementById("maintenance-reboot-output").textContent = JSON.stringify(result, null, 2);
});
document.querySelector('input[name="volume"]').addEventListener("input", (event) => document.getElementById("volume-value").textContent = event.target.value);
document.querySelector('input[name="bass"]').addEventListener("input", (event) => document.getElementById("bass-value").textContent = event.target.value);



document.getElementById("rename-device-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const deviceId = form.get("device_id");
  try {
    const result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/rename`, {
      name: form.get("name"),
      dry_run: form.get("dry_run") === "on",
      memory_checked: form.get("memory_checked") === "on",
    });
    document.getElementById("rename-device-output").textContent = JSON.stringify(result, null, 2);
    if (!result.dry_run) await refreshDeviceState({ live: true });
    markRiskPanels();
  } catch (error) {
    document.getElementById("rename-device-output").textContent = String(error);
  }
});


document.getElementById("system-settings-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const formElement = event.currentTarget;
  if (formElement.inert) return;
  const previous = displayedPreferences;
  const current = editablePreferences(formElement);
  const output = document.getElementById("system-settings-output");
  output.textContent = "";
  const modeSwitch = document.getElementById("ui-mode-switch");
  if (modeSwitch) modeSwitch.disabled = true;
  formElement.inert = true;
  setFormBusy(formElement, true, uiCopy("Wird gespeichert…", "Saving…"));
  try {
    const { changedSettings, editsConfirmed } = await import("./js/settings-edits.mjs");
    if (!previous) throw new Error(uiCopy("Einstellungen fehlen", "Settings unavailable"));
    const payload = changedSettings(previous, current);
    const changed = Object.keys(payload).length > 0;
    const result = changed ? await postJson("/api/system/settings", payload) : await getJson("/api/system/settings");
    if (!editsConfirmed(payload, result)) {
      throw new Error(uiCopy("Einstellungen nicht bestätigt", "Settings not confirmed"));
    }
    const hostChanged = result.lan_host !== state.systemSettings?.lan_host;
    state.systemSettings = result;
    // Saving settings is independent of the follow-up server observation.
    // Never invite a second save because only the observation failed.
    if (hostChanged) {
      void detectSetupWizardServer().catch(error =>
        reportPageRequestFailure(error, "Serveradresse nicht bestätigt", "Server address not confirmed"));
    }
    try { state.offlineStatus = await getJson("/api/offline/status"); } catch { state.offlineStatus = null; }
    renderSystemSettings();
    formElement.querySelector('button[type="submit"]').dataset.idleText = i18nT("save_settings");
    output.textContent = changed ? uiCopy("Einstellungen gespeichert.", "Settings saved.")
      : uiCopy("Keine Änderungen. Einstellungen neu eingelesen.", "No changes. Settings refreshed.");
  } catch (error) {
    output.textContent = uiCopy("Speichern nicht bestätigt. Bitte Einstellungen neu laden.",
      "Save not confirmed. Please reload settings.");
    reportPageRequestFailure(error, "Speichern nicht bestätigt. Einstellungen erneut lesen, bevor du es noch einmal versuchst.", "Save not confirmed. Read the settings again before trying again.");
  } finally {
    formElement.inert = false;
    if (modeSwitch) modeSwitch.disabled = false;
    setFormBusy(formElement, false);
  }
});

document.getElementById("ui-mode-switch")?.addEventListener("change", async (event) => {
  const control = event.currentTarget;
  const preferences = document.getElementById("system-settings-form");
  if (control.disabled || preferences?.inert) return;
  const uiMode = control.value;
  control.disabled = true;
  if (preferences) preferences.inert = true;
  try {
    const result = await postJson("/api/system/settings", { ui_mode: uiMode });
    if (result?.ui_mode !== uiMode) throw new Error(uiCopy("Modus nicht bestätigt", "Mode not confirmed"));
    receiveSystemSettings(result, { modeConfirmed: true });
    syncSafeStartControl();
    const name = control.selectedOptions[0].textContent;
    showToast(uiCopy(`${name} aktiviert.`, `${name} enabled.`));
  } catch (error) {
    applyUiPreferences();
    showApiError(error, uiCopy("Modus nicht bestätigt. Bitte neu laden.", "Mode not confirmed. Please reload."));
  } finally {
    if (preferences) preferences.inert = false;
    control.disabled = false;
  }
});

let factoryResetView;
const factoryResetForm = document.getElementById("lab-factory-reset-form");
if (factoryResetForm) {
  factoryResetForm.inert = true;
  factoryResetForm.addEventListener("submit", event => event.preventDefault());
  import("./js/factory-reset.mjs").then(({ bindFactoryReset }) => {
    factoryResetView = bindFactoryReset({
      form: factoryResetForm, devices: () => state.devices, postJson,
      refreshInventory: () => refreshDeviceState({ live: false }),
      uiCopy, showToast, text, escapeHtml, isLeaving: () => pageLeaving,
    });
    factoryResetForm.inert = false;
  }).catch(error => reportPageRequestFailure(error, "Werksreset nicht verfügbar", "Factory reset unavailable"));
}

document.getElementById("online-search-form").addEventListener("submit", event => {
  event.preventDefault();
  if (!stationCatalogue) return stationNotReady();
  return stationCatalogue.searchOnline(new FormData(event.currentTarget).get("q"));
});

document.getElementById("online-station-results").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-online-station]");
  if (!button) return;
  const station = state.onlineStations[Number(button.dataset.onlineStation)];
  if (!station) return;
  const message = document.getElementById("online-station-message");
  button.disabled = true;
  const label = button.textContent;
  button.textContent = uiCopy("Speichern …", "Saving…");
  const current = () => button.isConnected && state.onlineStations[Number(button.dataset.onlineStation)] === station;
  try {
    if (station.compatibility_warning) showToast(station.compatibility_warning, "error");
    // Match the server's trimmed URL when confirming the saved catalogue row.
    const streamUrl = typeof station.stream_url === "string" ? station.stream_url.trim() : "";
    const saved = await stationCatalogue.saveStation({
      name: station.name, stream_url: streamUrl, image_url: station.image_url,
    }, message, current, current);
    if (saved && current()) markRiskPanels();
  } finally {
    button.disabled = false;
    button.textContent = label;
  }
});

bindPreset("preset-profile-form", "submit", "saveProfile");
bindPreset("preset-profile-apply-form", "submit", "applyProfile");
bindPreset("preset-clone-form", "submit", "clone");
bindPreset("download-radio-presets", "click", "download");
bindPreset("preset-form", "submit", "saveSlot");
bindPreset("preset-slot-grid", "click", "slotClick");

document.getElementById("telemetry-probe-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const deviceId = form.get("device_id");
  const result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/telemetry/probe`, {
    endpoint: form.get("endpoint"),
    dry_run: form.get("dry_run") === "on",
  });
  document.getElementById("telemetry-probe-output").textContent = JSON.stringify(result, null, 2);
  markRiskPanels();
});

document.getElementById("radio-log-sources")?.addEventListener("click", async () => {
  const deviceId = document.getElementById("radio-log-device-select")?.value || document.getElementById("telemetry-device-select")?.value;
  if (!deviceId) return;
  const result = await getJson(`/api/devices/${encodeURIComponent(deviceId)}/radio-log/sources`);
  document.getElementById("radio-log-output").textContent = JSON.stringify(result, null, 2);
  markRiskPanels();
});

document.getElementById("radio-log-capture-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const deviceId = form.get("device_id");
  const result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/radio-log/capture`, {
    reason: form.get("reason"),
    include_cli: form.get("include_cli") === "on",
    dry_run: form.get("dry_run") === "on",
  });
  document.getElementById("radio-log-output").textContent = JSON.stringify(result, null, 2);
  if (!result.dry_run) {
    state.telemetry = await getJson("/api/telemetry");
    state.telemetrySummary = await getJson("/api/telemetry/summary");
    renderTelemetry();
  }
  markRiskPanels();
});

document.getElementById("ssh-log-capture-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const deviceId = form.get("device_id");
  const body = {
    username: form.get("username") || "root",
    reason: form.get("reason") || "manual-ssh",
    confirmation: form.get("confirmation") || "",
    dry_run: form.get("dry_run") === "on",
  };
  try {
    const result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/ssh-log/capture`, body);
    document.getElementById("ssh-log-output").textContent = JSON.stringify(result, null, 2);
    if (!result.dry_run) {
      state.telemetry = await getJson("/api/telemetry");
      state.telemetrySummary = await getJson("/api/telemetry/summary");
      renderTelemetry();
    }
    markRiskPanels();
  } catch (error) {
    document.getElementById("ssh-log-output").textContent = String(error);
  }
});

document.getElementById("probe-device-info").addEventListener("click", async () => {
  const form = new FormData(document.getElementById("device-info-form"));
  const deviceId = form.get("device_id");
  const result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/probe-info`, { dry_run: form.get("dry_run") === "on" });
  renderDeviceInfoCleartext(result);
  document.getElementById("device-info-output").textContent = JSON.stringify(result, null, 2);
  if (!result.dry_run) await loadAll();
  markRiskPanels();
});

document.getElementById("load-host-config").addEventListener("click", async () => {
  const deviceId = document.getElementById("device-info-select").value;
  const result = await getJson(`/api/devices/${encodeURIComponent(deviceId)}/host-config`);
  renderDeviceInfoCleartext(result);
  document.getElementById("device-info-output").textContent = JSON.stringify(result, null, 2);
});

document.getElementById("power-action-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const action = event.submitter?.dataset.powerAction;
  const form = new FormData(event.currentTarget);
  const deviceId = form.get("device_id");
  const result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/power/${encodeURIComponent(action)}`, {
    dry_run: form.get("dry_run") === "on",
    confirmation: form.get("confirmation") || "",
  });
  document.getElementById("power-action-output").textContent = JSON.stringify(result, null, 2);
});

document.getElementById("recovery-action-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const action = event.submitter?.dataset.recoveryAction;
  const form = new FormData(event.currentTarget);
  const deviceId = form.get("device_id");
  const device = state.devices.find((item) => item.device_id === deviceId);
  const confirmation = form.get("confirmation");
  const operation = startOperationOverlay(event.submitter?.textContent.trim() || "Recovery", device);
  try {
    const result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/recovery/${encodeURIComponent(action)}`, {
      confirmation,
      dry_run: form.get("dry_run") === "on",
      safe_startup_volume: Number(form.get("safe_startup_volume") || 30),
    });
    document.getElementById("recovery-output").textContent = JSON.stringify(result, null, 2);
    operation.waitForReboot();
  } catch (error) {
    document.getElementById("recovery-output").textContent = String(error);
    operation.fail(error);
  }
});

// Load one isolated settings controller. No probe happens until the user opens
// settings, chooses a radio or explicitly reloads it.
const deviceSettingsController = import("./js/device-settings.js").then(({ createDeviceSettingsController }) =>
  createDeviceSettingsController({
    getJson, postJson, copy: uiCopy, showToast, showApiError,
    devices: () => state.devices,
    refreshDevices: () => refreshDeviceState({ live: false }),
    refreshPresets: () => loadPresetsForSelectedDevice(),
  }),
);
async function loadDeviceSettings() {
  return (await deviceSettingsController).load();
}
function disarmSettingsSelection(select) {
  disarmTarget(select, uiCopy("Bitte Radio auswählen", "Select a radio"));
}

async function openLinkedClockSettings(current = () => true) {
  const prefix = "#device-settings=";
  const hash = window.location.hash;
  if (!hash.startsWith(prefix)) return;
  await deviceViewsReady;
  if (!targetView) return;
  const controller = await deviceSettingsController;
  // A slow application start must not take over a view already in use.
  if (!current() || pageLeaving || hash !== window.location.hash ||
      !document.querySelector('.nav-button.is-active[data-view="dashboard"]')) return;
  let id = "";
  try { id = decodeURIComponent(hash.slice(prefix.length)); } catch { /* malformed link: keep disarmed */ }
  const select = document.getElementById("settings-device-select");
  const radio = id && state.devices.find(d => d.device_id === id && !d.protected);
  const noDisplay = noRadioDisplay(radio, radio?.display_evidence);
  const valid = radio && !noDisplay && Array.from(select.options).some(option => option.value === id && !option.disabled);
  if (valid) {
    delete select.dataset.reselect;
    select.value = id;
  } else disarmSettingsSelection(select);
  renderRadioButtons(select);
  controller.prepare(valid
    ? uiCopy("Für Standby-Uhr und Uhrhelligkeit bitte das Radio neu einlesen.",
      "Reload the radio to adjust the standby clock and clock brightness.")
    : noDisplay ? uiCopy("Dieses Radio hat kein Display. Bitte ein anderes Radio wählen.",
      "This radio has no display. Select a different radio.")
    : uiCopy("Radio nicht verfügbar oder geschützt. Bitte ein Radio auswählen.",
      "Radio unavailable or protected. Select a radio."));
  showNavigationView(document.querySelector('.nav-button[data-view="device-settings"]'));
  applyCapabilityUi();
  (valid ? document.getElementById("reload-device-settings") : select).focus();
}

document.getElementById("settings-device-select")?.addEventListener("change", event => {
  if (event.target.value) delete event.target.dataset.reselect;
  loadDeviceSettings().catch((error) => showApiError(error, "Settings initialization failed"));
});
document.getElementById("reload-device-settings")?.addEventListener("click", () => {
  loadDeviceSettings().catch((error) => showApiError(error, "Settings initialization failed"));
});

document.getElementById("offline-preflight-run")?.addEventListener("click", async (event) => {
  const stationId = document.getElementById("preset-station-select")?.value;
  const output = document.getElementById("offline-preflight-output");
  if (!stationId) return showToast("Bitte zuerst ein Preset und einen Sender auswählen.", "error");
  const runButton = event.currentTarget;
  runButton.disabled = true;
  if (output) output.innerHTML = `<div class="empty">Offline-Abhängigkeiten werden analysiert …</div>`;
  try {
    state.offlinePreflight = await postJson("/api/offline/preflight", { station_id: Number(stationId), probe: Boolean(document.getElementById("offline-preflight-probe")?.checked) });
    renderOfflinePreflight();
  } catch (error) {
    if (output) output.innerHTML = `<div class="event-row status-warning"><strong>Preflight fehlgeschlagen</strong><small>${escapeHtml(error.message)}</small></div>`;
    showApiError(error, "Offline-Preflight fehlgeschlagen");
  } finally {
    runButton.disabled = false;
  }
});


document.getElementById("bass-capabilities-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const result = await postJson(`/api/devices/${encodeURIComponent(form.get("device_id"))}/bass-capabilities`, { dry_run: form.get("dry_run") === "on" });
  document.getElementById("bass-capabilities-output").textContent = JSON.stringify(result, null, 2);
});

document.getElementById("source-name-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const result = await postJson(`/api/devices/${encodeURIComponent(form.get("device_id"))}/sources/name-plan`, { source: form.get("source"), sourceAccount: form.get("sourceAccount"), name: form.get("name") });
  document.getElementById("source-name-output").textContent = JSON.stringify(result, null, 2);
});

// A loaded module alone is not a usable target list. Block native form
// submission even on import failure, and never replay an early click.
for (const form of document.querySelectorAll("#wireless-profile-form, #native-station-add-form")) {
  form.addEventListener("submit", event => event.preventDefault());
  for (const button of form.querySelectorAll("button")) button.disabled = true;
}
let manualRadioFactory, manualRadio;

function coreAvailable() {
  return Boolean(!pageLeaving && state.systemSettings && deviceCatalogLoaded && targetView);
}

// Settings, inventory and the lazy module can arrive in any order. Mount
// exactly once, without replaying submissions made before a target existed.
function syncCoreView() {
  const ready = coreAvailable();
  document.body.dataset.coreReady = String(ready);
  if (ready && manualRadioFactory && !manualRadio) {
    manualRadio = manualRadioFactory({
      getJson, postJson, copy: uiCopy, showApiError, devices: () => state.devices,
      available: () => coreAvailable() && document.body.classList.contains("lab-mode")
        && document.getElementById("first-run-warning")?.hidden !== false,
    });
  }
  manualRadio?.refresh();
}

import("./js/manual-radio.js").then(({ createManualRadioController }) => {
  manualRadioFactory = createManualRadioController;
  syncCoreView();
}).catch(error => reportPageRequestFailure(error, "Manuelle Bedienung nicht verfügbar", "Manual commands unavailable"));

document.getElementById("station-search")?.addEventListener("input", (event) => {
  state.stationFilter = event.target.value;
  renderStations();
});

document.getElementById("native-station-search-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const result = await postJson(`/api/devices/${encodeURIComponent(form.get("device_id"))}/station/search-native`, { source: form.get("source"), sourceAccount: form.get("sourceAccount"), query: form.get("query"), dry_run: form.get("dry_run") === "on" });
  document.getElementById("native-station-output").textContent = JSON.stringify(result, null, 2);
});

function bindStationEntry(id, status, quick) {
  document.getElementById(id)?.addEventListener("submit", async event => {
    event.preventDefault();
    if (!stationCatalogue) return stationNotReady();
    const form = event.currentTarget;
    if (quick && event.submitter && event.submitter.id !== "quick-station-add") return;
    if (form.getAttribute("aria-busy") === "true") return;
    const message = document.getElementById(status);
    const draft = () => Object.fromEntries([...new FormData(form)].map(([key, value]) => [key, value.trim()]));
    const data = draft();
    if (!data.name || !/^https?:\/\//i.test(data.stream_url) || !URL.canParse(data.stream_url)) {
      message.textContent = uiCopy("Bitte Sendername und gültige HTTP-/HTTPS-Adresse eingeben.",
        "Enter a station name and a valid HTTP or HTTPS address.");
      return;
    }
    const original = JSON.stringify(data);
    const unchanged = () => original === JSON.stringify(draft());
    const device = document.getElementById("station-play-device");
    const deviceId = !quick && device?.value;
    form.setAttribute("aria-busy", "true");
    setFormBusy(form, true, uiCopy("Speichern …", "Saving…"));
    try {
      const created = await stationCatalogue.saveStation(data, message, quick ? unchanged : null);
      if (!created) return;
      markRiskPanels();
      if (!unchanged()) return;
      form.reset();
      if (deviceId && device.value === deviceId) await playStation(created.id, true);
    } finally {
      form.removeAttribute("aria-busy");
      setFormBusy(form, false);
    }
  });
}

bindStationEntry("station-form", "station-save-status", false);
bindStationEntry("quick-station-form", "quick-station-message", true);

document.getElementById("station-upload-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const formElement = event.currentTarget;
  const status = document.getElementById("station-upload-status");
  if (formElement.getAttribute("aria-busy") === "true") return;
  const form = new FormData(formElement);
  const name = form.get("name").trim();
  if (!name) {
    status.textContent = uiCopy("Bitte einen Sendernamen eingeben.", "Enter a station name.");
    return;
  }
  formElement.setAttribute("aria-busy", "true");
  setFormBusy(formElement, true, uiCopy("Lädt hoch …", "Uploading…"));
  status.textContent = uiCopy("Audiodatei wird hochgeladen …", "Uploading audio file…");
  let uploaded = false;
  try {
    const response = await (window.BasswiesnAuth?.fetch || window.fetch)(`/api/stations/upload?name=${encodeURIComponent(name)}`, { method: "POST", body: form });
    const rejected = {
      413: uiCopy("Die Datei ist zu groß.", "The file is too large."),
      415: uiCopy("Dieses Audioformat wird nicht unterstützt.", "This audio format is not supported."),
      507: uiCopy("Nicht genügend Speicher für die Audiodatei.", "Not enough storage for the audio file."),
    };
    if (rejected[response.status]) {
      status.textContent = rejected[response.status];
      return;
    }
    if (!response.ok) throw new Error("upload_unconfirmed");
    const result = await response.json();
    if (!Number.isSafeInteger(result?.id) || result.id <= 0 || result.name !== name) throw new Error("upload_unconfirmed");
    uploaded = true;
    // Keep a new file the user selected while this upload was in flight.
    if (formElement.elements.file.files[0] === form.get("file") && formElement.elements.namedItem("name").value.trim() === name) {
      formElement.reset();
    }
    await refreshStations();
    if (!state.stations.some(item => item.id === result.id && item.name === name)) throw new Error("catalog_unconfirmed");
    status.textContent = uiCopy("Hochgeladen und in der Senderliste bestätigt.", "Uploaded and confirmed in the station list.");
  } catch {
    status.textContent = uploaded
      ? uiCopy("Hochgeladen. Senderliste neu laden, nicht erneut hochladen.", "Uploaded. Refresh the station list; do not upload again.")
      : uiCopy("Upload nicht bestätigt. Bitte zuerst die Senderliste neu laden.", "Upload not confirmed. Refresh the station list first.");
  } finally {
    formElement.removeAttribute("aria-busy");
    setFormBusy(formElement, false);
  }
});

async function playStation(...args) {
  if (!stationStart) return stationNotReady();
  return stationStart.playStation(...args);
}

document.getElementById("station-play-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  await playStation(form.get("station_id"), form.get("dry_run") === "on",
    form.get("reserve") ? document.getElementById("station-reserve").selectedOptions[0] : null, true);
});

document.getElementById("stations-table")?.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-play-station]");
  if (!button) return;
  const dryRun = new FormData(document.getElementById("station-play-form")).get("dry_run") === "on";
  await playStation(button.dataset.playStation, dryRun);
});



const batteryPatchForm = document.getElementById("battery-patch-form");
let batteryPatchView;
if (batteryPatchForm) {
  // Keep the form inert until its target and confirmation checks are bound.
  batteryPatchForm.addEventListener("submit", event => event.preventDefault());
  batteryPatchForm.inert = true;
  import("./js/battery-patch-view.mjs").then(({ bindBatteryPatch }) => {
    batteryPatchView = bindBatteryPatch({
      form: batteryPatchForm, devices: () => state.devices, getJson, postJson, uiCopy, showApiError,
    });
    batteryPatchForm.inert = false;
  }).catch(error => reportPageRequestFailure(error, "Akkudiagnose nicht verfügbar", "Battery diagnostics unavailable"));
}

const multiroomRoot = document.getElementById("view-multiroom");
multiroomRoot.inert = true;
const multiroomReady = import("./js/multiroom-controller.mjs").then(({ mountMultiroom }) => {
  multiroom = mountMultiroom({
    document, events: window, state, uiCopy, text, escapeHtml, stationName, statusPill, deviceName,
    getJson, postJson, deleteJson, showToast, setFormBusy, renderRadioButtons,
    confirm: message => window.confirm(message), isLeaving: () => pageLeaving, selectedDeviceId,
    play: (id, shortcut) => playStation(id, false, null, false, shortcut),
    invalidateZoneRemotes: ids => mainRemote?.zoneChanged(ids),
  });
  multiroomRoot.inert = false;
  return multiroom;
}).catch(error => reportPageRequestFailure(error, "Multiroom nicht verfügbar", "Multiroom unavailable"));

// A missing optional LAB panel must not disable ordinary grouping.
Promise.all([multiroomReady, import("./js/room-favorites.mjs")])
  .then(([controller, { mountRoomFavorites }]) => controller?.bindFavorites(mountRoomFavorites))
  .catch(error => reportPageRequestFailure(error, "Raumfavoriten nicht verfügbar", "Room favorites unavailable"));


document.getElementById("media-server-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const deviceId = form.get("device_id");
  const result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/media/list-servers`, { dry_run: form.get("dry_run") === "on" });
  document.getElementById("media-server-output").textContent = JSON.stringify(result, null, 2);
});

document.getElementById("media-local-browser")?.addEventListener("change", (event) => {
  const first = event.target.files?.[0];
  const uriInput = document.querySelector('#media-playlist-form input[name="uri"]');
  if (first && uriInput) uriInput.value = first.webkitRelativePath || first.name;
});

document.getElementById("media-playlist-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const formElement = event.currentTarget;
  const result = await postJson("/api/media-playlists", Object.fromEntries(new FormData(formElement).entries()));
  document.getElementById("media-server-output").textContent = JSON.stringify(result, null, 2);
  formElement?.reset?.();
  state.mediaPlaylists = await getJson("/api/media-playlists");
  renderMediaLibrary();
});

document.getElementById("clear-media-playlists")?.addEventListener("click", async () => {
  if (!window.confirm("Alle gespeicherten Medien-Sammlungen entfernen?")) return;
  const result = await deleteJson("/api/media-playlists");
  state.mediaPlaylists = [];
  renderMediaLibrary();
  showToast(`${result.deleted} Sammlung(en) entfernt.`);
});

document.getElementById("backup-plan-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const deviceId = form.get("device_id");
  const result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/backup/plan`, {});
  document.getElementById("backup-plan-output").textContent = JSON.stringify(result, null, 2);
});

document.getElementById("reference-create-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const deviceId = form.get("device_id");
  const result = await postJson(`/api/reference-setups/from-device/${encodeURIComponent(deviceId)}`, { name: form.get("name"), notes: form.get("notes") });
  document.getElementById("backup-reference-output").textContent = JSON.stringify(result, null, 2);
  state.referenceSetups = await getJson("/api/reference-setups");
  renderReferenceSetups();
});

document.getElementById("reference-apply-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const result = await postJson(`/api/reference-setups/${encodeURIComponent(form.get("setup_id"))}/apply/${encodeURIComponent(form.get("device_id"))}`, { dry_run: form.get("dry_run") === "on", memory_checked: form.get("memory_checked") === "on" });
  document.getElementById("backup-reference-output").textContent = JSON.stringify(result, null, 2);
});

document.getElementById("telnet-capabilities-load")?.addEventListener("click", async () => {
  const deviceId = document.getElementById("telnet-device-select")?.value;
  if (!deviceId) return;
  const result = await getJson(`/api/devices/${encodeURIComponent(deviceId)}/telnet/capabilities`);
  document.getElementById("telnet-output").textContent = JSON.stringify(result, null, 2);
});

document.getElementById("telnet-reboot-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const deviceId = form.get("device_id");
  if (!window.confirm("Telnet ist unverschlüsselt und startet das Radio neu. Fortfahren?")) return;
  const result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/telnet/reboot`, { confirmation: form.get("confirmation") || "" });
  document.getElementById("telnet-output").textContent = JSON.stringify(result, null, 2);
  document.getElementById("telnet-job-output").textContent = JSON.stringify(result, null, 2);
});

document.getElementById("standby-clock-status")?.addEventListener("click", async () => {
  const deviceId = document.getElementById("standby-clock-device-select")?.value;
  if (!deviceId) return;
  const result = await getJson(`/api/devices/${encodeURIComponent(deviceId)}/standby-clock/status`);
  document.getElementById("standby-clock-output").textContent = JSON.stringify(result, null, 2);
});

document.getElementById("standby-clock-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const deviceId = form.get("device_id");
  if (!window.confirm("Standby-Uhr-Recovery schreibt /clockDisplay und prüft danach den Status. Fortfahren?")) return;
  const result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/standby-clock/restore`, {
    confirmation: form.get("confirmation") || "",
    timezone: form.get("timezone") || "Europe/Berlin",
  });
  document.getElementById("standby-clock-output").textContent = JSON.stringify(result, null, 2);
  document.getElementById("telnet-job-output").textContent = JSON.stringify(result, null, 2);
});

let controlsModule;
let mainRemote;
let startPreference;
let syncEveningLimit;
const pendingControlReads = new Set();

function invalidateControlsSelection(targetChanged = false) {
  if (mainRemote) return mainRemote.invalidate(targetChanged);
  const target = document.getElementById("key-device-select").value;
  if (targetChanged && target) pendingControlReads.add(target);
}

function updateControlsAvailability() {
  if (mainRemote) return mainRemote.updateAvailability();
  // Inventory and command grids can be rebuilt while the module is loading.
  document.querySelectorAll("#view-controls button, #view-controls input, #view-controls select")
    .forEach(node => { node.disabled = true; });
}

function sendKeyCommand(key) {
  return mainRemote?.sendKeyCommand(key);
}

updateControlsAvailability();
Promise.all([import("./js/control-state.mjs"), import("./js/main-remote.mjs")])
  .then(([module, { mountMainRemote }]) => {
    controlsModule = module;
    mainRemote = mountMainRemote({
      devices: () => state.devices, isLeaving: () => pageLeaving, refreshReachability,
      catalogue: () => ({ presetOwner: state.presetOwner, presets: state.presets,
        presetStatus: state.presetStatus, stations: state.stations }),
      suggestedStartVolume: () => state.systemSettings?.safe_startup_volume,
      isGerman: () => state.systemSettings?.web_language === "de",
      stationStartVolume, uiCopy, text, getJson, postJson, requireReadFor: pendingControlReads,
    });
    pendingControlReads.clear();
    ({ startPreference, syncEveningLimit } = mainRemote);
  })
  .catch(error => reportPageRequestFailure(error, "Fernbedienung nicht verfügbar", "Remote unavailable"));

document.getElementById("key-command-form")?.addEventListener("submit", event => event.preventDefault());
document.getElementById("view-devices")?.addEventListener("click", async event => {
  const button = event.target.closest("[data-check-readiness]");
  if (!button || button.disabled) return;
  button.disabled = true;
  const message = button.closest("details").querySelector("[data-readiness-message]");
  message.textContent = uiCopy("Identität und Status werden gelesen …", "Reading identity and status …");
  try {
    const value = await postJson(`/api/devices/${encodeURIComponent(button.dataset.checkReadiness)}/diagnostics/readiness`, {confirm_read_only: true});
    state.deviceStatuses = state.deviceStatuses.filter(item => item.device_id !== value.device_id).concat(value);
    renderDevices();
    document.querySelectorAll("[data-check-readiness]").forEach(node => { if (node.dataset.checkReadiness === value.device_id) node.closest("details").open = true; });
  } catch {
    message.textContent = uiCopy("Prüfung nicht bestätigt. Es wurde nichts aktiviert oder geändert.", "Check not confirmed. Nothing was enabled or changed.");
  } finally { button.disabled = false; }
});
document.getElementById("controls-multiroom")?.addEventListener("click", () => {
  if (!mainRemote || mainRemote.isBusy()) return;
  multiroom?.openFromRemote(document.getElementById("key-device-select").value);
});

document.getElementById("display-settings-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const deviceId = form.get("device_id");
  const action = event.submitter?.dataset.displayAction || "save";
  const payload = {
    mode: form.get("mode"),
    include_date: form.get("include_date") === "on",
    probe: form.get("probe") === "on",
    station_id: form.get("station_id") || null,
    dry_run: form.get("dry_run") === "on",
  };
  let result;
  if (action === "preview") {
    result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/display/metadata-preview`, payload);
  } else if (action === "direct_select") {
    result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/display/direct-select`, payload);
  } else {
    result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/display/settings`, { mode: payload.mode });
  }
  document.getElementById("display-output").textContent = JSON.stringify(result, null, 2);
});



document.getElementById("display-recovery-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const result = await postJson(`/api/devices/${encodeURIComponent(form.get("device_id"))}/display-recovery/plan`, { mode: form.get("mode"), minutes: form.get("minutes"), cleanup_required: form.get("cleanup_required") === "on" });
  document.getElementById("display-output").textContent = JSON.stringify(result, null, 2);
});

document.getElementById("telemetry-debug-toggle")?.addEventListener("change", renderTelemetry);
function downloadDiagnosticFile(url, filename) {
  // A location change fires beforeunload even for attachments, leaving this
  // dashboard suspended without a matching pageshow. Keep downloads native.
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
}
document.getElementById("download-support-bundle")?.addEventListener("click", () => {
  downloadDiagnosticFile("/api/support-bundle", "support_bundle.zip");
});

document.addEventListener("click", async (event) => {
  const button = event.target.closest("button");
  const id = button?.id;
  if (!button) return;
  const deviceId = selectedDeviceId();
  try {
    if (id === "preset-checker-refresh") {
      await loadPresetsForSelectedDevice(true);
    } else if (id === "update-check") {
      if (button.disabled) return;
      const output = document.getElementById("update-status");
      const releaseLink = document.getElementById("official-release-link");
      releaseLink.hidden = true;
      releaseLink.removeAttribute("href");
      output.textContent = i18nT("loading");
      button.disabled = true;
      try {
        const result = await postJson("/api/update/official/check", {});
        window.dispatchEvent(new CustomEvent("basswiesn:official-release", { detail: result }));
        const messages = {
          update_available: uiCopy("Eine neuere Version ist verfügbar.", "A newer version is available."),
          up_to_date: uiCopy("Keine neuere stabile Version verfügbar.", "No newer stable version is available."),
          local_version_unknown: uiCopy("Die lokale Entwicklungsversion ist nicht vergleichbar.", "The local development version cannot be compared."),
          blocked_by_offline_mode: uiCopy("Die Prüfung ist im strikten Offline-Modus gesperrt.", "The check is blocked in strict offline mode."),
          rate_limited: uiCopy("GitHub begrenzt gerade die Anfragen. Bitte später erneut versuchen.", "GitHub is rate-limiting requests. Please try again later.")
        };
        output.textContent = `${messages[result.status] || uiCopy("Updateprüfung fehlgeschlagen. Bitte später erneut versuchen.", "Update check failed. Please try again later.")}${result.remote_version ? ` (${result.remote_version})` : ""}`;
        if (/^https:\/\/github\.com\/Zimbo88\/BASSWIESN\/releases\/tag\/v\d+\.\d+\.\d+$/.test(result.release_url || "")) {
          releaseLink.href = result.release_url;
          releaseLink.textContent = uiCopy("Veröffentlichung auf GitHub öffnen", "Open release on GitHub");
          releaseLink.hidden = false;
        }
      } finally { button.disabled = false; }
    }
  } catch (error) {
    const output = id?.startsWith("preset-checker") ? document.getElementById("preset-checker-message") : id === "update-check" ? document.getElementById("update-status") : document.getElementById("provider-status-message");
    if (output) output.textContent = `${error.message} Nächster Schritt: Radio/Netzwerk prüfen oder Support Bundle laden.`;
    showApiError(error, "Status/Aktion fehlgeschlagen");
  }
});

function updateClock() {
  if (document.hidden) return;
  const now = new Date();
  const date = document.getElementById("clock-date");
  const time = document.getElementById("clock-time");
  const language = state.systemSettings?.web_language || document.documentElement.lang;
  const locale = Object.hasOwn(window.BasswiesnI18n?.catalogs || {}, language) ? language : "en-GB";
  if (date) {
    const formatted = now.toLocaleDateString(locale, { weekday: "short", day: "2-digit", month: "2-digit", year: "numeric" });
    if (date.textContent !== formatted) date.textContent = formatted;
  }
  if (time) {
    const formatted = now.toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });
    if (time.textContent !== formatted) time.textContent = formatted;
  }
}
document.addEventListener("visibilitychange", updateClock);
setInterval(updateClock, 1000);
updateServerIdentity();
updateClock();

const labDetails = {
  envswitch: {
    title: "envswitch / boseurls",
    body: `Status: instruction/plan only. Not executed automatically.

Purpose: sync the runtime Marge and update URL layer after SDK XML changes.

Guard rails:
- backup first
- memory check first
- validate host and port before command construction
- use old POSIX-safe commands only
- capture current getpdo CurrentSystemConfiguration first
- reboot or verify /info after change`,
  },
  telnet: {
    title: "CLI 17000",
    body: `Status: instruction/plan only. Not executed automatically.

Purpose: diagnostics, recovery path and expert-only SSH preparation.

Known useful checks:
- getpdo CurrentSystemConfiguration
- sys reboot
- sys configuration bmxRegistryUrl ...
- envswitch boseurls set ...

Portable FW 27.x finding:
- the normal setup uses the confirmed HTTP/CLI path and does not require SSH
- BASSWIESN detects port 17000 read-only and shows the strategy
- BASSWIESN does not run shell-injection or auto-enable SSH from the normal setup flow

Normal setup should not depend on CLI 17000 when HTTP/XML APIs are enough.`,
  },
  persistence: {
    title: "Persistence scan",
    body: `Status: instruction/plan only. Read-only until backup exists.

Focus paths:
- /mnt/nv/BoseApp-Persistence/1/SystemConfigurationDB.xml
- /mnt/nv/BoseApp-Persistence/1/Marge.xml
- /mnt/nv/BoseApp-Persistence/1/Sources.xml
- /mnt/nv/BoseApp-Persistence/1/Presets.xml

Use old embedded-Linux-safe commands: sh, cat, ls, du, df, grep, sed, awk. Avoid modern shell features.`,
  },
  airplay: {
    title: "AirPlay notes",
    body: `Status: research notes only.

AirPlay and AirPlay2 findings stay in Lab because capability flags and multiroom behavior differ by firmware/model.

No automatic AirPlay patch belongs in the normal setup flow.`,
  },
};

document.querySelectorAll(".lab-item").forEach((button) => {
  button.addEventListener("click", () => {
    const item = labDetails[button.dataset.lab];
    document.querySelectorAll(".lab-item").forEach((node) => node.classList.remove("is-active"));
    button.classList.add("is-active");
    document.getElementById("lab-title").textContent = item.title;
    document.getElementById("lab-detail").textContent = item.body;
  });
});

const focusedRefresh = {
  "reload-stations": ["stations", updateStations],
  "reload-devices": ["devices", read => updateDeviceState(read, true)],
  "reload-features": ["features", loadFeatureStatus],
  "reload-schedules": ["schedules", updateSchedules],
  "reload-telemetry": ["telemetry", updateTelemetry],
};

async function refreshAll(event) {
  const button = event?.currentTarget;
  const original = button?.textContent;
  if (button) {
    button.disabled = true;
    button.textContent = uiCopy("Wird aktualisiert…", "Refreshing…");
  }
  try {
    const scoped = focusedRefresh[button?.id];
    let complete;
    if (scoped) {
      const [section, update] = scoped;
      const read = (await overviewReady).begin(section);
      await update(read);
      if (!read.current()) return;
      complete = read.complete();
    } else {
      complete = await loadAll({ live: button?.id === "refresh-all" || button?.id === "setup-refresh" });
    }
    if (complete === null || pageLeaving) return;
    if (complete) showToast(uiCopy("Daten wurden aktualisiert.", "Data refreshed."));
    else showToast(uiCopy("Aktualisierung unvollständig. Bitte erneut prüfen.", "Refresh incomplete. Please check again."), "error");
  } catch (error) {
    reportPageRequestFailure(error, "Aktualisierung fehlgeschlagen", "Refresh failed");
  } finally {
    if (button) {
      button.disabled = false;
      button.textContent = original;
    }
  }
}

document.getElementById("reload-health")?.addEventListener("click", refreshSystemHealth);
[...Object.keys(focusedRefresh), "refresh-all", "reload-preset-data", "reload-debug", "setup-refresh", "reload-multiroom", "reload-system-settings", "reload-media", "reload-backup", "reload-display"].forEach((id) => {
  const button = document.getElementById(id);
  if (button) button.addEventListener("click", refreshAll);
});

document.getElementById("clear-runtime-logs")?.addEventListener("click", async () => {
  if (!window.confirm("Laufzeitprotokolle wirklich leeren? Radio-Sicherungen bleiben erhalten.")) return;
  const result = await postJson("/api/maintenance/clear-logs", { confirmation: "YES" });
  document.getElementById("maintenance-message").textContent = `${result.request_logs + result.telemetry_logs} Protokolle entfernt. Sicherungen wurden behalten.`;
  await refreshAll();
});

document.getElementById("clear-test-devices")?.addEventListener("click", async () => {
  if (!window.confirm("Alle erkannten Testgeräte und deren Testdaten entfernen?")) return;
  const result = await postJson("/api/maintenance/clear-test-devices", { confirmation: "YES" });
  document.getElementById("maintenance-message").textContent = `${result.removed_count} Testgeräte entfernt.`;
  await refreshAll();
});

document.addEventListener("click", (event) => {
  const check = event.target?.closest?.("[data-check-device]");
  if (check) {
    event.preventDefault();
    refreshDeviceState({ live: true }).then(complete => {
      if (complete) showToast(uiCopy("Radiostatus geprüft.", "Radio status checked."));
      else showToast(uiCopy("Radiostatus unvollständig.", "Radio status incomplete."), "error");
    }).catch(error => reportPageRequestFailure(error, "Prüfung fehlgeschlagen", "Check failed"));
    return;
  }
  const remove = event.target?.closest?.("[data-remove-device]");
  if (remove) {
    event.preventDefault();
    const deviceId = remove.dataset.removeDevice;
    const device = state.devices.find((item) => item.device_id === deviceId);
    const confirmation = window.prompt(uiCopy(
      `${text(device?.name, deviceId)} nur lokal aus BASSWIESN entfernen? Am Radio wird nichts geändert.\n\nZum Bestätigen YES eingeben.`,
      `Remove ${text(device?.name, deviceId)} only from BASSWIESN? Nothing will be changed on the radio.\n\nEnter YES to confirm.`,
    ));
    if (!confirmation || confirmation.toLowerCase() !== "yes") return;
    (window.BasswiesnAuth?.fetch || window.fetch)(`/api/devices/${encodeURIComponent(deviceId)}`, {
      method: "DELETE",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirmation: "YES" }),
    })
      .then(async (response) => {
        if (!response.ok) throw new Error(await response.text());
        return response.json();
      })
      .then(async () => {
        await refreshDeviceState({ live: false });
        showToast(uiCopy("Radio wurde lokal entfernt.", "Radio was removed locally."));
      })
      .catch((error) => showApiError(error, uiCopy("Radio konnte nicht entfernt werden", "Radio could not be removed")));
    return;
  }
  const view = event.target.closest?.("[data-view-jump]")?.dataset.viewJump;
  if (view) document.querySelector(`.nav-button[data-view="${CSS.escape(view)}"]`)?.click();
});


document.addEventListener("change", (event) => {
  if (event.target?.id === "telemetry-range") {
    overviewReady.then(({ begin }) => updateTelemetry(begin("telemetry")))
      .catch(error => reportPageRequestFailure(error, "Diagnose nicht verfügbar", "Diagnostics unavailable"));
  }
});

document.addEventListener("click", (event) => {
  const id = event.target?.id;
  if (!["download-telemetry-json", "download-telemetry-csv", "download-telemetry-report"].includes(id)) return;
  const range = encodeURIComponent(document.getElementById("telemetry-range")?.value || "24h");
  if (id === "download-telemetry-report") {
    downloadDiagnosticFile(`/api/diagnostics/telemetry/report?range=${range}`, "basswiesn-telemetry.html");
  } else {
    const format = id === "download-telemetry-json" ? "json" : "csv";
    downloadDiagnosticFile(`/api/diagnostics/telemetry/export?format=${format}&range=${range}`, `basswiesn-telemetry.${format}`);
  }
});

function maybeShowFirstRunWarning() {
  const modal = document.getElementById("first-run-warning");
  const read = document.getElementById("first-run-warning-read");
  const ack = document.getElementById("first-run-warning-ack");
  if (!modal || !read || !ack || !state.systemSettings) return;
  const never = document.getElementById("first-run-warning-never");
  if (state.systemSettings.first_run_warning_required !== "true" || state.systemSettings.show_startup_warning === "false") return;
  const errorNote = document.getElementById("first-run-warning-error");
  if (modal.open) return;
  modal.hidden = false;
  syncBodyScrollLock();
  modal.addEventListener("cancel", event => event.preventDefault());
  modal.showModal();
  document.getElementById("first-run-warning-title").focus();
  read.addEventListener("change", () => { ack.disabled = !read.checked; });
  ack.addEventListener("click", async () => {
    if (!read.checked || ack.disabled || !modal.open) return;
    if (never?.checked) {
      ack.disabled = never.disabled = read.disabled = true;
      errorNote.hidden = true;
      try {
        const result = await postJson("/api/system/warnings/ack", {});
        if (result?.first_run_warning_required !== "false") throw new Error("Unconfirmed preference");
        state.systemSettings.first_run_warning_required = "false";
      } catch {
        // Never repeat an uncertain POST. The warning can still be acknowledged
        // for this visit without changing any saved preferences.
        errorNote.textContent = uiCopy(
          "Speichern nicht bestätigt. Zweites Häkchen entfernen und nur für diesen Besuch bestätigen.",
          "Save not confirmed. Clear the second checkbox to continue for this visit only.");
        errorNote.hidden = false;
        ack.disabled = never.disabled = read.disabled = false;
        // The recovery instruction appears below the checkbox. Focusing
        // an already visible checkbox alone can leave that text clipped.
        errorNote.scrollIntoView({ block: "center" });
        never.focus();
        return;
      }
    }
    modal.close();
    modal.hidden = true;
    syncBodyScrollLock();
    renderSystemSettings();
  });
}

function initPageHelp() { window.BasswiesnHelp?.install(); }

function simplifyActionForms() {
  // End-user pages execute the selected action directly.  Backend guards,
  // explicit danger confirmations and verification remain active internally.
  document.querySelectorAll('input[name="dry_run"]').forEach((input) => {
    // A schedule stores this choice for future runs. Keep it visible.
    if (input.form === alarmForm || input === stationPreview) return;
    // These LAB commands may disconnect a radio or start audio. Never inherit
    // the everyday-control default, including when their module loads later.
    input.checked = Boolean(input.closest("#native-station-add-form, #wireless-profile-form"));
    const label = input.closest("label");
    if (label) label.hidden = input.checked === false;
  });
  document.querySelectorAll('input[name="memory_checked"]').forEach((input) => {
    if (input.form === batteryPatchForm) {
      input.checked = false;
      input.autocomplete = "off";
      input.closest("label").hidden = false;
      return;
    }
    input.checked = true;
    const label = input.closest("label");
    if (label) label.hidden = true;
  });
}

ensureIntegratedPanels();
import("./js/provider-status.mjs")
  .then(({ createProviderStatus }) => {
    providerPanel = createProviderStatus({
      getJson, uiCopy, capabilities: id => state.deviceCapabilities.find(item => item.device_id === id),
    });
  })
  .catch(error => showApiError(error, uiCopy("Providerstatus nicht verfügbar", "Provider status unavailable")));
const storageMonitorReady = import("./js/storage-monitor.mjs")
  .then(({ createStorageMonitor }) => createStorageMonitor({ getJson, postJson, uiCopy }))
  .catch(error => showApiError(error, uiCopy("Speicheranzeige nicht verfügbar", "Storage monitor unavailable")));
initPageHelp();
simplifyActionForms();
markRiskPanels();
const localDiagnosticsReady = import("./js/local-diagnostics.mjs")
  .then(({ bindLocalDiagnostics }) => bindLocalDiagnostics({ getJson, postJson, uiCopy, showToast, showApiError }))
  .catch(error => showApiError(error, uiCopy("Lokale Diagnose nicht verfügbar", "Local diagnostics unavailable")));
const backupButton = document.getElementById("local-backup-create");
if (backupButton) {
  backupButton.disabled = true;
  import("./js/server-backup.mjs")
    .then(({ bindLocalBackup }) => {
      bindLocalBackup(backupButton, { postJson, uiCopy });
      backupButton.disabled = false;
    })
    .catch(error => showApiError(error, uiCopy("Sicherung nicht verfügbar", "Backup unavailable")));
}
// A newer full refresh takes over startup; an aborted first batch cannot
// mark its successor ready or refocus a view the user has already left.
async function finishInitialView(overview) {
  if (pageLeaving || !overview.current() || document.body.dataset.initialViewReady === "true") return;
  await openLinkedClockSettings(overview.current);
  if (pageLeaving || !overview.current()) return;
  markRiskPanels();
  document.body.dataset.initialViewReady = "true";
  localDiagnosticsReady.then(panel => panel?.loadInitial()).catch(() => {});
}
loadAll().catch(error => reportPageRequestFailure(error, "Oberfläche konnte nicht vollständig geladen werden.", "The interface could not be loaded completely."));
document.addEventListener("visibilitychange", () => {
  if (document.hidden) dashboardHealth?.cancelServiceStatus();
});
window.setInterval(() => {
  refreshServiceStatus({ passive: true }).catch(error => reportPageRequestFailure(error, "Dienststatus nicht bestätigt.", "Service status not confirmed."));
}, 30_000);
