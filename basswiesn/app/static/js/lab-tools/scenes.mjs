import {checkedTopology} from "../room-favorites.mjs";
import {matchesZonePreview, verifiedZone, watchRemoteChanges} from "../control-state.mjs";

const groups = "/api/lab/room-favorites/groups";
const ref = scene => ({id: scene.id, revision: scene.revision});
const ids = scene => [scene.master_device_id, ...scene.member_device_ids];
const level = value => Number.isInteger(value) && value >= 0 && value <= 100;
const node = (tag, text, cls = "") => {
  const el = document.createElement(tag);
  el.className = cls;
  el.textContent = text;
  return el;
};

function observeReport(report, selected, names, t) {
  const topology = {
    CONSISTENT: t("Gruppe bestätigt", "Group confirmed"),
    STANDALONE: t("Keine Gruppe", "No group"),
    DIVERGED: t("Gruppenmeldungen widersprechen sich", "Group reports conflict"),
    INCOMPLETE: t("Gruppe unvollständig erfasst", "Incomplete group report"),
  };
  const playback = {
    PLAYING: t("Alle melden Wiedergabe", "All report playback"),
    BUFFERING: t("Puffer wird gefüllt", "Buffering"),
    MIXED: t("Unterschiedliche Wiedergabe", "Playback differs"),
    IDLE: t("Inaktiv", "Idle"),
    UNKNOWN: t("Wiedergabe unklar", "Playback unknown"),
  };
  const role = {
    MASTER: t("Hauptradio", "Coordinator"), MEMBER: t("Mitglied", "Member"),
    STANDALONE: t("Einzelradio", "Standalone"), UNKNOWN: t("Rolle unklar", "Role unknown"),
  };
  const state = {
    PLAY_STATE: t("Spielt", "Playing"), PAUSE_STATE: t("Pause", "Paused"),
    STOP_STATE: t("Gestoppt", "Stopped"), BUFFERING: playback.BUFFERING, BUFFERING_STATE: playback.BUFFERING,
  };
  const issues = {
    READ_FAILED: t("Lesen fehlgeschlagen", "Read failed"), IDENTITY_MISMATCH: t("Identität abweichend", "Identity mismatch"),
    INVALID_PLAYBACK: playback.UNKNOWN, INVALID_ZONE: t("Gruppe unklar", "Group unknown"),
    OUTSIDE_SELECTION: t("Weitere Räume in der Gruppe", "Other rooms in the group"),
    ADDRESS_MISMATCH: t("Adresse abweichend", "Address mismatch"),
    MASTER_MISMATCH: t("Hauptradio abweichend", "Coordinator mismatch"),
    MEMBERSHIP_MISMATCH: t("Mitglieder abweichend", "Membership differs"),
  };
  const rows = new Map(report.rooms.map(room => [room.device_id, room]));
  if (report.acoustic_sync_verified !== false || !Object.hasOwn(topology, report.topology)
      || !Object.hasOwn(playback, report.playback) || report.rooms.length !== selected.length
      || !selected.every(key => rows.has(key))
      || (report.topology === "CONSISTENT" ? !rows.has(report.master_device_id) : report.master_device_id !== null)) {
    throw Error("INVALID_ZONE_REPORT");
  }
  const entry = node("li", [new Date().toLocaleTimeString(), topology[report.topology], playback[report.playback]].join(" · "));
  if (report.master_device_id && report.master_device_id !== selected[0]) {
    entry.append(node("strong", t(" · Anderes Hauptradio", " · Different coordinator"), "warn"));
  }
  for (const key of selected) {
    const row = rows.get(key);
    if (!Object.hasOwn(role, row.role) || !Array.isArray(row.issues) || row.issues.some(k => !Object.hasOwn(issues,k))
        || (row.master_device_id !== null && !rows.has(row.master_device_id))
        || (report.topology === "CONSISTENT" && (row.master_device_id !== report.master_device_id
          || row.role !== (key === report.master_device_id ? "MASTER" : "MEMBER")))) throw Error("INVALID_ROOM");
    const status = Object.hasOwn(state, row.play_status) ? state[row.play_status] : playback.UNKNOWN;
    entry.append(node("div", [names.get(key), role[row.role], status, row.source, ...row.issues.map(k => issues[k])]
      .filter(Boolean).join(" · ")));
  }
  return entry;
}

