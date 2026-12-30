import { checkedCommand, smartVolumeNote } from "./control-state.mjs";
import { ceilingNotice } from "./ceiling-rejection.mjs";
import { dlnaStartMessage, dlnaStartRejection } from "./dlna-start.mjs";

// A form, a table row and a room shortcut share one device-scoped start
// transaction. Stale completions never replace feedback for another choice.
export function createStationStart({
  document, state, uiCopy, text, selectedDeviceId, pendingStationActions,
  stationPreview, stationStartVolume, showToast, postJson, confirm, refreshReachability,
}) {
  let stationResultGeneration = 0;

  function syncStationActionLabels() {
    if (!document.body.classList.contains("lab-mode") && stationPreview.checked) {
      stationPreview.checked = false;
      invalidateStationResult();
    }
    const preview = stationPreview.checked;
    document.querySelector('#station-play-form [type="submit"]').textContent = preview
      ? uiCopy("Vorschau anzeigen", "Show preview") : uiCopy("Am Radio abspielen", "Play on radio");
    for (const button of document.querySelectorAll("#stations-table [data-play-station]")) {
      button.textContent = preview ? uiCopy("Vorschau", "Preview") : uiCopy("Abspielen", "Play");
    }
  }

  stationPreview.addEventListener("change", () => {
    invalidateStationResult();
    syncStationActionLabels();
  });

  function stationFeedback(message, result = null) {
    const output = document.getElementById("station-play-output");
    output.textContent = message;
    const details = document.getElementById("station-play-details");
    details.open = false;
    details.hidden = !result;
    document.getElementById("station-play-data").textContent = result ? JSON.stringify(result, null, 2) : "";
  }

  function invalidateStationResult() {
    stationResultGeneration += 1;
    stationFeedback("");
  }

  function resetStationStartChoice() {
    invalidateStationResult();
    const volume = document.getElementById("station-play-safe-volume");
    if (volume) volume.value = "";
  }

  document.getElementById("station-play-device")?.addEventListener("change", resetStationStartChoice);
  document.getElementById("station-play-select")?.addEventListener("change", invalidateStationResult);

  function showResult(result, { deviceId, stationId, title, room, dryRun, safeVolume,
    reserve, tuning, offerBoth, feedbackForTarget }) {
    const switched = reserve && !dryRun && result.station_id === reserve.id;
    const stationName = switched ? state.stations.find(item => item.id === reserve.id)?.name : title;
    if ((result?.device_id != null && result.device_id !== deviceId)
        || (result?.station_id != null && !switched && String(result.station_id) !== String(stationId))
        || (dryRun && (result?.device_id !== deviceId || result.dry_run !== true))) {
      throw new Error("station_response_mismatch");
    }
    if (!dryRun && result.verified === true)
      checkedCommand(deviceId, result, {station: String(switched ? reserve.id : stationId), ceiling: safeVolume?.ceiling, exact: safeVolume});
    const message = dryRun
      ? reserve ? uiCopy("Vorschau des Hauptsenders. Streams nicht geprüft.", "Primary preview. No streams checked.")
        : uiCopy("Vorschau erstellt; kein Audio gestartet.", "Preview ready; no audio started.")
      : result.verified === true
        ? tuning ? uiCopy("Radio meldet Wiedergabe. Wirkung der Stream-Optionen nicht bestätigt.", "Radio reports playback. Effect of stream settings not confirmed.")
          : offerBoth ? uiCopy("Radio meldet Wiedergabe. Beide Adressen geprüft; genutzte Variante unbekannt.", "Radio reports playback. Both addresses checked; active variant unknown.")
          : switched ? uiCopy("Radio meldet Wiedergabe des Ersatzstreams.", "Radio reports backup stream playback.")
          : uiCopy("Das Radio meldet Wiedergabe.", "The radio reports playback.")
        : uiCopy("Wiedergabe noch nicht bestätigt. Kein automatischer Wiederholungsversuch.", "Playback is not confirmed yet. No automatic retry.");
    const note = dryRun ? "" : smartVolumeNote({deviceId, result}, state.systemSettings?.web_language === "de");
    const feedback = `${room} · ${text(stationName, uiCopy("Ersatzstream", "Backup stream"))}: ${message}${note ? " " + note : ""}`;
    feedbackForTarget(feedback, result);
    showToast(feedback, dryRun || result.verified === true ? "success" : "warning");
  }

  function showFailure(error, { deviceId, stationId, title, room, dryRun, feedbackForTarget }) {
    const refusal = dlnaStartRejection(error, deviceId, stationId);
    if (refusal) {
      const notice = dlnaStartMessage(refusal, state.systemSettings?.web_language || document.documentElement?.lang);
      const message = `${room} · ${title}: ${notice}`;
      feedbackForTarget(message);
      return showToast(message, "warning");
    }
    if (error.code === "FAVORITE_CHANGED") {
      return feedbackForTarget(uiCopy("Belegung geändert. Bitte neu laden.", "Shortcut changed. Reload the list."));
    }
    if (error.code === "TUNING_UNAVAILABLE") {
      return showToast(uiCopy("Direkten Stream und LAB-Modus prüfen. Kein Startbefehl.",
        "Check the direct stream and LAB mode. No start command sent."), "warning");
    }
    if (error.code === "RESERVE_UNAVAILABLE") {
      return showToast(uiCopy("Keine eindeutige Streamwahl. Sender und Offline-Modus prüfen. Kein Startbefehl.",
        "No clear stream choice. Check stations and offline mode. No start command sent."), "warning");
    }
    if (error.code === "audio_safety_locked") {
      showToast(uiCopy("Wiedergabe gesperrt. Bitte zuerst die Audio-Sicherheitsprüfung im Setup ausführen.", "Playback is locked. Run the audio safety check in Setup before trying again."), "error");
      return;
    }
    const failure = dryRun ? uiCopy("Vorschau nicht verfügbar. Kein Start angefordert.", "Preview unavailable. No start requested.")
      : ceilingNotice(error, deviceId, "STATION", state.systemSettings?.web_language, uiCopy)
        || uiCopy("Senderstart nicht bestätigt. Erst den Radiozustand prüfen.", "Station start not confirmed. Check the radio state first.");
    const note = dryRun ? "" : smartVolumeNote({deviceId, actionError: error}, state.systemSettings?.web_language === "de");
    const message = `${room} · ${title}: ${failure}${note ? " " + note : ""}`;
    feedbackForTarget(message);
    showToast(message, "error");
  }

  async function playStation(stationId, dryRun = true, reserveOption = null, fromForm = false, shortcut = null) {
    const target = () => shortcut ? selectedDeviceId() : document.getElementById("station-play-device")?.value;
    const deviceId = target();
    if (!deviceId || !stationId) {
      return showToast(uiCopy("Bitte Radio und Sender auswählen.", "Select a radio and a station."), "warning");
    }
    if (pendingStationActions.has(deviceId)) {
      return showToast(uiCopy("Der vorherige Senderstart wird noch geprüft. Kein neuer Befehl gesendet.",
        "The previous start is still being checked. No new command sent."), "warning");
    }
    const selector = document.getElementById("station-play-select");
    const selection = selector.value;
    if (fromForm && selection !== String(stationId)) return;
    const generation = ++stationResultGeneration;
    const device = state.devices.find((item) => item.device_id === deviceId);
    const station = state.stations.find((item) => String(item.id) === String(stationId));
    // Table actions can target a different row from the form. Pin the clicked
    // row AND the form context, including a change away and back to the same ID.
    const revision = station?.catalog_revision;
    const current = () => generation === stationResultGeneration && target() === deviceId
      && (shortcut ? shortcut.current() : selector.value === selection)
      && state.stations.find(item => String(item.id) === String(stationId))?.catalog_revision === revision;
    if (shortcut && (!current() || !revision || revision !== shortcut.catalogRevision)) return;
    const feedbackForTarget = shortcut?.feedback || stationFeedback;
    let safeVolume = null;
    try { if (!dryRun) safeVolume = stationStartVolume(deviceId, !shortcut); } catch (error) { return showToast(error.message, "error"); }
    if (safeVolume !== null && safeVolume > 5) return showToast(uiCopy("Für einen Senderstart sind höchstens 5 erlaubt.", "Station start volume cannot exceed 5."), "error");
    const safetyCopy = safeVolume === null ? uiCopy("Lautstärke beibehalten.", "Keep current volume.")
      : safeVolume.ceiling !== undefined ? uiCopy(`Abendlimit: höchstens ${safeVolume.ceiling}, nie erhöhen.`, `Evening limit: at most ${safeVolume.ceiling}, never raise.`)
      : uiCopy(`Startlautstärke: ${safeVolume}.`, `Start volume: ${safeVolume}.`);
    const title = text(station?.name, uiCopy("Diesen Sender", "Station")), room = text(device?.name, deviceId);
    const reserve = reserveOption?.value ? {id:Number(reserveOption.value),
      primary_revision:reserveOption.dataset.primary, reserve_revision:reserveOption.dataset.reserve} : null;
    const offerBoth = reserve && document.getElementById("station-offer-both")?.matches(":checked:enabled");
    const timing = document.getElementById("station-timing"), metadata = document.getElementById("station-metadata");
    const tuning = fromForm && !reserve && document.body.classList.contains("lab-mode")
      && timing && metadata && !timing.disabled && !metadata.disabled
      && (timing.value !== "default" || metadata.value !== "default")
      ? {timing:timing.value, metadata:metadata.value, revision:station?.catalog_revision} : null;
    const clearReserve = () => {
      if (!reserveOption?.isConnected) return;
      reserveOption.parentElement.value = "";
      reserveOption.parentElement.dispatchEvent(new Event("change"));
    };
    const notice = reserve ? (offerBoth
      ? uiCopy(" Beide Streams desselben Programms prüfen und einmal anbieten: ", " Check and offer both streams of the same programme once: ")
      : uiCopy(" Bei HTTP 404/410 stattdessen: ", " On HTTP 404/410 use: ")) + reserveOption.text
      : tuning ? uiCopy(" Einmaliger Stream-Test: ", " One-time stream test: ")
        + timing.selectedOptions[0].text + " · " + metadata.selectedOptions[0].text : "";
    if (!dryRun && !confirm(uiCopy(`${title} auf ${room} starten? `, `Start ${title} on ${room}? `) + safetyCopy + notice)) {
      clearReserve();
      if (tuning) timing.value = metadata.value = "default";
      return;
    }
    // Another tab can change this radio's ceiling while the confirmation
    // dialog is open. Never send a different policy than the one approved.
    if (!dryRun) {
      try {
        if (!current() || JSON.stringify(stationStartVolume(deviceId, !shortcut)) !== JSON.stringify(safeVolume)) {
          return showToast(uiCopy("Radio, Sender oder Lautstärkelimit geändert. Bitte erneut prüfen.",
            "Radio, station or volume limit changed. Review before starting."), "warning");
        }
      } catch (error) { return showToast(error.message, "error"); }
    }
    const body = { dry_run: dryRun, trigger: "webui", trigger_type: "station" };
    if (shortcut) body.room_slot = shortcut.ref;
    if (tuning) {
      if (!current() || !document.body.classList.contains("lab-mode") || !tuning.revision ||
          document.getElementById("station-play-select")?.value !== String(stationId) ||
          timing.value !== tuning.timing || metadata.value !== tuning.metadata) {
        return showToast(uiCopy("Senderwahl erneut prüfen.", "Review station selection."), "warning");
      }
      body.stream_tuning = tuning;
      if (!dryRun) timing.value = metadata.value = "default";
    }
    if (reserve) {
      if (!document.body.classList.contains("lab-mode") || !reserveOption.isConnected ||
          !reserveOption.selected || station?.catalog_revision !== reserve.primary_revision ||
          offerBoth !== document.getElementById("station-offer-both")?.matches(":checked:enabled")) {
        return showToast(uiCopy("Senderwahl erneut prüfen.", "Review station selection."), "warning");
      }
      body.reserve = reserve;
      if (offerBoth) body.offer_both = true;
      if (!dryRun) clearReserve();
    }
    if (!dryRun && safeVolume !== null) body.safe_volume = safeVolume;
    const context = { deviceId, stationId, title, room, dryRun, safeVolume,
      reserve, tuning, offerBoth, feedbackForTarget };
    pendingStationActions.add(deviceId);
    try {
      feedbackForTarget("");
      const result = await postJson(`/api/devices/${encodeURIComponent(deviceId)}/stations/${encodeURIComponent(stationId)}/play`, body);
      if (current()) {
        showResult(result, context);
        const selected = result.selection_verified === true && result.status === "PENDING_READBACK";
        if (!dryRun && result.device_id === deviceId && result.station_id != null && result.dry_run === false &&
            (result.verified === true || selected)) refreshReachability?.(device);
      }
    } catch (error) {
      if (current()) showFailure(error, context);
    } finally {
      pendingStationActions.delete(deviceId);
    }
  }

  return { playStation, syncStationActionLabels, invalidateStationResult, resetStationStartChoice };
}
