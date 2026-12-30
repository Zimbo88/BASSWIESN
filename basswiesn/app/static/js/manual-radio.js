// Explicit LAB requests only. Initialization never contacts a radio.
// Server identity/profile/ownership remain the security boundary. Browser state
// prevents accidental repeats, but is not evidence of hardware completion.
export function createManualRadioController({ getJson, postJson, copy, showApiError, devices, available }) {
  const blocked = new Set();
  const bindings = [];

  function refresh() {
    for (const binding of bindings) binding.refresh();
  }

  function wirelessSummary(result) {
    // Whitelist the projection: even a successful response can contain SSIDs and XML.
    const unknown = copy("unbekannt", "unknown");
    const count = result.wifi_profile_count;
    const lines = [
      copy("Gespeicherte Profile: ", "Saved profiles: ") +
        (Number.isInteger(count) && count >= 0 && count <= 99999 ? count : unknown),
    ];
    const running = result.net_stats_available === true ? result.wireless_interface_running : null;
    if (running === true) {
      const signal = new Map([
        ["Poor", copy("schwach", "poor")], ["Marginal", copy("grenzwertig", "marginal")],
        ["Good", copy("gut", "good")], ["Excellent", copy("sehr gut", "excellent")],
      ]).get(result.wireless_signal_label);
      lines.push(copy("WLAN aktiv · Signal: ", "Wi-Fi active · Signal: ") + (signal || unknown));
      const channel = result.wireless_channel_hint;
      const band = result.wireless_band_ghz;
      // The service owns frequency conversion. Zero is not evidence of channel zero.
      if (result.wireless_frequency_khz_raw !== 0 && Number.isInteger(channel) && channel > 0 &&
          channel <= 196 && ["2.4", "5"].includes(band)) {
        lines.push(copy(
          `Rechnerischer Hinweis: Kanal ${channel} · ${band.replace(".", ",")} GHz (nicht gemessen)`,
          `Calculated hint: channel ${channel} · ${band} GHz (not measured)`));
      } else lines.push(copy("Kanal unbekannt", "Channel unknown"));
    } else {
      lines.push(running === false ? copy("WLAN nicht aktiv", "Wi-Fi inactive")
        : copy("WLAN-Status nicht verfügbar", "Wi-Fi status unavailable"));
    }
    lines.push(copy("Momentaufnahme: Kein Nachweis für Kanalwechsel oder Profilspeicherung.",
      "Snapshot only: cannot verify a channel change or profile save."));
    return lines.join("\n");
  }

  function bind(formId, outputId, kind) {
    const form = document.getElementById(formId);
    const output = document.getElementById(outputId);
    if (!form || !output) return;
    const select = form.elements.device_id;
    const read = kind === "wifi" ? document.getElementById("wireless-profile-read") : null;
    let selection = 0;
    let reading = false;
    let busy = false;
    const target = () => available() && devices().find(d => !d.protected && d.device_id === select.value);
    const targetKey = device => device ? JSON.stringify([device.device_id, device.radio_device_id,
      device.ip_address, device.model, device.firmware]) : "";
    let active = targetKey(target());
    const results = new Map();
    output.setAttribute("aria-live", "polite");
    if (kind === "wifi") {
      const hint = () => copy("Status lesen: Profilanzahl und WLAN-Signal ohne Netzwerknamen.",
        "Read status: profile count and Wi-Fi signal without network names.");
      let initialText = hint();
      output.textContent = initialText;
      // Settings may arrive after mount. Never replace a readback or a
      // warning with introductory text when the UI language changes.
      new MutationObserver(() => {
        if (output.textContent === initialText) {
          initialText = hint();
          output.textContent = initialText;
        }
      }).observe(document.documentElement, {attributeFilter: ["lang"]});
      const label = document.createElement("label");
      label.className = "toggle-line";
      const preview = document.createElement("input");
      preview.type = "checkbox";
      preview.name = "dry_run";
      preview.checked = true;
      label.append(preview, document.createTextNode(copy("Nur Vorschau", "Preview only")));
      form.insertBefore(label, form.querySelector(".button-row"));
      form.elements.understood.required = false; // Required for execution, not preview.
    }
    const reset = document.createElement("button");
    reset.type = "button";
    reset.className = "command";
    reset.dataset.manualReview = "true";
    reset.hidden = true;
    form.append(reset);

    function render(key, result, revision = selection) {
      // Remember the receipt for deliberate review, but never project it
      // onto a newer selection or the same ID at a different address.
      results.set(key, result);
      if (revision !== selection || key !== targetKey(target())) return;
      const deviceId = select.value;
      const heading = result.dry_run ? copy("Vorschau — nichts geändert", "Preview — nothing changed")
        : copy("Zustand nicht vollständig bestätigt — nicht blind wiederholen", "State not fully confirmed — do not retry blindly");
      output.textContent = `${heading}\n${deviceId}\n${JSON.stringify(result, null, 2)}`;
    }

    const binding = {
      refresh() {
        const key = targetKey(target());
        // A catalogue refresh can remove or replace a target without a DOM
        // change event. Never carry credentials or write consent to its successor.
        if (key !== active) {
          active = key;
          selection++;
          if (form.elements.password) form.elements.password.value = "";
          if (form.elements.token) form.elements.token.value = "";
          if (form.elements.understood) form.elements.understood.checked = false;
          form.elements.dry_run.checked = true;
          output.textContent = "";
        }
        reset.textContent = copy("Nach manueller Prüfung: neue Aktion", "After manual review: new action");
        for (const button of form.querySelectorAll('button[type="submit"]')) {
          button.disabled = !key || busy || reading || blocked.has(select.value);
        }
        if (read) read.disabled = !key || busy || reading;
        reset.hidden = !key || !blocked.has(select.value);
        reset.disabled = !key || busy;
      },
    };
    bindings.push(binding);
    select.addEventListener("change", () => {
      selection++;
      const key = targetKey(target());
      if (active !== key) {
        if (form.elements.password) form.elements.password.value = "";
        if (form.elements.token) form.elements.token.value = "";
      }
      active = key;
      if (results.has(active)) render(active, results.get(active));
      else output.textContent = "";
      refresh();
    });
    read?.addEventListener("click", async () => {
      const id = select.value;
      if (!id || busy || reading || read.disabled || !active || active !== targetKey(target())) return;
      const started = selection;
      const current = () => selection === started && select.value === id && active === targetKey(target());
      const unavailable = copy("Status nicht bestätigt. Radio und Verbindung prüfen.",
        "Status not confirmed. Check the radio and connection.");
      reading = true;
      refresh();
      output.textContent = copy("WLAN-Status wird gelesen…", "Reading Wi-Fi status…");
      try {
        const result = await getJson(`/api/devices/${encodeURIComponent(id)}/wireless-profiles`);
        if (!current()) return;
        output.textContent = result?.status === "OBSERVED" && result.device_id === id
          ? wirelessSummary(result) : unavailable;
        // A single observation never clears an uncertain write lock.
      } catch {
        if (current()) output.textContent = unavailable;
      } finally {
        reading = false;
        refresh();
      }
    });
    reset.addEventListener("click", () => {
      if (!active || active !== targetKey(target()) || busy || !window.confirm(copy(
        "Hast du den tatsächlichen Radiozustand geprüft? Dies bestätigt keine Speicherung und wiederholt keinen Befehl.",
        "Have you checked the actual radio state? This does not certify persistence or repeat a command."))) return;
      blocked.delete(select.value);
      refresh();
    });

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const data = new FormData(form);
      const deviceId = String(data.get("device_id") || "");
      if (!deviceId || busy || reading || blocked.has(deviceId)) return;
      const device = target();
      if (!device || deviceId !== device.device_id || active !== targetKey(device)) return;
      const key = active;
      const started = selection;
      const preview = data.get("dry_run") === "on";
      if (!preview && kind === "wifi" && data.get("understood") !== "on") return;
      if (!preview && !window.confirm(`${device.name || deviceId}\n${copy(
        "Das Radio kann die Wiedergabe starten oder das WLAN verlassen. Manuelle Wiederherstellung kann nötig sein. Einmal ausführen?",
        "The radio may start playback or leave Wi-Fi. Manual recovery may be necessary. Execute once?")}`)) return;
      const payload = { dry_run: preview };
      if (kind === "wifi") Object.assign(payload, {
        ssid: data.get("ssid"), password: data.get("password"), security_type: data.get("security_type"),
      });
      else Object.assign(payload, {
        source: data.get("source"), sourceAccount: data.get("sourceAccount"),
        token: data.get("token"), name: data.get("name"),
      });
      if (!preview) {
        // Insecure HTTP origins may lack randomUUID; getRandomValues remains
        // available. No random fallback or predictable operation key.
        const bytes = crypto.getRandomValues(new Uint8Array(16));
        payload.operation_id = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
        payload.confirmation = "YES";
        payload.acknowledge_manual_recovery = true;
      }
      busy = true;
      const controls = Array.from(form.querySelectorAll("input, select, button"));
      const disabled = controls.map((control) => control.disabled);
      controls.forEach((control) => { control.disabled = true; });
      form.setAttribute("aria-busy", "true");
      const endpoint = kind === "wifi" ? "wireless-profiles" : "station/add-native";
      try {
        const result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/${endpoint}`, payload);
        if (!preview) blocked.add(deviceId);
        render(key, result, started);
      } catch (error) {
        if (!preview) blocked.add(deviceId); // A lost HTTP response is not a failed radio write.
        render(key, error.payload?.detail || error.payload || { status: "OUTCOME_UNKNOWN", code: error.code || "REQUEST_FAILED" }, started);
        if (started === selection && key === targetKey(target())) showApiError(error);
      } finally {
        if (form.elements.password) form.elements.password.value = "";
        if (form.elements.token) form.elements.token.value = "";
        delete payload.password;
        delete payload.token;
        controls.forEach((control, index) => { control.disabled = disabled[index]; });
        busy = false;
        form.removeAttribute("aria-busy");
        refresh();
      }
    });
    form.dataset.manualControllerReady = "true";
    binding.refresh();
  }

  bind("wireless-profile-form", "wireless-profile-output", "wifi");
  bind("native-station-add-form", "native-station-output", "station");
  return { refresh };
}
