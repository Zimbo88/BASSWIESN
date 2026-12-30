/* Every device request starts at a named button. Never revive a stale room. */
(() => {
  const panel = document.getElementById("smart-lab"), api = window.BasswiesnApi;
  if (!panel || !api) return;
  const lab = () => document.body.classList.contains("lab-mode");
  const i = window.BasswiesnI18n;
  const language = () => i?.normalizeLanguage(document.documentElement.lang) || "en";
  const t = (de, en) => i?.radioCopy?.(language(), de, en) ?? (language() === "de" ? de : en);
  function element(tag, label, id) {
    const node = document.createElement(tag);
    if (label) node.textContent = label;
    if (id) node.id = id;
    return node;
  }
  function button(name, id) {
    const node = element("button", name, id);
    node.type = "button";
    node.className = "command";
    return node;
  }

  function mountProfile(root) {
    const load = button(t("Gespeicherte Radios laden", "Load saved rooms"), "smart-load");
    const room = element("select", "", "smart-room");
    const label = element("label", t("Radio ", "Room "));
    label.append(room);
    const check = button(t("Status am Radio prüfen", "Check status on radio"), "smart-check");
    const output = element("div", "", "smart-profile-result");
    output.setAttribute("role", "status");
    let stamp = 0;
    const valid = version => version === stamp && root.isConnected && lab();
    function busy(value) {
      room.disabled = value || !room.length;
      check.disabled = value || !room.value;
      load.disabled = value;
    }
    function reset() { stamp++; output.replaceChildren(); busy(false); }
    busy(false);
    room.addEventListener("change", reset);
    load.addEventListener("click", async () => {
      if (!lab() || load.disabled) return;
      const version = ++stamp;
      room.replaceChildren();
      busy(true);
      output.textContent = t("Liste wird geladen …", "Loading list…");
      try {
        const response = await api.getJson("/api/lab/workbench/devices");
        if (!valid(version)) return;
        const eligible = response.devices;
        if (eligible.length) room.add(new Option(t("Bitte auswählen", "Choose a room"), ""));
        for (const item of eligible) room.add(new Option(item.name || item.model || item.id, item.id));
        output.textContent = eligible.length ? "" : t("Kein freigegebenes Radio.", "No eligible radio.");
      } catch {
        if (valid(version)) output.textContent = t("Liste nicht verfügbar.", "Could not load rooms.");
      } finally { if (valid(version)) busy(false); }
    });

    function render(data) {
      const unknown = t("nicht bestätigt", "unconfirmed");
      const setup = {SOUNDTOUCH_CONFIGURED:t("eingerichtet","configured"),
        SOUNDTOUCH_NOT_CONFIGURED:t("nicht eingerichtet","not configured"),
        SOUNDTOUCH_CONFIGURING:t("Einrichtung läuft","configuring")};
      const mode = {MONO:"Mono",STEREO:"Stereo",NOT_AVAILABLE:t("nicht verfügbar","not available")};
      const clock = data.clock_enabled === true ? t("ein","on") : data.clock_enabled === false ? t("aus","off") : unknown;
      const lines = element("ul");
      const row = value => lines.append(element("li", value));
      row(t("Einrichtung: ", "Setup: ") + (setup[data.configuration] || unknown));
      row(t("Tonausgabe: ", "Output: ") + (mode[data.mono] || unknown));
      row(t("Standby-Uhr: ", "Standby clock: ") + clock + (Number.isInteger(data.brightness)
        ? t(" · Helligkeit ", " · Brightness ") + data.brightness : ""));
      if (data.brightness === 0 && data.clock_enabled === true)
        row(t("Die Uhr ist eingeschaltet, aber bei Helligkeit 0 möglicherweise unsichtbar.",
          "The clock is enabled but may be invisible at brightness 0."));
      const sources = {wifi:t("WLAN", "Wi-Fi"),soundtouch:"SoundTouch",general:t("allgemein","general")};
      row(t("Vom Radio gelistete Rückkehrfunktionen: ", "Return functions listed by the radio: ") +
        (data.advertised_returns.map(key => sources[key]).filter(Boolean).join(", ") || "—"));
      output.replaceChildren(lines);
      if (!data.recall) return;
      const safety = i.stationSafety(language());
      const recall = button(t("Letzte Auswahl: ", "Last selection: ") + data.recall.name, "smart-recall");
      recall.disabled = true;
      recall.setAttribute("aria-describedby", "smart-return-limit");
      output.append(recall, element("p", safety.standby + " " + safety.alternative, "smart-return-limit"));
    }

    check.addEventListener("click", async () => {
      if (!room.value || check.disabled || !lab()) return;
      const path = "/api/lab/smart/" + encodeURIComponent(room.value);
      const version = ++stamp;
      busy(true);
      output.textContent = t("Radio wird gelesen …", "Reading radio…");
      try {
        const data = await api.postJson(path + "/profile", {confirm:true});
        if (valid(version)) render(data);
      } catch (error) {
        if (valid(version)) output.textContent = i.stationStartError(language(), error) || t(
          "Status nicht bestätigt. Gerät, Firmware und Verbindung prüfen.",
          "Status unconfirmed. Check the device, firmware and connection.");
      } finally { if (valid(version)) busy(false); }
    });
    root.append(element("p", t(
      "Einrichtung, Uhr, Mono/Stereo und letzte Auswahl prüfen. Hier wird keine Wiedergabe gestartet.",
      "Check setup, clock, mono/stereo and the last selection. This check never starts playback.")),
      load, label, check, output);
    return reset;
  }

  let state = null, cleanups = [];
  const view = panel.closest(".view");
  function sync() {
    const next = lab() && view?.classList.contains("is-active") ? language() : "";
    if (state === next) return;
    state = next;
    for (const clear of cleanups) clear();
    cleanups = [];
    panel.replaceChildren();
    if (!next) return;
    panel.append(element("h3", t("Radio-Werkzeuge · LAB","Radio tools · LAB")));
    function add(id, title, mount) {
      const section = element("details", "", "smart-" + id);
      const root = element("div");
      section.append(element("summary", title), root);
      panel.append(section);
      let cleanup;
      function dispose() {
        if (typeof cleanup === "function") cleanup();
        cleanup = null;
        root.replaceChildren();
      }
      section.addEventListener("toggle", () => {
        if (!section.isConnected) return;
        dispose();
        if (section.open) cleanup = mount(root, api, t);
      });
      cleanups.push(dispose);
    }
    add("profile", t("Radiostatus und letzte Quelle", "Radio status and last source"), mountProfile);
    add("samples", t("Akku, Verstärker und Uhr · XML", "Battery, amplifier and clock · XML"), window.mountSmartDiagnostics);
    add("logs", t("WLAN, Multiroom und Latenz · Protokolle", "Wi-Fi, multiroom and latency · Logs"), window.mountSmartTimeline);
    add("messages", t("Durchsagen und Klingel · LAB", "Announcements and doorbell · LAB"), window.mountSmartAnnouncement);
    add("channels", t("Mono und Stereo · Hörvergleich", "Mono and stereo · Compare"), window.mountSmartStereo);
  }
  for (const node of [document.documentElement, document.body, view]) {
    if (node) new MutationObserver(sync).observe(node, {attributeFilter:["class","lang"]});
  }
  window.addEventListener("pagehide", () => {
    cleanups.forEach(fn => fn());
    cleanups = [];
    state = null;
    panel.replaceChildren();
  });
  window.addEventListener("pageshow", sync);
  sync();
})();
