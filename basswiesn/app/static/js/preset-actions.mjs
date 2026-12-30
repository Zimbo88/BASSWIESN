import { checkedCommand } from "./control-state.mjs";
import { ceilingNotice } from "./ceiling-rejection.mjs";

const validSlot = slot => /^[1-6]$/.test(slot);

// A positive flag cannot override a partial write or damage to other slots.
function verifiedWrite(result) {
  if (result?.dry_run !== false || result.verified !== true ||
      result.local_saved === false || result.reconciliation_required === true) return false;
  const report = result.integrity;
  return report === undefined || (report?.overall_status === "verified" &&
    report.target_verified === true && report.untouched_slots_verified === true &&
    report.rollback_recommended !== true && report.manual_review_required !== true &&
    Array.isArray(report.unexpected_changes) && report.unexpected_changes.length === 0);
}

function matchingMapping(presets, observed, stationId = observed.station_id) {
  const rows = presets.filter(row => row.button === observed.button);
  return rows.length === 1 && rows[0].diverged !== true &&
    (rows[0].mutation_state === undefined || rows[0].mutation_state === "LOCAL_COMMIT") &&
    (stationId === undefined || rows[0].station_id === stationId) &&
    (observed.location === undefined || rows[0].location === observed.location);
}

function verifiedCopy(result, payload, presets) {
  if (!verifiedWrite(result) || result.source_device_id !== payload.source_device_id ||
      result.target_device_id !== payload.target_device_id) return false;
  // Only populated buttons are sent. The readback can also contain untouched
  // slots from the destination; it must include every requested slot once.
  const { buttons, radio_slots: rows } = result;
  const distinctButtons = values => values.length > 0 && values.length <= 6 &&
    values.every(slot => Number.isInteger(slot) && validSlot(slot)) &&
    new Set(values).size === values.length;
  if (!Array.isArray(buttons) || !distinctButtons(buttons) || !Array.isArray(rows)) return false;
  const observed = rows.map(row => row?.button);
  if (!distinctButtons(observed) ||
      rows.some(row => row.device_id !== undefined && row.device_id !== payload.target_device_id)) return false;
  return buttons.every(button => {
    const row = rows.find(item => item.button === button);
    return row && (!presets || matchingMapping(presets, row));
  });
}

function verifiedSlot(result, deviceId, button, stationId, presets) {
  const observed = result?.radio_slot;
  if (!verifiedWrite(result) || result.device_id !== deviceId || result.button !== button ||
      observed?.button !== button) return false;
  if (observed.device_id !== undefined && observed.device_id !== deviceId) return false;
  if (result.station_id !== undefined && result.station_id !== stationId) return false;
  if (observed.station_id !== undefined && observed.station_id !== stationId) return false;
  // The write response identifies the radio slot, but the station ID lives
  // in the local mapping. Never infer it from an old label or stream name.
  return matchingMapping(presets, observed, stationId);
}

function verifiedDeletion(result, deviceId, button, revision, state) {
  if (result?.verified !== true || result.deleted !== true || result.device_id !== deviceId ||
      result.button !== button || result.dry_run === true || result.reconciliation_required === true ||
      result.local_deleted === false || state.presetOwner !== deviceId ||
      state.presets?.some(row => Number(row.button) === button)) return false;
  // Empty slots alone can also mean a failed list request. For revisioned
  // writes the passive status identifies the exact committed operation.
  if (result.revision === undefined && result.mutation_id === undefined) return true;
  if (result.revision !== revision + 1 || typeof result.mutation_id !== "string" || !result.mutation_id) return false;
  const status = state.presetStatus;
  const slot = status?.slots?.find(row => row.button === button);
  const mutation = slot?.mutation;
  return status?.device_id === deviceId && slot?.local_location === "" &&
    mutation?.id === result.mutation_id && mutation.revision === result.revision &&
    mutation.state === "LOCAL_COMMIT" && mutation.diverged === false;
}

