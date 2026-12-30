// Nothing is fetched when the view is opened. Stop also invalidates late replies.
(() => {
  "use strict";
  const panel = document.getElementById("radio-watch");
  const view = panel?.closest("#view-lab");
  const api = window.BasswiesnApi;
  if (!view || !api) return;
  const base = "/api/lab/radio-watch/";
  const language = () => /^de\b/i.test(document.documentElement.lang) ? "de" : "en";
  const t = (de, en) => language() === "de" ? de : en;
  const visible = () => !document.hidden && document.body.classList.contains("lab-mode") &&
    view.classList.contains("is-active") && panel.getClientRects().length > 0;
  function node(tag, text = "", classes = "") {
    const element = document.createElement(tag);
    element.className = classes;
    element.textContent = text;
    return element;
  }
  function button(id, action) {
    const element = node("button", "", "command");
    element.type = "button";
    element.id = "radio-watch-" + id;
    element.addEventListener("click", action);
    return element;
  }
  const status = node("p"), results = node("div"), room = node("select");
  status.setAttribute("role", "status");
  room.id = "radio-watch-room";
  const load = button("load", loadRooms), start = button("start", begin);
  const stop = button("stop", () => finish(t("Beendet.", "Stopped.")));
  const catalog = button("catalog", openCatalog), query = node("input");
  const entries = node("ul", "", "muted-copy"), count = node("p");
  query.type = "search";
  query.id = "radio-watch-query";
  count.setAttribute("role", "status");
  const prev = button("previous", () => renderCatalog(offset - 10));
  const next = button("next", () => renderCatalog(offset + 10));
  let session = null, pending = false, lookup = null, items = [], offset = 0;

  function message(entry) {
    const line = node("li", entry.number + " · " + entry[language()]);
    const code = node("strong", entry.name);
    code.className = "preset-dependency-line";
    line.append(node("br"), code);
    return line;
  }
  function renderCatalog(start) {
    const term = query.value.trim().toLowerCase();
    const matches = items.filter(row => /^\d+$/.test(term) ? String(row.number) === term :
      [row.name, row.de, row.en].some(text => text.toLowerCase().includes(term)));
    offset = Math.max(0, start);
    const end = Math.min(offset + 10, matches.length);
    entries.replaceChildren(...matches.slice(offset, end).map(message));
    count.textContent = matches.length ? (offset + 1) + "–" + end + " / " + matches.length :
      t("Keine passende Meldung.", "No matching message.");
    prev.disabled = !offset;
    next.disabled = end >= matches.length;
  }
  async function openCatalog() {
    if (!visible() || lookup) return;
    const controller = new AbortController();
    lookup = controller;
    catalog.disabled = true;
    count.textContent = t("Lade Meldungen…", "Loading messages…");
    try {
      const data = await api.getJson(base + "catalog", {signal: controller.signal, cache: "no-store"});
      if (!visible() || lookup !== controller) return;
      items = data;
      renderCatalog(0);
      query.disabled = false;
      query.focus();
    } catch {
      if (lookup === controller) count.textContent = t("Katalog nicht verfügbar.", "Catalogue unavailable.");
    } finally {
      if (lookup === controller) {
        lookup = null;
        catalog.disabled = false;
      }
    }
  }

  function controls() {
    load.disabled = !!session || pending;
    start.disabled = load.disabled || !room.value;
    stop.disabled = !session;
  }
  function finish(text, clear = false) {
    if (session) {
      clearTimeout(session.timer);
      clearTimeout(session.expiry);
      session.controller.abort();
      session = null;
    }
    if (clear) results.replaceChildren();
    status.textContent = text;
    controls();
  }
  function reset() {
    lookup?.abort();
    lookup = null;
    catalog.disabled = false;
    items = [];
    count.textContent = query.value = "";
    entries.replaceChildren();
    query.disabled = prev.disabled = next.disabled = true;
    room.replaceChildren(new Option(t("Radio auswählen", "Choose a radio"), ""));
    finish("", true);
  }
  function open(id, duration) {
    const run = {id, controller: new AbortController(), count: 0, deadline: performance.now() + duration};
    session = run;
    run.expiry = setTimeout(() => {
      if (session === run) finish(t("Zeit abgelaufen.", "Time limit reached."));
    }, duration);
    controls();
    return run;
  }
  function current(run) {
    if (run !== session) return false;
    if (!visible() || run.id !== room.value || performance.now() >= run.deadline) {
      finish(t("Beendet.", "Stopped."), true);
      return false;
    }
    return true;
  }
  async function loadRooms() {
    if (!visible() || pending || session) return;
    room.replaceChildren(new Option(t("Radio auswählen", "Choose a radio"), ""));
    finish(t("Lade Radioliste…", "Loading radio list…"), true);
    const run = open("", 10000);
    pending = true;
    try {
      const saved = await api.getJson("/api/lab/workbench/devices", {signal: run.controller.signal, cache: "no-store"});
      if (!current(run)) return;
      const rooms = saved.devices.filter(d => !d.protected && typeof d.id === "string" &&
        /^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$/.test(d.id));
      if (new Set(rooms.map(d => d.id.toUpperCase())).size !== rooms.length) throw new Error();
      const names = rooms.map(d => d.name || d.model || d.id);
      rooms.forEach((radio, i) => {
        const name = names[i];
        room.append(new Option(names.indexOf(name) === names.lastIndexOf(name) ? name : name + " · " + radio.id, radio.id));
      });
      finish(rooms.length ? "" : t("Keine freigegebenen Radios.", "No eligible radios."));
    } catch {
      if (run === session) finish(t("Radioliste nicht verfügbar.", "Radio list unavailable."));
    } finally {
      pending = false;
      controls();
    }
  }
  function begin() {
    if (!visible() || pending || session || !room.value) return;
    finish(t("Beobachte das Radio…", "Observing the radio…"), true);
    sample(open(room.value, 60000));
  }
  async function sample(run) {
    if (!current(run) || pending) return;
    pending = true;
    try {
      const data = await api.postJson(base + encodeURIComponent(run.id) + "/sample",
        {confirm: true}, {signal: run.controller.signal});
      if (!current(run)) return;
      show(run, data);
      if (data.hints.length) window.dispatchEvent(new CustomEvent("basswiesn:radio-change",
        {detail:{deviceId:run.id, topics:data.hints, zoneRole:data.zone_role}}));
      if (data.critical_codes?.some(c => c !== "ERROR_NONE")) {
        finish(t("Systemmeldung. Beobachtung angehalten.", "System alert. Monitoring stopped."));
        return;
      }
      if (data.reception === "CLOSED") finish(t("Ereigniskanal geschlossen.", "Event channel closed."));
      else if (run.count >= 4) finish(t("Beobachtung beendet.", "Observation complete."));
      else {
        status.textContent = t("Beobachtung läuft · ", "Observing · ") + run.count + " / 4";
        run.timer = setTimeout(() => sample(run), 3000);
      }
    } catch (error) {
      if (session !== run) return;
      const reasons = {
        RADIO_BUSY: t("Andere Prüfung läuft. Bitte warten.", "Another check is in progress. Please wait."),
        IDENTITY_MISMATCH: t("Falsches Gerät. Zuordnung prüfen.", "Wrong device. Check the room mapping."),
        TIMEOUT: t("Zeitüberschreitung. Verbindung prüfen.", "Timed out. Check the connection."),
        DEVICE_ACCESS_DENIED: t("Zugriff nicht erlaubt.", "Access denied."),
      };
      finish(Object.hasOwn(reasons, error?.code) ? reasons[error.code] :
        t("Keine verlässliche Antwort. Verbindung prüfen.", "No reliable response. Check the connection."), true);
    } finally {
      pending = false;
      controls();
    }
  }
  function show(run, data) {
    const labels = {
      language: t("Sprache", "Language"), name: t("Name", "Name"), configuration: t("Einrichtung", "Setup"),
      info: t("Geräteinfo", "Device info"), playback: t("Wiedergabe", "Playback"),
      softwareUpdate: t("Softwareupdate", "Software update"), connection: t("Verbindung", "Connection"),
      radio_error: t("Radiomeldung", "Radio message"),
      critical: t("Systemmeldung", "System alert"), group: t("Gruppe", "Group"), zone: "SoundTouch Zone",
      library: t("Medienserver", "Media server"), catalog: t("Bibliotheksinhalt", "Library contents"),
      sources: t("Quellen", "Sources"), services: t("Dienste", "Services"), accounts: t("Quellenkonten", "Source accounts"),
      MASTER: t("Hauptradio", "Coordinator"), MEMBER: t("Mitglied", "Member"), SOLO: t("Einzelradio", "Standalone"),
      ERROR_AMP_FAULT: t("Verstärkerfehler", "Amplifier fault"),
      ERROR_BATTERY_EXTREME_TEMP: t("Akkutemperatur außerhalb des Bereichs", "Battery temperature out of range"),
      ERROR_BATTERY_PRECHARGE: t("Akku-Vorladung", "Battery precharge"),
      ERROR_FACTORY_RESET: t("Hinweis zum Werksreset", "Factory reset notification"),
      ERROR_PRODUCT_UPDATE_REQUIRED: t("Produktupdate erforderlich", "Product update required"),
      ERROR_NONE: t("Kein Fehler gemeldet", "No fault reported"),
      STANDBY: "Standby", PLAY_STATE: t("Spielt", "Playing"), STOP_STATE: t("Gestoppt", "Stopped"),
      PAUSE_STATE: t("Pausiert", "Paused"), BUFFERING_STATE: t("Puffert", "Buffering"),
      SOUNDTOUCH_CONFIGURED: t("Eingerichtet", "Configured"),
      SOUNDTOUCH_CONFIGURING: t("Wird eingerichtet", "Setting up"),
      SOUNDTOUCH_NOT_CONFIGURED: t("Nicht eingerichtet", "Not configured"),
    };
    const label = key => Object.hasOwn(labels, key) ? labels[key] : t("Unbekannt", "Unknown");
    const observed = (field, value) => field === "language" && value ? value.toUpperCase() : label(value);
    const lines = node("ul");
    for (const field of ["language", "configuration", "playback"]) {
      const previous = run.previous?.[field], now = data[field];
      const change = previous && now && previous !== now ? observed(field, previous) + " → " : "";
      lines.append(node("li", label(field) + ": " + change + observed(field, now)));
    }
    if (data.name_changed === true) lines.append(node("li", t("Name im Messfenster geändert.", "Name changed during the sample.")));
    if (data.name_differs_from_saved === true) lines.append(node("li", t("Name weicht vom gespeicherten Namen ab.", "Name differs from the saved one.")));
    if (data.name_changed === null) lines.append(node("li", t("Name nicht vergleichbar.", "Name unavailable for comparison.")));
    if (data.name_changed === false && data.name_differs_from_saved !== true) {
      lines.append(node("li", t("Name im Messfenster unverändert.", "Name unchanged during the sample.")));
    }
    const block = node("section");
    const stamp = new Date().toTimeString().slice(0, 8);
    block.append(node("h4", stamp + t(" · Gelesener Zustand", " · Observed state")), lines);
    const hints = data.hints.map(label).join(", ");
    block.append(node("p", t("Ereignishinweise: ", "Event hints: ") + (hints || "—"), "muted-copy"));
    const messages = node("ul");
    if (data.zone_role) lines.append(node("li", "SoundTouch Zone: " + label(data.zone_role)));
    for (const code of data.critical_codes || []) {
      const item = node("li", label("critical") + ": " + label(code));
      if (code !== "ERROR_NONE") item.setAttribute("role", "alert");
      messages.append(item);
    }
    for (const entry of data.messages) messages.append(message(entry));
    for (const number of data.ambiguous) {
      messages.append(node("li", number + t(" · Mehrdeutig: Name fehlt.", " · Ambiguous: missing name.")));
    }
    if (data.unresolved) messages.append(node("li", t("Weitere Meldungen nicht zugeordnet.", "Some messages not resolved.")));
    if (data.reception === "LIMIT") messages.append(node("li", t("Nach 24 Ereignispaketen gekürzt.", "Limited to 24 event frames.")));
    if (messages.childElementCount) block.append(messages);
    results.prepend(block);
    run.previous = data;
    run.count++;
  }
  function build() {
    reset();
    panel.lang = language();
    load.textContent = t("Radioliste laden", "Load radio list");
    start.textContent = t("Änderungen beobachten", "Watch changes");
    stop.textContent = t("Beenden", "Stop");
    const actions = node("div", "", "button-row");
    actions.append(load, start, stop);
    const field = node("label", t("Gespeichertes Radio", "Saved radio"));
    field.append(room);
    catalog.textContent = t("Meldungskatalog laden", "Load message catalogue");
    prev.textContent = t("Zurück", "Previous");
    next.textContent = t("Weiter", "Next");
    const search = node("label", t("Nummer, Kennung oder Suchbegriff", "Number, identifier or search term"));
    search.append(query);
    const controls = node("div", "", "button-row");
    controls.append(prev, next);
    const details = node("details");
    details.append(node("summary", t("Fehler und Statuscodes nachschlagen", "Look up errors and status codes")),
      node("p", t("Ohne Radiozugriff. Manche Nummern haben mehrere Bedeutungen. Nicht jede Meldung ist ein Fehler.",
        "No radio access. Some numbers have multiple meanings. Not every message is an error.")),
      catalog, search, count, entries, controls);
    panel.replaceChildren(node("h3", t("Geräteänderungen · LAB", "Device changes · LAB")),
      node("p", t("Nur lesen: bis zu vier kurze Messfenster in einer Minute. Ereignisse sind Hinweise. Der tatsächliche Zustand wird separat gelesen. Zwischen den Messungen können Änderungen fehlen.",
        "Read only: up to four short samples in one minute. Events are hints. Actual state is read separately. Changes between samples can be missed."), "muted-copy"),
      field, actions, status, results, details);
  }
  room.addEventListener("change", () => finish("", true));
  query.addEventListener("input", () => renderCatalog(0));
  const observer = new MutationObserver(() => { if (!visible()) reset(); });
  for (const element of [document.body, view, panel]) {
    observer.observe(element, {attributes: true, attributeFilter: ["class", "hidden"]});
  }
  new MutationObserver(() => { if (panel.lang !== language()) build(); })
    .observe(document.documentElement, {attributes: true, attributeFilter: ["lang"]});
  document.addEventListener("visibilitychange", () => { if (document.hidden) reset(); });
  window.addEventListener("pagehide", reset);
  build();
})();
