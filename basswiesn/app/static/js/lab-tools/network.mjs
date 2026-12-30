import {connect, controls, facts, unit} from "./observe.mjs";
import {renderTrace} from "./link-trace.mjs";

const stamp = at => Number.isSafeInteger(at) ? new Date(at * 1000).toLocaleString() : "—";
const ms = value => Number.isFinite(value) && value >= 0 ? unit(value, "ms") : "—";
const isCount = value => Number.isSafeInteger(value) && value >= 0;

function description(row, t) {
  const code = row.status ? "HTTP " + row.status : t("Keine HTTP-Antwort", "No HTTP response");
  return (row.ok ? "OK" : t("Fehler", "Error")) + " · " + code + " · " + ms(row.ms);
}

// Bucket by the observed timestamps rather than by index. A gap without
// requests is not a successful request, zero latency or an outage.
function chart(rows, errors, {t, esc}) {
  if (!rows.length) return "";
  const begin = rows[0].at, end = rows.at(-1).at;
  const count = Math.min(24, Math.max(1, end - begin + 1));
  const bins = Array.from({length: count}, () => ({n:0, sum:0}));
  for (const row of rows) {
    if (errors ? row.ok : !row.ok || !isCount(row.ms)) continue;
    const bin = bins[Math.floor(count * (row.at - begin) / (end - begin + 1))];
    bin.n++;
    if (!errors) bin.sum += row.ms;
  }
  const values = bins.map(bin => !bin.n ? null : errors ? bin.n : Math.round(10 * bin.sum / bin.n) / 10);
  const peak = Math.max(...values);
  const title = errors ? t("Fehler je Zeitabschnitt", "Errors per interval")
    : t("Mittlere Antwortzeit erfolgreicher Abfragen", "Mean successful request time");
  if (!bins.some(bin => bin.n)) return `<p>${errors ? "HTTP: " + t("Keine Fehler erfasst.", "No errors recorded.")
    : t("Keine bestätigten Antwortzeiten.", "No confirmed response times.")}</p>`;
  const bars = values.map((value, i) => {
    if (value == null) return "";
    const w = 360 / count, height = Math.max(2, 72 * value / Math.max(1, peak));
    const from = begin + Math.ceil(i * (end - begin + 1) / count);
    return `<rect x="${i*w + 1}" y="${75-height}" width="${Math.min(w-2,24)}" height="${height}" fill="currentColor">
      <title>${esc(stamp(from))}: ${errors ? value : ms(value)} (n=${bins[i].n})</title></rect>`;
  }).join("");
  return `<figure><figcaption>${title} · Max. ${errors ? peak : ms(peak)}</figcaption>
    <svg viewBox="0 0 360 78" role="img" aria-label="${esc(title)}" class="tools-chart">
    <path d="M0 75H360" stroke="currentColor" opacity=".35"/>${bars}</svg>
    <small>${esc(stamp(begin))} → ${esc(stamp(end))}</small></figure>`;
}

function logList(parent, rows, {t, esc}) {
  const filter = parent.querySelector("[data-errors]");
  const list = parent.querySelector("ol");
  const more = parent.querySelector("[data-more]");
  let visible, page;
  function append() {
    list.insertAdjacentHTML("beforeend", visible.slice(page, page + 25).map(row =>
      `<li>${esc(stamp(row.at))} · ${esc(description(row,t))}</li>`).join(""));
    page += 25;
    more.hidden = page >= visible.length;
  }
  filter.onchange = () => {
    visible = rows.filter(row => !filter.checked || !row.ok).reverse();
    list.textContent = visible.length ? "" : "HTTP: " + t("Keine Fehler erfasst.", "No errors recorded.");
    page = 0;
    append();
  };
  more.onclick = append;
  filter.onchange();
}

const duration = seconds => isCount(seconds)
  ? Math.floor(seconds/3600) + " h " + Math.floor(seconds/60)%60 + " min" : null;

