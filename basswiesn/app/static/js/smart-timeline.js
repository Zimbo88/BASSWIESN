/* Saved, single-radio captures only. No polling, radio commands or browser storage. */
window.mountSmartTimeline = (panel, api, t) => {
  "use strict";
  const maxBytes = 256 * 1024;
  const el = (tag, text = "") => {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  };
  const names = {
    NETWORK_WIFI_CONNECTED: t("WLAN verbunden", "Wi-Fi connected"),
    NETWORK_WIFI_CONNECTING: t("WLAN verbindet", "Wi-Fi connecting"),
    NETWORK_WIFI_DISCONNECTED: t("WLAN getrennt", "Wi-Fi disconnected"),
    NETWORK_WIFI_RADIO_OFF: t("WLAN ausgeschaltet", "Wi-Fi radio off"),
    NETWORK_ETHERNET_CONNECTED: t("Ethernet laut Firmware aktiv · kein Kabelnachweis", "Firmware reports Ethernet active · cable not verified"),
    NETWORK_ETHERNET_DISCONNECTED: t("LAN getrennt", "Ethernet disconnected"),
    NETWORK_UNKNOWN: t("Netzwerkstatus unbekannt", "Network state unknown"),
    NETWORK_ENTERED_AP_MODE: t("Access Point aktiv", "Access point enabled"),
    NETWORK_EXITED_AP_MODE: t("Access Point verlassen", "Access point disabled"),
    CONNECTION_SAMPLE: t("Verbindungsmeldung", "Connection sample"),
    LINK_UP: t("Netzwerk verbunden (Medium offen)", "Network up (medium unknown)"),
    LINK_DOWN: t("Netzwerk getrennt (Medium offen)", "Network down (medium unknown)"),
    INVALID_SIGNAL: t("Signal nicht auswertbar", "Invalid signal"),
    POOR_SIGNAL: t("Signal schlecht", "Poor signal"),
    MARGINAL_SIGNAL: t("Signal grenzwertig", "Marginal signal"),
    GOOD_SIGNAL: t("Signal gut", "Good signal"),
    EXCELLENT_SIGNAL: t("Signal sehr gut", "Excellent signal"),
    CHECKING_SYNC: t("Zeitabgleich läuft", "Checking sync"),
    SYNC_REQUIRED: t("Zeitabgleich nötig", "Sync required"),
    SYNC_OK: t("Zeitabgleich bestätigt", "Sync reported OK"),
    COMM_FAILURE: t("Kommunikationsfehler", "Communication failure"),
    CLOCK_PING_FAILED: t("Zeitabfrage fehlgeschlagen", "Clock probe failed"),
    MASTER_RECONNECT: t("Mitglied zu weit zurück, verbindet erneut", "Member lagging, reconnecting"),
    NO_MASTER: t("Keine Zeitreferenz", "No clock master"),
    OUT_OF_SYNC: t("Nicht synchron", "Out of sync"),
    MEMBER_FAILURE: t("Wiedergabefehler beim Mitglied", "Member playback failure"),
    AUDIO_SYNC_WARNING: t("Audio-Synchronwarnung", "Audio sync warning"),
    LATENCY_PAUSE: t("Pause bei Latenzänderung", "Pause on latency change"),
    LATENCY_INCREASE: t("Latenz erhöht", "Latency increased"),
    BUFFER_LOW: t("Puffer knapp", "Buffer low"),
    BUFFER_EMPTY: t("Puffer leer", "Buffer empty"),
    BUFFER_UNDERRUN: t("Pufferunterlauf", "Buffer underrun"),
    BUFFERED: t("Puffer gefüllt", "Buffered"),
    RTSP_STALL: t("RTSP: Stillstand gezählt", "RTSP: stall counted"),
    RTSP_ACTIVITY: t("RTSP: wieder Datenaktivität", "RTSP: activity resumed"),
    RTSP_ABORT: t("RTSP: Abbruch wegen Stillstand", "RTSP: aborted after stall"),
    PLAYBACK_STABLE: t("Wiedergabe stabil gemeldet", "Playback reported stable"),
    VOLUME_MUTED: t("Radio meldet: stumm", "Radio reports mute on"),
    VOLUME_UNMUTED: t("Radio meldet: Stummschaltung aus", "Radio reports mute off"),
    VOLUME_ZERO: t("Aktuelle Lautstärke ist null", "Actual volume is zero"),
    AUDIO_USER_MUTE_MESSAGE: t("Nutzer-Stummschaltung gesendet, Wert offen", "User mute message sent, value unknown"),
    AUDIO_INTERNAL_MUTE_MESSAGE: t("Interne Stummschaltung gesendet, Wert offen", "Internal mute message sent, value unknown"),
    AUDIO_INTERNAL_MUTE: t("Interne Stummschaltung angefordert", "Internal mute requested"),
    AUDIO_INTERNAL_UNMUTE: t("Interne Tonfreigabe angefordert", "Internal unmute requested"),
    AUDIO_MUTE_REQUESTED: t("Stummschaltung angefordert, Ursprung offen", "Mute requested, origin unknown"),
    AUDIO_UNMUTE_REQUESTED: t("Tonfreigabe angefordert, Ursprung offen", "Unmute requested, origin unknown"),
    AUDIO_MUTE_REPORTED: t("Audiosteuerung meldet: stumm", "Audio controller reports mute on"),
    AUDIO_UNMUTE_REPORTED: t("Audiosteuerung meldet: Stummschaltung aus", "Audio controller reports mute off"),
    AUDIO_DSP_MUTE_TRANSITION: t("Signalprozessor schaltet den Ton um", "DSP mute transition"),
    AUDIO_HARDWARE_MUTED: t("Hardware meldet Stummschaltung", "Hardware mute reported"),
    AUDIO_OUTPUT_INIT_FAILED: t("Audioausgang konnte nicht starten", "Audio output failed to start"),
    AUDIO_OUTPUT_WRITE_FAILED: t("Audioausgabe fehlgeschlagen", "Audio output write failed"),
    AMPLIFIER_MUTE_ENABLE: t("Verstärker: AmpMute aktiviert", "Amplifier: AmpMute enabled"),
    AMPLIFIER_MUTE_DISABLE: t("Verstärker: AmpMute deaktiviert", "Amplifier: AmpMute disabled"),
    AMPLIFIER_FAULT: t("Verstärkerfehler gemeldet", "Amplifier fault reported"),
    BATTERY_POWER_REPORTED: t("Akkubetrieb gemeldet", "Battery power reported"),
    AC_POWER_REPORTED: t("Externe Stromversorgung gemeldet", "External power reported"),
    BATTERY_FAULT: t("Akkufehler gemeldet", "Battery fault reported"),
    BATTERY_TEMPERATURE_FAULT: t("Akkutemperatur außerhalb des Bereichs", "Battery temperature out of range"),
    BATTERY_COMM_ERROR: t("Kommunikation mit dem Akku gestört", "Battery communication error"),
    BATTERY_OVERVOLTAGE: t("Akkuspannung zu hoch", "Battery voltage too high"),
    BATTERY_TEMPERATURE_UNREADABLE: t("Temperatur nicht lesbar", "Temperature reading unavailable"),
    BATTERY_VOLTAGE_UNREADABLE: t("Akkuspannung nicht lesbar", "Battery voltage unavailable"),
    BATTERY_CHARGE_UNREADABLE: t("Ladezustand nicht lesbar", "Charge level unavailable"),
    BATTERY_ID_UNREADABLE: t("Akkuhersteller nicht lesbar", "Battery manufacturer unavailable"),
    BATTERY_FAULT_UNREADABLE: t("Akkufehlercode nicht lesbar", "Battery fault code unavailable"),
    BATTERY_DC_UNREADABLE: t("Netzbetrieb nicht feststellbar", "External power input unknown"),
    BATTERY_CHARGE_FAILED: t("Akku kann nicht laden", "Battery cannot charge"),
    BATTERY_PRECHARGE: t("Akku meldet Vorladung", "Battery precharge reported"),
    BATTERY_AUDIO_DISABLED: t("Akku meldet gesperrte Audioausgabe", "Battery reports audio disabled"),
    ZONE_MASTER_MODE: t("Lokaler Master-Modus", "Local master mode"),
    ZONE_MEMBER_MODE: t("Wechsel in den Mitgliedsmodus", "Switching to member mode"),
    ZONE_CLOCK_MASTER_CHANGED: t("Zeitreferenz gewechselt, Abgleich offen", "Clock master changed, sync unknown"),
    ZONE_FIRST_MEMBER_JOINED: t("Pufferanpassung beim ersten Mitglied", "Buffer policy for first member"),
    ZONE_LAST_MEMBER_LEFT: t("Puffervorgabe nach Austritt des letzten Mitglieds", "Buffer policy after last member left"),
    BUFFER_CAPACITY_SET: t("Puffergröße gesetzt, Füllstand offen", "Buffer capacity set, fill level unknown"),
  };
  const text = el("textarea");
  Object.assign(text, {id:"smart-log", rows:5, spellcheck:false, autocomplete:"off"});
  const paste = el("label", t("Text eines Radios einfügen", "Paste one radio’s log"));
  paste.append(text);
  const files = el("input");
  Object.assign(files, {type:"file", multiple:true, id:"smart-files", accept:".log,.xml,.txt,text/plain,text/xml"});
  const select = el("label", t("Oder 1–4 Dateien, eine pro Radio", "Or 1–4 files, one per radio"));
  select.append(files);
  const run = el("button", t("Zeitleiste auswerten", "Analyze timeline"));
  run.id = "smart-analyze";
  const clear = el("button", t("Eingaben löschen", "Clear inputs"));
  const controls = el("div");
  controls.className = "button-row";
  for (const button of [run, clear]) {
    button.type = "button";
    button.className = "command";
    controls.append(button);
  }
  const result = el("div");
  result.id = "smart-timeline-result";
  result.setAttribute("aria-live", "polite");
  let generation = 0;
  function reset() {
    generation++;
    result.replaceChildren();
    run.disabled = !text.value.trim() && !files.files.length;
  }
  text.addEventListener("input", () => { files.value = ""; reset(); });
  files.addEventListener("change", () => { if (files.files.length) text.value = ""; reset(); });
  clear.addEventListener("click", () => { text.value = files.value = ""; reset(); });
  reset();

  const line = n => t("Zeile ", "Line ") + n;
  const location = item => [line(item.line), item.at].filter(Boolean).join(" · ");
  function wifiSummary(box, history) {
    if (!history || (!history.last_state && !history.last_signal && !history.disconnect_reports)) return;
    box.append(el("h5", t("WLAN-Verlauf", "Wi-Fi history")));
    const status = [names[history.last_state], names[history.last_signal]].filter(Boolean);
    if (history.last_up === false) status.push(t("Netzwerk meldet DOWN", "Network reports DOWN"));
    if (history.last_up === true) status.push(t("Netzwerk meldet UP", "Network reports UP"));
    if (status.length) box.append(el("p", t("Zuletzt: ", "Last report: ") + status.join(" · ")));
    if (history.last_state === "NETWORK_WIFI_CONNECTED" && history.last_up === false) {
      box.append(el("p", t("WLAN verbunden, Netzwerk noch nicht bereit. Auf die nächste Statusmeldung achten.",
        "Wi-Fi connected but the network is not ready yet. Check the next status report.")));
    }
    const counts = [];
    if (history.disconnect_reports) {
      counts.push(t("Trennmeldungen: ", "Disconnect reports: ") + history.disconnect_reports,
        t("Getrennte Vorgänge: ", "Distinct episodes: ") + history.disconnect_episodes,
        t("Erneut verbunden: ", "Reconnected: ") + history.rejoins);
      if (history.last_rejoin_gap_seconds != null) {
        counts.push(t("Letzter Meldeabstand: ", "Last marker gap: ") + history.last_rejoin_gap_seconds + " s");
      }
    }
    if (history.signal_samples) {
      counts.push(t("Schwache oder grenzwertige Signale: ", "Poor or marginal signals: ") +
        history.weak_samples + " / " + history.signal_samples);
      const direction = {
        UP:t("stärker","stronger"), DOWN:t("schwächer","weaker"), SAME:t("gleiche Stufe","same level")
      }[history.signal_change];
      if (direction) counts.push(t("Letzte zwei Signalwerte: ", "Last two signal samples: ") + direction);
    }
    if (counts.length) box.append(el("p", counts.join(" · ")));
    if (history.disconnect_reports || history.weak_samples) {
      box.append(el("p", t("Diese Meldungen belegen keinen Kanalwechsel des Routers.",
        "These reports do not establish that the router changed channels.")));
    }
  }

  function bufferSummary(box, data) {
    if (!data || !(data.adjustments.length || data.low_warnings || data.empty_reports || data.underruns)) return;
    box.append(el("h5", t("Multiroom-Puffer", "Multiroom buffer")));
    const counts = [
      t("Größenänderungen: ", "Capacity changes: ") + data.capacity_changes,
      t("Puffer knapp: ", "Low: ") + data.low_warnings,
      t("Leer: ", "Empty: ") + data.empty_reports,
      t("Unterläufe: ", "Underruns: ") + data.underruns,
      t("Wieder gefüllt: ", "Refills: ") + data.refills,
    ];
    box.append(el("p", counts.join(" · ")), el("p", data.underruns || data.empty_reports ?
      t("Prüfe die benachbarten Zeit- und Gruppenmeldungen. Ein leerer Puffer erklärt allein noch keine Ursache.",
        "Check nearby timing and group reports. An empty buffer alone does not establish a cause.") :
      t("Eine andere Puffergröße ist für sich genommen kein Aussetzer.",
        "A different buffer capacity does not by itself indicate a dropout.")));
  }

  function bufferValues(data) {
    const values = [];
    for (const [key,label] of [
      ["capacity_raw",t("Kapazität","Capacity")], ["min_free_raw",t("Mindestreserve","Minimum free")],
      ["ring_min_raw",t("Ringpuffer-Minimum","Ring buffer minimum")],
      ["latency_raw",t("Latenz","Latency")], ["redistribution_mode_raw",t("Verteilmodus","Redistribution mode")],
    ]) {
      const value = data[key], previous = data["previous_" + key];
      if (value != null) values.push(label + ": " + (previous != null ? previous + " → " : "") + value);
    }
    if (data.previous_line) values.push(t("Vergleich: ", "Compared to: ") + line(data.previous_line));
    if (data.group_line) values.push(t("Benachbarte Gruppenmeldung: ", "Adjacent group report: ") + line(data.group_line));
    return t("Rohwerte (Einheit offen): ", "Raw values (unit unknown): ") + values.join(" · ");
  }

  function row(item, adjustment) {
    const parts = [location(item), names[item.code]];
    if (item.ambiguous) parts.push(t("Schnittstelle nicht eindeutig", "Ambiguous interface"));
    if (adjustment) parts.push(bufferValues(adjustment));
    if (item.format_only) parts.push(t("Hinweis aus Firmwareformat", "Firmware format hint"));
    if (item.signal) parts.push(names[item.signal]);
    if (typeof item.up === "boolean") parts.push(t("Netzwerk: ", "Network: ") + (item.up ? "UP" : "DOWN"));
    if (item.delta_raw != null) {
      parts.push(t("Rohwerte (Einheit offen)", "Raw values (unit unknown)") +
        ": Δ " + item.delta_raw + " → " + item.latency_raw);
    }
    if (item.from_line) {
      const start = line(item.from_line);
      parts.push(t("nach ", "after ") + start);
      if (item.marker_gap_seconds != null) {
        parts.push(t("Meldeabstand: ", "Marker gap: ") + item.marker_gap_seconds + " s");
      }
    }
    return el("li", parts.join(" · "));
  }

  function show(reports) {
    const summary = el("ul"), timelines = el("div");
    reports.forEach((report, index) => {
      const radio = "Radio " + (index + 1);
      const last = report.last_clock;
      const clock = last ? names[last.code] + " (" + last.code + ", " + location(last) + ")" :
        t("Keine Statusmeldung", "No status report");
      summary.append(el("li", radio + " · " + clock));
      const box = el("details");
      box.open = reports.length === 1;
      box.append(el("summary", radio + " · " + report.events.length + t(" Meldungen", " events")));
      if (report.events.length) {
        const counts = [
          t("Stabil nach Audiohinweis: ", "Stable after audio marker: ") + report.audio_stabilizations,
        ];
        if (report.network_reconnections) counts.push(t("Netzwerk erneut verbunden: ", "Network reconnected: ") + report.network_reconnections);
        if (report.standby_teardowns) counts.push(t("Standby-Trennung: ", "Standby teardown: ") + report.standby_teardowns);
        if (report.member_failures) counts.push(t("Uhr-/Pufferfehlerfolge: ", "Clock/buffer failure sequence: ") + report.member_failures);
        const list = el("ul");
        const adjustments = new Map((report.zone_buffer?.adjustments || []).map(x => [x.line, x]));
        list.append(...report.events.map(item => row(item, adjustments.get(item.line))));
        wifiSummary(box, report.wifi_history);
        bufferSummary(box, report.zone_buffer);
        if (counts.length > 1 || report.audio_stabilizations) box.append(el("p", counts.join(" · ")));
        if (report.events.some(item => /^(AUDIO_(?!SYNC)|AMPLIFIER_|VOLUME_|BATTERY_|AC_POWER)/.test(item.code))) {
          box.append(el("p", t(
            "Musik läuft, aber kein Ton? Erst Lautstärke und Stummschaltung am Radio prüfen. Interne Umschaltungen können normal sein. Ein Auftrag bestätigt keine Tonfreigabe.",
            "Playing but silent? Check volume and mute on the radio first. Internal transitions can be normal. A request does not confirm audible output."
          )));
        }
        box.append(list);
      } else {
        box.append(el("p", t("Keine bekannten Meldungen. Zustand offen.", "No recognized events. State unknown.")));
      }
      const families = Object.entries(report.unclassified_controller || {});
      if (families.length) {
        const details = el("details");
        details.append(el("summary", t("Weitere Systemmeldungen", "Other system messages")),
          el("p", t("Ohne einzelnen Zeitleisteneintrag. Kein Fehlernachweis. Erste und letzte Fundstelle im Original:",
            "Without an individual timeline entry. Not evidence of failure. First and last occurrence in the original:")));
        const list = el("ul");
        for (const [family, item] of families) {
          const positions = line(item.first) + (item.last === item.first ? "" : " / " + line(item.last));
          list.append(el("li", family + " · " + item.count + " × · " + positions));
        }
        details.append(list);
        box.append(details);
      }
      timelines.append(box);
    });
    result.replaceChildren(el("h4", t("Zonenuhr · letzter gemeldeter Status", "Zone clock · last reported state")),
      summary, el("p", t(
        "Dateireihenfolge, keine Live-Messung. Auch SYNC_OK belegt keinen gleichzeitigen Ton aller Radios. Meldeabstände sind keine Aussetzerlängen.",
        "File order, not a live measurement. Even SYNC_OK does not prove aligned sound across radios. Marker gaps are not dropout durations."
      )), timelines);
  }

  run.addEventListener("click", async () => {
    if (run.disabled) return;
    const id = ++generation;
    const valid = () => generation === id && panel.contains(run) &&
      panel.isConnected && document.body.classList.contains("lab-mode");
    if (!valid()) return;
    const selected = Array.from(files.files);
    const size = selected.length ? selected.reduce((sum, file) => sum + file.size, 0) :
      new TextEncoder().encode(text.value).length;
    if (selected.length > 4 || size > maxBytes) {
      result.textContent = t("Höchstens vier Dateien und 256 KiB insgesamt.", "At most four files and 256 KiB total.");
      return;
    }
    run.disabled = true;
    result.textContent = t("Auswertung läuft…", "Analyzing…");
    try {
      const decoder = new TextDecoder("utf-8", {fatal:true});
      const logs = selected.length ? await Promise.all(selected.map(async file =>
        decoder.decode(await file.arrayBuffer()))) : [text.value];
      if (logs.some(log => !log.trim() || log.includes("\0"))) throw new Error();
      const reports = [];
      for (const log of logs) {
        if (!valid()) return;
        reports.push(await api.postJson("/api/lab/smart/timeline", {text:log}));
      }
      if (valid()) {
        show(reports);
        text.value = files.value = "";
      }
    } catch {
      if (valid()) result.textContent = t(
        "Auswertung nicht möglich. Kurzen UTF-8-Ausschnitt je Radio verwenden und LAB-Zugriff prüfen.",
        "Could not analyze. Use a short UTF-8 sample per radio and check LAB access."
      );
    } finally {
      if (valid()) run.disabled = !text.value.trim() && !files.files.length;
    }
  });
  panel.replaceChildren(el("h3", t("WLAN, Multiroom und Latenz", "Wi-Fi, multiroom and latency")),
    el("p", t(
      "Textprotokoll oder XML zu Netzwerk, Lautstärke, Akku und Verstärker, zusammen bis 256 KiB. Vorher sensible Daten entfernen. Erst „Auswerten“ sendet die Inhalte an diesen BASSWIESN-Server. Kein Radiozugriff.",
      "Text log or XML for network, volume, battery and amplifier, up to 256 KiB total. Remove sensitive data first. Only Analyze sends content to this BASSWIESN server. No radio access."
    )), paste, select, controls, result);
  return () => { text.value = files.value = ""; reset(); };
};
