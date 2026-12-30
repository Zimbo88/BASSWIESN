// This is the inventory-owned subset. Other selectors (e.g. setup) have their own
// source of truth and must not be rebuilt when the cached radio inventory changes.
const targets = [
  "preset-device-select", "multiroom-master", "settings-device-select",
  "key-device-select", "display-device-select", "display-recovery-device-select",
  "schedule-device-select", "schedule-master-select", "rename-device-select",
  "telemetry-device-select", "radio-log-device-select", "ssh-log-device-select",
  "clone-source-device", "clone-target-device", "device-info-select",
  "profile-apply-device", "recovery-device-select", "recovery-reset-device-select",
  "media-device-select", "station-play-device", "native-station-device",
  "native-station-add-device", "bass-capabilities-device", "source-name-device",
  "wireless-profile-device", "zone-status-device", "backup-device-select",
  "reference-source-device", "reference-target-device", "telnet-device-select",
  "battery-patch-device-select", "standby-clock-device-select", "maintenance-reboot-device",
  "factory-reset-device-select", "scenario-master", "scenario-trigger-device",
];
const explicitAfterLoss = new Set([
  "preset-device-select", "settings-device-select", "factory-reset-device-select",
  "clone-source-device", "clone-target-device", "profile-apply-device", "scenario-master",
]);

// A browser silently chooses the first option when rebuilding a list. A lost
// selection must stay disarmed even after a later refresh populates an empty list.
export function resolveTarget(id, previous, ids, disarmed = false) {
  const kept = Boolean(previous && ids.has(previous));
  if (explicitAfterLoss.has(id) && (disarmed || (previous && !kept))) {
    return { value: "", disarmed: true };
  }
  const fallback = id === "schedule-master-select" ? "" : ids.keys().next().value ?? "";
  return { value: kept ? previous : fallback, disarmed: false };
}

export function disarmTarget(select, label) {
  select.dataset.reselect = "true";
  if (!select.querySelector('option[value=""]')) {
    const option = new Option(label, "");
    option.disabled = true;
    select.prepend(option);
  }
  select.value = "";
}