function watchdog(w, {t,esc}) {
  if (!Array.isArray(w?.stream_ends)) return "";
  const outcomes = {
    PLAYBACK_VERIFIED:t("Radio meldete wieder Wiedergabe", "Radio reported playback again"),
    READBACK_DIVERGED:t("Zurückgelesener Zustand weicht ab", "Device state diverged"),
    USER_STANDBY:t("Standby erkannt", "Standby detected"),
    SKIPPED:t("Kein Neustart versucht", "No restart attempted"),
  };
  const checks = {
    PLANNED:t("Geplant","Planned"), RUNNING:t("In Bearbeitung","In progress"),
    RECOVERED:t("Prüfung wieder erfolgreich","Check passed again"), FAILED:t("Fehlgeschlagen","Failed"),
    CANCELLED:t("Abgebrochen","Cancelled"), COOLDOWN:t("Wartezeit","Cooldown"), DENIED:t("Blockiert","Blocked"),
  };
  const rows = w.stream_ends.map(({at,outcome}) => `<li>${esc(stamp(at))} · ${Object.hasOwn(outcomes,outcome)
    ? outcomes[outcome] : t("Ergebnis unbestätigt", "Outcome unconfirmed")}</li>`);
  return `<article class="tools-card" data-watchdog>
    <h4>${t("Wiedergabeüberwachung", "Playback watchdog")}</h4>
    <small>${t("Letzte gespeicherte Werte, unabhängig vom Zeitraum. Eine erfolgreiche Abfrage bestätigt keinen hörbaren Ton.",
      "Latest saved values across all time. A successful poll does not confirm audible sound.")}</small>
    ${facts([
      [t("Letzte Abfrage", "Last poll"),stamp(w.last_poll_at)],
      [t("Zuletzt erfolgreich", "Last successful poll"),stamp(w.last_success_at)],
      [t("Zuletzt fehlgeschlagen", "Last failed poll"),stamp(w.last_failure_at)],
      [t("Fehler in Folge", "Consecutive failures"),w.failures],
      [t("Wartezeit nach Fehler", "Backoff after failure"),unit(w.backoff_seconds,"s")],
      [t("Längste beobachtete Wiedergabe", "Longest observed playback"),duration(w.longest_playback_seconds)],
      [t("Letzte automatische Prüfung ohne Radiobefehl", "Last automatic check without radio writes"),
        Object.hasOwn(checks,w.last_check_status) ? checks[w.last_check_status] : null],
    ],esc)}
    <h5>${t("Nach gemeldetem Streamende", "After a reported stream end")}</h5>
    ${rows.length ? `<ol>${rows.join("")}</ol>` : `<p>${t("Keine Einträge.", "No entries.")}</p>`}
    <small>${t("Bis zu fünf Entscheidungen aus dem Protokoll. Kein fester Neustart nach sechs Stunden.",
      "Up to five decisions from the log. No scheduled restart after six hours.")}</small>
  </article>`;
}

function firmwareMessages(log, {t,esc}) {
  if (!log?.counts || !isCount(log.captured_at)) return "";
  const labels = {
    CLOCK:t("Standby mit Uhr", "Standby with clock"),
    NO_CLOCK:t("Standby ohne Uhr", "Standby without clock"),
    PRESET:t("Presettaste gedrückt", "Preset key press"),
    PRESET_HOLD:t("Presettaste gehalten", "Preset key held"),
    CHARGING:t("Akku wird geladen", "Charging"),
    DISCHARGING:t("Akku entlädt sich", "Discharging"),
    FULL:t("Akku vollständig geladen", "Fully charged"),
    WIFI_RECONNECTING:t("WLAN verbindet sich erneut", "Wi-Fi reconnection in progress"),
    SYNC_LOSS:t("Taktsynchronisation verloren", "Clock synchronization lost"),
    DRIFT:t("Taktabweichung gemeldet", "Clock drift reported"),
    CONVERGED:t("Taktmodell hat sich eingependelt", "Clock model converged"),
  };
  const rows = Object.entries(labels).filter(([key])=>isCount(log.counts[key]) && log.counts[key])
    .map(([key,title])=>[title,log.counts[key]]);
  if (!rows.length) return "";
  return `<details data-firmware-messages><summary>${t("Firmwaremeldungen", "Firmware messages")} ·
    ${esc(stamp(log.captured_at))}</summary>
    <small>${t("Meldungen im letzten gespeicherten Protokoll, kein aktueller Zustand und keine Anzahl von Tastendrücken.",
      "Counts in the last saved log, not the current state or the number of button presses.")}</small>
    ${facts(rows,esc)}
    ${log.counts.CONVERGED ? `<small>${t("Das Taktmodell bestätigt keine hörbar synchrone Wiedergabe.",
      "The clock model does not prove that the sound is in sync.")}</small>` : ""}</details>`;
}

