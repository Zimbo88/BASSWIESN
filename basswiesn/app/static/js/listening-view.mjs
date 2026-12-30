function timerSummary(timer, labels) {
  const successes = timer.successes ?? timer.plays ?? 0;
  const errors = timer.failures ?? 0;
  const pending = timer.pending ?? 0;
  const rate = (successes > 0 || errors > 0) && Number.isFinite(timer.success_rate_percent)
    ? timer.success_rate_percent + "%" : "—";
  return {
    title: labels.rate + ": " + rate,
    counts: [labels.success + ": " + successes, labels.failures + ": " + errors, labels.pending + ": " + pending].join(" · "),
  };
}

// A period filter or detail click is local presentation state, not a radio
// refresh. Update just its report so keyboards and open disclosures survive.
export function bindListeningView({ getHistory, getStats, formatDuration, uiCopy, escapeHtml, text }) {
  const statsBox = document.getElementById("dashboard-play-stats");
  let listeningPeriod = "7d";
  let selected = { type: "overview", key: "" };

  function listeningHtml(stats) {
    const listening = stats.listening;
    const labels = { today: `${uiCopy("Heute", "Today")} (${listening?.timezone || "UTC"})`, "7d": uiCopy("Letzte 7 Tage", "Last 7 days"), "30d": uiCopy("Letzte 30 Tage", "Last 30 days"), all: uiCopy("Gesamter Zeitraum", "All time") };
    const options = Object.entries(labels).map(([key, label]) => `<option value="${key}" ${key === listeningPeriod ? "selected" : ""}>${escapeHtml(label)}</option>`).join("");
    return `<div class="listening-summary"><label for="listening-period">${uiCopy("Zeitraum", "Period")}</label><select id="listening-period">${options}</select><p class="muted-copy">${uiCopy("Geschätzte Wiedergabezeit aus bestätigten Radiozuständen. Mehrere Radios zählen getrennt; kein Nachweis für durchgehend hörbaren Ton.", "Estimated playback time from confirmed radio states. Radios count separately; this does not prove uninterrupted audible output.")} ${uiCopy("Tagesgrenze", "Day boundary")}: ${escapeHtml(listening?.timezone || "UTC")}. ${uiCopy("7 und 30 Tage sind rollende Zeiträume.", "7 and 30 days are rolling periods.")}</p><div class="listening-result" aria-live="polite">${periodHtml(listening?.periods?.[listeningPeriod])}</div></div>`;
  }

  function periodHtml(period) {
    if (!period) return `<div class="empty">${uiCopy("Statistik nicht verfügbar.", "Statistics unavailable.")}</div>`;
    const ranking = (items, label) => {
      if (!items?.length) return "";
      const max = items.reduce((largest, item) => Math.max(largest, item.seconds), 1);
      return `<section><h4>${escapeHtml(label)}</h4>${items.slice(0, 6).map(item => `<div class="listening-row"><div><strong>${escapeHtml(item.name)}</strong><span>${escapeHtml(formatDuration(item.seconds))}</span></div><meter min="0" max="${max}" value="${escapeHtml(item.seconds)}" aria-label="${escapeHtml(item.name)}"></meter><small>${escapeHtml(item.sessions)} ${uiCopy("erfasste Sitzungen", "recorded sessions")}</small></div>`).join("")}</section>`;
    };
    const endings = Object.entries(period?.observed_end_reasons || {});
    const lifecycle = `<details><summary>${uiCopy("Sitzungsenden und Datenlücken", "Session endings and evidence gaps")}</summary><p>${uiCopy("Ein gespeichertes Sitzungsende beweist keinen Tonaussetzer. Offene Intervalle werden nur bis zur letzten Bestätigung plus begrenzter Toleranz gezählt.", "A recorded session ending does not prove an audio dropout. Open intervals count only through the last confirmation plus a bounded tolerance.")}</p><p>${uiCopy("Noch offene Sitzungen", "Open sessions")}: ${Number(period?.open_sessions || 0)}</p><ul>${endings.map(([reason, count]) => `<li><code>${escapeHtml(reason)}</code>: ${Number(count)}</li>`).join("")}</ul></details>`;
    return period?.sessions ? `<div class="listening-total"><strong>${escapeHtml(formatDuration(period.seconds))}</strong><span>${escapeHtml(period.sessions)} ${uiCopy("erfasste Sitzungen", "recorded sessions")}</span></div>${ranking(period.by_device, uiCopy("Nach Radio", "By radio"))}${ranking(period.by_station, uiCopy("Häufig gehörte Sender", "Most listened stations"))}${lifecycle}` : `<div class="empty">${uiCopy("Noch keine bestätigte Wiedergabe in diesem Zeitraum.", "No confirmed playback in this period yet.")}</div>`;
  }

  function renderPlayback() {
    const historyBox = document.getElementById("dashboard-play-history");
    const history = getHistory();
    if (historyBox && !history) {
      historyBox.textContent = uiCopy("Wiedergabeverlauf nicht verfügbar.", "Playback history unavailable.");
    } else if (historyBox) {
      historyBox.innerHTML = history.length
        ? history.slice(0, 12).map((row) => {
            const zone = row.zone_member_ids?.length ? ` · Multiroom: ${row.zone_member_ids.join(", ")}` : "";
            const action = row.trigger === "stop" ? "Stop/Pause" : row.trigger?.startsWith("preset") ? "Preset Play" : row.trigger === "stream" ? "Stream Play" : "Play";
            const end = row.ended_at ? formatDuration(row.duration_seconds) : `läuft seit ${formatDuration(row.duration_seconds)}`;
            const source = row.station_display_name || row.station_name || row.stream_host || row.stream_url || row.source || "unbekannte Quelle";
            return `<div class="event-row"><span>${escapeHtml(row.started_at)} · ${escapeHtml(action)}</span><strong>${escapeHtml(text(row.device_name, row.device_id))} · ${escapeHtml(text(row.ip_address, ""))}</strong><small>${escapeHtml(source)} · ${escapeHtml(end)}${escapeHtml(zone)}</small></div>`;
          }).join("")
        : `<div class="empty">Noch keine Wiedergabe erfasst. Starte einen Stream oder ein Preset.</div>`;
    }
    renderPlaybackStatistics();
  }

  function renderPlaybackStatistics() {
    const stats = getStats();
    if (!stats) {
      statsBox.textContent = uiCopy("Statistik nicht verfügbar.", "Statistics unavailable.");
    } else {
      const expanded = statsBox.querySelector(":scope > details")?.open;
      const today = stats.today || {};
      const devices = stats.by_device || [];
      const stations = stats.by_station || [];
      const active = stats.active || [];
      const labels = window.BasswiesnI18n.playbackOutcomes();
      const todayHtml = `<div class="event-row"><span>${escapeHtml(labels.today)}</span>
        <strong>${escapeHtml(labels.starts + ": " + text(today.starts, 0))} · ${escapeHtml(labels.stops + ": " + text(today.stops, 0))}</strong>
        <small>${escapeHtml(labels.failures + ": " + text(today.errors, 0))}</small></div>`;
      const activeHtml = active.length ? active.map((item) => `<div class="event-row status-ready"><span>Jetzt aktiv</span><strong>${escapeHtml(text(item.device_name, item.device_id))} · ${escapeHtml(text(item.station_display_name, item.station))}</strong><small>${escapeHtml(formatDuration(item.seconds))}</small></div>`).join("") : "";
      const lifetime = stats.lifetime || {};
      const aggregate = stats.aggregate || {};
      const detailButton = (type, key, label, title, meta, extraClass = "") => `<button class="event-row stats-row ${extraClass}" type="button" aria-controls="dashboard-play-stats-detail" data-stats-detail="${escapeHtml(type)}" data-stats-key="${escapeHtml(key)}"><span>${escapeHtml(label)}</span><strong>${escapeHtml(title)}</strong><small>${escapeHtml(meta)}</small></button>`;
      const lifetimeHtml = detailButton("overview", "", "Lifetime", `${formatDuration((lifetime.total_seconds || 0))} · ${text(lifetime.total_plays, 0)} Plays`, `Heute ${text(aggregate.today_hours, 0)}h · Woche ${text(aggregate.week_hours, 0)}h · Monat ${text(aggregate.month_hours, 0)}h · Jahr ${text(aggregate.year_hours, 0)}h · Jahrzehnt ${text(aggregate.decade_hours, 0)}h · Gesamt ${text(aggregate.lifetime_hours, 0)}h`);
      const deviceHtml = devices.slice(0, 6).map((item) => detailButton("device", item.device_id, "Radio", text(item.device_name, item.device_id), `${item.plays} Plays · ${formatDuration(item.seconds || 0)} · Ø ${formatDuration(item.avg_session_seconds || 0)} · letzte Quelle: ${text(item.last_source, "unbekannt")}`)).join("");
      const stationHtml = stations.slice(0, 5).map((item) => detailButton("station", item.station_display_name || item.station, "Sender", item.station_display_name || item.station, `${item.plays} Plays · ${formatDuration(item.seconds)} · zuletzt ${text(item.last_played_at, "nie")}`)).join("");
      const presetHtml = (stats.top_presets || []).slice(0, 4).map((item) => detailButton("preset", String(item.preset_button), "Preset", `Preset ${text(item.preset_button)}`, `${text(item.plays, 0)} Plays · ${formatDuration(item.seconds || 0)}`)).join("");
      const triggerHtml = (stats.top_triggers || []).slice(0, 5).map((item) => detailButton("trigger", item.trigger_type, "Trigger", text(item.trigger_type), `${text(item.plays, 0)} Plays · ${formatDuration(item.seconds || 0)}`)).join("");
      const timer = stats.timer && timerSummary(stats.timer, labels);
      const timerHtml = timer ? detailButton("timer", "timer", labels.timer, timer.title, timer.counts) : "";
      const server = stats.server || {};
      const serverHtml = detailButton("server", "", "Server", `${formatDuration(server.current_uptime_seconds || 0)} aktuell · ${text(server.restart_count, 0)} Starts`, `Gesamt ${text(server.total_runtime_hours, 0)}h · erster Start ${text(server.first_boot, "unbekannt")}`);
      statsBox.innerHTML = listeningHtml(stats) + `<details class="easy-hidden" ${expanded ? "open" : ""}><summary>${uiCopy("Weitere Auswertungen", "More statistics")}</summary>${serverHtml + lifetimeHtml + todayHtml + activeHtml + deviceHtml + stationHtml + presetHtml + triggerHtml + timerHtml}</details>`;
    }
    renderPlaybackStatsDetail();
  }

  function renderPlaybackStatsDetail() {
    const box = document.getElementById("dashboard-play-stats-detail");
    if (!box) return;
    const stats = getStats();
    if (!stats) {
      box.innerHTML = "";
      return;
    }
    const yearly = (stats.yearly || []).map((item) => `<div class="event-row"><span>${escapeHtml(item.year)}</span><strong>${escapeHtml(formatDuration(item.seconds || 0))}</strong><small>${escapeHtml(text(item.plays, 0))} Plays</small></div>`).join("");
    const linked = (stats.device_history?.linked || []).map((item) => `<div class="event-row"><span>verknüpft</span><strong>${escapeHtml(text(item.current_name, item.device_id))}</strong><small>${escapeHtml(text(item.device_id))} · ${escapeHtml((item.known_names || []).join(", ") || "kein alter Name")} · ${escapeHtml((item.known_ips || []).join(", ") || text(item.current_ip, "keine IP"))}</small></div>`).join("");
    const removed = (stats.device_history?.removed || []).map((item) => `<div class="event-row status-caution"><span>historisch</span><strong>${escapeHtml(text((item.known_names || [])[0], item.device_id))}</strong><small>${escapeHtml(text(item.device_id))} · zuletzt ${escapeHtml(text(item.last_seen, "unbekannt"))} · nicht mehr in Geräteverwaltung</small></div>`).join("");
    let title = "Langzeitübersicht";
    let specific = "";
    if (selected.type === "device") {
      const item = (stats.by_device || []).find((row) => row.device_id === selected.key);
      title = `Radio: ${text(item?.device_name, selected.key)}`;
      specific = item ? `<div class="event-row"><span>Details</span><strong>${escapeHtml(text(item.plays, 0))} Plays · ${escapeHtml(formatDuration(item.seconds || 0))}</strong><small>Erster Einsatz ${escapeHtml(text(item.first_usage, "unbekannt"))} · letzter Einsatz ${escapeHtml(text(item.last_played_at, "unbekannt"))} · aktueller Name ${escapeHtml(text(item.current_device_name, "-"))} · damals ${escapeHtml(text(item.device_name_snapshot, "-"))}</small></div>` : "";
    } else if (selected.type === "station") {
      const item = (stats.by_station || []).find((row) => (row.station_display_name || row.station) === selected.key);
      title = `Sender: ${text(selected.key)}`;
      specific = item ? `<div class="event-row"><span>Details</span><strong>${escapeHtml(text(item.plays, 0))} Plays · ${escapeHtml(formatDuration(item.seconds || 0))}</strong><small>zuletzt ${escapeHtml(text(item.last_played_at, "unbekannt"))}</small></div>` : "";
    } else if (selected.type === "preset") {
      const item = (stats.top_presets || []).find((row) => String(row.preset_button) === selected.key);
      title = `Preset ${selected.key}`;
      specific = item ? `<div class="event-row"><span>Details</span><strong>${escapeHtml(text(item.plays, 0))} Plays · ${escapeHtml(formatDuration(item.seconds || 0))}</strong><small>zuletzt ${escapeHtml(text(item.last_played_at, "unbekannt"))}</small></div>` : "";
    } else if (selected.type === "timer" && stats.timer) {
      const labels = window.BasswiesnI18n.playbackOutcomes();
      const timer = timerSummary(stats.timer, labels);
      title = labels.timer;
      specific = `<div class="event-row"><span>${escapeHtml(timer.title)}</span><strong>${escapeHtml(timer.counts)}</strong><small>${escapeHtml(formatDuration(stats.timer.seconds || 0))}</small></div>`;
    } else if (selected.type === "trigger") {
      const item = (stats.top_triggers || []).find((row) => row.trigger_type === selected.key);
      title = `Trigger: ${text(selected.key)}`;
      specific = item ? `<div class="event-row"><span>Details</span><strong>${escapeHtml(text(item.plays, 0))} Plays · ${escapeHtml(formatDuration(item.seconds || 0))}</strong></div>` : "";
    } else if (selected.type === "server") {
      const server = stats.server || {};
      title = "Server Statistik";
      specific = `<div class="event-row"><span>Runtime</span><strong>${escapeHtml(formatDuration(server.total_runtime_seconds || 0))} total</strong><small>aktueller Lauf ${escapeHtml(formatDuration(server.current_uptime_seconds || 0))} · Neustarts ${escapeHtml(text(server.restart_count, 0))}</small></div>`;
    }
    box.innerHTML = `<div class="stats-detail-head"><strong>${escapeHtml(title)}</strong><small>Auswertung über bis zu 20 Jahre gespeicherte Nutzung.</small></div>${specific}<div class="stats-detail-grid"><section><h4>Jahre</h4>${yearly || '<div class="empty">Noch keine Jahresdaten.</div>'}</section><section><h4>Verknüpfte Radios</h4>${linked || '<div class="empty">Keine verknüpften Radios.</div>'}</section><section><h4>Historische Radios</h4>${removed || '<div class="empty">Keine entfernten Radios.</div>'}</section></div>`;
  }

  statsBox.addEventListener("change", event => {
    const { id, value } = event.target;
    if (id !== "listening-period" || !["today", "7d", "30d", "all"].includes(value)) return;
    listeningPeriod = value;
    statsBox.querySelector(".listening-result").innerHTML = periodHtml(getStats()?.listening?.periods?.[value]);
  });

  statsBox.addEventListener("click", event => {
    const button = event.target.closest("[data-stats-detail]");
    if (!button) return;
    selected = { type: button.dataset.statsDetail || "overview", key: button.dataset.statsKey || "" };
    renderPlaybackStatsDetail();
  });

  return { render: renderPlayback, statistics: renderPlaybackStatistics };
}
