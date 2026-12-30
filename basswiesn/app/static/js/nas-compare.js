/* Two independent views. A source row is not a UPnP server identity. */
(() => {
  "use strict";
  const panel = document.getElementById("nas-compare-lab");
  const inspector = document.getElementById("firmware-lab");
  const api = window.BasswiesnApi;
  if (!panel || !inspector || !api) return;
  const view = panel.closest(".view");
  panel.dataset.authoredCopy = "true";
  const language = () => /^de\b/i.test(document.documentElement.lang) ? "de" : "en";
  const active = () => document.body.classList.contains("lab-mode") && view?.classList.contains("is-active");
  const target = () => inspector.querySelector("#fw-target")?.value || "";
  const sources = ["STORED_MUSIC", "UPNP", "DLNA", "MUSIC_LIBRARY", "LOCAL_MUSIC", "STORED_MUSIC_MEDIA_RENDERER"];
  const node = (tag, text, id) => {
    const n = document.createElement(tag);
    if (text) n.textContent = text;
    if (id) n.id = id;
    if (tag === "button") { n.type = "button"; n.className = "command"; }
    return n;
  };

  function inventory(response) {
    if (response.status !== "fulfilled") return null;
    const value = response.value;
    if (typeof value?.enabled !== "boolean" || !Array.isArray(value.servers)) return null;
    const ids = value.servers.map(server => server?.id);
    if (ids.length > 16 || ids.some(id => typeof id !== "string" || !id.trim()) ||
        new Set(ids).size !== ids.length) return null;
    return {enabled:value.enabled, count:ids.length};
  }

  function readings(response) {
    if (response?.status !== "fulfilled" || response.value?.status !== "OBSERVED" ||
        !Array.isArray(response.value.readings)) return null;
    const rows = new Map();
    let absent = false;
    for (const row of response.value.readings) {
      if (row?.topic === "library" && row.state === "NOT_ADVERTISED") absent = true;
      if (!sources.includes(row?.topic)) continue;
      const {listed, ready, unknown} = row.values || {};
      if (row.state !== "READ_BACK" || rows.has(row.topic) ||
          ![listed, ready, unknown].every(n => Number.isSafeInteger(n) && n >= 0) ||
          !listed || ready + unknown > listed) return null;
      rows.set(row.topic, {listed, ready, unknown});
    }
    // Missing data and contradictory answers are not empty inventories.
    if ((absent && rows.size) || (!absent && !rows.size)) return null;
    const playbackUnavailable = response.value.readings.some(
      row => row?.topic === "selection" && row.state === "UNAVAILABLE");
    return {rows, playbackUnavailable};
  }

  let clear, comparingRadio = false;
  function build() {
    panel.lang = language();
    const t = (de, en) => panel.lang === "de" ? de : en;
    const box = node("details", "", "nas-compare");
    const saved = node("button", t("Nur gespeicherte Server zählen", "Count saved servers only"), "nas-saved");
    const read = node("button", t("Mit ausgewähltem Radio vergleichen", "Compare with selected radio"), "nas-read");
    const result = node("div", "", "nas-result");
    result.setAttribute("role", "status");
    const actions = node("div");
    actions.className = "button-row";
    actions.append(saved, read);
    box.append(node("summary", t("NAS: BASSWIESN und Radio vergleichen · LAB", "NAS: compare BASSWIESN and radio · LAB")),
      node("p", t("Das Radio oben im Inspektor auswählen. Erst „Vergleichen“ liest seine Medienquellen. Keine Serversuche und kein Wiedergabestart.",
        "Select a radio in the inspector above. Only Compare reads its media sources. No server discovery or playback.")),
      actions, result);
    panel.replaceChildren(box);
    let version = 0, selected = target();
    clear = (changed = false, incomplete = false) => {
      version++;
      comparingRadio = false;
      selected = target();
      saved.disabled = false;
      read.disabled = !selected;
      result.textContent = incomplete ? t("Beobachtung unvollständig. Bitte erneut vergleichen.", "Observation incomplete. Compare again.")
        : changed ? t("Quellen geändert. Bitte erneut vergleichen.", "Sources changed. Compare again.") : "";
    };
    clear();
    box.ontoggle = () => { if (!box.open && box.isConnected) clear(); };

    async function compare(live) {
      if (!active() || !box.open || saved.disabled || (live && (!target() || target() !== selected))) return;
      const room = selected, request = ++version;
      comparingRadio = live;
      saved.disabled = read.disabled = true;
      result.textContent = t("Prüfe …", "Checking …");
      const tasks = [api.getJson("/api/dlna/servers")];
      if (live) tasks.push(api.postJson("/api/lab/firmware/" + encodeURIComponent(room) + "/media", {confirm:true}));
      const [local, radio] = await Promise.allSettled(tasks);
      if (request !== version || !box.isConnected || !box.open || target() !== room || !active()) return;
      saved.disabled = false;
      read.disabled = !room;
      result.replaceChildren();
      const p = message => result.append(node("p", message));
      const data = inventory(local);
      result.append(node("strong", t("BASSWIESN · Gespeichert", "BASSWIESN · Saved")));
      if (data) {
        p(t("DLNA-Server: ", "DLNA servers: ") + data.count + (data.enabled ?
          t(" · Bibliothek aktiviert", " · Library enabled") : t(" · Bibliothek deaktiviert", " · Library disabled")));
        p(t("Erreichbarkeit nicht geprüft. Dazu die DLNA-Bibliothek separat öffnen.",
          "Reachability not checked. Open the DLNA library separately to test it."));
      } else p(t("Serverliste nicht lesbar.", "Server list unavailable."));
      if (!live) return;
      result.append(node("strong", t("Radio · Momentaufnahme", "Radio · Snapshot")));
      const observed = readings(radio);
      if (!observed) {
        p(t("Keine verlässliche Geräteantwort. Auswahl und Verbindung prüfen.",
          "No reliable response. Check the selected radio and its connection."));
        return;
      }
      const {rows, playbackUnavailable} = observed;
      if (playbackUnavailable) p(t("Quellen gelesen. Wiedergabestatus nicht verfügbar.",
        "Sources read. Playback status unavailable."));
      if (!rows.size) p(t("Keine Bibliotheksquelle gemeldet.", "No library source reported."));
      for (const [source, row] of rows) {
        p(source + ": " + row.ready + "/" + row.listed + t(" bereit", " ready") +
          (row.unknown ? t(" · Status unbekannt: ", " · Unknown status: ") + row.unknown : ""));
      }
      const renderer = rows.get("STORED_MUSIC_MEDIA_RENDERER");
      p(renderer?.listed === 1 && renderer.ready === 1 ?
        t("Medienrenderer bereit. Die Zuordnung zu Music Assistant ist separat zu prüfen.",
          "Media renderer ready. Check the Music Assistant mapping separately.") :
        t("Kein eindeutig bereiter Medienrenderer. Music Assistant kann den Start nicht freigeben.",
          "No single ready media renderer. Music Assistant playback cannot be approved."));
      p(rows.get("STORED_MUSIC")?.ready ?
        t("Zum Prüfen am Radio den Startordner in der Radiobibliothek lesen.",
          "To test browsing, read the root folder in the radio library.") :
        t("Keine bereite STORED_MUSIC-Quelle bestätigt. Das sagt nichts über den DLNA-Zugriff von BASSWIESN aus.",
          "No ready STORED_MUSIC source confirmed. This does not determine BASSWIESN’s DLNA access."));
      p(t("Quellen sind keine Server. Auch bei gleichen Zahlen sind weder dieselbe Bibliothek noch Wiedergabe belegt.",
        "Sources are not servers. Matching counts do not confirm the same library or playback."));
    }
    saved.onclick = () => compare(false);
    read.onclick = () => compare(true);
    return () => { if (selected !== target()) clear(); };
  }

  let update = build();
  inspector.addEventListener("change", event => { if (event.target.id === "fw-target") update(); });
  new MutationObserver(() => update()).observe(inspector, {childList:true, subtree:true});
  new MutationObserver(() => {
    if (panel.lang !== language()) update = build();
  }).observe(document.documentElement, {attributeFilter:["lang"]});
  const exit = new MutationObserver(() => { if (!active()) clear(); });
  exit.observe(document.body, {attributeFilter:["class"]});
  if (view) exit.observe(view, {attributeFilter:["class"]});
  window.addEventListener("basswiesn:radio-change", ({detail}) => {
    if (!comparingRadio || !active() || detail?.deviceId !== target() || !Array.isArray(detail.topics)) return;
    if (detail.incomplete || detail.topics.some(s => ["connection", "radio_error", "critical"].includes(s))) clear(false, true);
    else if (detail.topics.some(s => ["library", "catalog", "sources", "services", "accounts"].includes(s))) clear(true);
  });
  window.addEventListener("pagehide", () => clear());
})();