function scenePlan(scene, observed) {
  return {
    master_device_id: scene.master_device_id, member_device_ids: [...scene.member_device_ids],
    room_group: {...ref(scene), observed_revision: observed},
    station_id: null, preserve_volumes: true, set_start_volumes: false, start_volumes: {},
    latency_mode: "SYNC_TO_ZONE", dry_run: true, read_volumes: true, memory_checked: true,
  };
}

function topologyMessage(view, names, t) {
  const messages = {
    MATCHED: t("Gruppe bereits vollständig. Keine Änderung.", "Group already complete. No change."),
    SEPARATE: t("Alle Radios einzeln.", "All radios are separate."),
    PARTIAL: t("Einige Räume fehlen.", "Some rooms are missing."),
    CONFLICT: t("Andere Gruppe oder Adresse. Zuordnung prüfen.", "Different group or address. Check the selection."),
    INCONSISTENT: t("Widersprüchliche Gruppenmeldungen. Erneut prüfen.", "Conflicting group reports. Check again."),
    UNKNOWN: t("Nicht alle Radios bestätigt. Verbindung prüfen.", "Some rooms unconfirmed. Check connections."),
  };
  const roles = {
    STANDALONE: t("Einzelradio", "Standalone"), COORDINATOR: t("Hauptradio", "Coordinator"),
    MEMBER: t("Mitglied", "Member"), FOREIGN: t("Abweichende Gruppe", "Foreign group"),
    UNAVAILABLE: t("Keine Antwort", "No response"), INVALID: t("Antwort ungültig", "Invalid response"),
    IDENTITY_MISMATCH: t("Falsches Gerät", "Identity mismatch"), DISAGREES: t("Widerspruch", "Conflict"),
  };
  if (!view || !Object.hasOwn(messages, view.state) || !view.rooms.every(r => Object.hasOwn(roles, r.role))) {
    throw Error("INVALID_TOPOLOGY");
  }
  return messages[view.state] + " " + view.rooms.map(r => names.get(r.device_id) + ": " + roles[r.role]).join(" · ");
}

