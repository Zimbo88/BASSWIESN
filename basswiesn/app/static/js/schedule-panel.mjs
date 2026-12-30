import { blockedGroupEnd, createScheduleActions, groupEndNotice } from "./schedule-actions.mjs";

// The confirmation and list must agree, including an explicit zero volume.
export function scheduleVolume(row) {
  return row.volume ?? (row.multiroom_master_id && row.multiroom_member_ids?.length ? null : 25);
}

export function mountSchedulePanel({
  document, confirm, devices, beginRead, getJson, postJson, deleteJson, uiCopy, i18nT,
  text, escapeHtml, stationName, deviceName, renderRadioButtons, showToast, refreshListening, markRiskPanels,
}) {
  const alarmForm = document.getElementById("schedule-form");
  const alarmList = document.getElementById("schedule-list");
  const alarmFeedback = document.createElement("p");
  alarmFeedback.id = "schedule-feedback";
  alarmFeedback.setAttribute("role", "status");
  alarmList.before(alarmFeedback);
  const level = alarmForm.elements.volume;
  let editedVolume = false;
  level.addEventListener("input", () => { editedVolume = true; });
  alarmForm.addEventListener("reset", () => { editedVolume = false; });
  function volumeLabel(row) {
    return scheduleVolume(row) ?? uiCopy("je Raum beibehalten", "keep each room’s level");
  }
  for (const [source, other] of [["preset_button", "station_id"], ["station_id", "preset_button"]]) {
    alarmForm.elements[source].addEventListener("change", event => {
      if (event.currentTarget.value) alarmForm.elements[other].value = "";
    });
  }

  let schedules = [];
  let scheduleBusy = false;
  const scheduleActions = createScheduleActions({ getJson, postJson, deleteJson, readSchedules, uiCopy });

  function renderScheduleMembers() {
    const box = document.getElementById("schedule-members");
    if (!box) return;
    const masterId = document.getElementById("schedule-master-select")?.value;
    // A group has no implicit common gain. Never convert an empty choice
    // to zero or discard a level the listener has explicitly entered.
    level.required = !masterId;
    level.placeholder = masterId ? uiCopy("Je Raum beibehalten", "Keep each room’s level") : "";
    if (!editedVolume || (!masterId && !level.value)) {
      level.value = masterId ? "" : level.defaultValue;
      editedVolume = false;
    }
    const solo = document.getElementById("schedule-device-select");
    solo.disabled = Boolean(masterId);
    solo.closest("label").hidden = Boolean(masterId);
    const old = box.dataset.master === masterId ? new Set([...box.querySelectorAll("input:checked")].map(node => node.value)) : new Set();
    box.dataset.master = masterId;
    const rooms = devices();
    box.innerHTML = rooms.length
      ? rooms.map(device => {
          const blocked = !masterId || device.device_id === masterId || device.protected;
          return `<label class="member-row ${device.protected ? "is-protected" : ""}"><input type="checkbox" value="${escapeHtml(device.device_id)}" ${blocked ? "disabled" : old.has(device.device_id) ? "checked" : ""}><span data-authored-copy>${escapeHtml(text(device.name, device.device_id))}${device.protected ? uiCopy(" · geschützt", " · protected") : ""}</span><small>${escapeHtml(text(device.ip_address))}</small></label>`;
        }).join("")
      : `<div class="empty">${uiCopy("Zuerst Radios hinzufügen.", "Add radios first.")}</div>`;
  }

  function scheduleTargets(item) {
    return item.multiroom_master_id
      ? [item.multiroom_master_id, ...item.multiroom_member_ids].map(deviceName).join(" + ")
      : item.device_ids.map(deviceName).join(", ");
  }

  function scheduleSource(item) {
    return item.preset_button ? `Preset ${item.preset_button}` : stationName(item.station_id);
  }

  function renderSchedules() {
    syncScheduleControls();
    alarmList.innerHTML = schedules.length
      ? schedules.map(item => {
          const preview = scheduleActions.isPreview(item);
          const blocked = blockedGroupEnd(item);
          const mode = preview ? uiCopy("Nur Vorschau", "Preview only") : uiCopy("Wiedergabe", "Playback");
          const enabled = item.enabled ? uiCopy("Aktiviert", "Enabled") : uiCopy("Deaktiviert", "Disabled");
          const volume = volumeLabel(item);
          const stopAction = ({ stop: "Stop", standby: "Standby", stop_standby: "Stop + Standby" })[item.stop_action] || "Stop + Standby";
          const end = item.end_time && !blocked ? ` – ${escapeHtml(item.end_time)} · ${escapeHtml(stopAction)}` : "";
          const trigger = preview ? uiCopy("Vorschau prüfen", "Check preview") : uiCopy("Jetzt starten", "Start now");
          return `<div class="event-row"><span>${escapeHtml(item.start_time)}${end} · ${escapeHtml(scheduleDaysLabel(item.days))} · ${enabled}</span>
            <strong data-authored-copy>${escapeHtml(text(item.name))} · ${escapeHtml(scheduleSource(item))}</strong>
            <small>${item.multiroom_master_id ? "Multiroom" : "Radio"}: <span data-authored-copy>${escapeHtml(scheduleTargets(item))}</span> · ${uiCopy("Lautstärke", "Volume")} ${escapeHtml(volume)} · ${mode}</small>
            ${blocked ? `<strong role="alert">${escapeHtml(groupEndNotice(uiCopy))}</strong>` : ""}
            <div class="button-row"><button class="command" data-schedule-trigger="${escapeHtml(item.id)}" type="button" ${blocked ? "disabled" : ""}>${trigger}</button>
            <button class="command" data-schedule-toggle="${escapeHtml(item.id)}" data-enabled="${!item.enabled}" type="button" ${blocked && !item.enabled ? "disabled" : ""}>${item.enabled ? uiCopy("Deaktivieren", "Disable") : uiCopy("Aktivieren", "Enable")}</button>
            <button class="command danger" data-schedule-delete="${escapeHtml(item.id)}" type="button">${uiCopy("Löschen", "Delete")}</button></div></div>`;
        }).join("")
      : `<div class="empty">${uiCopy("Noch keine Wecker oder Timer.", "No alarms or timers yet.")}</div>`;
  }

  function scheduleDaysLabel(value) {
    const days = { mon: "monday", tue: "tuesday", wed: "wednesday", thu: "thursday", fri: "friday", sat: "saturday", sun: "sunday" };
    return text(value, "daily").split(",").map(token => {
      const key = token.trim();
      return Object.hasOwn(days, key) ? i18nT(days[key])
        : ["weekdays", "weekend", "daily", "once"].includes(key) ? i18nT(key) : key;
    }).join(", ");
  }

  function updateScheduleWeekdayControls() {
    const select = document.getElementById("schedule-days-select");
    const picker = document.getElementById("schedule-weekday-picker");
    if (!select || !picker) return;
    const custom = select.value === "custom";
    picker.classList.toggle("is-disabled", !custom);
    picker.querySelectorAll('input[name="weekday"]').forEach((input) => {
      input.disabled = !custom;
      if (!custom) input.checked = false;
    });
  }

  async function updateSchedules(read) {
    const rows = await read.list("/api/schedules");
    if (!read.current()) return;
    schedules = rows ?? [];
    if (rows) renderSchedules();
    else {
      alarmList.textContent = uiCopy("Pläne konnten nicht geladen werden. Bitte aktualisieren.", "Could not load schedules. Refresh to try again.");
      document.getElementById("clear-schedules").disabled = true;
    }
    updateScheduleWeekdayControls();
    return rows;
  }

  function syncScheduleControls() {
    const locked = scheduleBusy;
    document.getElementById("clear-schedules").disabled = locked || !schedules.some(row => row.dry_run === true);
    alarmList.inert = locked;
    alarmForm.inert = locked;
    alarmForm.querySelector('button[type="submit"]').disabled = locked;
  }

  function scheduleNotice(message, error = false) {
    alarmFeedback.textContent = message;
    showToast(message, error ? "error" : "success");
  }

  async function scheduleAction(action) {
    if (scheduleBusy) return;
    scheduleBusy = true;
    syncScheduleControls();
    alarmFeedback.textContent = uiCopy("Bitte warten …", "Please wait …");
    try {
      await action();
    } catch (error) {
      scheduleNotice(uiCopy("Aktion nicht bestätigt. Bitte erst aktualisieren. ", "Action not confirmed. Refresh before retrying. ") + error.message, true);
    } finally {
      scheduleBusy = false;
      syncScheduleControls();
    }
  }

  async function readSchedules() {
    const rows = await updateSchedules(await beginRead());
    if (!rows) throw new Error("SCHEDULE_READBACK_FAILED");
    return rows;
  }

  document.getElementById("schedule-master-select").addEventListener("change", renderScheduleMembers);
  document.getElementById("schedule-days-select")?.addEventListener("change", updateScheduleWeekdayControls);

  alarmForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (scheduleBusy || !alarmForm.reportValidity()) return;
    const memberIds = [...alarmForm.querySelectorAll("#schedule-members input:enabled:checked")].map(node => node.value);
    const { plan, error } = scheduleActions.plan(new FormData(alarmForm), memberIds, devices());
    if (error) return scheduleNotice(error, true);
    await scheduleAction(async () => {
      const saved = await scheduleActions.save(plan);
      alarmForm.reset();
      updateScheduleWeekdayControls();
      renderScheduleMembers();
      renderRadioButtons(alarmForm.elements.device_id);
      renderRadioButtons(alarmForm.elements.multiroom_master_id);
      scheduleNotice(uiCopy("Gespeichert und geprüft: ", "Saved and checked: ") + scheduleTargets(saved));
      markRiskPanels();
    });
  });

  document.getElementById("clear-schedules")?.addEventListener("click", () => scheduleAction(async () => {
    const visible = schedules.filter(row => row.dry_run === true);
    if (!visible.length || !confirm(uiCopy("Nur Vorschaupläne löschen? Anzahl: ", "Delete preview plans only? Count: ") + visible.length)) {
      alarmFeedback.textContent = "";
      return;
    }
    await scheduleActions.clearPreviews(visible);
    scheduleNotice(uiCopy("Vorschaupläne entfernt: ", "Preview plans removed: ") + visible.length);
  }));

  alarmList.addEventListener("click", event => {
    const button = event.target.closest("button");
    if (!button || scheduleBusy) return;
    const { scheduleTrigger, scheduleToggle, scheduleDelete } = button.dataset;
    const id = Number(scheduleTrigger || scheduleToggle || scheduleDelete);
    const row = schedules.find(item => item.id === id);
    if (!row) return;
    if (scheduleTrigger) {
      const preview = scheduleActions.isPreview(row);
      const volume = volumeLabel(row);
      if (!preview && !confirm(uiCopy("Jetzt Wiedergabe starten?", "Start playback now?") + "\n"
        + scheduleTargets(row) + " · " + scheduleSource(row) + " · " + uiCopy("Lautstärke ", "Volume ") + volume)) return;
      return scheduleAction(async () => {
        const outcome = await scheduleActions.trigger(row);
        if (outcome === "preview") return scheduleNotice(uiCopy("Vorschau geprüft. Keine Wiedergabe.", "Preview checked. No playback."));
        const verified = outcome === "verified";
        scheduleNotice(verified ? uiCopy("Wiedergabe bestätigt.", "Playback confirmed.")
          : uiCopy("Wiedergabe nicht bestätigt. Radiozustand prüfen.", "Playback not confirmed. Check radio state."), !verified);
        if (await refreshListening() === false) {
          alarmFeedback.textContent += uiCopy(" Statistik nicht aktualisiert.", " Statistics not refreshed.");
        }
      });
    }
    if (scheduleToggle) return scheduleAction(async () => {
      const enabled = await scheduleActions.toggle(row);
      scheduleNotice(enabled ? uiCopy("Aktiviert.", "Enabled.") : uiCopy("Deaktiviert.", "Disabled."));
    });
    if (scheduleDelete && confirm(uiCopy("Diesen Plan löschen?", "Delete this schedule?") + "\n" + row.name + " · " + scheduleTargets(row))) {
      return scheduleAction(async () => {
        await scheduleActions.remove(row);
        scheduleNotice(uiCopy("Plan gelöscht.", "Schedule deleted."));
      });
    }
  });

  renderScheduleMembers();
  syncScheduleControls();
  return { renderMembers: renderScheduleMembers, update: updateSchedules };
}
