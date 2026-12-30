/* Read-only view of the separate, time-limited host trial. Never start a receiver here. */
(() => {
  "use strict";
  const anchor = document.querySelector(".airplay-readiness-panel");
  if (!anchor) return;
  const view = anchor.closest(".view");
  const t = (de, en) => window.BasswiesnI18n.copy(de, en);
  const panel = document.createElement("section");
  panel.id = "airplay-timed";
  panel.className = "panel lab-only";
  panel.dataset.authoredCopy = "true";
  panel.style.overflowWrap = "anywhere";
  anchor.after(panel);
  function add(tag, className = "") {
    const node = document.createElement(tag);
    node.className = className;
    panel.append(node);
    return node;
  }
  const title = add("h3");
  const instructions = add("p", "muted-copy");
  const refresh = add("button", "command");
  refresh.type = "button";
  const output = add("p");
  output.setAttribute("role", "status");
  const names = add("ul");
  const remaining = add("p", "muted-copy");
  const active = new Set(["PREPARING", "WAITING", "STREAMING"]);
  const states = {
    OFFLINE: ["Kein aktueller Test gemeldet.", "No current trial reported."],
    PREPARING: ["Der Server bereitet den Test vor. Bitte warten und eine bestehende Verbindung geöffnet lassen.", "The server is preparing the trial. Please wait and keep any current connection open."],
    WAITING: ["Jetzt am iPhone genau diese Einträge auswählen:", "Select these exact entries on your iPhone now:"],
    STREAMING: ["Ton bitte am Radio prüfen.", "Check for sound at the radio."],
    FINISHED: ["Test beendet. Die Testnamen sind nicht mehr gültig.", "Trial finished. The trial names are no longer valid."],
    REJECTED: ["Test nicht erfolgreich.", "Trial unsuccessful."],
    REVIEW: ["Abschluss ungeklärt. Vor einem neuen Start den Zustand prüfen lassen.", "Outcome unresolved. Have the state checked before starting again."],
    EXPIRED: ["Zeitfenster abgelaufen. Alte Testnamen nicht mehr auswählen.", "Time window expired. Do not select old trial names."]
  };
  const reasons = {
    AIRPLAY_TIMED_PREFLIGHT_NATIVE_AIRPLAY: ["Das Radio meldet natives AirPlay. Ausgabe aufs iPhone zurückstellen und das Radio in Standby versetzen.", "The radio reports native AirPlay. Switch output back to the iPhone and put the radio in standby."],
    AIRPLAY_TIMED_PREFLIGHT_REQUIRES_STANDBY: ["Radio zuerst in Standby versetzen.", "Put the radio in standby first."],
    AIRPLAY_TIMED_PREFLIGHT_REQUIRES_STANDALONE: ["Radio zuerst aus der SoundTouch-Gruppe nehmen.", "Remove the radio from the SoundTouch group first."],
    AIRPLAY_TIMED_PREFLIGHT_REQUIRES_UNMUTED: ["Stummschaltung am Radio aufheben.", "Unmute the radio."],
    NO_AUDIO: ["Keine Audiofreigabe bestätigt.", "No audio release confirmed."],
    PARTIAL: ["Audiofreigabe nur für einen Teil der Radios bestätigt.", "Audio release confirmed for only some radios."],
    TRIAL_FAILED: ["Test fehlgeschlagen. Testprotokoll prüfen.", "Trial failed. Check the trial log."]
  };
  function checked(data) {
    if (data?.ok !== true || typeof data.state !== "string" || !Object.hasOwn(states, data.state)
        || typeof data.code !== "string" || (data.code && !Object.hasOwn(reasons, data.code))
        || !Number.isInteger(data.seconds_left) || data.seconds_left < 0 || data.seconds_left > 180
        || !Number.isInteger(data.total) || data.total < 0 || data.total > 2
        || !Number.isInteger(data.released) || data.released < 0 || data.released > data.total
        || !Array.isArray(data.names) || (data.state === "STREAMING") !== (data.released > 0)
        || (data.state === "REJECTED" || data.state === "REVIEW") !== !!data.code
        || (data.state === "REVIEW" && data.code !== "TRIAL_FAILED")) return null;
    if (data.state === "WAITING" || data.state === "STREAMING") {
      if (!data.total || data.names.length !== data.total
          || !data.names.every(name => typeof name === "string" && /^AP2 [^\x00-\x1f\x7f%]+ Test [a-f0-9]{6}$/.test(name)
            && new TextEncoder().encode(name).length <= 50)
          || new Set(data.names).size !== data.total || new Set(data.names.map(name => name.slice(-6))).size !== 1) return null;
    } else if (data.names.length) return null;
    return data;
  }
  let state = null, failed = false, request = null, poll = null, expiry = null;
  function render() {
    title.textContent = t("AirPlay 2 · Zeitbegrenzter LAB-Test", "AirPlay 2 · Timed LAB trial");
    instructions.textContent = t(
      "Der normale AirPlay-Eintrag gehört zum Radio. Für den AP2-Test: Radio ohne Gruppe und ohne Stummschaltung in Standby lassen. Der Startpegel kommt vom Radio. Den Test mit dem freigegebenen lokalen Programm starten. Dann „AP2-Status lesen“ antippen und die angezeigten Namen am iPhone auswählen. Kein automatischer Start oder Neustart.",
      "The normal AirPlay entry belongs to the radio. For the AP2 trial, leave the radio in standby, ungrouped and unmuted. Its volume sets the starting level. Run the authorized local launcher. Then tap “Read AP2 status” and select the names shown here on your iPhone. No automatic start or restart.");
    refresh.textContent = t("AP2-Status lesen", "Read AP2 status");
    refresh.disabled = !!request;
    let message = failed ? t("Teststatus nicht verfügbar. Kein automatischer Wiederholungsversuch.", "Trial status unavailable. No automatic retry.")
      : request ? t("Status wird gelesen …", "Reading status…") : "";
    if (state) {
      message = t(...states[state.state]);
      if (state.state === "WAITING" && state.total === 1) message = t(
        "Jetzt am iPhone genau diesen Eintrag auswählen:", "Select this exact entry on your iPhone now:");
      if (state.code) message += " " + t(...reasons[state.code]);
      if (state.state === "STREAMING") message += " " + t("Audiofreigabe", "Audio release") + ": " + state.released + "/" + state.total;
    }
    if (output.textContent !== message) output.textContent = message;
    names.replaceChildren(...(state?.names || []).map(name => {
      const item = document.createElement("li");
      item.textContent = name;
      return item;
    }));
    names.hidden = !names.childElementCount;
    remaining.textContent = state?.names.length
      ? (state.state === "WAITING" ? t("Zeit zur Auswahl", "Time to select") : t("Verbleibende Testzeit", "Trial time left")) + ": " + state.seconds_left + " s"
      : "";
  }
  const visible = () => document.body.classList.contains("lab-mode") && !document.hidden
    && (!view || view.classList.contains("is-active")) && panel.getClientRects().length > 0;
  function reset() {
    clearTimeout(poll);
    clearTimeout(expiry);
    request?.abort();
    request = state = null;
    failed = false;
    render();
  }
  function expire() {
    reset();
    state = {state: "EXPIRED", names: []};
    render();
  }
  async function read() {
    if (!visible() || request) return;
    clearTimeout(poll);
    const controller = new AbortController();
    const sentAt = Date.now();
    request = controller;
    failed = false;
    render();
    const timeout = setTimeout(() => controller.abort(), 4000);
    let next;
    try {
      next = checked(await window.BasswiesnApi.getJson("/api/airplay-bridge/timed/status",
        {cache: "no-store", signal: controller.signal}));
    } catch (_) {
      next = null;
    } finally {
      clearTimeout(timeout);
    }
    if (request !== controller) return;
    if (!visible()) return reset();
    request = null;
    clearTimeout(expiry);
    state = next;
    failed = !next;
    if (next?.names.length) {
      // Withdraw stale iPhone labels even if the next status read stalls.
      const validMs = next.seconds_left * 1000 - Math.max(0, Date.now() - sentAt);
      if (validMs <= 0) return expire();
      expiry = setTimeout(expire, validMs);
    }
    render();
    if (active.has(next?.state)) poll = setTimeout(read, 2000);
  }
  refresh.addEventListener("click", read);
  const observer = new MutationObserver(() => { if (!visible()) reset(); });
  for (const node of [document.body, view]) {
    if (node) observer.observe(node, {attributes: true, attributeFilter: ["class", "hidden"]});
  }
  new MutationObserver(render).observe(document.documentElement, {attributes: true, attributeFilter: ["lang"]});
  document.addEventListener("visibilitychange", () => { if (document.hidden) reset(); });
  window.addEventListener("pagehide", reset);
  render();
})();
