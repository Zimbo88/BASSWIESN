/* Explicit LAB session control. No discovery, automatic start or POST retry. */
(() => {
  "use strict";
  const anchor = document.querySelector(".airplay-readiness-panel");
  if (!anchor) return;
  const t = (de, en) => window.BasswiesnI18n.copy(de, en);
  const api = window.BasswiesnApi;
  const box = document.createElement("section");
  box.className = "panel lab-only";
  box.id = "airplay-runtime";
  box.dataset.authoredCopy = "true";
  anchor.after(box);
  const title = document.createElement("h3");
  const note = document.createElement("p");
  const output = document.createElement("p");
  output.setAttribute("role", "status");
  output.setAttribute("aria-live", "polite");
  const label = document.createElement("label");
  label.htmlFor = "airplay-runtime-profile";
  const select = document.createElement("select");
  select.id = label.htmlFor;
  const summary = document.createElement("p");
  summary.id = "airplay-profile-summary";
  summary.style.overflowWrap = "anywhere";
  const confirmLabel = document.createElement("label");
  confirmLabel.className = "toggle-line";
  const confirm = document.createElement("input");
  confirm.type = "checkbox";
  confirm.setAttribute("aria-describedby", summary.id);
  const confirmText = document.createElement("span");
  confirmLabel.append(confirm, confirmText);
  const buttons = document.createElement("div");
  buttons.className = "button-row";
  const refresh = document.createElement("button");
  const start = document.createElement("button");
  refresh.type = start.type = "button";
  refresh.className = start.className = "command";
  buttons.append(refresh, start);
  const sessions = document.createElement("div");
  box.append(title, note, output, label, select, summary, confirmLabel, buttons, sessions);

  // This is a separate, browser-only illustration. Never derive its state
  // from real profiles, consent, or any device or receiver observation.
  function volumePreview() {
    function add(parent, tag, className = "") {
      const child = document.createElement(tag);
      child.className = className;
      parent.append(child);
      return child;
    }
    const preview = document.createElement("details");
    preview.id = "airplay-volume-preview";
    preview.className = "panel advanced-section lab-only";
    preview.dataset.authoredCopy = "true";
    box.after(preview);
    const heading = add(preview, "summary");
    const description = add(preview, "p", "muted-copy");
    description.id = "airplay-volume-explanation";
    const sliderLabel = add(preview, "label");
    const position = add(sliderLabel, "span");
    const slider = add(sliderLabel, "input");
    Object.assign(slider, {type: "range", min: "0", max: "100", step: "1", value: "50"});
    slider.setAttribute("aria-describedby", description.id);
    const rooms = add(preview, "div", "feature-status-summary");
    rooms.setAttribute("aria-live", "polite");
    rooms.setAttribute("aria-atomic", "true");
    const levels = [18, 8].map(startLevel => {
      const item = add(rooms, "div", "feature-summary-item");
      return {startLevel, name: add(item, "small"), number: add(item, "strong")};
    });
    const controls = add(preview, "div", "button-row");
    const mute = add(controls, "button", "command");
    const reset = add(controls, "button", "command");
    mute.type = reset.type = "button";
    const state = add(preview, "p", "muted-copy");
    state.setAttribute("role", "status");
    let muted = false;
    function paint() {
      heading.textContent = t("AirPlay 2 · Lautstärke offline simulieren", "AirPlay 2 · Offline volume simulation");
      description.textContent = t(
        "Nur ein Beispiel, kein Gerätezugriff. Der iPhone-Regler startet bei 50 %, jedes Radio bei seinem eigenen Pegel. Die neue Regelung ist in den MP3-Profilen nicht aktiv.",
        "Example only, no device access. The iPhone slider starts at 50%, each radio at its own level. MP3 profiles do not use this new control.");
      const value = slider.valueAsNumber;
      position.textContent = `iPhone · ${value} %`;
      slider.setAttribute("aria-valuetext", `${value} %`);
      slider.disabled = muted;
      levels.forEach(({startLevel, name, number}, index) => {
        name.textContent = `${t("Raum", "Room")} ${index ? "B" : "A"} · Start ${startLevel}`;
        // Fixed example: both start levels are below 50. The offline browser
        // test compares all 101 positions to the actual TimedVolume policy.
        const projected = value >= 50 ? startLevel + value - 50
          : value === 0 ? 0 : Math.max(1, Math.round(startLevel * value / 50));
        number.textContent = String(projected);
      });
      mute.textContent = t("Stream stumm", "Mute stream");
      mute.setAttribute("aria-pressed", String(muted));
      reset.textContent = t("Beispiel zurücksetzen", "Reset example");
      state.textContent = muted
        ? t("Stream stumm. Beide Radiopegel bleiben erhalten.", "Stream muted. Both radio levels are preserved.")
        : t("Stumm schaltet nur den Stream aus, nicht die Radios.", "Mute silences the stream, not the radios.");
    }
    slider.addEventListener("input", paint);
    mute.addEventListener("click", () => { muted = !muted; paint(); });
    reset.addEventListener("click", () => { muted = false; slider.value = "50"; paint(); });
    return paint;
  }
  const paintPreview = volumePreview();
  const terminal = new Set(["FINISHED", "FAILED", "RECOVERY_REQUIRED"]);
  let value = null, busy = false, reading = false, pending = "", timer = null, message = null;
  const storageKey = "basswiesn.ap2.pending";
  try { pending = sessionStorage.getItem(storageKey) || ""; } catch (_) { /* optional nonsecret ID */ }
  if (!/^[a-f0-9]{32}$/.test(pending)) pending = "";
  const active = () => document.body.classList.contains("lab-mode");
  const uncertain = ["Auftrag noch nicht bestätigt. Nur Status lesen, nicht erneut starten.",
    "Request not confirmed. Read status only; do not start again."];
  const states = {
    STARTING: ["Startauftrag gespeichert", "Start request recorded"],
    WAITING: ["Wartet auf AirPlay-Auswahl", "Waiting for AirPlay selection"],
    PREPARING: ["Sichert und prüft Radios", "Backing up and checking radios"],
    ACTIVE: ["Gerätezustand bestätigt; Ton bitte prüfen", "Device state verified; please check audio"],
    RESTORING: ["Vorheriger Zustand wird wiederhergestellt", "Restoring previous state"],
    STOPPING: ["Stopp angefordert; Wiederherstellung läuft", "Stop requested; restoration in progress"],
    FINISHED: ["Sitzung beendet und Wiederherstellung bestätigt", "Session ended and restoration verified"],
    FAILED: ["Sitzung fehlgeschlagen; keine ungeklärte Änderung gemeldet", "Session failed; no unresolved change reported"],
    RECOVERY_REQUIRED: ["Wiederherstellung ungeklärt – kein erneuter Start", "Restoration unresolved — do not restart"]
  };
  function checkedStatus(result) {
    // Missing targets or limits invalidate the whole view, not just one
    // row: a missing session could otherwise make a busy room look free.
    const targets = list => Array.isArray(list) && list.length > 0 && list.length <= 16
      && list.every(id => typeof id === "string" && id.length > 0 && id.length <= 128)
      && new Set(list).size === list.length;
    if (result?.version !== 1 || result.maturity !== "LAB" || result.hardware_acceptance !== "NOT_ESTABLISHED"
        || typeof result.available !== "boolean" || !Array.isArray(result.profiles) || result.profiles.length > 16
        || !Array.isArray(result.sessions) || result.sessions.length > 128
        || !result.profiles.every(p => typeof p?.id === "string" && /^[a-z0-9][a-z0-9-]{0,47}$/.test(p.id)
          && targets(p.targets) && typeof p.consumed === "boolean"
          && Number.isInteger(p.volume_limit) && p.volume_limit >= 1 && p.volume_limit <= 10
          && Number.isFinite(p.maximum_seconds) && p.maximum_seconds >= 1 && p.maximum_seconds <= 600)
        || !result.sessions.every(s => typeof s?.request_id === "string" && /^[a-f0-9]{32}$/.test(s.request_id)
          && typeof s.state === "string" && Object.hasOwn(states, s.state) && targets(s.targets))
        || new Set(result.profiles.map(p => p.id)).size !== result.profiles.length
        || new Set(result.sessions.map(s => s.request_id)).size !== result.sessions.length) {
      throw new Error("invalid AP2 status");
    }
    return result;
  }
  function render() {
    paintPreview();
    title.textContent = t("AP2-Bridge · MP3-Testprofile im LAB", "AP2 bridge · LAB MP3 test profiles");
    note.textContent = t("Zuerst Status lesen. Nur vorbereitete, zeitlich begrenzte Profile sind verfügbar. Start und Stopp erfordern eine Administratoranmeldung.",
      "Read the status first. Only prepared, time-limited profiles are available. Starting and stopping require administrator sign-in.");
    label.textContent = t("Vorbereitetes Profil", "Prepared profile");
    confirmText.textContent = t("Ich bestätige diese Geräte und die angezeigte Lautstärkegrenze.", "I confirm these devices and the displayed volume limit.");
    refresh.textContent = t("Status lesen", "Read status");
    start.textContent = t("Sitzung starten", "Start session");
    const selected = select.value;
    const locked = new Set((value?.sessions || [])
      .filter(item => !["FINISHED", "FAILED"].includes(item.state)).flatMap(item => item.targets));
    select.replaceChildren();
    for (const profile of value?.profiles || []) {
      const option = document.createElement("option");
      option.value = profile.id;
      option.disabled = profile.consumed || profile.targets.some(id => locked.has(id));
      option.textContent = `${profile.id}: ${profile.targets.join(", ")} · ${t("Lautstärke höchstens", "Volume at most")} ${profile.volume_limit} · ${profile.maximum_seconds}s`;
      select.append(option);
    }
    if ([...select.options].some(option => option.value === selected && !option.disabled)) select.value = selected;
    const option = select.selectedOptions[0];
    const available = !!value?.available && !!option && !option.disabled;
    select.disabled = confirm.disabled = busy || reading || !!pending || !active() || !available;
    if (confirm.disabled) confirm.checked = false;
    start.disabled = confirm.disabled || !confirm.checked;
    refresh.disabled = busy || reading;
    summary.textContent = available ? option.textContent : value
      ? t("Kein freies Profil. Sitzungsstatus prüfen oder auf dem Server ein neues Profil vorbereiten.",
          "No free profile. Check the sessions or prepare a fresh profile on the server.") : "";
    output.textContent = reading ? t("Status wird gelesen …", "Reading status…")
      : message ? t(...message) : pending ? t(...uncertain)
      : t("Noch kein Status gelesen. Es wurde nichts gestartet.", "Status not read yet. Nothing has started.");
    sessions.replaceChildren();
    for (const item of value?.sessions || []) {
      const row = document.createElement("div");
      row.className = "event-row";
      const text = document.createElement("p");
      text.textContent = `${item.targets.join(", ")}: ${states[item.state] ? t(...states[item.state]) : item.state}`;
      row.append(text);
      if (!terminal.has(item.state)) {
        const stop = document.createElement("button");
        stop.type = "button";
        stop.className = "command";
        stop.textContent = t("Beenden und wiederherstellen", "Stop and restore");
        stop.disabled = busy || reading || !active() || ["STOPPING", "RESTORING"].includes(item.state);
        stop.addEventListener("click", () => command("stop", {request_id: item.request_id}));
        row.append(stop);
      }
      sessions.append(row);
    }
  }
  async function read() {
    clearTimeout(timer);
    if (!active() || document.hidden || reading || busy) return;
    // A profile name may survive a service restart with different rooms or
    // limits. Never carry consent from an earlier status to the next one.
    reading = true;
    render();
    try {
      const response = await api.getJson("/api/airplay-bridge/runtime/status", {cache: "no-store", signal: AbortSignal.timeout(4000)});
      value = response.ok === true ? checkedStatus(response.result) : null;
      message = value ? ["Lokaler Dienst erreichbar. Ein Startauftrag ist noch kein Wiedergabenachweis.", "Local service reachable. A start request is not proof of playback."]
        : ["Kein vorbereiteter AP2-Dienst erreichbar. Es wurde nichts gestartet.", "No prepared AP2 service reachable. Nothing has started."];
      const current = value?.sessions?.find(item => item.request_id === pending);
      if (current && terminal.has(current.state)) {
        pending = "";
        try { sessionStorage.removeItem(storageKey); } catch (_) { /* optional */ }
      }
      if (pending && !current) message = uncertain;
    } catch (_) {
      value = null;
      message = ["Status nicht erreichbar. Kein automatischer Neustart.", "Status unavailable. No automatic restart."];
    }
    reading = false;
    render();
    if (pending) timer = setTimeout(read, 2000);
  }
  async function command(action, body) {
    if (busy || reading || !active()) return;
    clearTimeout(timer);
    busy = true;
    if (action === "start") {
      pending = body.request_id;
      try { sessionStorage.setItem(storageKey, pending); } catch (_) { /* optional */ }
    }
    render();
    try {
      const result = await api.postJson(`/api/airplay-bridge/runtime/${action}`, body);
      // The API reports explicit rejections through 4xx. A missing or
      // invalid 2xx receipt must never unlock a duplicate submission.
      if (result?.ok !== true) {
        message = uncertain;
      } else {
        value = checkedStatus(result.result);
        message = value.sessions.some(item => item.request_id === body.request_id)
          ? ["Auftrag gesendet. Tatsächlichen Zustand zurücklesen.", "Request sent. Read status to confirm the result."]
          : uncertain;
      }
    } catch (error) {
      message = ["Auftrag nicht bestätigt. Nicht erneut senden; Status prüfen.", "Request not confirmed. Do not resend; check status."];
      if (error.status && [400, 401, 403, 409].includes(error.status) && action === "start") {
        pending = "";
        try { sessionStorage.removeItem(storageKey); } catch (_) { /* optional */ }
        const code = error.payload?.code || error.code;
        message = [`Start abgelehnt: ${code}`, `Start rejected: ${code}`];
      }
    } finally {
      busy = false;
      confirm.checked = false;
      render();
      if (pending) timer = setTimeout(read, 2000);
    }
  }
  refresh.addEventListener("click", read);
  confirm.addEventListener("change", render);
  select.addEventListener("change", () => { confirm.checked = false; render(); });
  start.addEventListener("click", () => {
    if (start.disabled) return;
    // randomUUID requires HTTPS, but a LAN installation can use HTTP.
    // The local service accepts exactly 16 random bytes as lowercase hex.
    const requestId = Array.from(crypto.getRandomValues(new Uint8Array(16)),
      byte => byte.toString(16).padStart(2, "0")).join("");
    command("start", {profile: select.value, request_id: requestId});
  });
  new MutationObserver(render).observe(document.body, {attributes: true, attributeFilter: ["class"]});
  new MutationObserver(render).observe(document.documentElement, {attributes: true, attributeFilter: ["lang"]});
  window.addEventListener("pagehide", () => clearTimeout(timer));
  render();
})();