function diagnostics(d, {t, esc}) {
  if (d?.source !== "SAVED_EVIDENCE" || d.radio_contacted !== false) return "";
  const power = d.power === "AC" ? t("Netzteil", "External power")
    : d.power === "BATTERY" ? t("Akku", "Battery") : null;
  const codes = Array.isArray(d.fault_codes) ? d.fault_codes.join(", ") : "";
  return `<article class="tools-card" data-diagnostics>
    <h4>${t("Gespeicherte Selbstdiagnose", "Saved device diagnostics")}</h4>
    <small>${t("Letzte Befunde unabhängig vom Zeitraum. Kein Live-Status. „—“ bedeutet unbekannt, nicht fehlerfrei.",
        "Latest findings across all time. Not a live status. “—” means unknown, not fault-free.")}</small>
    ${facts([
      [t("Neustart bestätigt am", "Restart confirmed at"), stamp(d.last_verified_reboot_at)],
      [t("Laufzeit bei Erfassung", "Uptime at capture"), duration(d.uptime_seconds)],
      [t("Laufzeit erfasst am", "Uptime recorded at"), stamp(d.uptime_observed_at)],
      [t("Start geschätzt", "Estimated boot time"), stamp(d.estimated_boot_at)],
      [t("Stromversorgung", "Power supply"), power],
      [t("Akku", "Battery"), unit(d.battery_pct,"%")],
      [t("Akkutemperatur", "Battery temperature"), unit(d.temperature_c,"°C")],
      [t("Akkuspannung", "Battery voltage"), unit(d.voltage_v,"V")],
      [t("Messung", "Sample"), d.sensor_source ? d.sensor_source+" · "+stamp(d.sensor_observed_at) : null],
      [t("Grenzwerte: Temperatur / Spannung", "Limits: temperature / voltage"),
        (unit(d.temperature_limit_c,"°C") ?? "—")+" / "+(unit(d.voltage_limit_v,"V") ?? "—")],
      [t("Protokollierte Fehler", "Logged faults"), codes ? codes+" · "+stamp(d.faults_observed_at) : null],
    ], esc)}${firmwareMessages(d.firmware_messages,{t,esc})}</article>${watchdog(d.watchdog, {t,esc})}`;
}

