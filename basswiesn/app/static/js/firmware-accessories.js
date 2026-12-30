/* No automatic reads, file storage or use of the live radio selection. */
window.BasswiesnAccessories = (() => {
  "use strict";
  const labels = t => ({
    btPlaying:t("Bluetooth verbunden. Das Radio meldet Wiedergabe. Bei Stille auch die Lautstärke der Quelle prüfen.",
      "Bluetooth connected. The radio reports playback. If silent, also check the source volume."),
    btIdle:t("Verbunden, aber pausiert oder gestoppt. Wiedergabe an der Quelle prüfen.",
      "Connected, but paused or stopped. Check playback on the source."),
    btBuffering:t("Verbunden. Das Radio puffert noch.","Connected. The radio is still buffering."),
    btPlayerMissing:t("Verbunden, Wiedergabe unklar.","Connected, playback unknown."),
    btLinkMissing:t("Bluetooth gewählt. Verbindungsstatus fehlt oder ist nicht eindeutig.",
      "Bluetooth selected. Connection status missing or ambiguous."),
    btDisagreement:t("Wiedergabe gemeldet, Verbindung nicht bestätigt. Nach dem Wechsel neu prüfen.",
      "Playback reported without a confirmed connection. Check again after the transition."),
    btNoLink:t("Noch keine bestätigte Bluetooth-Verbindung. Eine gespeicherte Kopplung allein genügt nicht.",
      "No confirmed Bluetooth connection yet. A stored pairing alone is not enough."),
    btChanged:t("Bluetooth oder Wiedergabe hat sich geändert. Bitte erneut prüfen.",
      "Bluetooth or playback changed. Please check again."),
    btOtherSource:t("Bluetooth ist nicht die aktive Quelle. Eine Verbindung im Hintergrund bleibt möglich.",
      "Bluetooth is not the selected source. A background connection remains possible."),
    btSourceMissing:t("Quelle unklar. Bluetooth-Aktivität nicht bestimmbar.",
      "Source unknown. Cannot determine Bluetooth activity."),
    remote:t("Hardware-Fernbedienung prüfen","Inspect hardware remote"),
    lightswitch:t("Lightswitch-Fernbedienung","Lightswitch remote"),
    remoteComponent:t("Komponenteneintrag der Fernbedienung","Remote component record"),
    remoteRecordPopulated:t("Seriennummer hinterlegt","Serial recorded"),
    remoteUnknown:t("Kopplung und Empfang eines Tastendrucks lassen sich hier nicht bestätigen. Auch ein leerer Eintrag schließt eine Fernbedienung nicht aus. Gespeicherte Meldungen unten prüfen.",
      "Pairing and button reception cannot be confirmed here. Even an empty record does not rule out a remote. Inspect saved events below."),
  });

  const descriptions = t => ({
    Precharge:t("Vorladung","Precharging"), Failed:t("Akkufehler","Battery fault"),
    CannotCharge:t("Laden nicht möglich","Unable to charge"),
    TempOutOfRange:t("Temperatur außerhalb des Bereichs","Temperature out of range"),
    VoltageTooHigh:t("Spannung zu hoch","Voltage too high"),
    BatteryCommError:t("Kommunikation mit dem Akku gestört","Battery communication fault"),
    AudioDisabled:t("Audioausgabe laut Akkumeldung gesperrt","Battery report: audio disabled"),
    FAULTS_MISSING:t("Fehlerliste fehlt","No fault list supplied"),
    FAULTS_EMPTY:t("Fehlerliste leer","Empty fault list"),
    ERROR_AMP_FAULT:t("Verstärkerfehler gemeldet","Amplifier fault reported"),
    ERROR_BATTERY_EXTREME_TEMP:t("Extreme Akkutemperatur","Extreme battery temperature"),
    ERROR_BATTERY_PRECHARGE:t("Vorladung gemeldet","Precharge reported"),
    ERROR_FACTORY_RESET:t("Werkseinstellungen gemeldet","Factory reset indicated"),
    ERROR_PRODUCT_UPDATE_REQUIRED:t("Produktupdate erforderlich","Product update required"),
    ERROR_NONE:t("Keine kritische Meldung in diesem Eintrag","No critical error in this record"),
    UNKNOWN:t("Wert unbekannt","Unknown value"),
    BATTERY_COMM_ERROR:t("Fehler der Akkukommunikation","Battery communication fault"),
    BATTERY_TEMPERATURE_FAULT:t("Temperaturfehler am Akku","Battery temperature fault"),
    BATTERY_FAULT:t("Kritischer Akkufehler","Critical battery fault"),
    AMPLIFIER_FAULT:t("Verstärkerfehler","Amplifier fault"),
    IrRemote:t("Infrarot","Infrared"), LightswitchRemote:"Lightswitch", BoselinkRemote:"Bose link",
    press:t("Gedrückt","Pressed"), release:t("Losgelassen","Released"),
    repeat:t("Wiederholung","Repeat"), timeout:t("Zeitüberschreitung","Timeout"),
    pnh:"pnh", xpnh:"xpnh",
    LowPowerStandby:t("Energiespar-Standby","Low power standby"),
    FullPower:t("Normalbetrieb","Full power"),
    NetworkStandby:t("Netzwerk-Standby","Network standby"),
    LowPowerChargingStandby:t("Lade-Standby","Charging standby"),
  });

  function describe(event, words, t) {
    const parts = [t("Zeile ","Line ")+event.line];
    if (event.topic === "notice") parts.push(event.number+": "+t(event.de,event.en));
    if (event.topic === "key") {
      parts.push(words[event.sender],event.key,words[event.state]);
      if (event.paired_line) parts.push(t("gedrückt in Zeile ","pressed on line ")+event.paired_line);
    }
    if (event.topic === "battery") {
      if (event.power_mode) parts.push(words[event.power_mode]);
      if (event.capable === false) parts.push(t("Akku nicht unterstützt","Battery not supported"));
      if (event.present === false) parts.push(t("Kein Akku gemeldet","Battery reported absent"));
      if (event.present === true) parts.push(t("Akku vorhanden","Battery present"));
      if (Number.isInteger(event.charge)) parts.push(event.charge+" %");
      if (Number.isInteger(event.delta)) {
        const sign = event.delta > 0 ? "+" : "";
        parts.push(sign+event.delta+t(" Prozentpunkte"," percentage points"));
      }
    }
    if (event.battery_power === true) parts.push(t("Akkubetrieb","Battery power"));
    if (event.battery_power === false) parts.push(t("Externe Versorgung","External power"));
    if (event.format_only) parts.push(t("Nur Format erkannt","Format match only"));
    for (const code of event.codes) {
      if (!["BATTERY_POWER_REPORTED","AC_POWER_REPORTED"].includes(code)) parts.push(words[code] || words.UNKNOWN);
    }
    return parts.join(" · ");
  }

  function show(report, out, t, node) {
    const words = descriptions(t);
    out.replaceChildren(node("p",t("Treffer: ","Matches: ")+report.events.length+
      t(" · Übersprungen: "," · Skipped: ")+report.skipped));
    if (!report.events.length) {
      out.append(node("p",t("Keine passenden Meldungen. Das ist keine Entwarnung.",
        "No matching records. This does not rule out faults.")));
      return;
    }
    if (report.events.some(e => e.topic === "battery" || typeof e.battery_power === "boolean")) {
      out.append(node("p",t("Wechsel der Stromquelle: ","Power source changes: ")+report.source_changes+
        t(". Die Differenz vergleicht aufeinanderfolgende Messungen bei gleicher Versorgung. Externe Versorgung allein belegt keinen Ladevorgang.",
          ". Changes compare consecutive samples on the same supply. External power alone does not prove charging.")));
    }
    if (report.events.some(e => e.topic === "key")) {
      out.append(node("p",t("Tastendrücke mit Loslassen: ","Press/release pairs: ")+report.completed_keys+
        t(" · Nicht abgeschlossen: "," · Incomplete: ")+report.incomplete_keys+
        t(" · Loslassen ohne Druck: "," · Releases without a press: ")+report.unmatched_releases+
        t(". Die Absenderangabe beweist keinen echten Tastendruck. Auch der Mitschnitt kann unvollständig sein.",
          ". A sender field does not prove a physical press. The capture may also be incomplete.")));
    }
    const list = node("ul");
    for (const event of report.events) list.append(node("li",describe(event,words,t)));
    out.append(list);
  }

  function mount(panel, api, t, node) {
    const box = node("details","","fw-history");
    const help = node("p",t(
      "Nur gespeicherte Daten eines Radios, älteste zuerst: je Zeile ein vollständiges XML oder ein Logeintrag. Auch ein einzelnes mehrzeiliges XML ist möglich. Vorher private Daten entfernen. Auswertung auf dem BASSWIESN-Server, ohne Radiokontakt.",
      "Use saved records from one radio, oldest first: one complete XML or log record per line, or one formatted XML document. Remove private data first. Analysis runs on the BASSWIESN server without contacting a radio."),"fw-history-help");
    const title = node("label",t("Mitschnitt (max. 256 KiB, 512 Treffer)","Capture (up to 256 KiB, 512 matches)"));
    const input = node("textarea","","fw-capture");
    input.setAttribute("aria-describedby",help.id);
    Object.assign(input,{rows:5, cols:20, spellcheck:false, autocomplete:"off"});
    title.append(input);
    const run = node("button",t("Verlauf prüfen","Inspect history"),"fw-analyze");
    const clear = node("button",t("Eingabe leeren","Clear input"),"fw-clear");
    for (const button of [run,clear]) { button.type = "button"; button.className = "command"; }
    const out = node("div","","fw-history-result");
    out.setAttribute("role","status");
    let sequence = 0;
    const valid = id => id === sequence && box.isConnected && document.body.classList.contains("lab-mode");
    const reset = () => { sequence++; out.replaceChildren(); run.disabled = !input.value.trim(); };
    input.addEventListener("input",reset);
    clear.addEventListener("click",()=>{ input.value = ""; reset(); input.focus(); });
    run.addEventListener("click",async () => {
      if (run.disabled || !valid(sequence)) return;
      const id = ++sequence;
      run.disabled = true;
      out.textContent = t("Wird ausgewertet…","Analyzing…");
      try {
        if (new TextEncoder().encode(input.value).length > 262144) throw {code:"INVALID_INPUT"};
        const report = await api.postJson("/api/lab/firmware/accessory-history",{text:input.value});
        if (valid(id)) show(report,out,t,node);
      } catch (error) {
        if (valid(id)) out.textContent = ["INVALID_INPUT","INVALID_ACCESSORY_HISTORY"].includes(error.code)
          ? t("Größe, XML und Geräte-IDs prüfen. Nur Daten eines Radios verwenden.",
            "Check size, XML and device IDs. Use one radio only.")
          : t("Auswertung nicht verfügbar. LAB und Verbindung prüfen.","Analysis unavailable. Check LAB and connection.");
      } finally {
        if (valid(id)) run.disabled = false;
      }
    });
    reset();
    box.append(node("summary",t("Akku, Fernbedienung und Bluetooth · gespeicherter Verlauf",
      "Battery, remote and Bluetooth · saved history")),help,title,run,clear,out);
    panel.append(box);
  }
  return {labels,mount};
})();
