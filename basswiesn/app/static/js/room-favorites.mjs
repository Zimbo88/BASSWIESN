// The two panels only remember intent. Playback and grouping must still
// go through the ordinary device confirmation and readback controls.
const base = "/api/lab/room-favorites";
const el = (tag, text, cls) => {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (cls) node.className = cls;
  return node;
};

function button(text, action, id) {
  const node = el("button", text, "command");
  node.type = "button";
  if (id) node.id = id;
  node.addEventListener("click", action);
  return node;
}

function panel(id, title, copy, after) {
  const box = el("details", "", "panel lab-only");
  box.id = id;
  box.dataset.i18nStatic = "";
  const msg = el("p", "", "form-message");
  msg.setAttribute("role", "status");
  const actions = el("div", "", "button-row");
  const list = el("div", "", "event-list");
  box.append(el("summary", title), el("p", copy, "muted-copy"), actions, msg, list);
  after.after(box);
  return {box, msg, actions, list};
}

// A response for another saved selection or an incomplete set of rooms is
// never a basis for a preview, even if its summary claims a safe state.
export function checkedTopology(group, result) {
  const view = result?.topology;
  const ids = [group.master_device_id, ...group.member_device_ids];
  if (ids.length < 2 || new Set(ids).size !== ids.length ||
      result?.id !== group.id || result.revision !== group.revision ||
      !Array.isArray(view?.rooms) || view.rooms.length !== ids.length ||
      view.rooms.some((r, i) => r?.device_id !== ids[i])) return null;
  const roles = view.rooms.map(r => r.role);
  if (view.state === "SEPARATE" || view.state === "PARTIAL") {
    if (typeof view.observed_revision !== "string" || !/^[a-f0-9]{64}$/.test(view.observed_revision)) return null;
    if (view.state === "SEPARATE" && !roles.every(role => role === "STANDALONE")) return null;
    if (view.state === "PARTIAL" && (roles[0] !== "COORDINATOR" || !roles.includes("MEMBER") ||
        !roles.includes("STANDALONE") || !roles.slice(1).every(role => ["MEMBER","STANDALONE"].includes(role)))) return null;
  } else if (view.observed_revision !== null) return null;
  if (view.state === "MATCHED" && (roles[0] !== "COORDINATOR" || !roles.slice(1).every(r => r === "MEMBER"))) return null;
  return view;
}

