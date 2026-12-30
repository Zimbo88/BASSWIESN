import { checkedCommand } from "./control-state.mjs";

// Rendering has no transport and never authorizes a group change.
export function createMultiroomView({
  document, state, uiCopy, text, escapeHtml, stationName, statusPill,
}) {
  const zoneForm = document.getElementById("multiroom-form");
  const zonePreview = document.getElementById("multiroom-preview");
  let removalId = null;

  function renderMembers() {
    const view = document.getElementById("view-multiroom");
    if (view) view.hidden = false;
    const box = document.getElementById("multiroom-members");
    if (!box) return;
    const selectedMembers = new Set(Array.from(box.querySelectorAll("input:checked")).map((node) => node.value));
    const masterId = document.getElementById("multiroom-master")?.value;
    box.innerHTML = state.devices.length
      ? state.devices.map((device) => `<label class="member-row ${device.protected ? "is-protected" : ""}"><input type="checkbox" value="${escapeHtml(device.device_id)}" ${selectedMembers.has(device.device_id) && device.device_id !== masterId && !device.protected ? "checked" : ""} ${device.device_id === masterId || device.protected ? "disabled" : ""}><span>${escapeHtml(text(device.name, device.device_id))}${device.protected ? " · GESCHÜTZT" : ""}</span><small>${escapeHtml(text(device.ip_address))}</small></label>`).join("")
      : `<div class="empty">Add at least two devices first.</div>`;
    const remove = document.getElementById("multiroom-remove-device");
    if (remove) {
      if (!state.devices.some(d => d.device_id === removalId && !d.protected)) {
        removalId = null;
      }
      remove.innerHTML = state.devices.map((device) => `<button class="radio-choice ${removalId === device.device_id ? "is-selected" : ""}" type="button" data-multiroom-remove-device="${escapeHtml(device.device_id)}" ${device.protected ? "disabled" : ""}><strong>${escapeHtml(text(device.name, device.device_id))}</strong><small>${escapeHtml(device.ip_address)}${device.protected ? " · geschützt" : ""}</small></button>`).join("");
      remove.querySelectorAll("[data-multiroom-remove-device]").forEach((button) => button.addEventListener("click", () => {
        removalId = button.dataset.multiroomRemoveDevice;
        remove.querySelectorAll("[data-multiroom-remove-device]").forEach((item) => item.classList.toggle("is-selected", item.dataset.multiroomRemoveDevice === removalId));
      }));
    }
    renderStartVolumes();
  }

  function renderStartVolumes() {
    const enabled = document.getElementById("multiroom-start-volumes-enabled")?.checked;
    const form = document.getElementById("multiroom-form");
    form.elements.volume.disabled = enabled || form.elements.preserve_volumes.checked;
    form.elements.volume.required = !form.elements.volume.disabled;
    const box = document.getElementById("multiroom-start-volumes");
    if (!box) return;
    box.hidden = !enabled;
    box.querySelectorAll("input").forEach(input => { input.disabled = !enabled; });
    if (!enabled) return;
    const ids = [
      document.getElementById("multiroom-master")?.value,
      ...Array.from(document.querySelectorAll("#multiroom-members input:checked")).map((node) => node.value),
    ].filter(Boolean);
    const oldValues = new Map(Array.from(box.querySelectorAll("input[data-start-volume]")).map((input) => [input.dataset.startVolume, input.value]));
    box.innerHTML = ids.map((deviceId) => {
      const device = state.devices.find((item) => item.device_id === deviceId);
      return `<label>${escapeHtml(text(device?.name, deviceId))}<input data-start-volume="${escapeHtml(deviceId)}" type="number" min="0" max="100" required value="${escapeHtml(oldValues.get(deviceId) ?? "1")}"></label>`;
    }).join("");
  }

  function renderMethods() {
    const box = document.getElementById("multiroom-methods");
    if (!box) return;
    const methods = Array.isArray(state.multiroomMethods) ? state.multiroomMethods : state.lastKnownMultiroomState.methods;
    box.innerHTML = methods.length
      ? methods.map((method) => `<article class="method-card ${method.recommended ? "is-recommended" : ""}"><span>${method.recommended ? "Empfohlen" : "Alternative / Information"}</span><h3>${escapeHtml(method.label)}</h3><strong>${escapeHtml(method.purpose)}</strong><p>${escapeHtml(method.detail)}</p><code>${escapeHtml(method.endpoint)}</code></article>`).join("")
      : `<div class="empty">Multiroom ist bereit. Methoden werden geladen.</div>`;
  }

  function outputLatency(sample) {
    if (sample?.known === true && Number.isInteger(sample.milliseconds) && sample.milliseconds >= 0)
      return `${sample.milliseconds} ms`;
    const reason = {
      NOT_ADVERTISED: uiCopy("Von der Firmware nicht angeboten", "Not advertised by firmware"),
      NOT_FOUND: uiCopy("Abfragepfad nicht gefunden (HTTP 404)", "Readout not found (HTTP 404)"),
      TIMEOUT: uiCopy("Zeitlimit erreicht", "Timed out"),
      UNAVAILABLE: uiCopy("Abfrage fehlgeschlagen", "Read failed"),
      INVALID_RESPONSE: uiCopy("Antwort nicht auswertbar", "Unreadable response"),
      IDENTITY_MISMATCH: uiCopy("Geräte-ID stimmt nicht überein", "Radio ID mismatch"),
    }[sample?.state] || uiCopy("Kein Messwert bestätigt", "No confirmed reading");
    return sample?.deferred ? reason + uiCopy(" · Abfrage pausiert", " · Query paused") : reason;
  }

  function renderFriendlyZone(result) {
    const { zone } = result;
    // Some radios include the master in their member list. Counting it
    // twice makes a two-room group appear to have three participants.
    const others = new Set(zone.members.map(row => row.device_id).filter(Boolean));
    others.delete(zone.master_device_id);
    const allowed = (result.sources || []).filter(item => item.multiroom_allowed && item.status === "READY").map(item => item.source);
    const title = zone.active ? uiCopy("Multiroom ist aktiv", "Multiroom active")
      : uiCopy("Dieses Radio ist gerade allein", "This radio is standalone");
    const description = zone.active ? `${uiCopy("Hauptradio", "Main radio")}: ${escapeHtml(zone.master_device_id)} ·
      ${uiCopy("Weitere Radios", "Other radios")}: ${others.size}` : uiCopy("Keine Zone verbunden", "No group connected");
    return `<div class="result-status ${zone.active ? "ok" : "neutral"}"><strong>${title}</strong><span>${description}</span></div>
      <dl class="friendly-details"><div><dt>${uiCopy("Synchronisation", "Synchronization")}</dt>
      <dd>${escapeHtml(text(result.latency_mode, uiCopy("unbekannt", "unknown")))}</dd></div>
      <div><dt>${uiCopy("Ausgabeverzögerung", "Output latency")}</dt>
      <dd>${escapeHtml(outputLatency(result.output_latency))}</dd></div>
      <div><dt>${uiCopy("Geeignete Quellen", "Eligible sources")}</dt>
      <dd>${escapeHtml(allowed.join(", ") || uiCopy("keine gemeldet", "none reported"))}</dd></div></dl>`;
  }

  function renderScenarioMembers() {
    const box = document.getElementById("scenario-members");
    if (!box) return;
    const masterId = document.getElementById("scenario-master")?.value;
    const chosen = new Set(Array.from(box.querySelectorAll("input:checked"), node => node.value));
    box.innerHTML = state.devices.length
      ? state.devices.map(device => {
        const disabled = device.device_id === masterId || device.protected;
        const selection = disabled ? "disabled" : chosen.has(device.device_id) ? "checked" : "";
        return `<label class="member-row ${device.protected ? "is-protected" : ""}">
          <input type="checkbox" value="${escapeHtml(device.device_id)}" ${selection}>
          <span>${escapeHtml(text(device.name, device.device_id))}${device.protected ? " · GESCHÜTZT" : ""}</span>
          <small>${escapeHtml(text(device.ip_address))}</small></label>`;
      }).join("")
      : `<div class="empty">Add devices first.</div>`;
  }

  function renderScenarios() {
    const view = document.getElementById("view-multiroom");
    if (view) view.hidden = false;
    const box = document.getElementById("multiroom-scenarios");
    if (!box) return;
    const scenarios = Array.isArray(state.multiroomScenarios) ? state.multiroomScenarios : state.lastKnownMultiroomState.scenarios;
    box.innerHTML = scenarios.length
      ? scenarios.map(scenario => {
        const approved = state.multiroomPendingScenario?.id === scenario.id;
        return `<div class="event-row">
          <span>${statusPill("BASSWIESN_MULTIROOM_PRESET")} · Hauptradio ${escapeHtml(text(scenario.master_device_id))} · ${(scenario.member_device_ids || []).length} Räume · ${scenario.preserve_volumes ? "kein SetVolume durch BASSWIESN" : "mit Lautstärkelogik"}</span>
          <strong>${escapeHtml(scenario.name)}</strong>
          <small>Nicht im Radio gespeichert · BASSWIESN-Server erforderlich · manuelle WebUI-Aktivierung · Sender ${escapeHtml(stationName(scenario.station_id))}. Eine gespeicherte Tasten-Zuordnung löst derzeit nichts automatisch aus.</small>
          <div class="button-row">
            <button class="command primary" data-scenario-activate="${escapeHtml(scenario.id)}" type="button" ${approved ? "" : "disabled"}>${approved ? "Vorschau bestätigen und starten" : "Zuerst Vorschau öffnen"}</button>
            <button class="command" data-scenario-preview="${escapeHtml(scenario.id)}" type="button">Vorschau und Details</button>
            <button class="command" data-scenario-delete="${escapeHtml(scenario.id)}" type="button">Löschen</button>
          </div></div>`;
      }).join("")
      : `<div class="empty">No multiroom scenarios saved.</div>`;
  }

  function renderZonePreview(plan, result) {
    const { payload } = plan;
    const volumeRows = (result.current_volumes || []).map(item =>
      `<span>${escapeHtml(text(item.name, item.device_id))} · ${escapeHtml(item.ip_address)} · ${uiCopy("Lautstärke", "Volume")} ${escapeHtml(text(item.volume, uiCopy("unbekannt", "unknown")))}</span>`).join("");
    const volumePlan = payload.preserve_volumes
      ? uiCopy("Keine Lautstärkebefehle. Die Firmware kann trotzdem Werte ändern.", "No volume commands. Firmware may still change levels.")
      : payload.set_start_volumes
        ? uiCopy("Einzelwerte: ", "Individual levels: ") + Object.entries(payload.start_volumes).map(([id, n]) => `${escapeHtml(id)}: ${n}`).join(", ")
        : uiCopy("Gruppenlautstärke: ", "Group volume: ") + payload.volume;
    const station = payload.station_id ? zoneForm.elements.station_id.selectedOptions[0]?.textContent : null;
    zonePreview.innerHTML = `<strong>${uiCopy("Hauptradio", "Main radio")}</strong><span>${escapeHtml(result.master)}</span>
      <strong>${uiCopy("Teilnehmer", "Members")}</strong><span>${escapeHtml(result.members.join(", "))}</span>
      <strong>${uiCopy("Aktuelle Lautstärken", "Current volumes")}</strong>${volumeRows || uiCopy("Nicht gelesen", "Not read")}
      <strong>${uiCopy("Geplante Aktion", "Planned action")}</strong><span>${volumePlan}</span>
      <span>${escapeHtml(station || uiCopy("Vorhandene Quelle", "Current source"))} · ${escapeHtml(payload.latency_mode)}</span>`;
    zonePreview.hidden = false;
  }

  function verifiedSummary(plan, result) {
    const warnings = result.volume_warnings || [];
    const warning = warnings.length
      ? `<span>${result.preserve_volumes ? uiCopy("Bose-Firmware änderte trotz ausbleibendem SetVolume", "Firmware changed levels without a volume command")
        : uiCopy("Bose-Firmware normalisierte Werte nach der bestätigten Startlautstärke", "Firmware changed levels after the verified start")}
        : ${warnings.map(item => `${escapeHtml(item.device_id)} ${escapeHtml(item.requested_start_volume ?? item.before)} → ${escapeHtml(item.after)}`).join(", ")}.
        ${uiCopy("BASSWIESN hat nicht heimlich zurückkorrigiert.", "BASSWIESN did not override those changes.")}</span>` : "";
    const level = result.preserve_volumes ? uiCopy("ohne Lautstärkebefehl", "no volume command")
      : result.set_start_volumes ? uiCopy("Einzelwerte geprüft", "individual levels verified")
        : uiCopy("Lautstärke: ", "Volume: ") + escapeHtml(result.volume);
    // A verified group can still have a PENDING_READBACK station start.
    let stationPending = false;
    if (plan.payload.station_id) {
      try {
        checkedCommand(plan.payload.master_device_id, result.playback, { station: plan.payload.station_id });
      } catch { stationPending = true; }
    }
    const stationNote = stationPending
      ? uiCopy("Senderstart nicht bestätigt. Bitte Wiedergabe prüfen.", "Station start not confirmed. Check playback.") : "";
    return `<div class="result-status ${warnings.length || stationPending ? "pending" : "ok"}">
      <strong>${uiCopy("Multiroom bestätigt", "Multiroom confirmed")}</strong>
      <span>${escapeHtml(result.master)} + ${escapeHtml(result.members.join(", "))} · ${level}</span>${warning}${stationNote}</div>`;
  }

  return {
    renderMembers, renderMethods, renderScenarios, renderScenarioMembers, renderStartVolumes,
    renderFriendlyZone, renderZonePreview, verifiedSummary, removalId: () => removalId,
  };
}
