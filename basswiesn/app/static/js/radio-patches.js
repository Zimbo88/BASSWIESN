/* Explicit LAB plans. No inspection, SSH, playback or installation on load. */
(() => {
  "use strict";
  const panel = document.getElementById("radio-patches");
  if (!panel) return;
  panel.dataset.authoredCopy = "true";
  const copy = {
    de: {
      title: "Radio-Darstellung und Patches", open: "Auswahl öffnen", radio: "Radio", save: "Plan speichern",
      note: "LAB · Display und Bootlogo sind im Setup optional. Normal lässt Firmware und bestehende Patches unverändert. Dieser separate Plan installiert nichts. Der neue Setup-Ablauf benötigt noch Hardwareabnahme.",
      help: "Hilfe und Kompatibilität", keep: "Unverändert lassen", enable: "Einbau vorsehen", disable: "Rückbau vorsehen",
      display: "Display: Sender, Titel/Interpret, Uhr", bootlogo: "Bootbild: BASSWIESN", battery: "Ersatzbatterie",
      battery_kind: "Eingebaute Batterie", unknown: "Nicht geprüft", original: "Originalbatterie", compatible_replacement: "Geprüfte kompatible Ersatzbatterie",
      display_help: "Normale Wiedergabe: feste Zeilen und zentrierte Uhr. Bei fehlenden Musikdaten: Sender einmal, Uhr größer. Nur nach geprüftem vollständigem Neustart; BoseApp niemals im laufenden Betrieb ersetzen.",
      bootlogo_help: "BASSWIESN über dem nativen Statusfeld. Kein Bootloader-Patch; der Schriftzug ist nicht für das allererste Bootbild garantiert. Im Setup sind beide Patches bei passenden Geräten vorausgewählt und einzeln abwählbar. »Original« baut die installierten Teile gemeinsam zurück.",
      battery_help: "Nur für passende SoundTouch-Portables mit kompatibler Ersatzbatterie. Nicht für Originalbatterien nötig. Display und Bootlogo dürfen BatteryMonitor nicht verändern; vorhandene Anpassungen werden erhalten.",
      blocked: "Neustart per langem Tastendruck: noch nicht für die Installation freigegeben.",
      wifi: "WLAN-Wiederverbindung · nicht installierbar",
      wifi_help: "Der optionale Test ist nur für den SoundTouch 30 mit SCM-Funkmodul vorgesehen. Erst wenn die WLAN-Verbindung nachweislich mindestens 120 Sekunden unterbrochen ist, versucht das Radio einmal, sich neu zu verbinden. Ein ausgefallener Sender reicht dafür nicht aus. Kein Zurücksetzen des Radios. Die Prüfung am Gerät steht noch aus.",
      saved: "Plan gespeichert. Am Radio wurde nichts geändert.", busy: "Bitte warten …",
      failed: "Auswahl nicht verfügbar. Mit „Auswahl öffnen“ neu laden.", empty: "Kein ungeschütztes Radio gespeichert.",
      uncertain: "Speicherung nicht bestätigt. Auswahl vor weiteren Änderungen neu laden. Am Radio wurde nichts geändert.",
      changed: "Der Plan wurde zwischenzeitlich geändert. Auswahl neu laden und vergleichen.",
      portable: "Batterieänderungen sind nur für SoundTouch Portable möglich.",
      profile: "Für dieses Radio ist kein passendes Patchprofil bestätigt.",
      no_display: "SoundTouch 10 hat kein Display. Display und Bootlogo sind nicht verfügbar.",
      clear: "Der gespeicherte Plan enthält nicht unterstützte Optionen. Setze sie zum Löschen auf „Unverändert lassen“ bzw. „Nicht geprüft“ und speichere den Plan.",
      battery_required: "Für diesen Plan ist eine geprüfte kompatible Ersatzbatterie erforderlich.",
    },
    en: {
      title: "Radio presentation and patches", open: "Open selection", radio: "Radio", save: "Save plan",
      note: "LAB · Display and boot lettering are optional in setup. Normal preserves firmware and existing patches. This separate plan installs nothing. The new setup workflow still requires hardware acceptance.",
      help: "Help and compatibility", keep: "Keep unchanged", enable: "Plan installation", disable: "Plan removal",
      display: "Display: station, title/artist, clock", bootlogo: "Boot image: BASSWIESN", battery: "Replacement battery",
      battery_kind: "Installed battery", unknown: "Not checked", original: "Original battery", compatible_replacement: "Verified compatible replacement battery",
      display_help: "Playback uses fixed rows and a centred clock. Missing song data: one station label and a larger clock. Activation requires a verified full reboot; never replace a running BoseApp.",
      bootlogo_help: "BASSWIESN above the native progress field. No bootloader patch; lettering on the very first boot frame is not guaranteed. Setup preselects both on compatible radios. Uncheck either to leave it unchanged. Restore original removes the installed parts together.",
      battery_help: "Only for exact SoundTouch Portable profiles with compatible replacement batteries. Not needed for original batteries. Display and logo must not alter BatteryMonitor; existing modifications are retained.",
      blocked: "Long-press reboot is not qualified for installation yet.",
      wifi: "Wi-Fi recovery · installation unavailable",
      wifi_help: "This optional trial is only for the SoundTouch 30 with an SCM wireless module. After at least 120 seconds of confirmed Wi-Fi loss, the radio tries to reconnect once. A failed stream alone does not trigger recovery. The trial does not reset the radio. Hardware validation is still pending.",
      saved: "Plan saved. No radio was changed.", busy: "Please wait …",
      failed: "Selection unavailable. Choose “Open selection” to reload.", empty: "No unprotected radio is stored.",
      uncertain: "Save not confirmed. Reload before editing again. No radio was changed.",
      changed: "The plan changed in the meantime. Reload the selection and compare.",
      portable: "Battery changes are available only for SoundTouch Portable.",
      profile: "No matching patch profile has been verified for this radio.",
      no_display: "SoundTouch 10 has no display. Display and boot logo are unavailable.",
      clear: "The saved plan contains unsupported options. To clear them, select “Keep unchanged” or “Not checked” and save the plan.",
      battery_required: "This plan requires a verified compatible replacement battery.",
    },
  };
  const text = key => (copy[document.documentElement.lang.split("-")[0]] || copy.en)[key] || copy.en[key] || key;
  const escape = value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const state = {open: false, busy: false, devices: [], device: "", selection: null, original: null, message: ""};
  const defaults = {display:"keep", bootlogo:"keep", battery:"keep", battery_kind:"unknown"};
  let view = 0;
  const active = () => document.body.classList.contains("lab-mode");
  function planAvailable() {
    const radio = state.devices.find(d => d.device_id === state.device);
    if (!radio || !state.selection || !state.original || state.original.device !== state.device) return false;
    const display = radio.presentation_supported === true && radio.model !== "SoundTouch 10";
    const battery = display && radio.model === "SoundTouch Portable" && radio.battery_supported === true;
    let incompatible = false;
    let cleared = false;
    for (const [key, neutral] of Object.entries(defaults)) {
      const supported = key.startsWith("battery") ? battery : display;
      const field = panel.querySelector("#patch-" + key);
      if (!field || field.value !== state.selection[key]) return false;
      // Old plans remain visible after a profile change. Only the operator can clear them.
      const stale = !supported && field.value !== neutral;
      incompatible ||= stale;
      cleared ||= !supported && !stale && state.original[key] !== neutral;
      field.disabled = state.busy || (!supported && !stale);
      for (const option of field.options) option.disabled = !supported && option.value !== neutral;
      field.setAttribute("aria-describedby", "patch-compatibility");
    }
    const wrongBattery = state.selection.battery === "enable" && state.selection.battery_kind !== "compatible_replacement";
    const messages = [];
    if (!display) messages.push(text(radio.model === "SoundTouch 10" ? "no_display" : "profile"));
    else if (!battery) messages.push(text("portable"));
    if (incompatible) messages.push(text("clear"));
    else if (wrongBattery) messages.push(text("battery_required"));
    panel.querySelector("#patch-compatibility").textContent = messages.join(" ");
    const available = !state.busy && !incompatible && !wrongBattery && (display || battery || cleared)
      && panel.querySelector("#patch-device").value === state.device;
    panel.querySelector("#patch-save").disabled = !available;
    return available;
  }
  async function request(path, options = {}) {
    const response = await (window.BasswiesnAuth?.fetch || window.fetch)("/api/lab/radio-patches" + path, {cache: "no-store", ...options});
    const result = await response.json();
    if (!response.ok) throw new Error(result?.detail?.code || "PATCH_REQUEST_FAILED");
    return result;
  }
  const select = (key, values, chosen) => `<label>${escape(text(key))}<select id="patch-${key}" ${state.busy ? "disabled" : ""}>${values.map(v => `<option value="${v}" ${v === chosen ? "selected" : ""}>${escape(text(v))}</option>`).join("")}</select></label>`;
  function render() {
    panel.setAttribute("aria-busy", String(state.busy));
    panel.innerHTML = `<h3>${escape(text("title"))}</h3><p>${escape(text("note"))}</p><button type="button" class="command" id="patch-open" ${state.busy ? "disabled" : ""}>${escape(text("open"))}</button>
      <p role="status" aria-live="polite">${escape(state.busy ? text("busy") : state.message ? text(state.message) : "")}</p>
      <details><summary>${escape(text("help"))}</summary>${["display_help", "bootlogo_help", "battery_help", "blocked"].map(k => `<p>${escape(text(k))}</p>`).join("")}</details>
      <details id="patch-wifi-help"><summary>${escape(text("wifi"))}</summary><p>${escape(text("wifi_help"))}</p></details>`;
    if (!state.open) return;
    if (!state.devices.length) { panel.insertAdjacentHTML("beforeend", `<p>${escape(text("empty"))}</p>`); return; }
    panel.insertAdjacentHTML("beforeend", `<label>${escape(text("radio"))}<select id="patch-device" ${state.busy ? "disabled" : ""}>${state.devices.map(d => `<option value="${escape(d.device_id)}" ${state.device === d.device_id ? "selected" : ""}>${d.name ? escape(d.name) + " · " : ""}${escape(d.device_id)}</option>`).join("")}</select></label>`);
    if (state.selection) {
      panel.insertAdjacentHTML("beforeend", `<p id="patch-compatibility" aria-live="polite"></p><div class="settings-form">${["display","bootlogo","battery"].map(k => select(k,["keep","enable","disable"],state.selection[k])).join("")}${select("battery_kind",["unknown","original","compatible_replacement"],state.selection.battery_kind)}</div><button type="button" class="command" id="patch-save" disabled>${escape(text("save"))}</button>`);
      planAvailable();
    }
  }
  async function run(action, saving = false) {
    if (state.busy || !active()) return;
    const origin = document.activeElement?.id;
    const revision = view;
    state.busy = true; state.message = ""; render();
    try { await action(revision); } catch (error) {
      if (saving && error.message === "PORTABLE_REQUIRED") state.message = "portable";
      else if (saving && error.message === "ORIGINAL_OR_UNKNOWN_BATTERY_DOES_NOT_NEED_PATCH") state.message = "battery_required";
      else {
        state.selection = null;
        state.message = error.message === "PATCH_SELECTION_CHANGED" ? "changed" : saving ? "uncertain" : "failed";
      }
    }
    finally {
      state.busy = false;
      if (!active() || revision !== view) { state.open = false; state.selection = null; state.message = ""; }
      render();
      if (active() && revision === view && document.activeElement === document.body && origin?.startsWith("patch-")) {
        (document.getElementById(origin) || document.getElementById("patch-open"))?.focus({preventScroll:true});
      }
    }
  }
  async function load(revision) {
    state.selection = null; state.original = null;
    const device = state.device;
    const plan = await request(`/${encodeURIComponent(device)}/selection`);
    if (!active() || !state.open || device !== state.device || revision !== view
        || !plan || typeof plan.revision !== "string" || !plan.revision
        || (plan.device_id !== undefined && plan.device_id !== device)
        || !["display", "bootlogo", "battery"].every(key => ["keep", "enable", "disable"].includes(plan[key]))
        || !["unknown", "original", "compatible_replacement"].includes(plan.battery_kind)) {
      throw new Error("PATCH_SELECTION_INVALID");
    }
    state.original = {...plan, device};
    state.selection = plan;
  }
  panel.addEventListener("change", e => {
    if (state.busy || !active()) return;
    if (e.target.id === "patch-device") {
      state.device = e.target.value; state.selection = null; run(load);
    } else if (state.selection && ["patch-display","patch-bootlogo","patch-battery","patch-battery_kind"].includes(e.target.id)) {
      state.selection[e.target.id.slice(6)] = e.target.value;
      state.message = "";
      panel.querySelector('[role="status"]').textContent = "";
      planAvailable();
    }
  });
  panel.addEventListener("click", e => {
    const id = e.target.closest("button")?.id;
    if (id === "patch-open") run(async revision => {
      state.selection = null;
      state.open = false;
      const {devices} = await request("");
      if (!active() || revision !== view) return;
      if (!Array.isArray(devices) || devices.some(d => typeof d?.device_id !== "string" || !d.device_id)
          || new Set(devices.map(d => d.device_id)).size !== devices.length) throw new Error("PATCH_DEVICES_INVALID");
      state.devices = devices; state.open = true;
      state.device = state.devices.some(d => d.device_id === state.device) ? state.device : state.devices[0]?.device_id || "";
      if (state.device) await load(revision);
    });
    if (id === "patch-save" && planAvailable()) run(async version => {
      const device = state.device;
      const {display,bootlogo,battery,battery_kind,revision} = state.selection;
      const desired = {display,bootlogo,battery,battery_kind};
      const receipt = await request(`/${encodeURIComponent(device)}/selection`, {method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify({...desired,revision})});
      if (!active() || !state.open || version !== view || state.device !== device) return;
      await load(version);
      if (receipt.status !== "PLANNED" || receipt.installed !== false
          || (receipt.device_id !== undefined && receipt.device_id !== device)
          || state.selection.revision !== receipt.revision
          || Object.keys(desired).some(key => state.selection[key] !== desired[key])) {
        throw new Error("PATCH_PLAN_READBACK_MISMATCH");
      }
      state.message = "saved";
    }, true);
  });
  new MutationObserver(render).observe(document.documentElement,{attributes:true,attributeFilter:["lang"]});
  new MutationObserver(() => {
    if (!active()) {
      ++view;
      state.open = false; state.selection = null; state.message = "";
      render();
    }
  }).observe(document.body,{attributes:true,attributeFilter:["class"]});
  render();
})();
