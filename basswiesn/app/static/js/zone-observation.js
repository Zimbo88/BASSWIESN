// A manual LAB observation is a bounded series of readbacks, not a zone command.
(() => {
  "use strict";
  const panel = document.getElementById("zone-observation");
  const view = panel?.closest("#view-multiroom");
  const api = window.BasswiesnApi;
  if (!view || !api) return;

  const language = () => /^de\b/i.test(document.documentElement.lang) ? "de" : "en";
  const t = (de, en) => language() === "de" ? de : en;
  const visible = () => document.body.classList.contains("lab-mode") && !document.hidden &&
    view.classList.contains("is-active") && panel.getClientRects().length > 0;
  function node(tag, text = "", classes = "") {
    const el = document.createElement(tag);
    el.textContent = text;
    el.className = classes;
    return el;
  }
  function button(id, handler) {
    const el = node("button", "", "command");
    el.id = "zone-observation-" + id;
    el.type = "button";
    el.addEventListener("click", handler);
    return el;
  }
  const load = button("rooms", loadRooms), start = button("start", begin);
  const stop = button("stop", () => finish(t("Gestoppt.", "Stopped.")));
  const choices = node("div", "", "member-list room-picker");
  const status = node("p"), results = node("div", "", "event-list"), history = node("ol", "", "muted-copy");
  const actions = node("div", "", "button-row");
  status.setAttribute("role", "status");
  choices.setAttribute("role", "group");
  actions.append(load, start, stop);
  panel.dataset.authoredCopy = "true";
  const rooms = new Map();
  const selected = () => Array.from(rooms.keys()).filter(id => rooms.get(id).input.checked);
  let session = null, pending = false;

  function controls() {
    const n = selected().length;
    load.disabled = !!session || pending;
    start.disabled = load.disabled || n < 2 || n > 8;
    stop.disabled = !session;
    for (const {input} of rooms.values()) input.disabled = n >= 8 && !input.checked;
  }
  function finish(message, clear = false) {
    if (session) {
      clearTimeout(session.next);
      clearTimeout(session.expiry);
      session.controller.abort();
      session = null;
    }
    if (clear) {
      results.replaceChildren();
      history.replaceChildren();
    }
    status.textContent = message;
    controls();
  }
  function reset() {
    rooms.clear();
    choices.replaceChildren();
    finish("", true);
  }
  function build() {
    reset();
    panel.lang = language();
    load.textContent = t("Gespeicherte Radios laden", "Load saved radios");
    start.textContent = t("Beobachtung starten", "Start observation");
    stop.textContent = t("Stopp", "Stop");
    choices.setAttribute("aria-label", t("Radios beobachten", "Radios to observe"));
    panel.replaceChildren(node("h3", t("Multiroom beobachten · LAB", "Observe multiroom · LAB")),
      node("p", t("Wähle 2–8 Radios. Nur lesen: bis zu sechs Abfragen in einer Minute, mindestens 10 Sekunden Abstand. Ob der Ton synchron ist, lässt sich so nicht prüfen.",
        "Choose 2–8 radios. Read only: up to six samples in one minute, at least 10 seconds apart. This cannot verify audible synchronisation."), "muted-copy"),
      choices, actions, status, results, history);
  }
  function open(duration, ids = []) {
    const run = {ids, controller: new AbortController(), count: 0, roles: new Map(), deadline: performance.now() + duration};
    session = run;
    run.expiry = setTimeout(() => {
      if (session === run) finish(t("Zeit abgelaufen.", "Time limit reached."));
    }, duration);
    controls();
    return run;
  }
  // Keep the in-flight lock until the promise settles, even if an aborted
  // request resolves late. It must never publish to a different selection.
  function current(run) {
    if (session !== run) return false;
    const ids = selected();
    if (!visible() || performance.now() >= run.deadline ||
        run.ids.length !== ids.length || run.ids.some((id, i) => id !== ids[i])) {
      finish(t("Beobachtung beendet.", "Observation ended."), true);
      return false;
    }
    return true;
  }
  async function loadRooms() {
    if (!visible() || pending || session) return;
    reset();
    const run = open(10000);
    pending = true;
    status.textContent = t("Lade gespeicherte Radios…", "Loading saved radios…");
    try {
      const saved = await api.getJson("/api/lab/workbench/devices", {signal: run.controller.signal, cache: "no-store"});
      if (!current(run)) return;
      const seen = new Set();
      const labelFor = device => device.name || device.model || device.id;
      const names = saved.devices.map(labelFor);
      for (const device of saved.devices) {
        const id = device.id;
        if (typeof id !== "string" || !id.trim() || device.protected) continue;
        if (seen.has(id.toUpperCase())) throw new Error("Ambiguous room");
        seen.add(id.toUpperCase());
        const label = node("label", "", "member-row"), input = node("input");
        const base = labelFor(device);
        const name = names.indexOf(base) === names.lastIndexOf(base) ? base : base + " · " + id;
        input.type = "checkbox";
        input.value = id;
        label.append(input, node("span", name, "muted-copy"));
        choices.append(label);
        rooms.set(id, {input, name});
      }
      finish(rooms.size < 2 ? t("Mindestens zwei freigegebene Radios speichern.", "Save at least two eligible radios.") : "");
    } catch {
      if (session === run) {
        reset();
        status.textContent = t("Radioliste nicht verfügbar.", "Radio list unavailable.");
      }
    } finally {
      pending = false;
      controls();
    }
  }
  function begin() {
    const ids = selected();
    if (!visible() || pending || session || ids.length < 2 || ids.length > 8) return;
    finish(t("Lese Gruppenstatus…", "Reading group status…"), true);
    sample(open(60000, ids));
  }
  async function sample(run) {
    if (!current(run) || pending) return;
    pending = true;
    try {
      const report = await api.postJson("/api/lab/firmware/zone/observe",
        {confirm: true, device_ids: run.ids}, {signal: run.controller.signal});
      if (!current(run)) return;
      const failed = show(run, report);
      if (failed) finish(t("Prüfung gestoppt. Betroffene Radios prüfen.", "Observation stopped. Check the affected radios."));
      else if (run.count === 6) finish(t("Beobachtung beendet.", "Observation complete."));
      else {
        status.textContent = t("Beobachtung läuft.", "Observing.");
        run.next = setTimeout(() => sample(run), 10000);
      }
    } catch (error) {
      const reasons = {
        RADIO_BUSY: t("Ein Radio wird bereits geprüft. Bitte warten.", "A radio is already being checked. Please wait."),
        DEVICE_ACCESS_DENIED: t("Zugriff verweigert. Freigabe prüfen.", "Access denied. Check device permissions."),
        TIMEOUT: t("Zeitüberschreitung. Verbindung prüfen.", "Timed out. Check the connection."),
      };
      const reason = Object.hasOwn(reasons, error?.code) ? reasons[error.code] :
        t("Keine verlässliche Antwort. Radioliste neu laden.", "No reliable response. Reload the radio list.");
      if (session === run) finish(t("Gestoppt. ", "Stopped. ") + reason, true);
    } finally {
      pending = false;
      controls();
    }
  }

  function show(run, report) {
    const topology = {CONSISTENT: t("Gruppe bestätigt", "Group confirmed"), STANDALONE: t("Keine Gruppe", "No group"),
      DIVERGED: t("Gruppenangaben weichen ab", "Conflicting group reports"), INCOMPLETE: t("Unvollständig", "Incomplete")};
    const roles = {MASTER: t("Hauptradio", "Main radio"), MEMBER: t("Mitglied", "Member"),
      STANDALONE: t("Einzelradio", "Standalone"), UNKNOWN: t("Rolle unbekannt", "Unknown role")};
    const playback = {PLAYING: t("Wiedergabe", "Playing"), BUFFERING: t("Puffer wird gefüllt", "Buffering"),
      IDLE: t("Inaktiv", "Idle"), MIXED: t("Unterschiedliche Wiedergabezustände", "Mixed playback states"),
      UNKNOWN: t("Wiedergabe unbekannt", "Playback unknown")};
    const states = {PLAY_STATE: playback.PLAYING, PAUSE_STATE: t("Pausiert", "Paused"), STOP_STATE: t("Gestoppt", "Stopped"),
      BUFFERING: playback.BUFFERING, BUFFERING_STATE: playback.BUFFERING, INVALID_SOURCE: t("Quelle ungültig", "Invalid source")};
    const issues = {
      READ_FAILED: t("Lesen fehlgeschlagen", "Read failed"), IDENTITY_MISMATCH: t("Falsches Radio", "Identity mismatch"),
      INVALID_ZONE: t("Gruppenstatus ungültig", "Invalid group status"), INVALID_PLAYBACK: t("Wiedergabestatus ungültig", "Invalid playback status"),
      OUTSIDE_SELECTION: t("Gruppe enthält weitere Radios", "Group includes other radios"),
      ADDRESS_MISMATCH: t("Adresse weicht ab", "Address mismatch"), MASTER_MISMATCH: t("Hauptradio weicht ab", "Main radio mismatch"),
      MEMBERSHIP_MISMATCH: t("Mitglieder weichen ab", "Different members"),
    };
    const rows = new Map(report.rooms.map(room => [room.device_id, room]));
    if (report.acoustic_sync_verified !== false || !Object.hasOwn(topology, report.topology) ||
        (report.topology === "CONSISTENT" ? !rows.has(report.master_device_id) : report.master_device_id !== null) ||
        !Object.hasOwn(playback, report.playback) || report.rooms.length !== run.ids.length ||
        !run.ids.every(id => rows.has(id))) throw new Error("Invalid observation");
    const changes = [], buffering = [];
    let failed = report.topology === "INCOMPLETE";
    const cards = run.ids.map(id => {
      const room = rows.get(id), name = rooms.get(id).name, previous = run.roles.get(id);
      if (!Object.hasOwn(roles, room.role) || !Array.isArray(room.issues) ||
          (room.master_device_id !== null && !rows.has(room.master_device_id)) ||
          room.issues.some(code => !Object.hasOwn(issues, code))) throw new Error("Invalid room");
      if (previous && room.role !== "UNKNOWN" && previous !== room.role) {
        changes.push(name + ": " + roles[previous] + " → " + roles[room.role]);
      }
      run.roles.set(id, room.role);
      const card = node("div", "", "event-row");
      const playing = Object.hasOwn(states, room.play_status) ? states[room.play_status] : playback.UNKNOWN;
      if (room.play_status === "BUFFERING" || room.play_status === "BUFFERING_STATE") buffering.push(name);
      card.append(node("strong", name), node("span", roles[room.role] + " · " + playing));
      for (const code of room.issues) {
        card.append(node("span", issues[code], "warn"));
        if (!["MASTER_MISMATCH", "MEMBERSHIP_MISMATCH", "OUTSIDE_SELECTION"].includes(code)) failed = true;
      }
      return card;
    });
    results.replaceChildren(...cards);
    // This is the browser's receipt time, not a radio timestamp or a clock comparison.
    const now = new Date();
    const stamp = node("time", now.toTimeString().slice(0, 8));
    stamp.dateTime = now.toISOString();
    stamp.title = t("Antwort im Browser empfangen", "Response received in browser");
    const entry = node("li");
    entry.append(stamp, " · ", topology[report.topology] + " · " + playback[report.playback]);
    if (buffering.length) entry.append(node("br"), t("Puffert: ", "Buffering: ") + buffering.join(", "));
    if (changes.length) entry.append(node("br"), t("Rollenwechsel: ", "Role change: ") + changes.join("; "));
    history.append(entry);
    run.count++;
    return failed;
  }

  choices.addEventListener("change", () => finish(t("Auswahl geändert. Zum Lesen starten.", "Selection changed. Start to read."), true));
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