function report(data, ctx) {
  const {t, esc} = ctx;
  ctx.root.querySelector("[data-saved]").innerHTML = diagnostics(data.diagnostics, ctx);
  const rows = data.timeline;
  const label = t("Letzter gespeicherter Kontakt", "Last recorded contact");
  const detail = ctx.root.querySelector("[data-history]");
  const findings = data.patterns || {};
  detail.innerHTML = facts([
    [t("Gerät", "Device"), data.name || data.device_id],
    [t("Modell", "Model"), data.model || null], ["Firmware", data.firmware || null],
    [label, stamp(data.last_seen)],
    [t("Abfragen", "Requests"), data.sample_count],
    [t("Fehler", "Errors"), rows.length ? data.failures : null],
    [t("Davon HTTP / Transport", "Of which HTTP / transport"), rows.length
      ? (data.errors.HTTP ?? 0) + " / " + (data.errors.TRANSPORT ?? 0) : "— / —"],
    [t("Mittelwert / Streuung", "Mean / standard deviation"), ms(data.mean_ms) + " / " + ms(data.variation_ms)],
    [t("Längste Serie ohne HTTP-Antwort", "Longest run without HTTP reply"), rows.length ? findings.longest_no_http_run : null],
  ], esc);
  if (!data.trace?.revision) {
    detail.insertAdjacentHTML("beforeend", `<p>${t("Gespeicherte Messreihe","Saved readings")} · ${t("WLAN: ","Wi-Fi: ")}— · ICMP: —</p>`);
  }
  if (findings.longest_no_http_run>=3) {
    const alert = t("Mindestens drei fehlende Antworten in Folge (Abstand höchstens 3 Min.). Letzter Beginn: ",
      "At least three consecutive missing responses (at most 3 min apart). Last start: ");
    const returns = t("Serien mit anschließender HTTP-Antwort: ","Runs followed by an HTTP reply: ");
    detail.insertAdjacentHTML("beforeend",`<p class="tools-error">${alert}${esc(stamp(findings.last_burst_start))}.
      ${returns}${esc(findings.http_returns_after_burst)}</p>`);
  }
  if (findings.player_slowdown) {
    detail.insertAdjacentHTML("beforeend",`<p class="tools-error">${t("Player antwortet langsamer. Median der letzten 5 erfolgreichen Abfragen gegenüber zuvor:",
      "Player replies are slower. Median of the last 5 successful requests versus earlier:")}
      ${esc(ms(findings.player_recent_ms))} / ${esc(ms(findings.player_previous_ms))}</p>`);
  }
  if (!rows.length) {
    detail.insertAdjacentHTML("beforeend", `<p>${t("Keine abgeschlossenen Abfragen in diesem Zeitraum.",
      "No completed requests in this period.")}</p>`);
    return;
  }
  detail.insertAdjacentHTML("beforeend", `${data.limited ? `<p>${t("Nur die letzten 2.000 Abfragen.",
      "Only the latest 2,000 requests.")}</p>` : ""}
    <div class="tools-grid">${chart(rows, false, ctx)}${chart(rows, true, ctx)}</div>
    <details><summary>${t("Verlauf und Fehler", "History and errors")}</summary>
    <label><input type="checkbox" data-errors ${data.failures ? "checked" : ""}>${t("Nur Fehler","Errors only")}</label>
    <ol></ol><button type="button" class="command" data-more>${t("Ältere anzeigen","Show older")}</button></details>`);
  logList(detail, rows, ctx);
}

function statusPages(display, role, signals, {t,esc}) {
  if (display?.version !== 1) return "";
  const pages = [
    [t("Netzwerk","Network"), stamp(display.observed_at),
      ["IP",display.ip],["WLAN",signals[display.wifi] || null]],
    [t("Wiedergabe","Playback"),stamp(display.observed_at),
      [t("Quelle","Source"),display.source],["Multiroom",role[display.role] || null]],
    [t("Gespeicherte Meldungen","Saved reports"),null,
      [t("Radio → Server","Radio → server"),stamp(display.last_inbound_report)],
      [t("Laufzeit","Uptime"),duration(display.uptime_seconds)], [t("Erfasst","Captured"),stamp(display.uptime_observed_at)],
      [t("Frühere Fehler","Previous faults"),display.previous_faults?.join(", ") || null],
      [t("Erfasst","Captured"),stamp(display.faults_observed_at)]],
  ];
  return `<details data-status-pages><summary>${t("Statusseiten für das Display","Display status pages")}</summary>
    <small>${t("Vorschau im Browser. Radio → Server zeigt die letzte gespeicherte Meldung, nicht den aktuellen Verbindungszustand.",
      "Browser preview. Radio → server shows the last recorded report, not current connectivity.")}</small>
    <div class="tools-grid">${pages.map(([heading,at,...lines])=>
    `<article class="tools-display"><h4>${esc(heading)}</h4>${facts(lines,esc)}
      ${at?`<small>${esc(at)}</small>`:""}</article>`).join("")}</div></details>`;
}

const signalNames = t => ({Poor:t("Schwach","Poor"), Marginal:t("Grenzwertig","Marginal"), Good:t("Gut","Good"),
                          Excellent:t("Sehr gut","Excellent")});