export function createDeviceTargets({
  devices, uiCopy, text, settingsLost, presetLost, resetProvider, refreshBattery,
  resetStationStartChoice, resetZoneStatus, invalidateRemote, remoteBindingChanged,
}) {
  const bound = new WeakSet();

  // Back can rebuild the whole page. Keep only the room ID in this history
  // entry, never a global default or evidence that a command completed.
  let returningRoom = "";
  try {
    const saved = history.state?.basswiesnRemoteRoom;
    if (typeof saved === "string") returningRoom = saved;
  } catch { /* History may be unavailable in an embedded browser. */ }

  function rememberRoom(id) {
    if (!id) return;
    returningRoom = "";
    try {
      if (history.state?.basswiesnRemoteRoom !== id) {
        history.replaceState({ ...history.state, basswiesnRemoteRoom: id }, "");
      }
    } catch { /* Keep the current selection independent of storage access. */ }
  }

  function pickerFor(select) {
    return select.parentElement?.querySelector(":scope > .radio-button-picker");
  }

  function markSelected(select) {
    pickerFor(select)?.querySelectorAll("[data-radio-value]").forEach(button => {
      const current = button.dataset.radioValue === select.value;
      button.classList.toggle("is-selected", current);
      button.setAttribute("aria-pressed", String(current));
    });
  }

  function buttons(select, radios = new Map(devices().map(d => [d.device_id, d]))) {
    if (!select) return;
    let picker = pickerFor(select);
    if (!picker) {
      picker = document.createElement("div");
      picker.className = "radio-button-picker";
      picker.setAttribute("role", "group");
      select.insertAdjacentElement("afterend", picker);
    }
    if (!bound.has(select)) {
      select.addEventListener("change", () => {
        if (select.id === "key-device-select" && select.value) {
          delete select.dataset.reselect;
          rememberRoom(select.value);
        }
        if (select.value && explicitAfterLoss.has(select.id)) delete select.dataset.reselect;
        markSelected(select);
      });
      bound.add(select);
    }
    select.classList.add("radio-select-fallback");
    picker.replaceChildren(...Array.from(select.options, option => {
      const device = radios.get(option.value);
      const button = document.createElement("button");
      button.className = "radio-choice";
      button.type = "button";
      button.dataset.radioValue = option.value;
      button.disabled = option.disabled;
      const name = document.createElement("strong");
      if (device) name.dataset.authoredCopy = "";
      name.textContent = device ? text(device.name, device.device_id) : option.textContent;
      button.append(name);
      if (device) {
        const detail = document.createElement("small");
        detail.textContent = text(device.ip_address);
        button.append(detail);
      }
      button.addEventListener("click", () => {
        if (select.matches(":disabled") || option.disabled || !select.contains(option)) return;
        select.value = option.value;
        select.dispatchEvent(new Event("change", { bubbles: true }));
      });
      return button;
    }));
    markSelected(select);
  }

  function allButtons() {
    const radios = new Map(devices().map(d => [d.device_id, d]));
    document.querySelectorAll('select[name="device_id"], select[name="master_device_id"], select[name="source_device_id"], select[name="target_device_id"], #scenario-trigger-device')
      .forEach(select => buttons(select, radios));
  }

  function reconcile(select, previous) {
    const changed = previous !== select.value;
    switch (select.id) {
      case "settings-device-select": if (previous && changed) settingsLost(select); break;
      case "preset-device-select": if (previous && changed) presetLost(); break;
      case "telemetry-device-select": if (changed) resetProvider(); break;
      case "battery-patch-device-select": refreshBattery(); break;
      case "station-play-device": if (changed) resetStationStartChoice(); break;
      case "zone-status-device": if (previous && changed) resetZoneStatus(); break;
      case "key-device-select":
        // An empty inventory must not arm a replacement remote on the next refresh.
        if (changed) {
          if (previous) select.dataset.roomRemoved = "true";
          invalidateRemote(Boolean(select.dataset.roomRemoved));
          if (select.value) delete select.dataset.roomRemoved;
        } else if (remoteBindingChanged()) invalidateRemote(true);
        break;
    }
  }

  function refresh(loaded) {
    const radios = devices().filter(d => !d.protected);
    const ids = new Set(radios.map(d => d.device_id));
    const options = radios.map(d => {
      const option = new Option(text(d.name, d.device_id) + " · " + text(d.ip_address), d.device_id);
      option.dataset.userLabel = "";
      return option;
    });
    for (const id of targets) {
      const select = document.getElementById(id);
      if (!select) continue;
      const previous = select.value;
      const restore = id === "key-device-select" && Boolean(returningRoom);
      const next = restore
        ? { value: returningRoom, disarmed: !ids.has(returningRoom) }
        : resolveTarget(id, previous, ids, Boolean(select.dataset.reselect));
      select.replaceChildren(...options.map(option => option.cloneNode(true)));
      if (id === "schedule-master-select") {
        select.prepend(new Option(uiCopy("Kein Multiroom", "No multiroom"), ""));
      } else if (!options.length) {
        select.append(new Option(loaded ? "No usable devices" : uiCopy("Radioliste nicht verfügbar.", "Radio list unavailable."), ""));
      }
      if (next.disarmed) {
        disarmTarget(select, id === "preset-device-select"
          ? uiCopy("Radio neu auswählen", "Select a radio again") : uiCopy("Bitte Radio auswählen", "Select a radio"));
      } else select.value = next.value;
      if (restore) {
        // A missing or protected room stays unselected across refreshes.
        // Even a matching room requires an explicit read, not a radio probe.
        if (select.value) returningRoom = "";
        invalidateRemote(true);
      } else {
        if (id === "key-device-select" && !previous && !select.dataset.roomRemoved) rememberRoom(select.value);
        reconcile(select, previous);
      }
    }
  }
  return { refresh, buttons, allButtons };
}
