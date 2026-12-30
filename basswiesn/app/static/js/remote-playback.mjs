// Local labels are not evidence of which preset is currently playing.
export function presetNames(deviceId, presets, stations, status) {
  const names = new Map();
  if (!deviceId || !Array.isArray(presets) || !Array.isArray(stations) ||
      presets.some(row => row?.device_id != null && row.device_id !== deviceId)) return names;
  const observed = status?.device_id === deviceId && status.radio_observed_at && !status.radio_error
    && Array.isArray(status.slots) ? status.slots : [];
  for (const preset of presets) {
    if (!preset || preset.diverged) continue;
    // A provider warning or a different title is not a slot mismatch. Only
    // use an existing comparison for the same local assignment.
    const slot = preset.location && observed.find(item =>
      item?.button === preset.button && item.local_location === preset.location);
    if (Array.isArray(slot?.checks) && slot.checks.some(check => check?.status === "BROKEN" &&
        ["location", "radio_slot", "source_account"].includes(check.id))) continue;
    // Older responses supplied the name directly. A current mapping must
    // resolve in the catalogue, never fall back to a stale embedded name.
    const name = preset.station_id === undefined ? preset.station_name
      : stations.find(station => station?.id != null && String(station.id) === String(preset.station_id))?.name;
    if (typeof name === "string" && name.trim()) names.set(Number(preset.button), name.trim());
  }
  return names;
}

// Both remotes display the same observation. No polling, timer extrapolation
// or inferred seek action: a reported duration is not a seek capability.
export function sourceAllows(key, transport) {
  const restricted = transport?.isAdvertisement === true || transport?.userAccountSuspended === true ||
    transport?.inactivityTimeoutExpired === true;
  if (restricted && /^(NEXT_TRACK|PREV_TRACK|SHUFFLE_|REPEAT_)/.test(key)) return false;
  // The provider may advertise these, but only readback and a local
  // preview are supported. Never convert a marker into a radio command.
  if (/^(SEEK|THUMB|RATE_|RATING|FAVORITE|ADD_FAVORITE|REMOVE_FAVORITE)/.test(key)) return false;
  if (key === "NEXT_TRACK") return transport?.next === true;
  if (key === "PREV_TRACK") return transport?.previous === true;
  if (key?.startsWith("SHUFFLE_")) return changedMode(key, transport?.shuffleSetting, ["SHUFFLE_OFF","SHUFFLE_ON"]);
  if (key?.startsWith("REPEAT_")) return changedMode(key, transport?.repeatSetting, ["REPEAT_OFF","REPEAT_ALL","REPEAT_ONE"]);
  return true;
}

function changedMode(key, current, supported) {
  return supported.includes(key) && supported.includes(current) && key !== current;
}

function duration(seconds) {
  const mins = Math.floor(seconds / 60);
  const pad = n => String(n).padStart(2, "0");
  return (mins >= 60 ? Math.floor(mins / 60) + ":" + pad(mins % 60) : String(mins)) + ":" + pad(seconds % 60);
}

// A local timeline only. Keep the last radio readback visible and immutable.
// The next observation (including invalidation) discards the entire preview.
function seekPreview(elapsed, total, german) {
  const preview = document.createElement("div");
  preview.className = "remote-seek-preview lab-only";
  const label = document.createElement("label");
  label.append(german ? "LAB · Spulvorschau – Radio unverändert" : "LAB · Seek preview – radio unchanged");
  const slider = document.createElement("input");
  Object.assign(slider, { type: "range", min: "0", max: String(total - 1), step: "1" });
  label.append(slider);
  const sample = document.createElement("output");
  function show(seconds) {
    const target = Math.max(0, Math.min(total - 1, seconds));
    slider.value = String(target);
    slider.setAttribute("aria-valuetext", duration(target));
    sample.value = " " + duration(target) + " / " + duration(total) + " ";
  }
  function jump(delta, caption) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = caption;
    button.addEventListener("click", () => show(slider.valueAsNumber + delta));
    return button;
  }
  slider.addEventListener("input", () => show(slider.valueAsNumber));
  preview.append(label, document.createElement("br"), jump(-10, "−10 s"), sample, jump(10, "+10 s"));
  show(elapsed);
  return preview;
}