function livePanel(ctx) {
  const {root, t, esc} = ctx;
  const area = root.querySelector("[data-live]");
  const address = root.querySelector("[data-address]");
  const samples = [];
  const role = {solo:t("Einzelradio","Standalone"), master:t("Hauptradio","Coordinator"), member:t("Mitglied","Member")};
  const signals = signalNames(t);
  const statuses = {PLAY_STATE:t("Spielt","Playing"), PAUSE_STATE:t("Pause","Paused"), STOP_STATE:t("Gestoppt","Stopped"),
    BUFFERING_STATE:t("Puffert","Buffering"), INVALID_SOURCE:t("Quelle ungültig","Invalid source")};
  let privatePreview;
  address.onchange = () => {
    const preview = area.querySelector("[data-status-pages]");
    if (address.checked || !privatePreview || !preview) return;
    const expanded = preview.open;
    preview.outerHTML = statusPages(privatePreview,role,signals,ctx);
    area.querySelector("[data-status-pages]").open = expanded;
  };
  return connect(ctx, observation => {
    privatePreview = null;
    if (!observation || observation.radio_write === true || !isCount(observation.observed_at)) {
      samples.length = 0;
      area.replaceChildren();
      return;
    }
    const o = observation;
    const wifi = o.wifi?.net_stats_available === true ? o.wifi : null;
    const running = wifi?.wireless_interface_running;
    const rssi = running === true && Object.hasOwn(signals, wifi.wireless_signal_label)
      ? signals[wifi.wireless_signal_label] : null;
    const channel = running === true && wifi.wireless_band_ghz && wifi.wireless_channel_hint
      ? unit(wifi.wireless_band_ghz, "GHz") + " · " + wifi.wireless_channel_hint : null;
    const status = Object.hasOwn(statuses, o.status) ? statuses[o.status] : null;
    const echo = o.echo;
    const ping = echo?.sent===3 && isCount(echo.received) && echo.received<=3 ?
      ms(echo.mean_ms)+" · "+echo.received+"/3 · "+unit(echo.missing_pct,"%") : null;
    samples.push({at:o.observed_at, ok:true, ms:o.observed_ms, rssi, ping});
    if (samples.length > 20) samples.shift();
    const expanded = area.querySelector("[data-status-pages]")?.open;
    if (o.display?.version === 1) privatePreview = {...o.display, ip:null};
    area.innerHTML = facts([
      [t("Antwort /now_playing", "Response /now_playing"), ms(o.observed_ms)],
      ...(Object.hasOwn(o,"reading_saved") ? [[t("Messreihe","Saved readings"), o.reading_saved ?
        t("Gespeichert · Verlauf neu laden","Saved · refresh history") : t("Nicht gespeichert","Not saved")]] : []),
      ...(Object.hasOwn(o,"echo") ? [[t("Ping · Antworten · Verlust","Ping · replies · loss"),
        ping ?? t("Nicht verfügbar", "Unavailable")]] : []),
      [t("WLAN-Schnittstelle", "Wi-Fi interface"), running === true ? t("Aktiv","Active")
        : running === false ? t("Inaktiv","Inactive") : null],
      [t("Signal laut Radio", "Signal reported by radio"), rssi],
      [t("Band / Kanalhinweis", "Band / suggested channel"), channel],
      [t("Rolle", "Role"), Object.hasOwn(role,o.group) ? role[o.group] : null],
      [t("Quelle", "Source"), o.source], [t("Wiedergabe", "Playback"), status],
    ], esc) + statusPages(address.checked ? o.display : privatePreview,role,signals,ctx);
    const pages = area.querySelector("[data-status-pages]");
    if (pages && expanded) pages.open = true;
    if (samples.length > 1) {
      const byTime = [...samples].sort((a,b) => a.at-b.at);
      area.insertAdjacentHTML("beforeend", `${chart(byTime, false, ctx)}
        <details><summary>${t("Abfragen in dieser Ansicht", "Readings in this view")}</summary><ol>
        ${byTime.reverse().map(row => `<li>${esc(stamp(row.at))} · ${esc(ms(row.ms))} · ${esc(row.rssi ?? "—")}${row.ping?" · ICMP: "+esc(row.ping):""}</li>`).join("")}
        </ol></details>`);
    }
  }, true);
}

