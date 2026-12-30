import { renderRadioSummary } from "./health-reader.mjs";

function researchTone(value) {
  const key = String(value || "UNKNOWN").toUpperCase();
  if (["HEALTHY", "PLAYING", "PAUSED", "SUCCESS", "RECOVERED", "CURRENT", "READY", "PRESENT"].includes(key)) return "ready";
  if (["FAILED", "SOURCE_INVALID", "SERVICE_UNAVAILABLE", "NOT_READY", "STALE", "ERROR"].includes(key)) return "bad";
  return "pending";
}

// Render only the selected radio's saved observations. This module owns no
// transport and opening an event never initiates a request.
export function createRadioHealthView({
  uiCopy, i18nPhraseT, text, escapeHtml, formatObservedAt,
  devices, noRadioDisplay, syncRadioEntryLinks, pending,
}) {
  const overview = document.getElementById("research-health-overview");
  const summary = document.createElement("section");
  summary.id = "radio-health-summary";
  summary.className = "panel";
  summary.setAttribute("role", "status");
  summary.dataset.authoredCopy = "";
  overview?.before(summary);

  function setResearchBadge(id, value) {
    const node = document.getElementById(id);
    if (!node) return;
    const label = text(value, "UNKNOWN");
    node.className = `status-pill status-${researchTone(label)}`;
    node.textContent = label;
  }

  function researchValue(label, value, detail = "") {
    return `<div class="event-row"><span>${escapeHtml(label)}</span><strong>${escapeHtml(text(value, "Unbekannt"))}</strong>${detail ? `<small>${escapeHtml(detail)}</small>` : ""}</div>`;
  }

  function emptyList(plane, message) {
    const label = plane.loading ? uiCopy("Wird geladen …", "Loading…")
      : plane.noRadio ? uiCopy("Bitte ein Radio wählen.", "Select a radio.")
      : plane.error === "HEALTH_READ_UNAVAILABLE" ? uiCopy("Status nicht verfügbar", "Status unavailable") : message;
    return `<div class="empty">${escapeHtml(label)}</div>`;
  }

  let timelineOwner;
  let opened = new Set();
  function renderDiagnosticTimeline(timeline, owner = timeline?.device_id, loading = false) {
    const box = document.getElementById("diagnostics-timeline");
    const count = document.getElementById("timeline-count");
    // The reader clears the projection between requests. Retain only the
    // expanded IDs during that gap, never evidence or another room's state.
    if (owner !== timelineOwner) opened.clear();
    else if (box && !box.hasAttribute("aria-busy")) {
      opened = new Set([...box.querySelectorAll("details[open][data-event-id]")].map(node => node.dataset.eventId).filter(Boolean));
    }
    timelineOwner = owner;
    if (!timeline) {
      if (count) count.textContent = "—";
      if (box) {
        if (loading) box.setAttribute("aria-busy", "true");
        else box.removeAttribute("aria-busy");
        box.textContent = loading ? uiCopy("Diagnoseereignisse werden geladen …", "Loading diagnostic events…")
          : uiCopy("Bitte ein Radio wählen.", "Select a radio.");
      }
      return;
    }
    const items = timeline.items || [];
    if (box) {
      box.removeAttribute("aria-busy");
      box.innerHTML = items.length ? items.map(item => {
        const id = String(item.event_id || item.id || "");
        const severity = ["info", "warning", "error"].includes(String(item.severity).toLowerCase()) ? String(item.severity).toLowerCase() : "info";
        const evidence = item.redacted === true && Array.isArray(item.evidence) ? item.evidence : [];
        const payload = evidence.length
          ? `<pre class="timeline-evidence">${escapeHtml(JSON.stringify(evidence, null, 2))}</pre>`
          : `<p>${escapeHtml(uiCopy("Für dieses Ereignis sind keine bereinigten Detaildaten gespeichert.", "No redacted detail data is stored for this event."))}</p>`;
        return `<details class="timeline-event severity-${severity}" data-event-id="${escapeHtml(id)}" ${opened.has(id) ? "open" : ""}>
          <summary><time datetime="${escapeHtml(item.occurred_at || "")}">${escapeHtml(formatObservedAt(item.occurred_at))}</time><strong>${escapeHtml(item.domain)} · ${escapeHtml(item.code)}</strong><span>${escapeHtml(i18nPhraseT(item.message || ""))}</span><span class="timeline-detail-label">${escapeHtml(uiCopy("Bericht ansehen", "View report"))}</span></summary>
          <p>${escapeHtml(uiCopy("Gespeicherte, bereinigte Beobachtung. Öffnen startet keine neue Prüfung am Radio.", "Stored, redacted observation. Opening this report does not probe the radio."))}</p>
          <small>${escapeHtml(uiCopy("Konfidenz", "Confidence"))}: ${escapeHtml(item.confidence ?? "–")}%${item.correlation_id ? ` · ${escapeHtml(uiCopy("Korrelation", "Correlation"))}: ${escapeHtml(item.correlation_id)}` : ""}</small>${payload}</details>`;
      }).join("") : emptyList(timeline, uiCopy("Noch keine Diagnoseereignisse gespeichert.", "No diagnostic events recorded yet."));
    }
    if (count) count.textContent = timeline.error === "HEALTH_READ_UNAVAILABLE" ? "—"
      : `${items.length} ${items.length === 1 ? uiCopy("Ereignis", "event") : uiCopy("Ereignisse", "events")}`;
  }

  function renderSources(playback, provider) {
    setResearchBadge("playback-health-badge", playback.state);
    const playbackBox = document.getElementById("playback-health-details");
    // Track reports may be newer than the last playback observation.
    // Neither the station timestamp nor the time the page opened is a readback.
    const observed = playback.observed_at;
    if (playbackBox) playbackBox.innerHTML = [
      typeof observed === "string" && Number.isFinite(Date.parse(observed))
        ? researchValue(uiCopy("Gespeicherter Stand", "Saved status"), formatObservedAt(observed),
          uiCopy("Keine Live-Abfrage. Den aktuellen Stand zeigt die Fernbedienung.",
            "Not a live check. Open the remote for the current state."))
        : "",
      researchValue("Grund", playback.reason || "Noch kein autoritativer Radio-Readback"),
      researchValue("Quelle gültig", playback.source_valid === null || playback.source_valid === undefined ? "Unbekannt" : playback.source_valid ? "Ja" : "Nein"),
      researchValue("Streamsignal", playback.stream_alive === null || playback.stream_alive === undefined ? "nur sekundär / unbekannt" : playback.stream_alive ? "erreichbar (sekundär)" : "nicht erreichbar"),
      researchValue("Recovery-Stufe", playback.recovery_stage ?? 0, "0 bedeutet reiner Readback"),
    ].join("");

    setResearchBadge("provider-health-badge", provider.state);
    const providerBox = document.getElementById("provider-health-details");
    if (providerBox) providerBox.innerHTML = (provider.providers || []).length
      ? provider.providers.map((item) => researchValue(item.provider_id, item.state,
        item.cause === "HISTORICAL_RADIO_RECEIPT"
          ? uiCopy("Frühere Statusmeldung, kein aktueller Nachweis.", "Past report, no current evidence.")
          : item.user_visible_reason || item.cause || uiCopy("Keine Störung gemeldet", "No issue reported"))).join("")
      : emptyList(provider, "Noch keine Provider-Beobachtung gespeichert.");
  }

  function renderMetadata(health, metadata) {
    setResearchBadge("metadata-health-badge", metadata.state);
    const metadataBox = document.getElementById("metadata-health-details");
    if (metadataBox) metadataBox.innerHTML = [
      researchValue("Sender", metadata.station_name),
      researchValue("Titel", metadata.track),
      researchValue("Interpret · Album", [metadata.artist, metadata.album].filter(Boolean).join(" · ") || null),
      researchValue("Herkunft", metadata.provenance, `Konfidenz ${metadata.confidence ?? 0}% · ${formatObservedAt(metadata.observed_at)}`),
    ].join("");
    const metadataForm = document.getElementById("live-metadata-form");
    if (metadataForm && !metadataForm.contains(document.activeElement)) {
      metadataForm.elements.track.value = metadata.track || "";
      metadataForm.elements.artist.value = metadata.artist || "";
      metadataForm.elements.album.value = metadata.album || "";
      metadataForm.elements.imageUrl.value = metadata.image_url || "";
    }
    const artwork = document.getElementById("metadata-artwork");
    if (artwork) {
      const candidate = String(health.artwork?.public_url || "");
      // Provider and station URLs are resolved server-side. The browser only
      // receives a same-origin cache endpoint or a shipped static icon.
      artwork.src = candidate.startsWith("/api/artwork-cache/") || candidate.startsWith("/static/") ? candidate : "/static/bmx-icons/orion/monochrome.svg";
      artwork.alt = metadata.station_name ? `Artwork für ${metadata.station_name}` : "Quellen-Symbol als Artwork-Fallback";
    }
  }

  function renderPolicies(restrictions, reporting) {
    setResearchBadge("restrictions-health-badge", restrictions.state);
    const restrictionBox = document.getElementById("restrictions-health-details");
    if (restrictionBox) restrictionBox.innerHTML = (restrictions.restrictions || []).length
      ? restrictions.restrictions.map((item) => researchValue(item.source_key, item.timer_enabled ? `${item.inactivity_timeout} Sekunden` : "deaktiviert", `empfangen ${formatObservedAt(item.received_at)}`)).join("")
      : emptyList(restrictions, "Keine Restriction empfangen; Inaktivitätstimer ist nicht aktiv.");

    setResearchBadge("reporting-health-badge", reporting.state);
    const reportingBox = document.getElementById("reporting-health-details");
    if (reportingBox) reportingBox.innerHTML = (reporting.providers || []).length
      ? reporting.providers.map((item) => {
        const old = item.evidence?.some?.(entry => entry?.type === "HISTORICAL_RADIO_RECEIPT");
        const detail = old
          ? uiCopy("Frühere Meldung vom Radio empfangen. Aktueller Status unbekannt. ",
            "Earlier radio report received. Current status unknown. ") + formatObservedAt(item.last_success)
          : `Queue ${item.queue_depth ?? 0}/20 · Retry ${item.retry_count ?? 0}/5` +
            (item.next_due_at ? uiCopy(" · fällig ", " · due ") + formatObservedAt(item.next_due_at) : "");
        return researchValue(item.provider_id, item.state, detail);
      }).join("")
      : emptyList(reporting, "Noch kein Reporting-Vertrag beobachtet.");
  }

  function renderAirplay(airplay) {
    setResearchBadge("airplay-health-badge", airplay.label || airplay.state);
    const airplaySummary = document.getElementById("airplay-health-summary");
    if (airplaySummary) airplaySummary.innerHTML = [
      researchValue("Ergebnis", airplay.label || "Unbekannt", airplay.blocking_stage && airplay.blocking_stage !== "NONE" ? `Blockierende Stufe: ${airplay.blocking_stage}` : "Kein blockierendes Gate beobachtet"),
      researchValue("Profil", [airplay.firmware_version, airplay.product_id, airplay.variant].filter(Boolean).join(" · ") || null, `Konfidenz ${airplay.confidence ?? 0}%`),
      researchValue("Evidence", airplay.provenance || "UNKNOWN", airplay.expires_at ? `Runtime-Evidence gültig bis ${formatObservedAt(airplay.expires_at)}` : "Keine flüchtige Runtime-Evidence gespeichert"),
    ].join("");
    const gateBox = document.getElementById("airplay-health-gates");
    if (gateBox) {
      const gates = [
        ["Product", airplay.product_allowed], ["Auth Hardware", airplay.auth_hardware_detected],
        ["STS", airplay.sts_registered], ["Source", airplay.source_visible], ["mDNS", airplay.mdns_visible],
        ["Pairing", airplay.pairing_ready], ["PTP", airplay.ptp_ready], ["Audio", airplay.audio_ready],
      ];
      gateBox.innerHTML = gates.map(([label, value]) => `<div><span>${escapeHtml(label)}</span><strong>${value === true ? "bereit" : value === false ? "blockiert" : "unbekannt"}</strong></div>`).join("");
    }
  }

  // Finishing an old command may only unlock its controls. Rerendering the
  // room would also replace the next room's unsaved clock or metadata.
  function controls(health) {
    const disabled = !health.deviceId || health.loading === true;
    const probe = document.getElementById("airplay-readonly-probe");
    probe.disabled = disabled || pending.has(probe);
    const metadata = document.getElementById("live-metadata-form");
    metadata.querySelector("button[type=submit]").disabled = disabled || pending.has(metadata);
    const form = document.getElementById("clock-metadata-form");
    const locked = disabled || health.clock?.managed_by_display_layout === true
      || health.clock?.state === "ERROR" || pending.has(form);
    form.querySelectorAll("input, select, button").forEach(node => { node.disabled = locked; });
  }

  function renderClock(health) {
    const clock = health.clock || { enabled: false, mode: "MISSING_TITLE", interval_seconds: 60 };
    const clockEnabled = document.getElementById("clock-metadata-enabled");
    const clockMode = document.getElementById("clock-metadata-mode");
    const clockInterval = document.getElementById("clock-metadata-interval");
    if (clockEnabled) clockEnabled.checked = clock.enabled === true;
    if (clockMode) clockMode.value = clock.mode || "MISSING_TITLE";
    if (clockInterval) clockInterval.value = Math.max(60, Number(clock.interval_seconds || 60));
    const layoutManaged = clock.managed_by_display_layout === true;
    const clockStatus = document.getElementById("clock-metadata-status");
    if (clockStatus && clock.state === "ERROR") {
      clockStatus.textContent = uiCopy("Aktueller Stand nicht bestätigt.", "Current state not confirmed.");
      clockStatus.dataset.clockBlocked = "true";
    } else if (clockStatus && layoutManaged) {
      const device = devices().find(item => item.device_id === health.deviceId);
      const evidence = clock.display_evidence;
      const unavailable = noRadioDisplay(device, evidence);
      const note = unavailable
        ? uiCopy("Dieses Radio hat kein Display.", "This radio has no display.")
        : evidence?.source === "invalid"
        ? uiCopy("Anzeigestatus nicht bestätigt. Die zusätzliche Uhr bleibt gesperrt.",
          "Display status not confirmed. The additional clock remains disabled.")
        : evidence?.state === "patched"
        ? uiCopy("Der Display-Patch enthält bereits eine Uhr. Der Titel braucht keine zusätzliche Uhrzeit.",
          "The display patch includes a clock. The title does not need a second clock.")
        : uiCopy("Uhrzeit und Reihenfolge werden gemeinsam in der Radioanzeige gespeichert.",
          "Time and field order are saved together in the radio display layout.");
      clockStatus.textContent = note;
      if (!unavailable && device && !device.protected) {
        const link = document.createElement("a");
        link.href = `/remote/${encodeURIComponent(health.deviceId)}#remote-display-panel`;
        link.textContent = uiCopy("Radioanzeige öffnen", "Open radio display");
        clockStatus.append(" ", link);
      }
      clockStatus.dataset.clockBlocked = "true";
    } else if (clockStatus?.dataset.clockBlocked) {
      clockStatus.replaceChildren();
      delete clockStatus.dataset.clockBlocked;
    }
  }

  function render(health) {
    const playback = health.playback || { state: "UNKNOWN" };
    const unconfirmed = { state: "UNKNOWN", loading: health.loading, noRadio: !health.deviceId };
    const provider = health.provider || unconfirmed;
    const metadata = health.metadata || { state: "UNKNOWN", stale: true };
    const restrictions = health.restrictions || unconfirmed;
    const reporting = health.reporting || unconfirmed;
    const airplay = health.airplay || { state: "UNKNOWN", label: "Unbekannt", blocking_stage: "UNKNOWN" };
    renderRadioSummary(summary, health, uiCopy);
    if (overview) {
      const cards = [
        ["Playback", playback], ["Provider", provider], ["Metadaten", metadata],
        ["Reporting", reporting], ["AirPlay 2", airplay, airplay.label || airplay.state],
      ];
      overview.innerHTML = health.deviceId
        ? cards.map(([label, row, value = row.state]) =>
          `<article class="metric research-health-card"><span>${escapeHtml(label)}</span><strong>${escapeHtml(text(value, "UNKNOWN"))}</strong><small>${escapeHtml(formatObservedAt(row.observed_at))}</small></article>`
        ).join("")
        : `<div class="empty">Radio wählen, um die gespeicherten Zustände zu laden.</div>`;
    }
    renderSources(playback, provider);
    renderMetadata(health, metadata);
    renderPolicies(restrictions, reporting);
    renderAirplay(airplay);
    renderClock(health);
    controls(health);
    syncRadioEntryLinks();
    renderDiagnosticTimeline(health.timeline, health.deviceId, health.loading);
  }

  return { render, controls, renderClock, timeline: renderDiagnosticTimeline };
}
