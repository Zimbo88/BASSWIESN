import { createDashboardHealth } from "./dashboard-health.mjs";

function browserServiceBase(configuredUrl, port) {
  const browserHost = window.location.hostname || "127.0.0.1";
  try {
    const configured = new URL(configuredUrl || "", window.location.href);
    const unusableHost = configured.hostname === "127.0.0.1"
      || configured.hostname === "localhost";
    const browserIsLanAddress = browserHost !== "127.0.0.1"
      && browserHost !== "localhost"
      && browserHost !== "0.0.0.0";
    if (browserIsLanAddress && configured.hostname !== browserHost) {
      return `${window.location.protocol}//${browserHost}:${port}`;
    }
    if (!unusableHost) return configured.origin;
  } catch { /* fall back to the host used to open the WebGUI */ }
  return `${window.location.protocol}//${browserHost}:${port}`;
}

export function bindDashboardHealth({
  shell, getServer, setSystemHealth, getJson, postJson, uiCopy, setStatus, escapeHtml, text,
}) {
  const box = document.getElementById("system-health");
  const button = document.getElementById("reload-health");
  let wasOpen = false;

  function serviceUrls() {
    const server = getServer() || {};
    return {
      cloud: browserServiceBase(server.cloud_base_url || shell.dataset.cloudBaseUrl, shell.dataset.cloudPort),
      debug: browserServiceBase(server.debug_base_url || shell.dataset.debugBaseUrl, shell.dataset.debugPort),
    };
  }

  function systemBusy(active) {
    if (button) button.disabled = active;
    if (active) {
      wasOpen = Boolean(box.querySelector("details[open]"));
      box.setAttribute("aria-busy", "true");
      setSystemHealth(null);
      box.textContent = uiCopy("Systemzustand wird geprüft …", "Checking system status…");
    } else {
      box.removeAttribute("aria-busy");
    }
  }

  function system(health) {
    setSystemHealth(health);
    if (!health) {
      box.textContent = uiCopy("Systemzustand nicht bestätigt. Bitte erneut prüfen.", "System status unavailable. Check again.");
      return;
    }
    const names = {
      api_alive: "Web API", database_alive: uiCopy("Datenbank", "Database"),
      writable_storage: uiCopy("Speicherrechte", "Storage permissions"),
      manifest_valid: uiCopy("Installationsdateien", "Installation files"),
      devices_reachable: uiCopy("Radios (gespeicherter Stand)", "Radios (saved state)"),
      emulator_healthy: uiCopy("Dienstanfragen", "Service requests"),
      websocket_polling: uiCopy("Statusabfragen", "Status polling"),
      https_status: "HTTPS", port_web: "Web-Port", port_cloud: "Cloud-Port",
      port_debug: uiCopy("Diagnose-Port", "Diagnostics port"), docker_running: "Docker",
    };
    const healthLabel = (value) => value === "green" ? "OK" : value === "red" ? "Problem" : uiCopy("Hinweis", "Notice");
    const healthClass = (value) => value === "green" ? "status-ready" : value === "red" ? "status-warning" : "status-caution";
    const checks = health.checks.map(check => {
      // The raw manifest contains server paths. Show the actionable result,
      // not the internal object, even when expanding the details.
      let detail = check.message || "";
      if (check.name === "manifest_valid") detail = check.status === "green"
        ? uiCopy("Paketprüfung bestanden.", "Package check passed.")
        : uiCopy("Paket nicht bestätigt. Installation vor einem Update prüfen.", "Package unverified. Check the installation before updating.");
      if (check.name === "devices_reachable") detail = uiCopy("Keine Live-Abfrage.", "No live device check.");
      const label = Object.hasOwn(names, check.name) ? names[check.name] : check.name;
      return `<div class="event-row ${healthClass(check.status)}"><span><i class="health-dot ${escapeHtml(check.status)}"></i>${escapeHtml(healthLabel(check.status))}</span><strong>${escapeHtml(label)}</strong><small>${escapeHtml(detail)}</small></div>`;
    });
    const ok = health.checks.filter(row => row.status === "green").length;
    const title = uiCopy("Prüfungen ohne Hinweis", "Checks without a warning");
    const details = uiCopy("Einzelprüfungen", "Individual checks");
    const open = wasOpen || health.status === "red" ? " open" : "";
    box.innerHTML = `<div class="event-row ${healthClass(health.status)}"><strong>${escapeHtml(healthLabel(health.status))}</strong><span>${escapeHtml(title)}: ${ok}/${checks.length}</span></div><details${open}><summary>${escapeHtml(details)}</summary>${checks.join("")}</details>`;
  }

  function servicesBusy(active) {
    for (const id of ["cloud-state", "debug-state"]) {
      const node = document.getElementById(id);
      if (active) node.setAttribute("aria-busy", "true");
      else node.removeAttribute("aria-busy");
    }
  }

  function services(cloudOnline, debugOnline) {
    // Drop stale data as soon as its listener is no longer confirmed.
    // The other listener's optional preview can be slow or cancelled.
    if (!cloudOnline) renderRegistry(null);
    if (!debugOnline) renderRequests(null);
    const unknown = uiCopy("nicht bestätigt", "not confirmed");
    if (cloudOnline !== null) {
      setStatus("cloud-state", cloudOnline, cloudOnline
        ? uiCopy("Dienst antwortet", "Service responding")
        : uiCopy("Cloud-Dienst prüfen", "Check the cloud service"));
    } else setStatus("cloud-state", null, unknown, "warn");
    if (debugOnline !== null) {
      const debugSummary = document.getElementById("debug-summary");
      debugSummary.textContent = debugOnline ? "Online" : uiCopy("Eingeschränkt", "Degraded");
      setStatus("debug-state", debugOnline, debugOnline
        ? uiCopy("Dienst antwortet", "Service responding")
        : uiCopy("Diagnose-Port prüfen", "Check the diagnostics port"), debugOnline ? "ok" : "warn");
    } else setStatus("debug-state", null, unknown, "warn");
  }

  function renderRequests(requests) {
    if (!requests) {
      const message = uiCopy("Anfragen konnten nicht geladen werden.", "Request history is unavailable.");
      document.getElementById("dashboard-requests").textContent = message;
      document.getElementById("debug-requests").textContent = message;
      document.getElementById("request-count").textContent = "–";
      return;
    }
    const compact = requests.slice(0, 12).map((r) => `<div class="event-row"><span>${escapeHtml(text(r.service))}</span><strong>${escapeHtml(text(r.method))} ${escapeHtml(text(r.path))}</strong><small>${escapeHtml(text(r.status_code))} · ${escapeHtml(text(r.host))}</small></div>`).join("");
    document.getElementById("dashboard-requests").innerHTML = compact || `<div class="empty">No requests logged.</div>`;
    document.getElementById("debug-requests").innerHTML = requests.length
      ? requests.map((r) => `<div class="event-row"><span>${escapeHtml(text(r.ts))}</span><strong>${escapeHtml(text(r.service))} · ${escapeHtml(text(r.method))} ${escapeHtml(text(r.path))}</strong><small>${escapeHtml(text(r.status_code))} · ${escapeHtml(text(r.host))}</small></div>`).join("")
      : `<div class="empty">No requests logged.</div>`;
    document.getElementById("request-count").textContent = requests.length.toString();
  }

  function renderRegistry(catalogue) {
    const registry = catalogue ?? { error: uiCopy("Dienstvorschau nicht verfügbar.", "Service preview is unavailable.") };
    document.getElementById("registry-preview").textContent = JSON.stringify(registry, null, 2);
  }

  function preview(catalogue, requests, debugLinkFailed) {
    renderRegistry(catalogue);
    renderRequests(requests);
    if (debugLinkFailed) {
      const node = document.getElementById("debug-state");
      node.textContent = uiCopy("Browser-Link eingeschränkt", "Browser link limited");
      node.className = "warn";
      node.title = uiCopy("Browser-Link nicht erreichbar; interner Diagnostics-Service ist online.",
        "The diagnostics service is online, but the browser cannot reach its preview.");
    }
  }

  return createDashboardHealth({
    getJson, postJson, serviceUrls,
    view: { systemBusy, system, servicesBusy, services, preview },
  });
}
