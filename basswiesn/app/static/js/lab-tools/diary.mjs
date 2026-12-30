// Only saved data. Changing the title archive setting never starts a radio read.
const path = "/api/lab/diary";
function node(tag, label = "", cls = "") {
  const el = document.createElement(tag);
  el.className = cls;
  el.textContent = label;
  return el;
}
const row = () => node("div", "", "tools-row");
const card = () => node("section", "", "tools-card");
function button(label, click, disabled = false) {
  const btn = node("button", label, "command");
  btn.type = "button";
  btn.disabled = disabled;
  btn.onclick = click;
  return btn;
}
function field(name, control) {
  const label = node("label", name);
  label.append(control);
  return label;
}
function duration(seconds) {
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .map(value => String(value).padStart(2, "0")).join(":");
}

function breakdown(title, values, field = "seconds") {
  const section = node("details");
  const list = node("dl");
  const peak = Math.max(1, ...values.map(v => v[field]));
  for (const item of values) {
    const bar = node("meter", "", "tools-chart");
    bar.max = peak;
    bar.value = item[field];
    bar.setAttribute("aria-hidden", "true");
    const value = node("dd", field === "seconds" ? duration(item.seconds) : String(item.count));
    value.append(bar);
    list.append(node("dt", [item.name, item.artist].filter(Boolean).join(" – ")), value);
  }
  section.append(node("summary", title), list);
  return section;
}

function stationHistory(rows, t) {
  const section = node("details");
  const stations = node("div", "", "tools-grid");
  section.append(node("summary", t("Senderverlauf · Top 12","Station history · Top 12")),
    node("small", t("Nach Sendernamen gruppiert. Offline bedeutet, dass die Überwachung den Kontakt zum Radio verloren hat. Das belegt keinen Senderausfall.",
      "Grouped by station name. Offline means the monitor lost contact with the radio, not that the station failed.")),
    stations);
  for (const item of rows) {
    const station = card();
    const list = node("dl");
    list.append(
      node("dt", t("Sitzungsausschnitte","Session excerpts")), node("dd", String(item.sessions)),
      node("dt", t("Spielzeit aller Radios addiert","Total radio time")), node("dd", duration(item.seconds)),
      node("dt", t("Längster Ausschnitt","Longest excerpt")), node("dd", duration(item.longest_seconds)),
      node("dt", t("Beendet, als das Radio offline ging","Ended when radio went offline")), node("dd", String(item.offline_ends)));
    station.append(node("strong", item.name), list);
    stations.append(station);
  }
  return section;
}

