// A foreground read can repair the saved transport state. Re-read only the
// local catalogue; don't probe other rooms or rebuild any action pickers.
export function createReachabilityRefresh({ state, getJson, isLeaving, commit }) {
  const pending = new WeakSet();
  const recovered = new WeakSet();

  function applyHealth(rows) {
    // Older startup diagnostics can finish after the foreground read.
    const updates = state.devices.filter(device => recovered.has(device));
    const ids = new Set(updates.map(device => device.device_id));
    return rows.filter(row => !ids.has(row.device_id)).concat(updates.map(device => device.policy));
  }

  async function refresh(device) {
    if (!device?.device_id || !state.devices.includes(device) || device.protected || device.access_protected ||
        isLeaving() || pending.has(device) || recovered.has(device)) return;
    const id = device.device_id;
    const health = state.deviceHealth.find(row => row.device_id === id) || device.policy;
    if (device.reachable !== false && !device.failure_count && !device.last_failed_at &&
        !["open", "half_open"].includes(health?.circuit_state)) return;
    pending.add(device);
    let rows;
    try {
      rows = await getJson("/api/devices", { cache: "no-store" });
    } catch { return; }
    finally { pending.delete(device); }
    if (isLeaving() || !state.devices.includes(device) || !Array.isArray(rows)) return;
    const matches = rows.filter(row => row?.device_id === id);
    const latest = matches[0];
    if (matches.length !== 1 || latest.reachable !== true || latest.protected || latest.access_protected ||
        latest.failure_count || latest.last_failed_at || latest.policy?.reachable === false ||
        (latest.policy?.radio_ip && latest.policy.radio_ip !== device.ip_address) ||
        latest.policy?.device_id !== id || latest.policy.circuit_state !== "closed" ||
        ["ip_address", "radio_device_id", "firmware", "protected", "access_protected"].some(key => latest[key] !== device[key])) return;
    const previous = { ...device };
    for (const key of ["reachable", "ready", "last_seen_at", "last_failed_at", "failure_count", "offline_reason", "policy"]) {
      device[key] = latest[key];
    }
    recovered.add(device);
    state.deviceHealth = applyHealth(state.deviceHealth);
    commit(previous);
  }
  return { refresh, applyHealth };
}