async function history(ctx, key, hours, signal, compact=false, around=null) {
  const url = "/api/lab/tools/" + encodeURIComponent(key) + "/network?hours=" + hours;
  const range = around == null ? "" : "&around=" + around;
  const data = await ctx.api.getJson(compact ? url + range + "&summary=true" : url, {signal, cache:"no-store"});
  if (data?.device_id !== key || data.hours !== hours || (data.around ?? null) !== around
      || data.source !== "DEVICE_INTERACTIONS" || typeof data.limited !== "boolean"
      || data.radio_contacted !== false || !isCount(data.sample_count) || data.sample_count > 2000
      || !isCount(data.failures) || data.failures > data.sample_count) throw Error("INVALID_NETWORK_HISTORY");
  if (compact) {
    if (data.sample_count ? !isCount(data.latest_at) : data.latest_at !== null)
      throw Error("INVALID_NETWORK_SUMMARY");
    if (around !== null && (typeof data.partial !== "boolean"
        || !isCount(data.replies) || data.replies > data.sample_count
        || data.sample_count - data.replies > data.failures
        || (data.sample_count && Math.abs(around - data.latest_at) > 90)))
      throw Error("INVALID_NETWORK_WINDOW");
    return data;
  }
  if (!Array.isArray(data.timeline) || data.timeline.length !== data.sample_count
      || !data.errors || typeof data.errors !== "object" || Array.isArray(data.errors)
      || !data.timeline.every((r,i,rows) => typeof r?.ok === "boolean" && isCount(r.at)
        && (!i || rows[i-1].at <= r.at) && (r.status == null || isCount(r.status))
        && (!r.ok || (r.status >= 200 && r.status < 300))
        && (r.ms == null || isCount(r.ms)))) throw Error("INVALID_NETWORK_HISTORY");
  const failed = data.timeline.filter(row => !row.ok);
  const http = failed.filter(row => row.status > 0).length;
  if (failed.length !== data.failures || (data.errors.HTTP ?? 0) !== http
      || (data.errors.TRANSPORT ?? 0) !== failed.length - http) throw Error("INVALID_NETWORK_HISTORY");
  return data;
}

function summary(data, t) {
  if (!data) return t("Nicht verfügbar", "Unavailable");
  if (data.around != null) {
    const missing = data.sample_count - data.replies;
    const errorsWithReply = data.failures - missing;
    return [
      ...(data.sample_count ? [
        t("HTTP-Antworten", "HTTP replies") + ": " + data.replies +
          (errorsWithReply ? " (" + t("Fehler: ","Errors: ") + errorsWithReply + ")" : ""),
        t("Keine HTTP-Antwort", "No HTTP response") + ": " + missing,
        t("Zuletzt: ","Latest: ") + stamp(data.latest_at),
      ] : [t("Keine Abfragen", "No requests")]),
      data.partial ? t("Ausschnitt", "Partial history") : "",
    ].filter(Boolean).join(" · ");
  }
  if (!data.sample_count) return t("Keine Abfragen", "No requests");
  return [
    t("Abfragen: ","Requests: ") + data.sample_count,
    t("Fehler: ","Errors: ") + data.failures,
    "Ø " + ms(data.mean_ms),
    t("Zuletzt: ","Latest: ") + stamp(data.latest_at),
    data.limited ? t("Ausschnitt", "Partial history") : "",
  ].filter(Boolean).join(" · ");
}

function addReports(data, select, {root,t,esc}) {
  const reports = data.reports;
  if (!Array.isArray(reports?.recent) || !reports.counts) return;
  const labels = {
    FINISH:t("Stream beendet", "Stream ended"),
    USER_STOP:t("Stopp durch Nutzer", "User stop"),
    USER_PAUSE:t("Pause durch Nutzer", "User pause"),
    SYSTEM_STOP:t("Stopp durch das System", "System stop"),
    ERROR:t("Stopp mit Fehlermeldung", "Stop with error"),
    SYSTEM_PAUSE:t("Systempause", "System pause"),
    BUFFER_UNDERFLOW:t("Wiederanlauf nach leerem Puffer", "Restart after buffer underrun"),
  };
  const group = document.createElement("optgroup");
  group.label = t("Wiedergabemeldungen", "Playback reports");
  for (const row of reports.recent.slice(0,25)) {
    if (!isCount(row?.at) || !row.at || !Object.hasOwn(labels,row.kind)) continue;
    const p = row.position;
    const position = isCount(p) ? [Math.floor(p/3600), Math.floor(p/60)%60, p%60]
      .map(value=>String(value).padStart(2,"0")).join(":") : "—";
    group.append(new Option(stamp(row.at)+" · "+labels[row.kind]+" · "+position, String(row.at)));
  }
  if (!group.childElementCount && !reports.limited) return;
  const stats = Object.entries(labels).filter(([key])=>isCount(reports.counts[key]) && reports.counts[key])
    .map(([key,label])=>[label,reports.counts[key]]);
  if (reports.counts.FINISH && isCount(reports.finishes_near_six_hours)) {
    stats.push([labels.FINISH+" · 06:00:00 ±60 s",reports.finishes_near_six_hours]);
  }
  const title = esc(group.label);
  const note = t("Meldungen können sich wiederholen. Die Position ist keine Laufzeit. Zum Verbindungscheck andere Räume vergleichen.",
    "Reports may repeat. The position is not elapsed wall time. Compare other rooms to check connectivity.");
  root.querySelector("[data-reports]").innerHTML = `<h5>${title}</h5>${facts(stats,esc)}
    ${reports.limited?`<p>${t("Ausschnitt", "Partial history")}</p>`:""}
    <small>${note} ${t("Gemeldete Position", "Reported position")}: hh:mm:ss</small>`;
  if (group.childElementCount) select.append(group);
}

