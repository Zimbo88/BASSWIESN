// The browser chooses a library ID and a saved radio. The server alone binds
// the radio to the renderer and authorizes one action for that exact preview.
const root = document.querySelector("#ma-player");
const api = window.BasswiesnApi;
const lang = () => /^de\b/i.test(document.documentElement.lang) ? "de" : "en";
const t = (de, en) => lang() === "de" ? de : en;
const service = "/api/lab/music-assistant/";
function el(tag, text = "", cls = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = cls;
  return node;
}
function control(tag, id, label) {
  const field = el("label", label);
  const input = el(tag);
  input.id = "ma-" + id;
  field.htmlFor = input.id;
  field.append(input);
  return [field, input];
}
function reason(e) {
  const messages = {
    PLAYER_NOT_CONFIGURED: t("Für dieses Radio fehlt die Zuordnung zum DLNA-Player.", "No DLNA player mapped to this radio."),
    AUTH_REQUIRED: t("Bitte als Administrator anmelden.", "Admin login required."),
    PROVIDER_DISABLED: t("Music Assistant ist nicht aktiviert.", "Music Assistant is disabled."),
    PROVIDER_UNAVAILABLE: t("Music Assistant ist nicht erreichbar. Verbindung prüfen.", "Music Assistant is unavailable. Check the connection."),
    LOCAL_TRACK_REQUIRED: t("Der Titel braucht genau eine lokale Dateiquelle.", "Choose a track with a single local file source."),
    DISCRETE_TRACKS_REQUIRED: t("Music Assistant muss Einzeltitel melden. Flow-Modus prüfen.", "Music Assistant must report individual tracks. Check flow mode."),
    SOLO_RADIO_REQUIRED: t("Das Radio darf keiner Gruppe angehören.", "The radio must not belong to a group."),
    QUIET_VOLUME_REQUIRED: t("Stumm aufheben und am Radio Stufe 1–5 wählen. Eine niedrigere Startgrenze hat Vorrang. Erst nach stabilem Pegel erneut prüfen.",
      "Unmute and set the radio to 1–5, respecting any lower start limit. Wait for the level to settle and check again."),
    AUDIO_LOCKED: t("Eine andere Wiedergabeprüfung ist aktiv. Bitte erst deren Ergebnis prüfen.",
      "Another playback check is active. Check its result first."),
    STOPPED_RADIO_REQUIRED: t("Das Radio muss eingeschaltet und gestoppt sein.", "Power on and stop the radio."),
    EMPTY_QUEUE_REQUIRED: t("Die Warteschlange muss leer sein. Wiederholen und Zufall ausschalten.", "Empty the queue and disable shuffle and repeat."),
    RENDERER_NOT_READY: t("Radio meldet keinen bereiten Medienrenderer. NAS-Status prüfen; es wurde nichts gestartet.",
      "The radio does not report a ready media renderer. Check NAS status. Nothing started."),
    PREVIEW_CHANGED: t("Auswahl oder Zustand geändert. Neu prüfen.", "Selection or state changed. Check again."),
  };
  return messages[e.code] || t("Nicht bestätigt. Radio und Music Assistant prüfen.", "Not confirmed. Check the radio and Music Assistant.");
}

