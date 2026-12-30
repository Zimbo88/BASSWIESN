import { checkedCommand, controlBinding, verifiedZone } from "./control-state.mjs";

// A saved scenario is only intent. Its preview must cover this exact ordered
// list, volume policy and source before the UI can offer a real start.
export function matchesScenarioPreview(row, preview) {
  return !!row && preview?.id === row.id && preview.dry_run === true && preview.blocked === false
    && Array.isArray(preview.protected_devices) && !preview.protected_devices.length
    && Array.isArray(preview.current_volumes)
    && (!preview.preserve_volumes || JSON.stringify(preview.current_volumes.map(item => item?.device_id))
      === JSON.stringify([row.master_device_id, ...row.member_device_ids]))
    && typeof preview.revision === "string" && /^[0-9a-f]{64}$/.test(preview.revision)
    && preview.scenario === row.name && preview.master_device_id === row.master_device_id
    && JSON.stringify(preview.member_device_ids) === JSON.stringify(row.member_device_ids)
    && preview.station_id === row.station_id && (!row.station_id || !!preview.station)
    && typeof preview.preserve_volumes === "boolean" && preview.preserve_volumes === row.preserve_volumes
    && (preview.preserve_volumes || (preview.volume === (row.volume ?? 5)
      && Number.isInteger(preview.volume) && preview.volume >= 0 && preview.volume <= 100));
}

export function createScenarioActions({
  state, postJson, uiCopy, escapeHtml, deviceName, sceneOutput, render, runZoneChange, isLeaving, confirm,
}) {
  let sceneRevision = 0;
  let checkingScenario = false;

  function discardScenarioPreview(refresh = true) {
    sceneRevision++;
    if (!state.multiroomPendingScenario && !checkingScenario) return;
    checkingScenario = false;
    state.multiroomPendingScenario = null;
    sceneOutput.textContent = uiCopy("Bitte die Szene erneut prüfen.", "Preview the scene again.");
    if (refresh) render();
  }

  function scenarioSelection(id) {
    const row = state.multiroomScenarios.find(item => item.id === id);
    if (!row || !Array.isArray(row.member_device_ids) || !row.member_device_ids.length) return "";
    const ids = [row.master_device_id, ...row.member_device_ids];
    const bindings = ids.map(key => controlBinding(state.devices.find(d => d.device_id === key && !d.protected)));
    return new Set(ids).size === ids.length && bindings.every(Boolean) ? JSON.stringify([row, bindings]) : "";
  }

  function validateSelection() {
    const pending = state.multiroomPendingScenario;
    if (pending && pending.selection !== scenarioSelection(pending.id)) discardScenarioPreview(false);
  }

  function scenarioSummary(preview) {
    const room = id => deviceName(id) + " (" + id + ")";
    const source = preview.station_id ? preview.station + " (#" + preview.station_id + ")"
      : uiCopy("Aktuelle Quelle", "Current source");
    const level = preview.preserve_volumes
      ? uiCopy("Lautstärken beibehalten", "Keep current volumes")
      : uiCopy("Alle Lautstärken auf ", "Set all volumes to ") + preview.volume + "%";
    return [preview.scenario, uiCopy("Hauptradio: ", "Main radio: ") + room(preview.master_device_id),
      uiCopy("Mitglieder: ", "Members: ") + preview.member_device_ids.map(room).join(", "), source, level].join("\n");
  }

  async function startScenario(pending) {
    const {id, revision, preview} = pending;
    let result;
    try {
      result = await postJson("/api/multiroom/scenarios/" + id + "/activate", {confirm:true, revision});
    } catch (error) {
      if (error.status !== 409 || error.code !== "SCENARIO_CHANGED") throw error;
      sceneOutput.textContent = uiCopy("Szene geändert. Kein Start. Bitte die Vorschau neu öffnen.",
        "Scene changed. Nothing started. Open a new preview.");
      return;
    }
    const plan = {...preview, set_start_volumes:false, start_volumes:{}, latency_mode:"SYNC_TO_ZONE"};
    if (result?.activated !== true || result.id !== id || result.revision !== revision
        || !verifiedZone(plan, result.result)) throw new Error("ZONE_READBACK_MISMATCH");
    const notices = [preview.scenario + " · " + uiCopy("Gruppe bestätigt", "Group confirmed")];
    if (preview.station_id) {
      try {
        checkedCommand(preview.master_device_id, result.result.playback, {station:String(preview.station_id)});
      } catch {
        notices.push(uiCopy("Senderstart nicht bestätigt. Bitte Wiedergabe prüfen.", "Station start not confirmed. Check playback."));
      }
    }
    for (const warning of result.result.volume_warnings || []) {
      notices.push(uiCopy("Firmware änderte die Lautstärke: ", "Firmware changed volume: ") +
        warning.device_id + " " + warning.before + " → " + warning.after);
    }
    sceneOutput.innerHTML = '<div class="result-status ' + (notices.length > 1 ? "pending" : "ok")
      + '">' + notices.map(note => "<span>" + escapeHtml(note) + "</span>").join("") + "</div>";
  }

  function activate(id) {
    const pending = state.multiroomPendingScenario;
    // A timeout may happen after a write. Consume the approval even on failure.
    discardScenarioPreview();
    if (!pending || pending.id !== id || pending.selection !== scenarioSelection(id)) return;
    if (!confirm(uiCopy("Diese Szene starten?", "Start this scene?") + "\n" + pending.summary)) return;
    if (pending.selection !== scenarioSelection(id)) return;
    const ids = [pending.preview.master_device_id, ...pending.preview.member_device_ids];
    return runZoneChange(ids, sceneOutput, () => startScenario(pending));
  }

  async function preview(id) {
    discardScenarioPreview();
    const selection = scenarioSelection(id);
    const request = sceneRevision;
    checkingScenario = true;
    sceneOutput.textContent = uiCopy("Szene wird geprüft …", "Checking scene …");
    try {
      const preview = await postJson("/api/multiroom/scenarios/" + id + "/preview", {});
      if (request !== sceneRevision || isLeaving()) return;
      const row = state.multiroomScenarios.find(item => item.id === id);
      if (!selection || selection !== scenarioSelection(id) || !matchesScenarioPreview(row, preview)) {
        sceneOutput.textContent = preview?.blocked
          ? uiCopy("Gruppe blockiert. Auswahl und Geräteschutz prüfen.", "Group blocked. Check selection and device protection.")
          : uiCopy("Szene stimmt nicht mit der Liste überein. Bitte neu laden.", "Scene differs from the list. Reload the page.");
        return;
      }
      const summary = scenarioSummary(preview);
      const levels = preview.current_volumes.map(item => item.name + ": " +
        (Number.isInteger(item.volume) && item.volume >= 0 && item.volume <= 100
          ? item.volume + "%" : uiCopy("unbekannt", "unknown"))).join(", ");
      sceneOutput.innerHTML = '<div class="result-status pending"><strong>' + escapeHtml(summary).replaceAll("\n", "<br>")
        + '</strong><span>' + escapeHtml(levels) + "</span></div>";
      state.multiroomPendingScenario = {id, revision:preview.revision, preview, summary, selection};
      render();
    } catch {
      if (request === sceneRevision) sceneOutput.textContent =
        uiCopy("Vorschau nicht bestätigt. Bitte neu prüfen.", "Preview not confirmed. Check again.");
    } finally {
      if (request === sceneRevision) checkingScenario = false;
    }
  }

  return { discard: discardScenarioPreview, validateSelection, preview, activate };
}