export function mountRoomFavorites({getJson, postJson, t, state, selectedDeviceId, deviceName,
                                   multiroomPlan, play, preview, discardPreview, syncScenes}) {
  const lab = () => document.body.classList.contains("lab-mode");
  const allowed = id => state.devices.some(r => r.device_id === id && !r.protected);
  const presetDevice = document.getElementById("preset-device-select");
  const stationPicker = document.getElementById("preset-station-select");
  let epoch = 0, groupEpoch = 0;
  let slots, groups, comparison;

  function forgetSlots() {
    epoch++;
    slots.list.replaceChildren();
    slots.msg.textContent = "";
  }

  async function loadBank(edit) {
    const {box, list, msg} = slots;
    const id = selectedDeviceId();
    if (!box.open || !lab()) return;
    if (!allowed(id)) {
      forgetSlots();
      msg.textContent = t("Bitte ein verfügbares Radio wählen.", "Select an available radio.");
      return;
    }
    const version = ++epoch;
    const current = () => version === epoch && id === selectedDeviceId() && allowed(id) && lab() && box.open;
    const path = base + "/slots/" + encodeURIComponent(id);
    list.replaceChildren();
    msg.textContent = t("Lade …", "Loading …");
    try {
      const bank = edit ? await postJson(path, edit) : await getJson(path);
      if (!current()) return;
      if (bank.device_id !== id || bank.slots.length !== 6) throw Error();
      msg.textContent = deviceName(id) + (edit ? t(" · Gespeichert", " · Saved") : "");
      for (const slot of bank.slots) {
        const ref = {number: slot.number, revision: slot.revision};
        const station = state.stations.find(s => slot.available && s.id === slot.station?.station_id &&
          s.catalog_revision === slot.station.catalog_revision);
        const row = el("div", "", "event-row");
        const actions = el("div", "", "button-row");
        const title = station?.name || (slot.station ? t("Sender geändert. Neu belegen.", "Station changed. Reassign.") :
          t("Frei", "Empty"));
        const name = el("strong", slot.number + " · " + title);
        name.dataset.authoredCopy = "";
        row.append(name, actions);
        function assign(clear) {
          if (!current()) return;
          const s = state.stations.find(item => String(item.id) === stationPicker.value);
          if (!clear && (!s?.catalog_revision || s.internal || s.lab_only || s.purpose)) {
            msg.textContent = t("Oben einen gespeicherten Sender auswählen.", "Select a saved station above.");
            return;
          }
          const choice = clear ? t("Entfernen", "Clear") : s.name;
          if (!window.confirm(deviceName(id) + " · " + slot.number + ": " + choice + "?") || !current()) return;
          loadBank({...ref, station: clear ? null : {station_id:s.id, catalog_revision:s.catalog_revision}});
        }
        if (station) actions.append(button(t("Abspielen", "Play"), async () => {
          if (!current()) return;
          const feedback = value => { if (current()) msg.textContent = value; };
          await play(station.id, {ref, current, catalogRevision:station.catalog_revision, feedback});
        }, "room-play-" + slot.number));
        actions.append(button(t("Obigen Sender merken", "Save selected station"), () => assign(false),
          "room-save-" + slot.number));
        if (slot.station) actions.append(button(t("Entfernen", "Clear"), () => assign(true), "room-clear-" + slot.number));
        list.append(row);
      }
    } catch {
      if (current()) {
        list.replaceChildren();
        msg.textContent = t("Belegung nicht bestätigt. Bitte neu laden.", "Shortcut not confirmed. Reload the list.");
      }
    }
  }

  function forgetComparison(reason = "") {
    if (!comparison) return;
    comparison.button.disabled = !comparison.ids.every(allowed);
    comparison.output.replaceChildren();
    comparison.output.textContent = reason;
    comparison = null;
  }

  async function compareRooms(group, current, ids, check, output) {
    if (!current() || !ids.every(allowed)) return;
    discardPreview();
    forgetComparison();
    const request = {output, ids, button:check};
    comparison = request;
    check.disabled = true;
    output.textContent = t("Lese Gruppenstatus aller Räume …", "Reading group status in each room …");
    const valid = () => current() && comparison === request;
    try {
      const result = await postJson(base + "/groups/status", {id:group.id, revision:group.revision});
      if (!valid()) return;
      const view = checkedTopology(group, result);
      const labels = {
        MATCHED: t("Gruppe vollständig. Nichts zu ändern.", "The group is complete. No change needed."),
        SEPARATE: t("Alle Radios sind einzeln. Gruppe neu bilden?", "All radios are separate. Recreate this group?"),
        PARTIAL: t("Einige Räume fehlen. Einzelne Radios wieder hinzufügen?", "Some rooms are missing. Rejoin the separate radios?"),
        CONFLICT: t("Andere Gruppe oder Adresse erkannt. Zuerst die Zuordnung prüfen.",
          "Different group or address detected. Review the assignment first."),
        INCONSISTENT: t("Radios melden unterschiedliche Gruppen. Später erneut prüfen.",
          "Room reports disagree. Check again later."),
        UNKNOWN: t("Status unvollständig. Verbindung und Radio prüfen.", "Incomplete status. Check the radio and its connection."),
      };
      const roles = {
        STANDALONE:t("Einzelradio", "Standalone"), COORDINATOR:t("Hauptradio", "Main radio"),
        MEMBER:t("Mitglied", "Member"), FOREIGN:t("Andere Gruppe oder Adresse", "Other group or address"),
        UNAVAILABLE:t("Keine Antwort", "No response"), INVALID:t("Antwort nicht bestätigt", "Unverified response"),
        IDENTITY_MISMATCH:t("Geräteprofil abweichend", "Different device profile"),
        DISAGREES:t("Abweichende Meldung", "Conflicting report"),
      };
      if (!view || !ids.every(allowed) || !Object.hasOwn(labels, view.state) ||
          !view.rooms.every(room => Object.hasOwn(roles, room.role))) throw Error();
      const details = el("ul");
      for (const room of view.rooms) {
        const line = el("li", deviceName(room.device_id) + " · " + roles[room.role]);
        line.dataset.authoredCopy = "";
        details.append(line);
      }
      output.replaceChildren(el("strong", labels[view.state]), details);
      if (view.observed_revision) output.append(button(t("Vorschau öffnen", "Open preview"), () => {
        if (!valid()) return;
        const selected = {...group, observed_revision:view.observed_revision};
        const ready = ids.every(allowed) && preview(selected);
        forgetComparison(ready ?
          t("Vorschau oben prüfen und separat bestätigen.", "Review the preview above and confirm separately.") :
          t("Vorschau nicht möglich. Erneut vergleichen.", "No preview available. Compare again."));
      }, "room-review-" + group.id));
    } catch {
      if (valid()) forgetComparison(t("Status nicht bestätigt. Auswahl neu laden und prüfen.",
        "Status not confirmed. Reload the selection and check again."));
    } finally {
      if (valid()) check.disabled = !ids.every(allowed);
    }
  }

  window.addEventListener("basswiesn:radio-change", ({detail}) => {
    if (comparison?.ids.includes(detail?.deviceId) && Array.isArray(detail?.topics) &&
        detail.topics.some(topic => ["group","zone","critical"].includes(topic))) {
      forgetComparison(t("Änderung gemeldet. Erneut vergleichen.", "Change reported. Compare again."));
    }
  });

  async function loadGroups(save) {
    const {box, msg, list} = groups;
    if (!lab() || !box.open) return;
    forgetComparison();
    discardPreview();
    const version = ++groupEpoch;
    const current = () => groupEpoch === version && lab() && box.open;
    const url = base + "/groups";
    list.replaceChildren();
    msg.textContent = t("Lade …", "Loading …");
    try {
      if (save) {
        await postJson(url, save);
        if (!current()) return;
        const field = box.querySelector("input");
        if (field.value.trim() === save.name) field.value = "";
        await syncScenes();
      }
      const result = await getJson(url);
      if (!current()) return;
      msg.textContent = save ? t("Raumauswahl gespeichert.", "Rooms saved.") :
        result.length ? "" : t("Noch keine Raumauswahl.", "No rooms saved yet.");
      for (const group of result) {
        const ids = [group.master_device_id, ...group.member_device_ids];
        const row = el("div", "", "event-row");
        const title = el("strong", group.name + " · " + ids.map(deviceName).join(" → "));
        title.dataset.authoredCopy = "";
        const output = el("div", "", "form-message");
        output.id = "room-status-" + group.id;
        output.setAttribute("role", "status");
        const check = button(t("Status vergleichen", "Compare status"),
          () => compareRooms(group, current, ids, check, output), "room-compare-" + group.id);
        check.disabled = !ids.every(allowed);
        if (check.disabled) output.textContent = t("Nicht alle Radios sind verfügbar.", "Not all radios are available.");
        const contents = el("div");
        contents.append(title, output);
        row.append(contents, check);
        list.append(row);
      }
    } catch (e) {
      if (current()) msg.textContent = e.code === "GROUP_NAME_USED" ?
        t("Name bereits vergeben.", "Name already taken.") :
        t("Raumauswahl nicht bestätigt. Bitte neu laden.", "Rooms not confirmed. Reload the list.");
    }
  }

  function build() {
    forgetComparison();
    if (groups) discardPreview();
    epoch++;
    groupEpoch++;
    slots?.box.remove();
    groups?.box.remove();
    slots = panel("room-slots", t("Web-Tasten 7–12 · LAB", "Web buttons 7–12 · LAB"),
      t("Radio und Sender oben wählen. Diese sechs Tasten sind nur in BASSWIESN gespeichert. Die Tasten am Radio bleiben unverändert.",
        "Select a radio and station above. Only BASSWIESN stores these six extra buttons. The physical presets stay unchanged."),
      presetDevice.closest(".preset-builder"));
    const reload = t("Neu laden", "Reload");
    slots.actions.append(button(reload, () => loadBank()));
    slots.box.ontoggle = () => slots.box.open ? loadBank() : forgetSlots();
    groups = panel("room-groups", t("Raumauswahl merken · LAB", "Remember rooms · LAB"),
      t("Merkt nur Hauptradio und Räume. „Status vergleichen“ liest jedes Radio. Erst nach Vorschau und Bestätigung wird die Gruppe mit den bisherigen Lautstärken gebildet. Löschen unter Szenen.",
        "Remembers only the main radio and rooms. Compare status reads each radio. Preview and confirm to group them without setting volumes. Delete in saved scenes."),
      document.getElementById("multiroom-preview"));
    const name = el("input");
    name.id = "room-group-name";
    name.maxLength = 60;
    const label = el("label", t("Gruppenname", "Group name"));
    label.append(name);
    groups.actions.append(label, button(t("Auswahl speichern", "Save rooms"), () => {
      const {payload, ids, bindings} = multiroomPlan();
      if (!name.value.trim() || ids.length < 2 || !bindings.every(Boolean) || !ids.every(allowed)) {
        groups.msg.textContent = t("Name, Hauptradio und weitere Räume wählen.", "Enter a name and select at least two rooms.");
        return;
      }
      loadGroups({name: name.value.trim(), master_device_id:payload.master_device_id,
        member_device_ids:payload.member_device_ids});
    }, "room-save-group"), button(reload, () => loadGroups()));
    groups.box.ontoggle = () => {
      if (groups.box.open) loadGroups();
      else { groupEpoch++; forgetComparison(); discardPreview(); }
    };
  }
  build();
  presetDevice.addEventListener("change", () => { forgetSlots(); if (slots.box.open) loadBank(); });
  new MutationObserver(build).observe(document.documentElement, {attributes:true, attributeFilter:["lang"]});
  new MutationObserver(() => {
    if (!lab()) {
      slots.box.open = false;
      groups.box.open = false;
      forgetSlots();
      groupEpoch++;
    }
  }).observe(document.body, {attributes:true, attributeFilter:["class"]});
}