function mount() {
  root.lang = lang();
  const box = el("details");
  root.replaceChildren(el("h3", "Music Assistant · LAB"), box);
  const [queryField, query] = control("input", "query", t("Titel oder Interpret", "Track or artist"));
  query.type = "search";
  query.maxLength = 200;
  const [roomField, room] = control("select", "room", t("Einzelnes Radio", "Single radio"));
  const [trackField, track] = control("select", "track", t("Titel", "Track"));
  const [agreeField, agree] = control("input", "consent", t("Diesen Titel einmal am gewählten Radio starten", "Start this track once on the selected radio"));
  agree.type = "checkbox";
  const find = el("button", t("Bibliothek durchsuchen", "Search library"), "command");
  const check = el("button", t("Radio und Titel prüfen", "Check radio and track"), "command");
  const play = el("button", t("Titel starten", "Start track"), "command primary");
  for (const button of [find, check, play]) button.type = "button";
  const msg = el("p");
  msg.setAttribute("role", "status");
  const results = el("div", "", "form-grid");
  results.append(trackField, roomField);
  box.append(el("summary", t("Lokalen Titel am Radio abspielen", "Play a local track on a radio")),
    el("p", t("Admin-Anmeldung und zugeordneter DLNA-Player erforderlich. Nur eigene Dateien, leere Warteschlange, Radio gestoppt. Stufe 1–5, höchstens die eingestellte Startgrenze.",
      "Requires admin login and a mapped DLNA player. Own files only, empty queue, radio stopped. Use volume 1–5, never above the configured start limit.")),
    queryField, find, results, check, msg, agreeField, play);
  let preview, current, timer;
  const visible = () => box.open && !document.hidden && document.body.classList.contains("lab-mode")
    && root.closest("#view-lab")?.classList.contains("is-active");
  const sync = () => {
    query.disabled = room.disabled = track.disabled = Boolean(current);
    find.disabled = Boolean(current) || !query.value.trim();
    results.hidden = check.hidden = !track.options.length;
    check.disabled = Boolean(current) || !room.value || !track.value;
    agreeField.hidden = play.hidden = !preview;
    play.disabled = !preview || !agree.checked || Boolean(current);
  };
  const reset = (all = false) => {
    clearTimeout(timer);
    preview = null;
    agree.checked = false;
    msg.textContent = "";
    if (all) {
      room.replaceChildren();
      track.replaceChildren();
    }
    sync();
  };

  async function run(action) {
    if (!visible() || current || action.disabled) return;
    const body = {device_id: room.value, item_id: track.value, confirm:true};
    const starting = action === play;
    if (starting && (!preview || !agree.checked || preview.device_id !== room.value || preview.item_id !== track.value)) return;
    const accepted = preview;
    const title = track.selectedOptions[0]?.dataset.title;
    const session = current = new AbortController();
    const opts = {signal: session.signal};
    reset(action === find);
    msg.textContent = t("Bitte warten …", "Please wait …");
    try {
      if (action === find) {
        const [catalog, saved] = await Promise.all([
          api.postJson(service + "tracks", {query: query.value.trim()}, opts),
          api.getJson("/api/lab/workbench/devices", opts),
        ]);
        if (current !== session || !visible()) return;
        track.add(new Option(t("Titel wählen", "Choose track"), ""));
        room.add(new Option(t("Radio wählen", "Choose radio"), ""));
        for (const item of catalog.items) {
          const option = new Option([item.name, ...item.artists].join(" · "), item.item_id);
          option.dataset.title = item.name;
          track.add(option);
        }
        for (const device of saved.devices) room.add(new Option(device.name + " · " + device.id.slice(-4), device.id));
        msg.textContent = !catalog.items.length ? t("Kein Treffer.", "No matches.") :
          !saved.devices.length ? t("Kein Radio verfügbar.", "No radio available.") : "";
        return;
      }
      const result = await api.postJson(service + "audition", starting
        ? {...body, operation:"play", approval:accepted.approval} : {...body, operation:"check"}, opts);
      if (current !== session || !visible()) return;
      if (!starting) {
        if (result?.status !== "PREVIEW" || typeof result.approval !== "string" || !result.approval.trim()
            || body.device_id !== room.value || body.item_id !== track.value || !title || result.title !== title
            || !Number.isInteger(result.volume) || result.volume < 1 || result.volume > 5) {
          msg.textContent = reason({code:"PREVIEW_CHANGED"});
          return;
        }
        preview = {...body, approval:result.approval, title, volume:result.volume};
        msg.textContent = [room.selectedOptions[0].text, result.title, t("Lautstärke ", "Volume ") + result.volume,
          t("60 Sekunden gültig", "Valid for 60 seconds")].join(" · ");
        timer = setTimeout(() => {
          reset();
          msg.textContent = t("Vorschau abgelaufen. Erneut prüfen.", "Preview expired. Check again.");
        }, 60000);
      } else {
        const matches = result.title === accepted.title && result.volume === accepted.volume;
        const verified = value => matches && value === true ? t("bestätigt", "verified") : t("nicht bestätigt", "unconfirmed");
        const status = matches && result.status === "PLAYING" && result.queue_verified === true && result.radio_verified === true
          ? t("Ton bitte selbst prüfen.", "Check audible output yourself.")
          : t("Kein neuer Versuch. Beide Zustände prüfen.", "No retry. Check both players.");
        msg.textContent = [t("Warteschlange: ", "Queue: ") + verified(result.queue_verified),
          "Radio: " + verified(result.radio_verified), status].join(" · ");
      }
    } catch (e) {
      if (current === session) msg.textContent = reason(e) + (starting
        ? t(" Kein automatischer Neustart.", " No automatic retry.") : "");
    } finally {
      if (current === session) { current = null; sync(); }
    }
  }
  for (const button of [find, check, play]) button.onclick = () => run(button);
  query.oninput = () => reset(true);
  track.onchange = room.onchange = () => reset();
  agree.onchange = sync;
  const clear = () => {
    current?.abort();
    current = null;
    query.value = "";
    reset(true);
  };
  const hide = () => { if (!visible()) clear(); };
  box.ontoggle = hide;
  sync();
  return {clear, hide};
}

if (root && api) {
  let panel = mount();
  const observer = new MutationObserver(() => panel.hide());
  for (const node of [document.body, root.closest("#view-lab")])
    observer.observe(node, {attributes:true, attributeFilter:["class"]});
  new MutationObserver(() => {
    if (root.lang !== lang()) { panel.clear(); panel = mount(); }
  }).observe(document.documentElement, {attributes:true, attributeFilter:["lang"]});
  window.addEventListener("pagehide", () => panel.clear());
  document.addEventListener("visibilitychange", () => panel.hide());
}