// Presentation only. Protected radios remain visible here, never in the action pickers.
export function renderDirectory({
  devices, deviceHealth, deviceStatuses, deviceCatalogLoaded,
  uiCopy, text, statusPill, escapeHtml, formatObservedAt,
}) {
  const isProtected = (d) => Boolean(d?.protected);
  const protectedBadge = (d) => isProtected(d) ? statusPill("GESCHÜTZT · kein Netzwerkzugriff", "bad") : "";
  const health = new Map(deviceHealth.map(item => [item.device_id, item]));
  const statuses = new Map(deviceStatuses.map(item => [item.device_id, item]));
  const policyLine = (d) => {
    const h = health.get(d.device_id) || d.policy || {};
    if (!h.device_id || isProtected(d)) return "";
    // A closed breaker permits requests; it does not prove current reachability
    // or audible playback. Keep that distinction in the everyday summary.
    const labels = {
      open: uiCopy("Automatische Anfragen pausiert", "Automatic requests paused"),
      half_open: uiCopy("Einzelne Wiederholungsprüfung erlaubt", "One retry check allowed"),
      closed: uiCopy("Geräteanfragen freigegeben", "Device requests allowed"),
    };
    const label = h.safe_mode_active && h.suspected_state === "unknown"
      ? uiCopy("Gespeicherter Status unlesbar. Automatik pausiert.", "Saved status unreadable. Automation paused.")
      : labels[h.circuit_state] || uiCopy("Verbindungsprüfung ausstehend", "Connection check pending");
    const stamp = (value) => value ? formatObservedAt(value) : uiCopy("nicht beobachtet", "not observed");
    const last = `${uiCopy("Letzte Antwort", "Last response")}: ${stamp(h.last_successful_lifesign)}`;
    const next = h.circuit_state !== "closed" && h.next_planned_poll
      ? ` · ${uiCopy("Nächste Prüfung", "Next check")}: ${stamp(h.next_planned_poll)}` : "";
    const backoff = Number(h.current_backoff_seconds);
    const detail = [
      ["Circuit", text(h.circuit_state, "UNKNOWN")],
      [uiCopy("Vermuteter Zustand", "Suspected state"), text(h.suspected_state, "UNKNOWN")],
      [uiCopy("Warteintervall", "Retry interval"), Number.isFinite(backoff) && backoff >= 0 ? `${backoff}s` : "UNKNOWN"],
      [uiCopy("Grund", "Reason"), text(h.last_skip_reason, "—")],
    ].map(([name, value]) => `<div><dt>${escapeHtml(name)}</dt><dd><code>${escapeHtml(value)}</code></dd></div>`).join("");
    return `<div class="policy-line easy-hidden"><small>${statusPill(label, h.circuit_state === "open" ? "pending" : "")} ${escapeHtml(last + next)}</small><details class="lab-only"><summary>${escapeHtml(uiCopy("Technische Verbindungsdetails", "Technical connection details"))}</summary><dl>${detail}</dl></details></div>`;
  };
  const badges = (d) => {
    if (isProtected(d)) return "";
    const s = statuses.get(d.device_id) || {};
    const unknown = uiCopy("nicht geprüft", "not checked");
    const flag = (label, value) => statusPill(`${label}: ${typeof value !== "boolean" ? unknown : value ? uiCopy("vorhanden", "present") : uiCopy("nicht vorhanden", "absent")}`);
    const sshLabel = s.ssh === "available" ? uiCopy("SSH-Prüfung erfolgreich", "SSH check succeeded") : s.ssh === "not_verified" ? uiCopy("SSH-Prüfung nicht möglich", "SSH check unavailable") : uiCopy("SSH nicht geprüft", "SSH not checked");
    return `<details class="device-status-badges easy-hidden"><summary>${escapeHtml(uiCopy("Erweiterte Geräteprüfung", "Advanced device check"))}</summary><div>${statusPill(sshLabel)}${flag(uiCopy("SSH-Startmarker", "SSH startup marker"), s.persistent_ssh)}${flag("remote_services", s.remote_services)}${flag(uiCopy("Host-Umleitung", "Host redirect"), s.host_redirect)}</div><p class="muted-copy">${escapeHtml(uiCopy("Nur lesen. Marker sind kein Nachweis für den nächsten Neustart oder das korrekte Umleitungsziel.", "Read only. Markers do not prove the next startup or a correct redirect destination."))}</p><small>${escapeHtml(s.observed_at ? `${s.stale ? uiCopy("Veraltet", "Stale") : uiCopy("Geprüft", "Checked")}: ${s.observed_at}` : unknown)}</small><button class="command" data-check-readiness="${escapeHtml(d.device_id)}" type="button">${escapeHtml(uiCopy("Jetzt nur lesend prüfen", "Run read-only check"))}</button><p class="form-message" data-readiness-message></p></details>`;
  };
  const offlineLine = (d) => {
    if (d.offline_reason === "DEVICE_RECORD_UNREADABLE") {
      return `<small>${escapeHtml(uiCopy("Gerätedaten unlesbar. Lokale Sicherung prüfen.", "Device record unreadable. Check your local backup."))}</small>`;
    }
    return d.reachable === false ? `<small>offline · zuletzt gesehen ${escapeHtml(text(d.last_seen_at, "unbekannt"))}${d.offline_reason ? ` · ${escapeHtml(d.offline_reason)}` : ""}</small>` : "";
  };
  const repairButton = (d) => !isProtected(d) && ["mixed", "bose", "other"].includes(d.configured_for) ? `<button class="command" data-view-jump="setup" type="button">Setup reparieren</button>` : "";
  const checkButton = (d) => isProtected(d) ? `<span class="protected-label">vollständig geschützt</span>` : `<button class="command" data-check-device="${escapeHtml(d.device_id)}" type="button">erneut prüfen</button>`;
  const rows = devices.map((d) => `<tr class="${isProtected(d) ? "protected-device" : ""}"><td><span data-authored-copy>${escapeHtml(text(d.name))}</span>${protectedBadge(d)}${badges(d)}${offlineLine(d)}${policyLine(d)}</td><td>${escapeHtml(text(d.ip_address))}</td><td>${escapeHtml(text(d.model))}</td><td>${escapeHtml(text(d.firmware))}</td><td>${statusPill(d.configured_for)}</td><td>${d.ready ? statusPill("bereit", "ready") : statusPill(d.reachable === false ? "offline" : "prüfen", "pending")}</td><td><strong>${escapeHtml(text(d.serial_number, d.radio_device_id))}</strong><small class="identifier-detail">ID ${escapeHtml(text(d.radio_device_id))}</small></td><td>${checkButton(d)}${repairButton(d)}${isProtected(d) ? `<span class="protected-label">Keine Schreibaktion</span>` : `<button class="command danger" data-remove-device="${escapeHtml(d.device_id)}" type="button">Entfernen</button>`}</td></tr>`).join("");
  const unavailable = escapeHtml(uiCopy("Radioliste nicht verfügbar.", "Radio list unavailable."));
  const emptyRadios = deviceCatalogLoaded ? "No devices configured." : unavailable;
  document.getElementById("devices-table").innerHTML = rows || `<tr><td colspan="8" class="empty">${emptyRadios}</td></tr>`;
  document.getElementById("dashboard-devices").innerHTML = devices.length
      ? devices.map((d) => `<div class="list-row ${isProtected(d) ? "protected-device" : ""}"><strong data-authored-copy>${escapeHtml(text(d.name, d.device_id))}</strong><span>${escapeHtml(text(d.ip_address))} · ${escapeHtml(text(d.model))} · ${escapeHtml(text(d.firmware))}</span><small>${escapeHtml(text(d.configured_for))} · ${d.ready ? "ready" : "pending"} ${isProtected(d) ? "· GESCHÜTZT · KEIN NETZWERKZUGRIFF" : ""}</small>${policyLine(d)}</div>`).join("")
    : `<div class="empty">${emptyRadios}</div>`;
  const readiness = document.getElementById("device-readiness");
  if (readiness) {
    readiness.innerHTML = devices.length
      ? devices.map((d) => `<div class="event-row"><span>${statusPill(d.configured_for)} ${d.ready ? statusPill("ready") : statusPill("pending")}</span><strong data-authored-copy>${escapeHtml(text(d.name, d.device_id))}</strong><small>${escapeHtml(text(d.marge_url, "kein margeURL Cache"))}</small>${policyLine(d)}</div>`).join("")
      : `<div class="empty">${deviceCatalogLoaded ? "Noch kein Radio angelegt." : unavailable}</div>`;
  }

  const cards = document.getElementById("devices-cards");
  if (cards) {
    cards.innerHTML = devices.length
    ? devices.map((d) => `<article class="device-card ${isProtected(d) ? "protected-device" : ""}"><header><strong data-authored-copy>${escapeHtml(text(d.name, d.device_id))}</strong>${protectedBadge(d)}${statusPill(d.reachable === false ? "offline" : d.configured_for)}</header><div>${escapeHtml(text(d.model))}</div><small>${escapeHtml(text(d.ip_address))} · Firmware ${escapeHtml(text(d.firmware))}</small><small>Seriennummer ${escapeHtml(text(d.serial_number, "nicht ausgelesen"))}</small>${offlineLine(d)}${badges(d)}${policyLine(d)}<code>${escapeHtml(text(d.radio_device_id, d.device_id))}</code><div class="button-row">${isProtected(d) ? "" : `<a class="command remote-link" href="/remote/${encodeURIComponent(d.device_id)}">Fernbedienung öffnen</a>`}${checkButton(d)}${repairButton(d)}${isProtected(d) ? "" : `<button class="command danger" data-remove-device="${escapeHtml(d.device_id)}" type="button">Entfernen</button>`}</div></article>`).join("")
      : `<div class="empty">${emptyRadios}</div>`;
  }
}