// Keep target locks across rendering (buttons may be replaced during a write).
// Lock both ends of a clone and release explicitly even after failed readback.
export function createPresetActions({
  document, state, uiCopy, selectedDeviceId, stationStartVolume, showToast, postJson, confirm,
  FormData, pendingPresetActions, showApiError, renderPresetProfiles, stationName,
  markRiskPanels, refreshListening, loadPresetsForSelectedDevice, refreshRemotePresets, getJson, deleteJson, setFormBusy,
}) {
  let selection = 0;
  let draft = 0;
  function clearDraftReceipt() {
    draft += 1;
    document.getElementById("preset-form-status").textContent = "";
    document.getElementById("preset-result").textContent = "";
  }
  document.getElementById("preset-form")?.addEventListener("change", event => {
    if (event.target.name === "button" || event.target.name === "station_id") clearDraftReceipt();
  });
  document.getElementById("preset-slot-grid")?.addEventListener("click", event => {
    if (event.target.closest("[data-slot]")) clearDraftReceipt();
  });
  document.getElementById("preset-device-select")?.addEventListener("change", () => {
    // The button picker also emits change on a second tap of the same radio.
    if (selectedDeviceId() === state.presetOwner) return;
    selection += 1;
    // Neither a receipt nor an in-flight save message belongs to the next room.
    clearDraftReceipt();
  });
  let copySelection = 0;
  document.getElementById("preset-clone-form")?.addEventListener("change", () => {
    copySelection += 1;
    document.getElementById("preset-clone-output").textContent = "";
  });

  function bindSelection(deviceId) {
    const generation = selection;
    return () => selection === generation && selectedDeviceId() === deviceId;
  }

  // Copies and profile transfers have their own destination picker. Refresh
  // the affected local snapshot without moving either room or starting a probe.
  function refreshDestination(deviceId, current) {
    if (current()) return loadPresetsForSelectedDevice();
    if (deviceId !== selectedDeviceId()) return refreshRemotePresets(deviceId);
  }

  async function withTargets(targets, operation) {
    if (targets.some(id => !id || pendingPresetActions.has(id))) return;
    targets.forEach(id => pendingPresetActions.add(id));
    try {
      await operation();
    } finally {
      targets.forEach(id => pendingPresetActions.delete(id));
    }
  }

  // Only an explicit pre-write refusal permits "nothing changed". A timeout
  // or an inconsistent receipt must still lead to the normal read-back advice.
  async function showSelectionConflict(error, output, current, requestedButton, status) {
    const detail = error?.payload?.detail;
    if (error?.status !== 409 || detail?.error !== "preset_selection_conflict" ||
        detail.radio_write_count !== 0 || detail.local_saved !== false ||
        detail.reconciliation_required !== false || detail.verified !== false ||
        detail.automatic_retry !== false) return false;
    const { button, conflicting_button: other, conflict_scope: scope } = detail;
    if (![button, other].every(n => Number.isInteger(n) && validSlot(n)) || button === other ||
        !["radio", "batch"].includes(scope) ||
        (requestedButton !== undefined && (scope !== "radio" || requestedButton !== button))) return false;
    const message = scope === "radio" ? uiCopy(
      `Dieser Sender liegt schon auf Taste ${other}. Das Radio könnte ihn auf Taste ${button} verschieben. Nichts geändert. Bitte wähle einen anderen Sender.`,
      `This station is already on preset ${other}. The radio could move it to preset ${button}. Nothing changed. Choose a different station.`,
    ) : uiCopy(
      `Für Taste ${other} und ${button} ist derselbe Sender vorgesehen. Nichts geändert. Bitte wähle unterschiedliche Sender.`,
      `Presets ${other} and ${button} would use the same station. Nothing changed. Choose different stations.`,
    );
    output.textContent = message;
    if (status) status.textContent = message;
    showToast(message, "error");
    // The closed intent may advance a revision even though the mapping did
    // not change. Refresh only the visible local cache, never a radio probe.
    if (current()) await loadPresetsForSelectedDevice();
    return true;
  }

  async function saveProfile(event) {
    event.preventDefault();
    const formElement = event.currentTarget;
    const form = new FormData(formElement);
    const slots = [1, 2, 3, 4, 5, 6].map((slot) => ({
      button: slot,
      station_id: document.getElementById(`profile-slot-${slot}`)?.value || null,
      label: stationName(document.getElementById(`profile-slot-${slot}`)?.value || null),
    }));
    const data = { name: form.get("name"), description: form.get("description"), slots };
    setFormBusy(formElement, true);
    try {
      const result = await postJson("/api/preset-profiles", data);
      document.getElementById("preset-result").textContent = JSON.stringify(result, null, 2);
      formElement?.reset?.();
      state.presetProfiles = await getJson("/api/preset-profiles");
      renderPresetProfiles();
    } catch (error) {
      showApiError(error, uiCopy("Profil nicht bestätigt.", "Profile not confirmed."));
    } finally {
      setFormBusy(formElement, false);
    }
  }

  async function applyProfile(event) {
    event.preventDefault();
    const element = event.currentTarget;
    const form = new FormData(element);
    const profileId = form.get("profile_id");
    const deviceId = form.get("device_id");
    if (!profileId) return;
    const current = bindSelection(deviceId);
    const sameForm = () => element.elements.namedItem("device_id")?.value === deviceId
      && element.elements.namedItem("profile_id")?.value === profileId;
    await withTargets([deviceId], async () => {
      setFormBusy(element, true);
      try {
        const result = await postJson(`/api/preset-profiles/${encodeURIComponent(profileId)}/apply/${encodeURIComponent(deviceId)}`, {
          dry_run: false, memory_checked: true,
        });
        if (!sameForm()) return;
        document.getElementById("preset-result").textContent = JSON.stringify(result, null, 2);
        await refreshDestination(deviceId, current);
      } catch (error) {
        if (!sameForm() || await showSelectionConflict(error, document.getElementById("preset-result"), current)) return;
        showApiError(error, "Preset konnte nicht bestätigt werden");
      } finally {
        setFormBusy(element, false);
      }
    });
  }

  async function clone(event) {
    event.preventDefault();
    const element = event.currentTarget;
    if (element.querySelector('button[type="submit"]')?.disabled) return;
    const payload = Object.fromEntries(new FormData(element).entries());
    const targets = [payload.source_device_id, payload.target_device_id];
    const output = document.getElementById("preset-clone-output");
    if (!targets[0] || !targets[1] || targets[0].toUpperCase() === targets[1].toUpperCase()) {
      output.textContent = uiCopy(
        "Bitte zwei verschiedene Radios als Quelle und Ziel wählen.", "Select two different radios as source and destination.");
      return;
    }
    const current = bindSelection(payload.target_device_id);
    const pair = copySelection;
    const sameForm = () => pair === copySelection
      && element.elements.namedItem("target_device_id")?.value === payload.target_device_id
      && element.elements.namedItem("source_device_id")?.value === payload.source_device_id;
    const unconfirmed = uiCopy("Kopie nicht bestätigt. Bitte Presets am Zielradio prüfen.",
      "Copy not confirmed. Check the presets on the destination radio.");
    await withTargets(targets, async () => {
      output.textContent = uiCopy("Presets werden kopiert …", "Copying presets…");
      setFormBusy(element, true, output.textContent);
      try {
        const result = await postJson("/api/presets/clone", payload);
        if (!sameForm()) return;
        if (result?.dry_run === false) await refreshDestination(payload.target_device_id, current);
        if (!sameForm()) return;
        const presets = current() ? state.presets : null;
        if (!verifiedCopy(result, payload, presets)) {
          output.textContent = unconfirmed;
          showToast(unconfirmed, "error");
          return;
        }
        const slots = result.buttons.join(", ");
        output.textContent = uiCopy(`Kopiert und am Zielradio geprüft: ${slots}.`,
          `Copied and verified on the destination radio: ${slots}.`);
        markRiskPanels();
      } catch (error) {
        if (!sameForm() || await showSelectionConflict(error, output, current)) return;
        output.textContent = unconfirmed;
        showApiError(error, unconfirmed);
      } finally {
        setFormBusy(element, false);
      }
    });
  }

  async function download(event) {
    const deviceId = selectedDeviceId();
    const current = bindSelection(deviceId);
    const button = event.currentTarget;
    await withTargets([deviceId], async () => {
      button.disabled = true;
      try {
        const result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/presets/download`, { dry_run: false });
        if (!current()) return;
        document.getElementById("preset-result").textContent = JSON.stringify(result, null, 2);
        if (!result.dry_run) await loadPresetsForSelectedDevice();
      } catch (error) {
        if (current()) showApiError(error, "Preset konnte nicht bestätigt werden");
      } finally {
        button.disabled = false;
      }
    });
  }

  async function saveSlot(event) {
    event.preventDefault();
    const formElement = event.currentTarget;
    if (formElement.querySelector('button[type="submit"]')?.disabled) return;
    const data = Object.fromEntries(new FormData(formElement).entries());
    const deviceId = data.device_id;
    const stationId = Number(data.station_id);
    const revision = draft;
    const current = bindSelection(deviceId);
    const sameDraft = () => current() && revision === draft
      && formElement.elements.button.value === data.button
      && formElement.elements.station_id.value === data.station_id;
    if (!current() || !validSlot(data.button) || !Number.isSafeInteger(stationId) || stationId <= 0) return;
    await withTargets([deviceId], async () => {
      const output = document.getElementById("preset-result");
      const status = document.getElementById("preset-form-status");
      setFormBusy(formElement, true, uiCopy("Preset wird gespeichert …", "Saving preset…"));
      output.textContent = uiCopy(`Preset ${data.button} wird übertragen und anschließend vom Radio gelesen …`,
        `Saving preset ${data.button} and reading it back from the radio…`);
      if (status) status.textContent = output.textContent;
      try {
        const result = await postJson(`/api/presets/${encodeURIComponent(deviceId)}/${data.button}`,
          { station_id: stationId, dry_run: false, memory_checked: true });
        if (!current()) return;
        await loadPresetsForSelectedDevice();
        if (!sameDraft()) return;
        const preview = result?.dry_run === true && result.verified !== true &&
          result.device_id === deviceId && result.button === Number(data.button);
        if (!preview && (state.presetOwner !== deviceId ||
            !verifiedSlot(result, deviceId, Number(data.button), stationId, state.presets))) {
          throw new Error(uiCopy("Preset nicht bestätigt. Bitte erneut einlesen.", "Preset could not be verified. Read the radio again."));
        }
        output.textContent = preview
          ? uiCopy(`Vorschau für Preset ${result.button}. Nichts gespeichert.`, `Preview for preset ${result.button}. Nothing saved.`)
          : uiCopy(`Preset ${result.button} gespeichert und am Radio überprüft.`, `Preset ${result.button} saved and verified on the radio.`);
        if (status) status.textContent = output.textContent;
        showToast(output.textContent);
      } catch (error) {
        if (!sameDraft()) return;
        if (await showSelectionConflict(error, output, current, Number(data.button), status)) return;
        const advice = `Preset ${data.button}: ` + uiCopy("Speichern nicht bestätigt. Bitte Presets vom Radio neu laden, bevor du es erneut versuchst.",
          "Save not confirmed. Reload the radio presets before trying again.");
        output.textContent = advice + "\n" + error.message;
        if (status) status.textContent = advice;
        showApiError(error, advice);
      } finally {
        setFormBusy(formElement, false);
      }
    });
  }

  async function playSlot(play, deviceId, current) {
    const slot = play.dataset.playPresetSlot;
    if (!validSlot(slot)) return;
    play.disabled = true;
    try {
      const safeVolume = stationStartVolume(deviceId);
      const payload = { key: `PRESET_${slot}` };
      if (safeVolume !== null) payload.safe_volume = safeVolume;
      const result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/key`, payload);
      if (!current()) return;
      checkedCommand(deviceId, result, {key: payload.key, ceiling: safeVolume?.ceiling, exact: safeVolume});
      document.getElementById("preset-result").textContent = JSON.stringify(result, null, 2);
    } catch (error) {
      if (!current()) return;
      const notice = ceilingNotice(error, deviceId, "KEY", state.systemSettings?.web_language, uiCopy);
      if (notice) {
        document.getElementById("preset-result").textContent = notice;
        showToast(notice, "error");
      } else {
        showApiError(error, uiCopy("Presetstart nicht bestätigt.", "Preset start not confirmed."));
      }
      return;
    } finally {
      play.disabled = false;
    }
    if (await refreshListening() === false && current()) {
      showToast(uiCopy("Statistik nicht aktualisiert.", "Statistics not refreshed."), "error");
    }
  }

  async function deleteSlot(button, deviceId, current) {
    const { deletePreset: slot, presetRevision } = button.dataset;
    const revision = Number(presetRevision);
    if (!validSlot(slot) || !presetRevision || !Number.isSafeInteger(revision) || revision < 0) return;
    if (!confirm(uiCopy(`Preset ${slot} entfernen?`, `Remove preset ${slot}?`))) return;
    if (!current() || !button.isConnected || state.presetOwner !== deviceId ||
        button.dataset.deletePreset !== slot || button.dataset.presetRevision !== presetRevision) return;
    button.disabled = true;
    clearDraftReceipt();
    try {
      const result = await deleteJson(`/api/presets/${encodeURIComponent(deviceId)}/${slot}?expected_revision=${revision}`);
      if (!current()) return;
      await loadPresetsForSelectedDevice();
      if (!current()) return;
      const verified = verifiedDeletion(result, deviceId, Number(slot), revision, state);
      document.getElementById("preset-result").textContent = verified
        ? `Preset ${slot} wurde auf dem Radio entfernt und per Readback bestätigt.`
        : `Preset ${slot}: Löschstatus konnte nicht bestätigt werden.`;
      if (verified) showToast(uiCopy(`Preset ${slot} wurde entfernt`, `Preset ${slot} removed.`));
      else showToast(uiCopy(`Preset ${slot}: Löschstatus konnte nicht bestätigt werden.`,
        `Preset ${slot}: removal not confirmed.`), "error");
    } catch (error) {
      if (!current()) return;
      document.getElementById("preset-result").textContent = `Löschen fehlgeschlagen: ${error.message}`;
      showApiError(error, `Preset ${slot} konnte nicht sicher entfernt werden`);
    } finally {
      button.disabled = false;
    }
  }

  async function slotClick(event) {
    const deviceId = selectedDeviceId();
    if (!deviceId || state.presetOwner !== deviceId) return;
    const current = bindSelection(deviceId);
    const play = event.target.closest("[data-play-preset-slot]");
    const button = play || event.target.closest("[data-delete-preset]");
    if (!button || !button.isConnected || button.disabled) return;
    await withTargets([deviceId], () => play
      ? playSlot(button, deviceId, current)
      : deleteSlot(button, deviceId, current));
  }

  return { saveProfile, applyProfile, clone, download, saveSlot, slotClick };
}
