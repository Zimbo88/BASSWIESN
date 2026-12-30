// Keep form intent, stale-row checks and API receipts together. The view
// owns the confirmation dialogs and must not retry an uncertain write.
export function blockedGroupEnd(row) {
  return Boolean(row.dry_run === false && row.end_time && row.multiroom_master_id && row.multiroom_member_ids?.length);
}

export function groupEndNotice(uiCopy) {
  return uiCopy("Automatisches Gruppenende nicht sicher prüfbar. Endzeit entfernen oder ein einzelnes Radio wählen.",
    "Automatic group stop cannot be verified. Remove the end time or choose one radio.");
}

export function schedulePlan(form, memberIds, devices, uiCopy) {
  const master = form.get("multiroom_master_id") || "";
  const target = master || form.get("device_id");
  const station = form.get("station_id");
  const preset = form.get("preset_button");
  const weekdays = form.getAll("weekday");
  const days = form.get("days") === "custom" ? weekdays.join(",") : form.get("days");
  if (form.get("end_time") && form.get("start_time") === form.get("end_time")) {
    return { error: uiCopy("Start und Ende müssen verschieden sein.", "Start and end must be different.") };
  }
  if (Boolean(station) === Boolean(preset)) return { error: uiCopy("Sender oder Preset wählen.", "Select a station or preset.") };
  if (!days) return { error: uiCopy("Mindestens einen Wochentag wählen.", "Select at least one weekday.") };
  if (master && !memberIds.length) return { error: uiCopy("Mindestens ein Mitglied wählen.", "Select at least one member.") };
  if (![target, ...memberIds].every(id => id && devices.some(d => d.device_id === id && !d.protected))) {
    return { error: uiCopy("Radio neu auswählen.", "Select a radio again.") };
  }
  const plan = {
    name: form.get("name"), start_time: form.get("start_time"), end_time: form.get("end_time"), days,
    device_ids: [target], station_id: station ? Number(station) : null, preset_button: preset ? Number(preset) : null,
    volume: master && !form.get("volume") ? null : Number(form.get("volume")), stop_action: form.get("stop_action"),
    multiroom_master_id: master, multiroom_member_ids: master ? memberIds : [], dry_run: form.has("dry_run"),
  };
  return blockedGroupEnd(plan) ? { error: groupEndNotice(uiCopy) } : { plan };
}

function isPreview(row) {
  return row.dry_run !== false;
}

export function createScheduleActions({ getJson, postJson, deleteJson, readSchedules, uiCopy }) {
  // Do not dispatch a stale action after a different tab has edited the plan.
  // The server still owns authorization and the physical device preflight.
  async function checkSchedulesCurrent(expected) {
    const rows = await getJson("/api/schedules");
    if (!expected.every(row => rows.some(item => item.id === row.id && JSON.stringify(item) === JSON.stringify(row)))) {
      throw new Error("SCHEDULE_CHANGED");
    }
  }

  async function save(plan) {
    if (blockedGroupEnd(plan)) throw new Error("MULTIROOM_END_UNSUPPORTED");
    const { id } = await postJson("/api/schedules", plan);
    const saved = (await readSchedules()).find(row => row.id === id);
    if (!saved?.enabled || Object.keys(plan).some(key => JSON.stringify(saved[key]) !== JSON.stringify(plan[key]))) {
      throw new Error("SCHEDULE_READBACK_MISMATCH");
    }
    return saved;
  }

  async function deleteSchedule(id) {
    const result = await deleteJson(`/api/schedules/${encodeURIComponent(id)}`);
    if (result?.id !== id || result.deleted !== true) throw new Error("SCHEDULE_DELETE_UNCONFIRMED");
  }

  async function remove(row) {
    await checkSchedulesCurrent([row]);
    await deleteSchedule(row.id);
    if ((await readSchedules()).some(item => item.id === row.id)) throw new Error("SCHEDULE_DELETE_UNCONFIRMED");
  }

  // Never call the legacy collection DELETE: it would also remove real alarms.
  async function clearPreviews(visible) {
    if (!visible.length || !visible.every(row => row.dry_run === true)) throw new Error("SCHEDULE_CHANGED");
    const ids = visible.map(row => row.id);
    await checkSchedulesCurrent(visible);
    let remaining;
    try {
      for (const id of ids) await deleteSchedule(id);
    } finally { remaining = await readSchedules(); }
    if (remaining.some(row => ids.includes(row.id))) throw new Error("SCHEDULE_DELETE_UNCONFIRMED");
  }

  async function trigger(row) {
    if (blockedGroupEnd(row)) throw new Error("MULTIROOM_END_UNSUPPORTED");
    const preview = isPreview(row);
    await checkSchedulesCurrent([row]);
    const path = `/api/schedules/${encodeURIComponent(row.id)}/trigger`;
    const result = await postJson(path, { dry_run: preview });
    if (result?.schedule?.id !== row.id || result.dry_run !== preview) throw new Error("SCHEDULE_RESPONSE_MISMATCH");
    if (preview && result.ok === true) return "preview";
    return result.ok === true && result.status === "VERIFIED" && result.verified === true && !preview
      ? "verified" : "unconfirmed";
  }

  async function toggle(row) {
    if (!row.enabled && blockedGroupEnd(row)) throw new Error("MULTIROOM_END_UNSUPPORTED");
    await checkSchedulesCurrent([row]);
    const enabled = !row.enabled;
    const path = `/api/schedules/${encodeURIComponent(row.id)}/enable`;
    const result = await postJson(path, { enabled });
    const readback = (await readSchedules()).find(item => item.id === row.id);
    if (result?.id !== row.id || result.enabled !== enabled || readback?.enabled !== enabled) {
      throw new Error("SCHEDULE_UPDATE_UNCONFIRMED");
    }
    return enabled;
  }

  return {
    plan: (form, members, devices) => schedulePlan(form, members, devices, uiCopy),
    save, remove, clearPreviews, isPreview, trigger, toggle,
  };
}