function result(data, t, load, allRadios) {
  const report = card();
  const zone = data.timezone;
  const lang = document.documentElement.lang || "en";
  const date = new Intl.DateTimeFormat(lang, {timeZone: zone, dateStyle:"short", timeStyle:"short"});
  const when = seconds => date.format(seconds * 1000);
  const precise = new Intl.DateTimeFormat(lang, {timeZone:zone, year:"numeric", month:"2-digit",
    day:"2-digit", hour:"2-digit", minute:"2-digit", second:"2-digit", timeZoneName:"short"});
  const at = seconds => precise.format(seconds * 1000);
  const range = `${when(data.start)} – ${when(data.end)} · ${zone}`;
  report.append(node("h4", range));
  const heading = t("Geschätzte Spielzeit","Estimated play time");
  let note = t("Nur bestätigte Sitzungen. Gleichzeitige Räume zählen einzeln. Einzelne Titel belegen keine Spieldauer oder hörbaren Ton.",
    "Confirmed sessions only. Concurrent rooms count separately. Track observations do not prove duration or audible output.");
  const stats = allRadios && data.seconds && data.concurrency;
  if (stats && [stats.unique_seconds, stats.overlap_seconds, stats.peak_radios].every(Number.isSafeInteger)) {
    const times = node("dl");
    times.append(
      node("dt", t("Spielzeit aller Radios addiert","Total radio time")), node("dd", duration(data.seconds)),
      node("dt", t("Zeit mit mindestens einem Radio","Time with at least one radio")), node("dd", duration(stats.unique_seconds)),
      node("dt", t("Zeit mit mehreren Radios","Time with multiple radios")), node("dd", duration(stats.overlap_seconds)),
      node("dt", t("Maximal gleichzeitig aktive Radios","Peak simultaneous radios")), node("dd", String(stats.peak_radios)));
    report.append(node("h4", heading, "tools-current"), times);
    note += " " + t("Eine Überschneidung belegt keine synchrone Wiedergabe.",
      "Overlap does not prove synchronized playback.");
  } else {
    const estimate = !data.seconds && data.entries.length ? t("Nicht ermittelbar","Unknown") : duration(data.seconds);
    report.append(node("span", `${heading}: ${estimate}`, "tools-current"));
  }
  report.append(node("small", note));
  if (data.seconds) {
    const stamp = new Intl.DateTimeFormat(lang, data.period === "day"
      ? {timeZone: zone, hour:"2-digit", minute:"2-digit", timeZoneName:"short"}
      : {timeZone: zone, day:"numeric", month:"short"});
    report.append(breakdown(t("Zeitverlauf","Timeline"), data.timeline.map(v =>
      ({name: stamp.format(v.at * 1000), seconds:v.seconds}))));
    for (const [label, rows] of [[t("Radios","Radios"),data.by_radio],
      [t("Sender","Stations"),data.by_station], [t("Quellen","Sources"),data.by_source]]) {
      if (rows.length) report.append(breakdown(`${label} · Top 12`, rows));
    }
    if (data.station_history?.length) report.append(stationHistory(data.station_history, t));
  }
  if (data.track_observations) {
    report.append(node("h4", `${t("Bestätigte Titelbeobachtungen","Confirmed track observations")}: ${data.track_observations}`),
      node("small", t("Je Radio zählt ein Archiveintrag einmal pro gewähltem Zeitraum. Nur der erste und letzte Messpunkt sind gespeichert. Momentaufnahmen zählen nicht. Die Anzahl ist keine Wiedergabezeit.",
        "Each archive entry counts once per radio in the selected period. Only the first and last samples are stored. Snapshots do not count. Counts are not play time.")));
    if (data.by_artist.length) report.append(breakdown(t("Interpreten · Top 12","Artists · Top 12"), data.by_artist, "count"));
    report.append(breakdown(t("Titel · Top 12","Tracks · Top 12"),data.by_title,"count"));
  }
  if (!data.entries.length) {
    report.append(node("p", t("Keine Einträge für diese Auswahl.","No entries for these filters.")));
    return report;
  }
  const pages = Math.ceil(data.count / data.page_size);
  report.append(node("h4", `${t("Einträge","Entries")}: ${data.count}`));
  for (const item of data.entries) {
    const entry = node("article", "", "tools-card");
    const context = [item.radio, item.station, item.source].filter(Boolean).join(" · ");
    if (item.kind === "session") {
      entry.append(node("strong", context), node("span",
        `${at(item.started)} – ${at(item.ended)} · ${duration(item.seconds)}`));
    } else {
      entry.append(node("strong", [item.title,item.artist].filter(Boolean).join(" – ")));
      if (item.album) entry.append(node("span", `Album: ${item.album}`));
      entry.append(node("span", context));
      if (item.kind === "track") {
        entry.append(node("small",t("Titelarchiv","Title archive")));
        if (item.first_seen < item.last_seen) {
          entry.append(node("span", t("Zuerst erfasst: ","First seen: ")+at(item.first_seen)),
            node("span", t("Zuletzt erfasst: ","Last seen: ")+at(item.last_seen)));
        } else entry.append(node("span",t("Einmal erfasst: ","Seen once: ")+at(item.metadata_at)));
        if (item.session_started != null) {
          entry.append(node("small",t("Zeitlich passende Sitzung: ","Matching session window: ")+
            at(item.session_started)+" – "+at(item.session_ended)));
        }
      } else entry.append(node("small",t("Momentaufnahme · ","Snapshot · ")+at(item.metadata_at)));
    }
    report.append(entry);
  }
  if (pages > 1) {
    const links = row();
    links.append(button(t("Zurück","Previous"), () => load(data.page - 1), !data.page),
      node("span", `${data.page + 1} / ${pages}`),
      button(t("Weiter","Next"), () => load(data.page + 1), data.page + 1 >= pages));
    report.append(links);
  }
  return report;
}

function consent(data, name, t, change) {
  const section = card();
  const status = !data.recording ? t("aus","off") : data.passive
    ? t("mit Wiedergabeüberwachung","including playback monitoring") : t("nur manuell","manual only");
  section.append(node("h4", `${t("Titelarchiv","Title archive")} · ${name} · ${status}`),
    node("small", t(
      "Speichert bis zu {limit} Titel aus manuellen Messungen und der Live-Ansicht. Optional kommen in LAB auch bestätigte Titel aus der laufenden Wiedergabeüberwachung hinzu, selbst bei geschlossenem Browser. Keine zusätzlichen Abfragen. Ausschalten behält die Einträge.",
      "Saves up to {limit} tracks from manual readings and live view. In LAB, you can also include confirmed tracks from existing playback monitoring, even with the browser closed. No extra polling. Switching off keeps saved entries.").replace("{limit}", data.track_limit)));
  const buttons = row();
  const clear = () => {
    if (window.confirm(`${name}: ${t("Titelarchiv löschen und ausschalten? Normale Wiedergabesitzungen bleiben erhalten.",
      "Clear and disable the title archive? Normal playback sessions are kept.")}`)) void change("clear");
  };
  if (!data.archive_invalid) buttons.append(data.recording
    ? button(t("Archiv ausschalten","Disable archive"), () => change("disable"))
    : button(t("Archiv einschalten","Enable archive"), () => change("enable")));
  if (data.recording) buttons.append(data.passive
    ? button(t("Nur manuell erfassen","Switch to manual only"), () => change("enable"))
    : button(t("Wiedergabeüberwachung einbeziehen","Include playback monitoring"), () => change("enable_passive")));
  buttons.append(button(t("Titelarchiv löschen","Clear title archive"), clear));
  section.append(buttons);
  return section;
}

