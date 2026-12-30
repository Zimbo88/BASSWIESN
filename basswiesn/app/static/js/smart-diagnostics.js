/* One saved sample, no radio reads, polling or local storage. */
window.mountSmartDiagnostics = (panel, api, t) => {
  "use strict";
  const node = (tag, text = "") => {
    const item = document.createElement(tag);
    item.textContent = text;
    return item;
  };
  const labels = {
    battery: t("Portable-Akku", "Portable battery"),
    critical: t("Kritisches Ereignis", "Critical event"),
    configuration: t("SoundTouch-Einrichtung", "SoundTouch setup"),
    clock: t("Standby-Uhr", "Standby clock"),
  };
  const clues = {
    Precharge: t("Akku in Vorladung.", "Battery precharging."),
    Failed: t("Akkufehler gemeldet.", "Battery failure reported."),
    CannotCharge: t("Akku kann nicht geladen werden.", "Battery cannot charge."),
    TempOutOfRange: t("Akkutemperatur außerhalb des Bereichs.", "Battery temperature out of range."),
    VoltageTooHigh: t("Akkuspannung zu hoch.", "Battery voltage too high."),
    BatteryCommError: t("Kommunikation mit dem Akku gestört.", "Battery communication error."),
    AudioDisabled: t("Audioausgabe laut Akkumeldung gesperrt. Das kann fehlenden Ton erklären.",
      "Battery report says audio was disabled. This could explain missing sound."),
    FAULTS_MISSING: t("Keine Fehlerliste übermittelt. Akkuzustand offen.", "No fault list supplied. Battery health unknown."),
    FAULTS_EMPTY: t("Die übermittelte Fehlerliste ist leer.", "The supplied fault list is empty."),
    ERROR_AMP_FAULT: t("Verstärkerfehler gemeldet. Das kann fehlenden Ton erklären, belegt aber keinen dauerhaften Defekt.",
      "Amplifier fault reported. This could explain missing sound but does not prove permanent damage."),
    ERROR_BATTERY_EXTREME_TEMP: t("Extreme Akkutemperatur gemeldet.", "Extreme battery temperature reported."),
    ERROR_BATTERY_PRECHARGE: t("Vorladung des Akkus gemeldet.", "Battery precharge reported."),
    ERROR_FACTORY_RESET: t("Hinweis auf Werkseinstellungen.", "Factory reset indicated."),
    ERROR_PRODUCT_UPDATE_REQUIRED: t("Produktupdate laut Meldung erforderlich.", "Product update required according to this event."),
    ERROR_NONE: t("Dieses Ereignis meldet keinen kritischen Fehler.", "This event reports no critical error."),
    SOUNDTOUCH_CONFIGURED: t("SoundTouch ist laut Status eingerichtet.", "SoundTouch reported as configured."),
    SOUNDTOUCH_NOT_CONFIGURED: t("SoundTouch ist laut Status nicht eingerichtet. Einrichtung prüfen.",
      "SoundTouch reported as not configured. Check setup."),
    SOUNDTOUCH_CONFIGURING: t("Einrichtung lief zum Zeitpunkt der Aufnahme.", "Setup was in progress at capture time."),
    BRIGHTNESS_ZERO: t("Warnung: Helligkeit 0. Die Standby-Uhr kann auch bei aktivierter Anzeige dunkel bleiben.",
      "Warning: brightness is 0. The standby clock may stay dark even when enabled."),
    BRIGHTNESS_SET: t("Helligkeit über 0. Ob die Uhr sichtbar ist, bleibt offen.", "Brightness above 0. Clock visibility is unconfirmed."),
    UNKNOWN: t("Angabe fehlt oder ist unbekannt.", "Value missing or unknown."),
  };
  const fields = {
    percent_charge: t("Akkustand (%)", "Charge (%)"),
    running_on_battery: t("Akkubetrieb", "Running on battery"),
    present: t("Akku vorhanden", "Battery present"),
    capable: t("Akku unterstützt", "Battery supported"),
    brightness_level: t("Helligkeit", "Brightness"),
    user_enable: t("Uhr aktiviert", "Clock enabled"),
  };
  const input = node("textarea"), run = node("button", t("XML auswerten", "Inspect XML")), result = node("div");
  input.id = "smart-diagnostics-xml";
  input.rows = 4;
  input.cols = 60;
  input.spellcheck = false;
  input.autocomplete = "off";
  run.id = "smart-diagnostics-check";
  run.type = "button";
  run.className = "command";
  run.disabled = true;
  result.id = "smart-diagnostics-result";
  result.setAttribute("role", "status");
  const label = node("label", t("Gespeichertes XML (max. 16 KiB)", "Saved XML (max. 16 KiB)"));
  label.append(input);
  const hint = node("p", t(
    "Eine Aufnahme ohne Zugangsdaten einfügen. BASSWIESN prüft nur diese Kopie. Kein Radiozugriff, kein Nachweis des aktuellen Zustands.",
    "Paste one sample without credentials. BASSWIESN checks this copy only. No radio access or confirmation of current state."));
  hint.append(node("br"), node("small", "powerManagementResponse · criticalErrorUpdate · soundTouchConfigurationStatus · clockDisplay"));
  panel.dataset.authoredCopy = "true";
  panel.replaceChildren(node("h4", t("Gespeicherte Radiomeldung prüfen", "Inspect a saved radio report")), hint, label, run, result);

  function show({source, kind, codes, values}) {
    if (source !== "saved_xml" || !Object.hasOwn(labels, kind) || !Array.isArray(codes) || !codes.length) {
      throw new Error();
    }
    const list = node("ul");
    for (const code of codes) {
      const known = typeof code === "string" && Object.hasOwn(clues, code);
      const item = node("li", known ? clues[code] : clues.UNKNOWN);
      if (known && code !== "UNKNOWN" && !code.startsWith("FAULTS_") && kind !== "clock") {
        item.append(" ", node("code", code));
      }
      if (code === "BRIGHTNESS_ZERO") item.className = "warn";
      list.append(item);
    }
    for (const [field, name] of Object.entries(fields)) {
      const value = values[field];
      if (typeof value === "boolean") list.append(node("li", name + ": " + (value ? t("Ja", "Yes") : t("Nein", "No"))));
      else if (Number.isInteger(value) && value >= 0 && value <= 100) list.append(node("li", name + ": " + value));
    }
    result.replaceChildren(node("strong", labels[kind]), list);
  }
  input.addEventListener("input", () => {
    result.replaceChildren();
    run.disabled = !input.value.trim();
  });
  run.addEventListener("click", async () => {
    if (run.disabled || !document.body.classList.contains("lab-mode")) return;
    if (input.value.length > 16384 || new TextEncoder().encode(input.value).length > 16384) {
      result.textContent = t("XML ist größer als 16 KiB.", "XML exceeds 16 KiB.");
      return;
    }
    run.disabled = input.readOnly = true;
    result.textContent = t("Prüfe Aufnahme …", "Checking sample …");
    try {
      const report = await api.postJson("/api/lab/smart/diagnostics", {xml: input.value});
      show(report);
      input.value = "";
    } catch (error) {
      result.textContent = error.status === 422 || error.status === 400
        ? t("XML ungültig oder nicht unterstützt.", "Invalid or unsupported XML.")
        : t("Auswertung fehlgeschlagen. LAB und Anmeldung prüfen.", "Inspection failed. Check LAB mode and sign-in.");
    } finally {
      input.readOnly = false;
      run.disabled = !input.value.trim();
    }
  });
};