export function renderPlayback(panel, anchor, snapshot, german) {
  const current = snapshot?.selected_preset;
  const slot = Number.isInteger(current) && current >= 1 && current <= 6 ? current : null;
  const capabilities = snapshot?.transport;
  for (const button of panel.querySelectorAll("[data-preset],[data-key-command]")) {
    const key = button.dataset.keyCommand;
    const active = (slot !== null && (Number(button.dataset.preset) === slot || key === "PRESET_" + slot)) ||
      key && (key === capabilities?.shuffleSetting || key === capabilities?.repeatSetting);
    if (active) button.setAttribute("aria-current", "true");
    else button.removeAttribute("aria-current");
  }
  const id = anchor.id + "-progress";
  document.getElementById(id)?.remove();
  const container = document.createElement("div");
  container.id = id;
  container.className = "remote-progress";
  if (slot !== null) {
    const reported = capabilities?.reportedPreset === slot;
    container.append(reported
      ? (german ? "Radio meldet: Preset " : "Radio reports: Preset ") + slot
      : (german ? "Auswahl: Preset " : "Selection: Preset ") + slot);
  }
  const { elapsed, total } = capabilities || {};
  const reason = capabilities?.userAccountSuspended === true
    ? (german ? "Anbieterkonto gesperrt" : "Provider account suspended")
    : capabilities?.inactivityTimeoutExpired === true
      ? (german ? "Sitzung wegen Inaktivität beendet" : "Session expired due to inactivity")
      : capabilities?.isAdvertisement === true ? (german ? "Werbung" : "Advertisement") : "";
  if (reason) {
    const badge = document.createElement("strong");
    badge.textContent = reason;
    if (slot !== null) container.append(document.createElement("br"));
    container.append(badge);
  } else if (Number.isSafeInteger(elapsed) && Number.isSafeInteger(total) && total > 0 && elapsed >= 0 && elapsed <= total) {
    const label = german ? "Zuletzt gelesen" : "Last read";
    const progress = document.createElement("progress");
    progress.setAttribute("aria-label", german ? "Titelfortschritt" : "Track progress");
    progress.max = total;
    progress.value = elapsed;
    if (slot !== null) container.append(document.createElement("br"));
    container.append(label + ": " + duration(elapsed) + " / " + duration(total) + " · " +
      duration(total - elapsed) + (german ? " übrig" : " left"), document.createElement("br"), progress);
    if (capabilities.seekPreview === true && capabilities.seekSupported === true && total > 1 && elapsed < total) {
      container.append(seekPreview(elapsed, total, german));
    }
  }
  if (capabilities && !reason) {
    const feedback = [];
    if (capabilities.isFavorite === true) feedback.push(german ? "Favorit" : "Favorite");
    else if (capabilities.favoriteEnabled === true)
      feedback.push(german ? "Favoriten unterstützt" : "Favorites supported");
    const rating = capabilities.rating;
    if (rating === "UP") feedback.push(german ? "Gefällt mir" : "Liked");
    else if (rating === "DOWN") feedback.push(german ? "Gefällt mir nicht" : "Disliked");
    else if (rating === "NONE") feedback.push(german ? "Nicht bewertet" : "Not rated");
    else if (capabilities.rateEnabled === true)
      feedback.push(german ? "Bewertung unterstützt" : "Ratings supported");
    if (feedback.length) {
      const notice = document.createElement("small");
      notice.textContent = (german ? "Anbieter · nur Anzeige: " : "Provider · read only: ") + feedback.join(" · ");
      if (container.hasChildNodes()) container.append(document.createElement("br"));
      container.append(notice);
    }
  }
  if (container.hasChildNodes()) anchor.after(container);
}