export async function render({root, id, rooms, t, signal, api}) {
  const form = node("form", "", "tools-card");
  const period = node("select");
  for (const [value,name] of [["day",t("Tag","Day")],["week",t("Woche","Week")],
    ["month",t("Monat","Month")],["all",t("Letzte 62 Tage","Last 62 days")]]) period.add(new Option(name,value));
  const station = node("select");
  const search = node("input");
  search.type = "search";
  search.maxLength = 120;
  const all = node("input");
  all.type = "checkbox";
  all.checked = !id;
  const filters = row();
  filters.append(field(t("Zeitraum","Period"),period),field(t("Sender","Station"),station),
    field(t("Suche: Titel, Interpret, Album …","Search: track, artist, album…"),search));
  if (id && rooms.length > 1) filters.append(field(t("Alle Radios","All radios"),all));
  const actions = row();
  const earlier = button(t("Früher","Earlier"), () => {offset++; void load();});
  const later = button(t("Später","Later"), () => {offset--; void load();});
  const apply = node("button", t("Anzeigen","Show"), "command primary");
  apply.type = "submit";
  actions.append(earlier,later,apply);
  const status = node("div");
  status.setAttribute("role","status");
  const body = node("div","","tools-pane");
  form.append(node("h4",t("Musik-Tagebuch","Music diary")),
    node("small",t("Bis zu 62 Tage aus lokalen Daten. Diese Ansicht fragt kein Radio ab.",
      "Up to 62 days of local history. This view never contacts a radio.")), filters, actions);
  root.replaceChildren(form,status,body);

  let offset = 0;
  let appliedSearch = "";
  let busy = false;
  function reset() {
    offset = 0;
    station.value = "";
    void load();
  }
  period.onchange = all.onchange = reset;
  station.onchange = () => load();
  form.onsubmit = event => {event.preventDefault(); void load();};
  async function load(page = 0, action = "", revision) {
    if (signal.aborted || busy) return;
    busy = true;
    const device_id = all.checked ? "" : id;
    // Paging buttons refer to the displayed results, not a new search
    // typed since that page was loaded.
    const term = search.value.trim();
    const params = {device_id, period:period.value, offset, station:station.value, search:term,
      page:term===appliedSearch ? page : 0};
    for (const control of form.elements) control.disabled = true;
    body.replaceChildren();
    status.className = "tools-muted";
    status.textContent = t("Wird geladen …","Loading…");
    let data;
    try {
      if (action) {
        if (!revision) throw new Error("DIARY_RELOAD");
        await api.postJson(path + "/recording", {device_id:id, action, consent_revision:revision}, {signal});
        if (signal.aborted) return;
      }
      data = await api.postJson(path, params, {signal});
      if (signal.aborted) return;
      appliedSearch = term;
      station.replaceChildren(new Option(t("Alle Sender","All stations"),""));
      for (const name of new Set([...data.stations,params.station])) if (name) station.add(new Option(name,name));
      station.value = params.station;
      status.textContent = "";
      if (data.archive_invalid) {
        status.className = "tools-error";
        status.textContent = t("Ein Titelarchiv ist nicht lesbar. Sitzungen sind weiter verfügbar.",
          "A title archive could not be read. Sessions are still available.");
      }
      if (device_id) body.append(consent(data,data.room_label || rooms.find(r => r.device_id === id)?.name || id,t,
        mode => load(data.page, mode, data.consent_revision)));
      body.append(result(data,t,load,!device_id));
    } catch {
      if (signal.aborted) return;
      status.className = "tools-error";
      status.textContent = action ? t("Änderung nicht bestätigt. Mit „Anzeigen“ den aktuellen Stand laden und prüfen.",
        "Change not confirmed. Choose Show to check the current status.") : t("Tagebuch nicht verfügbar. Bitte kürzeren Zeitraum oder ein Radio wählen.",
        "Diary unavailable. Try a shorter period or a single radio.");
    } finally {
      busy = false;
      if (!signal.aborted) {
        for (const control of form.elements) control.disabled = false;
        earlier.disabled = !data?.can_go_back;
        later.disabled = !offset;
      }
    }
  }
  await load();
}
