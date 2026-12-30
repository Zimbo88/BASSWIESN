import { mountProviderObservation } from "./provider-observation.mjs";

/** Show only observations for the currently selected room. No passive refresh. */
export function createProviderStatus({ getJson, uiCopy, capabilities }) {
  const select = document.getElementById("telemetry-device-select");
  const load = document.getElementById("provider-status-load");
  const message = document.getElementById("provider-status-message");
  const grid = document.getElementById("provider-status-grid");
  const runtime = document.getElementById("runtime-state-output");
  const features = document.getElementById("capability-state-output");
  mountProviderObservation(grid, getJson, uiCopy);
  const priority = new Set(["LOCAL_INTERNET_RADIO", "TUNEIN", "RADIO_BROWSER", "PANDORA", "SPOTIFY", "DEEZER", "AMAZON"]);
  let pending;
  let phase = "idle";
  let rows = [];
  let owner = "";

  function reset() {
    pending?.abort();
    pending = null;
    owner = select.value;
    phase = "idle";
    rows = [];
    load.disabled = !select.value;
    render();
  }

  // Language preferences can arrive after this panel mounts. Refresh only
  // local labels; do not invalidate, resubmit or translate a radio readback.
  function render() {
    if (owner !== select.value) return reset();
    grid.replaceChildren();
    if (phase === "loaded") {
      rows.forEach(card);
      message.textContent = select.selectedOptions[0].text + " · " + uiCopy(
        "Dienst und Quelle getrennt geprüft. Kein Tontest.", "Separate service and source checks. Audio not tested.");
      return;
    }
    runtime.textContent = features.textContent = uiCopy("Noch nicht geladen.", "Not loaded yet.");
    if (phase === "loading") message.textContent = uiCopy("Status wird gelesen …", "Reading status …");
    else if (phase === "mismatch") message.textContent = uiCopy("Keine passende Antwort für dieses Radio.", "No matching response for this radio.");
    else if (phase === "failed") message.textContent = uiCopy(
      "Status nicht lesbar. Bitte Verbindung prüfen.", "Cannot read status. Check the connection.");
    else message.textContent = select.value
      ? uiCopy("Nur auf Klick lesen: ", "Read on request only: ") + select.selectedOptions[0].text
      : uiCopy("Bitte zuerst ein Radio wählen.", "Select a radio first.");
  }

  function append(parent, tag, text, cls = "") {
    const node = document.createElement(tag);
    node.className = cls;
    node.textContent = text;
    parent.append(node);
    return node;
  }

  function flag(parent, label, value) {
    const result = value === true ? uiCopy("Ja", "Yes") : value === false
      ? uiCopy("Nein", "No") : uiCopy("Unbekannt", "Unknown");
    const tone = value === true ? "status-ok" : value === false ? "status-warning" : "";
    append(parent, "span", label + ": " + result, "status-pill " + tone);
  }

  function card(item) {
    const article = append(grid, "article", "", "provider-card");
    const header = append(article, "header", "");
    append(header, "strong", item.name);
    if (item.provider_id != null) append(header, "code", "ID " + item.provider_id);
    const signals = append(article, "div", "");
    flag(signals, uiCopy("Dienst verfügbar", "Service available"), item.service_available);
    flag(signals, uiCopy("Quelle bereit", "Source ready"), item.source_available);
    flag(signals, uiCopy("Beides bestätigt", "Both ready"), item.ready);
    flag(signals, uiCopy("Quelle gelistet", "Source listed"), item.visible_in_sources);
    if (item.auth_model) append(article, "small", "Auth: " + item.auth_model);
  }

  load.addEventListener("click", async () => {
    reset();
    const room = select.value;
    if (!room) return;
    const controller = new AbortController();
    pending = controller;
    const current = () => controller === pending && select.value === room;
    load.disabled = true;
    phase = "loading";
    render();
    try {
      const data = await getJson("/api/devices/" + encodeURIComponent(room) + "/provider-status",
        { signal: controller.signal });
      if (!current()) return;
      if (data?.device_id !== room || !Array.isArray(data.providers)) {
        phase = "mismatch";
        return;
      }
      rows = data.providers.filter(row => priority.has(row?.name));
      runtime.textContent = JSON.stringify(data.runtime_state ?? {}, null, 2);
      features.textContent = JSON.stringify(capabilities(room) ?? {}, null, 2);
      phase = "loaded";
    } catch {
      if (current()) phase = "failed";
    } finally {
      if (current()) {
        load.disabled = false;
        pending = null;
        render();
      }
    }
  });
  select.addEventListener("change", reset);
  new MutationObserver(render).observe(document.documentElement, { attributeFilter: ["lang"] });
  window.addEventListener("pagehide", reset);
  reset();
  return { reset };
}
