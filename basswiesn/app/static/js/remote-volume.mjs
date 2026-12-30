// This is an exact, per-radio level. The independent LAB ceiling can
// only lower that level and must never be restored as an exact setting.
const storageKey = id => "basswiesn_remote_safe_start_" + id;
const valid = n => Number.isInteger(n) && n >= 0 && n <= 100;

export function volumeRequest(value, previous) {
  if (!valid(value) || !valid(previous)) throw new Error("invalid_volume");
  return {value, dry_run: false, expected_previous: {volume: previous}};
}

export function startsPlayback(key) {
  return key.startsWith("PRESET_") || ["PLAY", "PLAY_PAUSE", "POWER"].includes(key);
}

// Keep receipts local to the command. Do not reuse the previous room's
// measurements on refresh, when changing targets, or after a failed read.
export function smartVolumeNote({deviceId, result, actionError, readback, kind}, german) {
  const receipt = actionError ? (actionError.payload ?? actionError.detail)?.detail : result;
  const v = receipt?.smart_volume;
  if (!deviceId || !v || receipt.device_id !== deviceId || receipt.dry_run !== false
      || (readback && (readback.device_id !== deviceId || readback.verified !== true))
      || !valid(v.before) || (v.activation !== null && !valid(v.activation))
      || (v.requested !== null && !valid(v.requested))) return "";
  const failed = receipt.status === "DIVERGED" && receipt.verified === false && v.final === null;
  const confirmed = receipt.status === "VERIFIED" && receipt.verified === true && receipt.ok === true
    && !receipt.reconciliation_required && valid(v.final) && typeof v.final_muted === "boolean";
  if (!failed && !confirmed) return "";
  const copy = (de, en) => german ? de : en;
  const changed = v.activation !== null && v.activation !== (v.requested ?? v.before);
  if (!failed && !changed && v.before === v.final && v.before_muted === v.final_muted
      && !v.final_muted && v.final !== 0) return "";
  const parts = [copy("Vorher", "Before") + " " + v.before + " %"];
  if (v.requested !== null) parts.push(copy("Startvorgabe", "Requested") + " " + v.requested + " %");
  if (changed) {
    let activation = copy("Beim Start", "On start") + " " + v.activation + " %";
    if (v.activation_muted === true) activation += copy(" (stumm)", " (muted)");
    parts.push(activation);
  }
  if (failed || kind === "readback_failed" || readback?.volume !== v.final) {
    parts.push(copy("Endpegel nicht bestätigt", "Final volume not confirmed"));
  } else {
    const muteConfirmed = readback.muted === v.final_muted;
    // On a legacy radio only the numeric level can be confirmed. Never
    // present that unchanged level as evidence that MUTE succeeded.
    if (kind !== "diverged" && (muteConfirmed || (receipt.key !== "MUTE" && readback.muted == null))) {
      let end = copy("Bestätigt", "Confirmed") + " " + v.final + " %";
      if (readback.muted === true) end += copy(" (stumm)", " (muted)");
      parts.push(end);
    }
    if (!muteConfirmed) parts.push(copy("Stummschaltung nicht bestätigt", "Mute state not confirmed"));
  }
  let note = parts.join(" · ") + ".";
  if (changed && v.woke === true && v.matches_wake_threshold === true) {
    note += copy(" Der Sprung passt zur Einschaltschwelle des Radios.",
      " The change is consistent with the radio’s wake threshold.");
  }
  return note;
}

export function decodeStart(raw, suggested) {
  if (raw === null || raw === "false") {
    // Both remotes can offer 0–5. Do not silently clamp a louder global
    // preference into a different exact setting, even on first activation.
    return {enabled: false, value: valid(suggested) && suggested <= 5 ? suggested : null};
  }
  try {
    const saved = JSON.parse(raw);
    if (saved?.mode === "exact" && typeof saved.enabled === "boolean"
        && (saved.value === null || valid(saved.value))) {
      return {enabled: saved.enabled, value: saved.value};
    }
  } catch { /* Invalid records require the same confirmation as legacy "true". */ }
  return {enabled: true, value: null};
}

export function installStartVolume({current, toggle, field, input, suggested, isGerman}) {
  let bound = "";
  let displayed;
  const unsaved = new Set();
  const note = document.createElement("small");
  note.setAttribute("role", "status");
  note.dataset.authoredCopy = "true";
  field.after(note);
  const max = Number(input.max);
  const copy = (de, en) => isGerman() ? de : en;
  function showWarning() {
    const missing = toggle.checked && !(valid(input.valueAsNumber) && input.valueAsNumber <= max);
    note.textContent = displayed === undefined || unsaved.has(bound)
      ? copy("Speichern nicht möglich. Bitte Browserspeicher prüfen.", "Cannot save. Check browser storage.")
      : missing ? copy(`Sichere Startlautstärke: Bitte eine ganze Zahl von 0 bis ${max} eingeben oder die Option ausschalten.`,
        `Safe start volume: enter a whole number from 0 to ${max} or turn it off.`) : "";
    note.hidden = !note.textContent;
    input.setAttribute("aria-invalid", String(missing));
  }
  function read(id) {
    try { return localStorage.getItem(storageKey(id)); }
    catch { return undefined; }
  }
  function sync() {
    bound = current();
    displayed = bound ? read(bound) : null;
    const saved = decodeStart(unsaved.has(bound) ? undefined : displayed, suggested());
    toggle.checked = saved.enabled;
    field.hidden = !saved.enabled;
    input.value = saved.value ?? "";
    showWarning();
  }
  function save() {
    // An event from a field still bound to the previous room must never
    // overwrite a preference in the new room or in a more recent tab.
    if (!bound || current() !== bound || read(bound) !== displayed) return sync();
    field.hidden = !toggle.checked;
    const n = input.valueAsNumber;
    const raw = JSON.stringify({mode: "exact", enabled: toggle.checked, value: valid(n) && n <= max ? n : null});
    try {
      localStorage.setItem(storageKey(bound), raw);
      unsaved.delete(bound);
      displayed = raw;
    } catch { unsaved.add(bound); }
    showWarning();
  }
  function exact(id) {
    if (unsaved.has(id)) throw new Error(copy("Bitte Browserspeicher prüfen und die Startlautstärke erneut wählen.",
      "Check browser storage and choose the start volume again."));
    if (!id || id !== bound || id !== current() || displayed === undefined || read(id) !== displayed) {
      sync();
      throw new Error(note.textContent || copy("Startlautstärke geändert. Bitte erneut prüfen.",
        "Start volume changed. Review it before starting."));
    }
    const saved = decodeStart(displayed, suggested());
    if (saved.enabled !== toggle.checked || (saved.enabled && (saved.value === null ||
        saved.value > max || saved.value !== input.valueAsNumber))) {
      showWarning();
      throw new Error(note.textContent || copy("Bitte Startlautstärke prüfen.", "Check the start volume."));
    }
    return saved.enabled ? saved.value : null;
  }
  toggle.addEventListener("change", save);
  input.addEventListener("input", save);
  window.addEventListener("storage", event => {
    if (event.key === null || event.key === storageKey(bound)) sync();
  });
  window.addEventListener("pageshow", sync);
  sync();
  return {sync, exact, enabled: id => unsaved.has(id) || decodeStart(read(id), suggested()).enabled};
}