export async function render(ctx) {
  const {root, t, esc, signal, id, rooms} = ctx;
  const entries = rooms.filter(r => r.device_id && !r.protected);
  const selected = entries.find(r => r.device_id === id);
  if (!selected) {
    root.textContent = t("Zuerst ein freigegebenes Radio auswählen.", "Select an eligible radio first.");
    return;
  }
  const names = new Map();
  const key = room => (room.name || room.device_id).trim().normalize().toLowerCase();
  for (const room of entries) names.set(key(room), (names.get(key(room)) ?? 0) + 1);
  const label = room => names.get(key(room)) > 1 && room.name ? room.name + " · " + room.device_id : room.name || room.device_id;
  root.innerHTML = `<h3>${t("Netzwerk","Network")} · ${esc(label(selected))}</h3>
    <article class="tools-card">
      <h4>${t("Aktuell am Radio", "Current radio readings")}</h4>
      <label><input type="checkbox" data-echo>${t("Zusätzlich 3 Pings pro Messung","Include 3 pings per reading")}</label>
      <label><input type="checkbox" data-save-reading>${t("Messreihe lokal speichern (bis zu 500 Messungen, Verlauf bis 31 Tage)",
        "Save readings locally (up to 500 samples, history up to 31 days)")}</label>
      <label><input type="checkbox" data-address>${t("IP-Adresse in Statusvorschauen anzeigen","Show IP address in status previews")}</label>
      ${controls(t)}
      <div data-live></div>
      <small>${t("Antwortzeit: BASSWIESN → /now_playing. WLAN-Werte aus /netStats. Ping misst nur fehlende ICMP-Antworten im LAN, nicht verlorene Audiodaten. Bei gesperrtem Ping keine Auswertung. „—“ bedeutet unbekannt.",
        "Response time: BASSWIESN → /now_playing. Wi-Fi from /netStats. Ping loss means missed LAN echo replies, not missing audio. No measurement if ping is unavailable. “—” means unknown.")}</small>
    </article>
    <article class="tools-card">
      <h4>HTTP · ${t("Gespeicherte Abfragen", "Recorded requests")}</h4>
      <div class="tools-row"><label>${t("Zeitraum", "Time range")}
        <select data-hours><option value="1">1 h</option><option value="6">6 h</option>
          <option value="24" selected>24 h</option><option value="168">${t("7 Tage","7 days")}</option>
          <option value="744">${t("31 Tage","31 days")}</option></select></label>
        <button type="button" class="command" data-refresh-history>${t("Verlauf neu laden","Refresh history")}</button>
      </div>
      <small>${t("Lokales Protokoll aller abgeschlossenen Radioabfragen ohne Cache. Mittelwert und Standardabweichung nur für erfolgreiche Aufrufe. Fehler sind keine Belege für einen WLAN-Abbruch.",
        "Local log of completed, uncached radio requests. Mean and standard deviation use successful requests only. Errors do not prove a Wi-Fi disconnect.")}</small>
      <div data-history role="status"></div>
      <div data-link-trace></div>
    </article>
    <div data-saved></div>
    <article class="tools-card">
      <h4>${t("Alle Radios", "All radios")}</h4>
      <div data-reports></div>
      <label data-window-picker hidden>${t("Zeitraum", "Time range")} · ±90 s
        <select data-around></select>
        <small data-window-hint>${t("±90 s um den Fehler. Auch HTTP-Fehler sind Antworten. Ohne Abfrage ist der Zustand unbekannt.",
          "±90 s around the error. HTTP errors are replies too. No request means unknown status.")}</small>
      </label>
      <button type="button" class="command" data-overview>${t("Gespeicherte Daten vergleichen", "Compare saved data")}</button>
      <small>${t("Gleicher Zeitraum, kein Radiokontakt.", "Same period, no radio contact.")}</small>
      <div data-comparison role="status"></div>
    </article>`;
  const pauseForClear = livePanel(ctx);
  const hours = root.querySelector("[data-hours]");
  const detail = root.querySelector("[data-history]");
  const compare = root.querySelector("[data-overview]");
  const overview = root.querySelector("[data-comparison]");
  const picker = root.querySelector("[data-window-picker]");
  const around = root.querySelector("[data-around]");
  const hint = root.querySelector("[data-window-hint]");
  around.onchange = () => {
    overview.replaceChildren();
    hint.hidden = !around.value || !around.selectedOptions[0]?.parentElement?.hasAttribute("data-failures");
  };
  const refresh = root.querySelector("[data-refresh-history]");
  const loading = t("Lade gespeicherte Abfragen …", "Loading recorded requests…");
  let owner;
  const current = reader => reader === owner && !signal.aborted && root.isConnected;
  signal.addEventListener("abort", () => owner?.abort(), {once:true});
  async function load() {
    owner?.abort();
    const reader = owner = new AbortController();
    overview.replaceChildren();
    picker.hidden = true;
    around.replaceChildren();
    root.querySelector("[data-reports]").replaceChildren();
    around.disabled = false;
    root.querySelector("[data-link-trace]").replaceChildren();
    root.querySelector("[data-saved]").replaceChildren();
    detail.textContent = loading;
    refresh.disabled = compare.disabled = true;
    try {
      const data = await history(ctx, id, Number(hours.value), reader.signal);
      if (current(reader)) {
        report(data, ctx);
        const times = new Set();
        around.add(new Option(t("Zeitraum", "Time range") + ": " + data.hours + " h", ""));
        const failures = document.createElement("optgroup");
        failures.label = t("Fehlerzeitpunkt", "Failure time");
        failures.dataset.failures = "";
        for (const row of data.timeline.slice().reverse()) {
          if (row.ok || !row.at || times.has(row.at)) continue;
          times.add(row.at);
          failures.append(new Option(stamp(row.at) + " · " + description(row,t), String(row.at)));
          if (times.size === 25) break;
        }
        if (times.size) around.append(failures);
        addReports(data,around,ctx);
        picker.hidden = around.options.length < 2;
        around.selectedIndex = picker.hidden ? 0 : 1;
        hint.hidden = !times.size;
        renderTrace(ctx,data.trace,load,{stamp,ms,chart,signals:signalNames(t),pauseForClear,target:label(selected)});
      }
    } catch {
      if (current(reader)) detail.textContent = t("Verlauf nicht bestätigt. Bitte neu laden.",
        "History unconfirmed. Please reload.");
    } finally {
      if (current(reader)) refresh.disabled = compare.disabled = false;
    }
  }
  compare.onclick = async () => {
    const reader = owner, period = Number(hours.value);
    if (!current(reader) || compare.disabled) return;
    const anchor = Number(around.value) || null;
    compare.disabled = around.disabled = true;
    overview.textContent = loading;
    // At most three local database reads in flight. Keep summaries, not
    // hundreds of devices' raw logs or a second retained network database.
    const lines = [], queue = entries.entries();
    async function worker() {
      for (const [index, room] of queue) {
        if (!current(reader)) return;
        const row = await history(ctx, room.device_id, period, reader.signal, true, anchor).catch(() => null);
        lines[index] = [label(room), summary(row, t)];
      }
    }
    await Promise.all([worker(), worker(), worker()]);
    if (current(reader)) {
      const heading = anchor === null ? "" : `<p>${esc(stamp(anchor))} ±90 s</p>`;
      overview.innerHTML = heading + facts(lines, esc);
      compare.disabled = around.disabled = false;
    }
  };
  hours.onchange = refresh.onclick = load;
  await load();
}