export async function render({root, id, rooms, t, esc, signal, api, presetScene}) {
  const eligible = rooms.filter(r => r.device_id && !r.protected);
  const names = new Map(eligible.map(r => [r.device_id, (r.name || r.device_id) + (r.name ? " · " + r.device_id : "")]));
  if (!names.has(id) || new Set(eligible.map(r => r.device_id.toUpperCase())).size !== eligible.length || names.size < 2) {
    root.textContent = t("Mindestens zwei freigegebene Radios mit eindeutiger Kennung erforderlich.",
      "At least two eligible radios with distinct identities are required.");
    return;
  }
  root.innerHTML = `<h3>${t("Multiroom-Szenen", "Multiroom scenes")}</h3>
    <p class="tools-muted">${t("Hier speicherst du Hauptradio und Räume. Szenen mit Sender, Lautstärke oder Tastenbelegung bleiben unter Multiroom. Speichern und Löschen ändern kein Radio.",
      "Save the coordinator and rooms here. Scenes with stations, volume or button assignments stay in Multiroom. Saving and deleting never change a radio.")}</p>
    <fieldset data-scene-controls class="tools-card">
      <legend>${t("Raumauswahl", "Room selection")}</legend>
      <div class="tools-row"><button type="button" class="command" data-load>${t("Szenen laden", "Load scenes")}</button>
        <label>${t("Szene", "Scene")}<select data-scenes></select></label></div>
      <div class="tools-grid"><label>${t("Name", "Name")}<input data-name maxlength="60" required></label>
        <label>${t("Hauptradio", "Coordinator")}<select data-master></select></label></div>
      <fieldset><legend>${t("Weitere Räume", "Additional rooms")}</legend>
        ${[...names].map(([key, name]) => `<label><input type="checkbox" value="${esc(key)}">${esc(name)}</label>`).join("")}
      </fieldset>
      <div class="tools-row"><button type="button" class="command" data-save>${t("Speichern", "Save")}</button>
        <button type="button" class="command" data-delete>${t("Vorlage löschen", "Delete template")}</button></div>
      <p>${t("Zum Aktivieren die Szene zuerst speichern. Die Prüfung liest Gruppen und Lautstärken. Erst nach Bestätigung wird die Gruppe mit der aktuellen Quelle und ohne Lautstärkebefehle eingerichtet.",
        "Save the scene first. The check reads groups and volume levels. Confirm separately to group the rooms using the current source, without volume commands.")}</p>
      <button type="button" class="command" data-check>${t("Radios prüfen und Vorschau öffnen", "Check radios and preview")}</button>
      <div data-preview></div>
      <button type="button" class="command primary" hidden data-start>${t("Szene aktivieren", "Activate scene")}</button>
      <p role="status" class="form-message"></p>
      <h4>${t("Synchronisationsmonitor", "Synchronization monitor")}</h4>
      <p class="tools-muted">${t("Liest einmalig die ausgewählten 2–8 Radios. Letzte sechs Abfragen mit Empfangszeit im Browser. Gleiche Wiedergabemeldungen beweisen keinen hörbaren Gleichlauf.",
        "Reads the selected 2–8 radios once. The last six checks show browser receipt times. Matching playback reports cannot prove audible synchronization.")}</p>
      <button type="button" class="command" data-observe>${t("Gruppenstatus jetzt lesen", "Read group status now")}</button>
      <ol data-history aria-live="polite"></ol>
    </fieldset>`;
  const $ = sel => root.querySelector(sel);
  const controls = $("[data-scene-controls]"), picker = $("[data-scenes]"), title = $("[data-name]");
  const master = $("[data-master]"), check = $("[data-check]"), start = $("[data-start]");
  const feedback = $("[role=status]"), preview = $("[data-preview]"), history = $("[data-history]");
  const boxes = [...controls.querySelectorAll("input[type=checkbox]")];
  for (const [key, name] of names) master.add(new Option(name, key));
  const current = () => !signal.aborted && root.isConnected && root.contains(controls) && document.body.classList.contains("lab-mode");
  const draft = () => ({name:title.value.trim(), master_device_id:master.value,
    member_device_ids: boxes.filter(b => b.checked && b.value !== master.value).map(b => b.value)});
  let saved = [], scene = null, approval = null, generation = 0, peers = [];

  function unchanged() {
    if (!scene) return false;
    const data = draft();
    return data.name === scene.name && data.master_device_id === scene.master_device_id
      && data.member_device_ids.length === scene.member_device_ids.length
      && data.member_device_ids.every(key => scene.member_device_ids.includes(key));
  }
  function refresh() {
    for (const box of boxes) {
      box.parentElement.hidden = box.value === master.value;
      if (box.parentElement.hidden) box.checked = false;
    }
    const data = draft(), count = ids(data).length;
    check.disabled = !unchanged();
    $("[data-delete]").disabled = !scene;
    $("[data-save]").disabled = !data.name || count < 2 || count > 16 || unchanged();
    $("[data-observe]").disabled = count < 2 || count > 8;
  }
  function invalidate(message = "") {
    generation++;
    approval = null;
    start.hidden = true;
    preview.replaceChildren();
    peers.forEach(peer => peer?.close());
    peers = [];
    feedback.textContent = message;
  }
  function choose() {
    invalidate();
    history.replaceChildren();
    scene = saved.find(s => String(s.id) === picker.value) ?? null;
    title.value = scene?.name ?? "";
    master.value = scene?.master_device_id ?? id;
    for (const box of boxes) box.checked = scene?.member_device_ids.includes(box.value) ?? false;
    refresh();
  }
  function list(rows, selected = "") {
    saved = rows.filter(s => ids(s).every(key => names.has(key)));
    picker.replaceChildren(new Option(t("Neue Szene", "New scene"), ""));
    for (const s of saved) picker.add(new Option(s.name, String(s.id)));
    picker.value = selected;
    choose();
  }
  list([]);
  picker.onchange = choose;
  title.oninput = () => { invalidate(); refresh(); };
  master.onchange = () => { invalidate(); history.replaceChildren(); refresh(); };
  for (const box of boxes) box.onchange = master.onchange;
  signal.addEventListener("abort", () => invalidate(), {once:true});
  const updated = () => invalidate(t("Zustand geändert. Bitte erneut prüfen.", "State changed. Check again."));
  window.addEventListener("basswiesn:radio-change", ({detail}) => {
    if (peers.length && ids(draft()).includes(detail?.deviceId)
        && detail?.topics?.some(k => ["group","zone","critical"].includes(k))) updated();
  }, {signal});

  function bind(el, action, uncertain = false) {
    el.onclick = async () => {
      if (!current() || controls.disabled || el.disabled || el.hidden) return;
      const previous = approval;
      invalidate(t("Bitte warten …", "Please wait …"));
      const stamp = generation;
      const valid = () => stamp === generation && current();
      controls.disabled = true;
      try {
        await action(valid, previous);
      } catch (error) {
        if (valid()) invalidate(uncertain ? t("Gruppenänderung nicht bestätigt. Bitte Gruppenstatus lesen. Kein automatischer Neuversuch.",
          "Group change not confirmed. Read group status. No automatic retry.")
          : error?.code === "GROUP_NAME_USED" ? t("Name bereits vergeben.", "Name already taken.")
          : error?.code === "FAVORITE_CHANGED" ? t("Vorlage geändert. Szenen neu laden.", "Template changed. Reload scenes.")
          : t("Nicht bestätigt. Freigabe und Auswahl prüfen, dann neu laden.",
              "Not confirmed. Check permissions and selection, then reload."));
      } finally {
        controls.disabled = false;
        refresh();
      }
    };
  }
  bind($("[data-load]"), async valid => {
    const rows = await api.getJson(groups, {signal, cache:"no-store"});
    if (!valid()) return;
    list(rows);
    feedback.textContent = saved.length ? t("Szene auswählen.", "Select a scene.")
      : t("Noch keine passende Raumauswahl.", "No matching room selection yet.");
  });
  bind($("[data-save]"), async valid => {
    const data = draft();
    const changed = await api.postJson(scene ? "/api/lab/scenes/edit" : groups,
      scene ? {...ref(scene), ...data} : data);
    if (!valid()) return;
    if (!Number.isSafeInteger(changed?.id) || changed.id < 1 || !/^[a-f0-9]{64}$/.test(changed.revision)
        || (scene && (scene.id !== changed.id || scene.revision === changed.revision))
        || changed.name !== data.name || JSON.stringify(ids(changed)) !== JSON.stringify(ids(data))) throw Error();
    list([...saved.filter(s => s.id !== changed.id), changed], String(changed.id));
    feedback.textContent = t("Szene gespeichert. Kein Radio geändert.", "Scene saved. No radio changed.");
  });
  bind($("[data-delete]"), async valid => {
    if (!scene || !window.confirm(t("Nur die gespeicherte Vorlage löschen?", "Delete only the saved template?")
      + "\n" + scene.name) || !valid()) return invalidate();
    const result = await api.postJson("/api/lab/scenes/remove", ref(scene));
    if (!valid()) return;
    if (result?.id !== scene.id || result.revision !== scene.revision) throw Error();
    list(saved.filter(s => s.id !== scene.id));
    feedback.textContent = t("Vorlage gelöscht. Laufende Gruppen bleiben unverändert.",
      "Template deleted. Active groups stay unchanged.");
  });
  bind($("[data-observe]"), async valid => {
    const selected = ids(draft());
    const report = await api.postJson("/api/lab/firmware/zone/observe",
      {confirm:true, device_ids:selected}, {signal});
    if (!valid()) return;
    history.prepend(observeReport(report, selected, names, t));
    if (history.childElementCount > 6) history.lastChild.remove();
    feedback.textContent = t("Momentaufnahme unten.", "Snapshot below.");
  });
  bind(check, async valid => {
    if (!unchanged()) return updated();
    peers = ids(scene).map(key => watchRemoteChanges(key, updated));
    const result = await api.postJson(groups + "/status", ref(scene), {signal});
    if (!valid()) return;
    const view = checkedTopology(scene, result);
    const message = topologyMessage(view, names, t);
    if (!view.observed_revision) return invalidate(message);
    const plan = scenePlan(scene, view.observed_revision);
    const answer = await api.postJson("/api/multiroom/preview", plan, {signal});
    if (!valid()) return;
    if (!unchanged() || !matchesZonePreview(plan, answer)
        || !answer.current_volumes.every(r => level(r.volume))) {
      return invalidate(t("Auswahl oder Lautstärken nicht bestätigt. Kein Start.",
        "Rooms or volume levels not confirmed. Activation blocked."));
    }
    preview.append(node("p", message));
    for (const key of ids(scene)) {
      const currentLevel = answer.current_volumes.find(r => r.device_id === key).volume;
      const role = key === scene.master_device_id ? t("Hauptradio", "Coordinator") : t("Mitglied", "Member");
      preview.append(node("p", role + ": " + names.get(key) + " · " + currentLevel + "%"));
    }
    preview.append(node("p", t("Die Gruppe verwendet die Zonenverzögerung. Die Firmware kann Pegel trotzdem ändern.",
      "The group uses zone latency. Firmware may still change levels.")));
    approval = plan;
    start.hidden = false;
    feedback.textContent = t("Vorschau bereit. Noch keine Änderung.", "Preview ready. Nothing changed yet.");
  });
  bind(start, async (valid, plan) => {
    // Consume this preview before dispatch. A missing reply is never permission
    // to repeat a zone write; only a fresh comparison can lead to another plan.
    if (!plan || !unchanged() || scene.revision !== plan.room_group.revision) return updated();
    const selected = ids(scene);
    if (!window.confirm(t("Diese Gruppe aktivieren und jedes Radio prüfen?",
      "Activate this group and verify each radio?") + "\n" + scene.name + "\n"
      + selected.map(key => names.get(key)).join("\n")) || !valid()) return invalidate();
    const notify = () => {
      for (const key of selected) {
        const peer = watchRemoteChanges(key, () => {});
        peer?.announce();
        peer?.close();
      }
    };
    notify();
    try {
      const result = await api.postJson("/api/multiroom/set", {...plan, dry_run:false, read_volumes:false});
      if (!valid()) return;
      if (!verifiedZone(plan, result)) throw Error("ZONE_READBACK_MISMATCH");
      feedback.textContent = t("Gruppe von allen Radios bestätigt. Kein Lautstärkebefehl.",
        "Group confirmed by every radio. No volume command.");
      for (const row of result.verification) {
        preview.append(node("div", names.get(row.device_id) + " · " + row.volume + "%"));
      }
      if (result.volume_warnings?.length) preview.append(node("p", t(
        "Die Firmware hat Pegel verändert. Bitte am Radio prüfen.",
        "Firmware changed volume levels. Please check the radios."), "warn"));
    } finally { notify(); }
  }, true);
  if (presetScene && current()) {
    // A gesture may select an unchanged local template. It must not inspect
    // or contact any of its radios, let alone approve an activation.
    controls.disabled = true;
    try {
      const rows = await api.getJson(groups, {signal, cache:"no-store"});
      if (!current()) return;
      const found = rows.find(row => row.id === presetScene.id && row.revision === presetScene.revision);
      if (!found || !ids(found).includes(id) || !ids(found).every(key => names.has(key))) throw Error();
      list(rows, String(found.id));
      feedback.textContent = t("Szene geladen. Vor dem Aktivieren alle Radios prüfen.",
        "Scene loaded. Check the radios before activation.");
    } catch {
      if (current()) invalidate(t("Szene oder Zuordnung geändert. Bitte neu laden.",
        "Scene or assignment changed. Please reload."));
    } finally { controls.disabled = false; }
  }
}
