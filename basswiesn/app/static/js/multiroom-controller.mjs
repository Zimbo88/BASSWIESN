import { completeReceipts, verifiedZone } from "./control-state.mjs";
import { createScenarioActions } from "./multiroom-scenarios.mjs";
import { confirmedZoneChange, createMultiroomPlan } from "./multiroom-plan.mjs";
import { createMultiroomView } from "./multiroom-view.mjs";

export function mountMultiroom({
  document, events, state, uiCopy, text, escapeHtml, stationName, statusPill, deviceName,
  getJson, postJson, deleteJson, showToast, setFormBusy, renderRadioButtons,
  confirm, isLeaving, selectedDeviceId, play, invalidateZoneRemotes,
}) {
  const zoneForm = document.getElementById("multiroom-form");
  const zoneConfirm = document.getElementById("multiroom-confirm");
  const zonePreview = document.getElementById("multiroom-preview");
  const zoneOutput = document.getElementById("multiroom-output");
  const zoneStatus = document.getElementById("zone-status-output");
  const zoneStatusSelect = document.getElementById("zone-status-device");
  const sceneOutput = document.getElementById("multiroom-scenario-output");
  let zoneBusy = false;
  let statusRequest = null;
  let observedStatusBinding = "";

  const view = createMultiroomView({ document, state, uiCopy, text, escapeHtml, stationName, statusPill });
  const plans = createMultiroomPlan({ readForm, devices: () => state.devices, valid: () => zoneForm.checkValidity(), isLeaving });
  const scenarioActions = createScenarioActions({
    state, postJson, uiCopy, escapeHtml, deviceName, sceneOutput, runZoneChange,
    render: renderMultiroomScenarios, isLeaving, confirm,
  });

  function readForm() {
    const values = new FormData(zoneForm);
    const individual = values.has("set_start_volumes");
    return {
      master_device_id: values.get("master_device_id"),
      member_device_ids: [...zoneForm.querySelectorAll("#multiroom-members input:checked")].map(node => node.value),
      station_id: values.get("station_id") || null,
      volume: Number(values.get("volume") ?? 5),
      preserve_volumes: values.has("preserve_volumes"),
      set_start_volumes: individual,
      start_volumes: individual ? Object.fromEntries([...zoneForm.querySelectorAll("[data-start-volume]")]
        .map(node => [node.dataset.startVolume, node.valueAsNumber])) : {},
      latency_mode: values.get("latency_mode"), dry_run: true, memory_checked: true, read_volumes: true,
    };
  }

  function resetMultiroomPlan(edited = false) {
    plans.reset(edited);
    zoneConfirm.hidden = true;
    zonePreview.hidden = true;
    zonePreview.replaceChildren();
    if (edited && !zoneBusy) zoneOutput.textContent = uiCopy("Auswahl geändert. Bitte eine neue Vorschau erstellen.",
      "Selection changed. Create a new preview.");
  }
  for (const event of ["input", "change"]) zoneForm.addEventListener(event, () => resetMultiroomPlan(true));

  function renderMultiroomMembers() {
    view.renderMembers();
    if (plans.pending() && !plans.current(plans.pending())) resetMultiroomPlan(true);
    if (observedStatusBinding && plans.binding(zoneStatusSelect.value) !== observedStatusBinding) resetZoneStatus();
  }

  function renderMultiroomScenarios() {
    scenarioActions.validateSelection();
    view.renderScenarios();
  }

  function leave() {
    scenarioActions.discard();
    resetZoneStatus();
    resetMultiroomPlan(true);
  }

  document.getElementById("multiroom-master").addEventListener("change", renderMultiroomMembers);
  document.getElementById("multiroom-members")?.addEventListener("change", view.renderStartVolumes);
  document.getElementById("multiroom-start-volumes-enabled")?.addEventListener("change", (event) => {
    // Leaving the individual-start editor must not silently enable a common
    // volume write. Only unchecking "preserve" requests a common volume.
    const preserve = document.querySelector('#multiroom-form input[name="preserve_volumes"]');
    if (preserve) preserve.checked = !event.currentTarget.checked;
    view.renderStartVolumes();
  });
  document.querySelector('#multiroom-form input[name="preserve_volumes"]')?.addEventListener("change", (event) => {
    if (event.currentTarget.checked) {
      const custom = document.getElementById("multiroom-start-volumes-enabled");
      if (custom) custom.checked = false;
    }
    view.renderStartVolumes();
  });
  document.getElementById("scenario-master")?.addEventListener("change", view.renderScenarioMembers);

  function resetZoneStatus() {
    statusRequest?.abort();
    statusRequest = null;
    observedStatusBinding = "";
    zoneStatus.textContent = uiCopy("Für dieses Radio bitte den Status neu lesen.", "Read the status for this radio again.");
  }
  zoneStatusSelect.addEventListener("change", resetZoneStatus);
  document.getElementById("zone-status-form").addEventListener("submit", async event => {
    event.preventDefault();
    const id = zoneStatusSelect.value;
    if (zoneBusy || isLeaving()) return;
    resetZoneStatus();
    const binding = plans.binding(id);
    if (!binding) return;
    const request = new AbortController();
    statusRequest = request;
    observedStatusBinding = binding;
    function current() {
      if (request !== statusRequest || isLeaving()) return false;
      if (id === zoneStatusSelect.value && plans.binding(id) === binding) return true;
      resetZoneStatus();
      return false;
    }
    zoneStatus.textContent = uiCopy("Status wird gelesen …", "Reading status …");
    try {
      const result = await getJson(`/api/multiroom/status/${encodeURIComponent(id)}`, { signal: request.signal });
      if (!current()) return;
      if (result?.device_id !== id || typeof result.zone?.active !== "boolean" || !Array.isArray(result.zone.members)
          || result.zone.active !== Boolean(result.zone.master_device_id)) throw new Error("ZONE_STATUS_UNCONFIRMED");
      zoneStatus.innerHTML = view.renderFriendlyZone(result);
    } catch (error) {
      if (current()) zoneStatus.textContent = uiCopy("Status nicht bestätigt: ", "Status not confirmed: ") + error.message;
    }
  });

  // Only explicit observations publish changes. Do not query group peers on a
  // hint or let an old preview become actionable after topology has changed.

  events.addEventListener("basswiesn:radio-change", ({detail}) => {
    if (!detail?.deviceId || !Array.isArray(detail.topics) ||
        !detail.topics.some(k => ["group","zone","critical"].includes(k))) return;
    const {deviceId, zoneRole} = detail;
    if (zoneStatusSelect.value === deviceId) {
      resetZoneStatus();
      const labels = {SOLO:uiCopy("Einzelradio","Standalone"), MASTER:uiCopy("Hauptradio","Coordinator"),
        MEMBER:uiCopy("Mitglied","Member")};
      if (Object.hasOwn(labels, zoneRole)) zoneStatus.textContent = "SoundTouch Zone: " + labels[zoneRole] +
        uiCopy(" · Für Details Status neu lesen.", " · Read status for details.");
    }
    if (plans.snapshot().ids.includes(deviceId)) {
      resetMultiroomPlan(true);
      if (!zoneBusy) zoneOutput.textContent = uiCopy("Radio meldet eine Änderung. Bitte neu prüfen.",
        "A radio reported a change. Check again.");
    }
    scenarioActions.discard();
  });

  function bindFavorites(mountRoomFavorites) {
    mountRoomFavorites({
      getJson, postJson, t: uiCopy, state, selectedDeviceId, deviceName, multiroomPlan: plans.snapshot,
      discardPreview() { if (plans.fromSavedGroup()) resetMultiroomPlan(true); },
      play,
      preview(group) {
        if (zoneBusy || isLeaving() || zoneForm.querySelector('button[type="submit"]').disabled) return false;
        const form = zoneForm.elements;
        resetMultiroomPlan(true);
        form.master_device_id.value = group.master_device_id;
        renderRadioButtons(form.master_device_id);
        form.station_id.value = "";
        form.preserve_volumes.checked = true;
        form.set_start_volumes.checked = false;
        form.latency_mode.value = "SYNC_TO_ZONE";
        renderMultiroomMembers();
        for (const n of zoneForm.querySelectorAll("#multiroom-members input")) {
          n.checked = !n.disabled && group.member_device_ids.includes(n.value);
        }
        if (!plans.adopt(group)) return false;
        zoneForm.requestSubmit();
        return true;
      },
      async syncScenes() {
        state.multiroomScenarios = await getJson("/api/multiroom/scenarios");
        renderMultiroomScenarios();
      },
    });
  }

  zoneForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (zoneBusy || isLeaving() || event.currentTarget.querySelector('button[type="submit"]').disabled) return;
    resetMultiroomPlan();
    const plan = plans.snapshot();
    if (!plans.eligible(plan) || !zoneForm.reportValidity()) {
      zoneOutput.textContent = uiCopy("Bitte ein Hauptradio und mindestens einen weiteren Raum auswählen.", "Select a main radio and at least one other room.");
      return;
    }
    zoneOutput.textContent = uiCopy("Lautstärken werden gelesen …", "Reading volume levels …");
    setFormBusy(zoneForm, true, uiCopy("Vorschau wird erstellt …", "Preparing preview …"));
    try {
      const result = await postJson("/api/multiroom/preview", plan.payload);
      if (plan.revision !== plans.revision()) return;
      if (!plans.approve(plan, result)) {
        if (!plans.current(plan)) return resetMultiroomPlan(true);
        zoneOutput.textContent = result?.blocked
          ? uiCopy("Vorschau blockiert: geschütztes Radio.", "Preview blocked: protected radio.")
          : uiCopy("Vorschau passt nicht zur Auswahl. Bitte neu prüfen.", "Preview does not match your selection. Check again.");
        return;
      }
      view.renderZonePreview(plan, result);
      zoneConfirm.hidden = false;
      zoneOutput.textContent = uiCopy("Vorschau erstellt. Erst die Bestätigung startet die Gruppe.", "Preview ready. Confirm to start the group.");
    } catch (error) {
      if (plan.revision !== plans.revision()) return;
      // Even if rendering failed after validation, no hidden approval remains.
      resetMultiroomPlan(true);
      zoneOutput.textContent = uiCopy("Vorschau fehlgeschlagen: ", "Preview failed: ") + error.message;
    } finally {
      setFormBusy(zoneForm, false);
    }
  });

  // Consume a preview before dispatch. A timeout may mean the group was
  // actually created, so the same confirmation must never replay it.
  async function runZoneChange(ids, output, action) {
    if (zoneBusy || isLeaving() || !ids.length || !ids.every(plans.binding) || new Set(ids).size !== ids.length) return;
    scenarioActions.discard();
    zoneBusy = true;
    resetMultiroomPlan(true);
    resetZoneStatus();
    const buttons = document.querySelectorAll('#multiroom-form button:enabled, #multiroom-remove:enabled, #multiroom-latency-form button:enabled, #zone-status-form button[type="submit"]:enabled');
    buttons.forEach(button => { button.disabled = true; });
    output.textContent = uiCopy("Änderung wird geprüft …", "Checking the change …");
    try {
      invalidateZoneRemotes(ids);
      await action();
    } catch (error) {
      output.textContent = uiCopy("Änderung nicht bestätigt. Bitte erst den Gruppenstatus lesen. Keine automatische Wiederholung.",
        "Change not confirmed. Read group status before trying again. No automatic retry.") + " " + error.message;
    } finally {
      try {
        invalidateZoneRemotes(ids);
      } finally {
        buttons.forEach(button => { button.disabled = false; });
        zoneBusy = false;
      }
    }
  }

  zoneConfirm.addEventListener("click", async () => {
    const plan = plans.pending();
    if (!plan || zoneBusy) return;
    if (!plans.current(plan)) return resetMultiroomPlan(true);
    if (!confirm(uiCopy("Multiroom starten und alle Radios prüfen?", "Start multiroom and verify every radio?")
      + "\n" + plan.ids.join(", "))) return;
    if (!plans.current(plan)) return resetMultiroomPlan(true);
    await runZoneChange(plan.ids, zoneOutput, async () => {
      const result = await postJson("/api/multiroom/set", { ...plan.payload, dry_run: false, read_volumes: false });
      if (!verifiedZone(plan.payload, result)) throw new Error("ZONE_READBACK_MISMATCH");
      zoneOutput.innerHTML = view.verifiedSummary(plan, result);
    });
  });

  function confirmedTarget(id, selected, message) {
    const binding = plans.binding(id);
    const revision = plans.revision();
    if (!binding || isLeaving() || !confirm(message)) return false;
    if (revision === plans.revision() && selected() === id && plans.binding(id) === binding) return true;
    resetMultiroomPlan(true);
    return false;
  }

  document.getElementById("multiroom-clear").addEventListener("click", async () => {
    const id = zoneForm.elements.master_device_id.value;
    if (zoneBusy || !id) return;
    if (!confirmedTarget(id, () => zoneForm.elements.master_device_id.value, uiCopy("Gruppe dieses Hauptradios auflösen und alle Teilnehmer prüfen?",
      "Dissolve this radio's group and verify all participants?") + "\n" + id)) return;
    await runZoneChange([id], zoneOutput, async () => {
      const result = await postJson("/api/multiroom/clear", { master_device_id: id, dry_run: false, memory_checked: true });
      if (result?.dry_run !== false || !confirmedZoneChange(result, id)) {
        throw new Error("ZONE_CLEAR_UNCONFIRMED");
      }
      if (result.already_clear === true && result.cleared === false && result.verification[id].active === false) {
        zoneOutput.textContent = id + uiCopy(" war bereits allein. Keine Änderung.", " was already standalone. No change.");
        return;
      }
      if (result.cleared !== true) throw new Error("ZONE_CLEAR_UNCONFIRMED");
      const ids = Object.keys(result.verification);
      invalidateZoneRemotes(ids);
      zoneOutput.innerHTML = `<div class="result-status ok"><strong>${uiCopy("Gruppe aufgelöst", "Group dissolved")}</strong>
        <span>${uiCopy("Zurückgelesene Radios: ", "Radios checked: ")}${escapeHtml(ids.join(", "))}</span></div>`;
    });
  });

  document.getElementById("multiroom-remove")?.addEventListener("click", async () => {
    const id = view.removalId();
    if (zoneBusy) return;
    if (!id) return showToast(uiCopy("Bitte zuerst ein Radio auswählen.", "Select a radio first."), "error");
    if (!confirmedTarget(id, view.removalId, uiCopy("Dieses Radio aus der Gruppe entfernen? Es bleibt in BASSWIESN gespeichert.",
      "Remove this radio from the group? It will stay in BASSWIESN.") + "\n" + id)) return;
    await runZoneChange([id], zoneOutput, async () => {
      const result = await postJson("/api/multiroom/remove-device", { device_id: id, confirmation: "REMOVE MEMBER" });
      if (result?.device_id !== id) throw new Error("ZONE_TARGET_MISMATCH");
      if (result.already_standalone === true && result.removed === false) {
        zoneOutput.textContent = id + uiCopy(" war bereits allein. Keine Änderung.", " was already standalone. No change.");
        return;
      }
      if (result.removed !== true || !confirmedZoneChange(result, id) || result.verify_master?.ok !== true) {
        throw new Error("ZONE_REMOVE_UNCONFIRMED");
      }
      invalidateZoneRemotes(Object.keys(result.verification));
      zoneOutput.textContent = result.name + uiCopy(" wurde aus der Gruppe entfernt.", " removed from the group.")
        + (result.remaining?.length ? uiCopy(" Verbleibend: ", " Remaining: ") + result.remaining.join(", ")
          : uiCopy(" Keine weitere Gruppe aktiv.", " No remaining group."));
    });
  });

  document.getElementById("multiroom-latency-form")?.addEventListener("submit", async event => {
    event.preventDefault();
    const mode = new FormData(event.currentTarget).get("mode");
    const { ids } = plans.snapshot();
    const output = document.getElementById("multiroom-latency-output");
    await runZoneChange(ids, output, async () => {
      const result = await postJson("/api/multiroom/latency", { mode, device_ids: ids });
      const ok = result?.mode === mode && completeReceipts(ids, result.results, item => item.status === "VERIFIED");
      output.innerHTML = `<div class="result-status ${ok ? "ok" : "bad"}"><strong>${ok
        ? uiCopy("Synchronisation eingestellt", "Synchronization set")
        : uiCopy("Nicht alle Radios haben bestätigt. Gruppenstatus neu lesen.", "Not all radios confirmed. Read group status again.")}</strong>
        <span>${escapeHtml(mode)} · ${escapeHtml(ids.join(", "))}</span></div>`;
    });
  });

  const sceneForm = document.getElementById("multiroom-scenario-form");
  let editingScene = false;
  function sceneVolume() {
    const { volume, preserve_volumes } = sceneForm.elements;
    volume.disabled = preserve_volumes.checked;
    volume.required = !volume.disabled;
  }
  if (sceneForm) {
    sceneForm.elements.preserve_volumes.addEventListener("change", sceneVolume);
    sceneVolume();
  }

  async function changeScene(write, confirmed) {
    scenarioActions.discard();
    editingScene = true;
    setFormBusy(sceneForm, true, uiCopy("Bitte warten …", "Please wait …"));
    sceneOutput.textContent = uiCopy("Szene wird geprüft …", "Checking scene …");
    try {
      const result = await write();
      const scenes = await getJson("/api/multiroom/scenarios");
      if (!Array.isArray(scenes)) throw new Error("SCENARIO_LIST_UNAVAILABLE");
      state.multiroomScenarios = scenes;
      renderMultiroomScenarios();
      const message = confirmed(result, scenes);
      if (!message) throw new Error("SCENARIO_NOT_CONFIRMED");
      sceneOutput.textContent = message;
    } catch {
      sceneOutput.textContent = uiCopy("Änderung nicht bestätigt. Bitte Szenen neu laden.",
        "Change not confirmed. Reload the scenes.");
    } finally {
      setFormBusy(sceneForm, false);
      editingScene = false;
    }
  }

  sceneForm?.addEventListener("submit", async event => {
    event.preventDefault();
    if (zoneBusy || editingScene || isLeaving()) return;
    const form = new FormData(sceneForm);
    const name = form.get("name").trim();
    const memberIds = Array.from(sceneForm.querySelectorAll("#scenario-members input:checked"), node => node.value);
    if (!name || !memberIds.length || ![form.get("master_device_id"), ...memberIds].every(plans.binding)) {
      sceneOutput.textContent = uiCopy("Bitte Namen, Hauptradio und mindestens einen weiteren Raum wählen.",
        "Enter a name and select a main radio and another room.");
      return;
    }
    if (state.multiroomScenarios.some(scene => scene.name === name)
        && !confirm(uiCopy("Gespeicherte Szene ersetzen?", "Replace saved scene?") + "\n" + name)) return;
    const payload = {
      name,
      description: form.get("description"),
      master_device_id: form.get("master_device_id"),
      member_device_ids: memberIds,
      station_id: form.get("station_id") ? Number(form.get("station_id")) : null,
      volume: form.has("preserve_volumes") ? null : sceneForm.elements.volume.valueAsNumber,
      preserve_volumes: form.has("preserve_volumes"),
      trigger_device_id: form.get("trigger_button") ? form.get("trigger_device_id") : "",
      trigger_button: form.get("trigger_button") ? Number(form.get("trigger_button")) : null,
    };
    await changeScene(() => postJson("/api/multiroom/scenarios", payload), (result, scenes) => {
      const row = scenes.find(item => item.id === result?.id);
      if (result?.name !== name || !row || !Object.entries(payload).every(
        ([key, value]) => JSON.stringify(row[key]) === JSON.stringify(value))) return "";
      return name + uiCopy(" · Szene gespeichert.", " · Scene saved.");
    });
  });

  document.getElementById("multiroom-scenarios")?.addEventListener("click", async event => {
    if (zoneBusy || editingScene || isLeaving()) return;
    const activate = event.target.closest("[data-scenario-activate]");
    if (activate) return scenarioActions.activate(Number(activate.dataset.scenarioActivate));
    const remove = event.target.closest("[data-scenario-delete]");
    if (remove) {
      const id = Number(remove.dataset.scenarioDelete);
      const row = state.multiroomScenarios.find(item => item.id === id);
      if (!row || !confirm(uiCopy("Diese Szene nur aus BASSWIESN löschen?", "Delete this scene from BASSWIESN only?")
          + "\n" + row.name)) return;
      await changeScene(() => deleteJson("/api/multiroom/scenarios/" + id), (result, scenes) =>
        result?.deleted === true && result.id === id && result.name === row.name && !scenes.some(item => item.id === id)
          ? row.name + uiCopy(" · Szene gelöscht. Kein Radio kontaktiert.", " · Scene deleted. No radio contacted.") : "");
      return;
    }
    const previewButton = event.target.closest("[data-scenario-preview]");
    if (previewButton) return scenarioActions.preview(Number(previewButton.dataset.scenarioPreview));
  });

  function openFromRemote(selected) {
    if (zoneBusy || isLeaving() || !plans.binding(selected)) return;
    // This is a new group based on the remote's current source. A previous
    // station choice or picker highlight must not follow it to a new master.
    zoneForm.elements.master_device_id.value = selected;
    renderRadioButtons(zoneForm.elements.master_device_id);
    zoneForm.elements.station_id.value = "";
    document.querySelector('#multiroom-form input[name="preserve_volumes"]').checked = true;
    document.getElementById("multiroom-start-volumes-enabled").checked = false;
    resetMultiroomPlan(true);
    zoneOutput.textContent = uiCopy("Weitere Räume auswählen und Vorschau prüfen.", "Select other rooms and check the preview.");
    document.querySelectorAll('#multiroom-members input[type="checkbox"]').forEach(node => { node.checked = false; });
    renderMultiroomMembers();
    document.querySelector('[data-view="multiroom"]').click();
  }

  // Device or catalogue responses may win the race with this module import.
  // Repaint from the latest inventory, never initiate reads from mounting.
  renderMultiroomMembers();
  view.renderScenarioMembers();
  if (state.lastKnownMultiroomState.rendered) {
    renderMultiroomScenarios();
    view.renderMethods();
  }

  return {
    renderMembers: renderMultiroomMembers, renderMethods: view.renderMethods,
    renderScenarios: renderMultiroomScenarios, renderScenarioMembers: view.renderScenarioMembers,
    resetPlan: resetMultiroomPlan, resetStatus: resetZoneStatus, leave, bindFavorites, openFromRemote,
  };
}
