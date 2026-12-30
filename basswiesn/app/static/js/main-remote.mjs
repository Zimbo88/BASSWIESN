import * as controlsModule from "./control-state.mjs";

// The full-page remote owns only its current readback. The standalone remote
// uses the same command verification and uncertainty barrier in control-state.
export function mountMainRemote({
  devices, catalogue, isLeaving, suggestedStartVolume, isGerman, stationStartVolume, refreshReachability,
  uiCopy, text, getJson, postJson, requireReadFor,
}) {
  const selectedDeviceId = () => document.getElementById("key-device-select").value;
  const controlsState = { busy: false, volume: null, deviceId: "", binding: "", playback: null };
  let controlsSelectionRevision = 0;
  const startPreference = controlsModule.installStartVolume({
    current: selectedDeviceId,
    toggle: document.getElementById("key-safe-volume-enabled"),
    field: document.getElementById("key-safe-volume-field"),
    input: document.getElementById("key-safe-volume"),
    suggested: suggestedStartVolume,
    isGerman,
  });
  const syncEveningLimit = controlsModule.installEveningLimit(
    document.getElementById("key-safe-volume-field"),
    selectedDeviceId,
    () => document.body.classList.contains("lab-mode"),
    isGerman
  );
  controlsState.binding = controlsBinding();
  const controlsCoordinator = controlsModule.createControlState({
    selectedDeviceId,
    allowed: id => !isLeaving() && Boolean(devices().find(item => item.device_id === id && !item.protected)),
    readState: (id, options) => getJson(`/api/devices/${encodeURIComponent(id)}/remote-state`, { ...options, cache: "no-store" }),
    watch: controlsModule.watchRemoteChanges,
    commit: renderControlsOutcome,
  });

  function controlsBinding() {
    const target = selectedDeviceId();
    const item = devices().find(d => d.device_id === target);
    return controlsModule.controlBinding(item) ?? "";
  }

  // The preset editor and the remote can be in different rooms. Share its
  // local snapshot when possible, but never move the editor to follow us.
  let presetTarget = "";
  let presetRows = [];
  let presetRead;
  let editor = {};
  let stationSource, remoteStations;
  function renderPresetLabels() {
    const target = selectedDeviceId();
    const { presetOwner, presets, stations, presetStatus } = catalogue();
    // A language change redraws the grid but must not restore older data
    // from the editor. Only a new catalogue snapshot supersedes a refresh.
    if (stationSource !== stations) stationSource = remoteStations = stations;
    if (editor.owner !== presetOwner || editor.source !== presets) {
      editor = { owner: presetOwner, source: presets, rows: presets };
      if (target === presetOwner) presetRead?.abort();
    }
    if (target !== presetTarget) {
      presetTarget = target;
      presetRows = [];
    }
    if (target === presetOwner) presetRows = editor.rows;
    const names = controlsModule.presetNames(target, presetRows, remoteStations, presetStatus);
    for (const button of document.querySelectorAll("#key-command-grid .remote-preset")) {
      const slot = Number(button.dataset.keyCommand.slice("PRESET_".length));
      const label = names.get(slot) || `Preset ${slot}`;
      button.dataset.authoredCopy = "";
      button.title = label;
      button.querySelector("small").textContent = label;
    }
  }

  async function readPresets(reloadStations = false) {
    const target = selectedDeviceId();
    if (!target || (!reloadStations && target === catalogue().presetOwner) ||
        !devices().some(item => item.device_id === target && !item.protected)) return;
    presetRead?.abort();
    presetRead = new AbortController();
    const { signal } = presetRead;
    const options = { signal, cache: "no-store" };
    const source = stationSource;
    const [rows, stations] = await Promise.all([
      getJson(`/api/presets/${encodeURIComponent(target)}`, options).catch(() => []),
      reloadStations ? getJson("/api/stations", options).catch(() => []) : null,
    ]);
    if (signal.aborted || isLeaving() || target !== selectedDeviceId()) return;
    if (reloadStations && source === stationSource) remoteStations = stations;
    if (target === editor.owner) editor.rows = rows;
    presetRows = rows;
    renderPresetLabels();
  }

  function invalidateControlsSelection(targetChanged = false) {
    controlsSelectionRevision += 1;
    presetRead?.abort();
    renderPresetLabels();
    controlsState.binding = controlsBinding();
    const deviceId = selectedDeviceId();
    controlsCoordinator.invalidate(targetChanged ? deviceId : undefined);
    controlsIdle();
    document.getElementById("key-command-output").textContent = "";
    document.getElementById("key-command-status").textContent = "";
    if (targetChanged && deviceId) renderControlsOutcome({kind: "external", deviceId});
    else if (controlsCoordinator.blocked(deviceId)) renderControlsOutcome({kind: "blocked", deviceId});
    updateControlsAvailability();
  }

  function updateControlsAvailability() {
    window.BasswiesnLabels?.refresh();
    const target = selectedDeviceId();
    const unavailable = !devices().some(item => item.device_id === target && !item.protected);
    const blocked = unavailable || controlsCoordinator.blocked(target);
    const panel = document.getElementById("view-controls");
    panel.querySelectorAll("button,input,select").forEach(node => { node.disabled = controlsState.busy; });
    const playback = controlsState.deviceId === target ? controlsState.playback : null;
    panel.querySelectorAll("[data-key-command]").forEach(node => {
      node.disabled = controlsState.busy || blocked || !controlsModule.sourceAllows(node.dataset.keyCommand, playback?.transport);
    });
    controlsModule.renderPlayback(panel, document.getElementById("key-now-playing"), playback, isGerman());
    document.getElementById("controls-multiroom").disabled = controlsState.busy || blocked;
    const slider = document.getElementById("key-volume-slider");
    const missing = controlsState.volume === null || controlsState.deviceId !== target;
    slider.disabled = controlsState.busy || blocked || missing;
    slider.hidden = missing;
    const hint = document.getElementById("key-volume-hint");
    const hints = window.BasswiesnI18n?.volumeHint;
    // An older open page may lack this new tip. That must never interrupt
    // initialization or the controls' existing read-back checks.
    if (hint && hints) {
      hint.hidden = !missing || unavailable || controlsState.busy || !!document.getElementById("key-command-status").textContent;
      hint.textContent = hints[document.documentElement.lang] || hints.en;
    }
    document.getElementById("reload-controls").disabled = unavailable || controlsState.busy;
  }

  function controlsIdle() {
    controlsState.playback = null;
    controlsState.volume = null;
    controlsState.deviceId = "";
    document.getElementById("key-volume-label").textContent = "—";
    document.getElementById("key-volume-slider").disabled = true;
    document.getElementById("key-now-playing").textContent = "";
  }

  function renderControlsReadback(value) {
    refreshReachability(devices().find(device => device.device_id === value.device_id));
    controlsState.deviceId = value.device_id;
    controlsState.playback = { transport: value.transport, selected_preset: value.selected_preset };
    controlsState.volume = value.volume;
    document.getElementById("key-volume-label").textContent = `${value.volume}%`;
    document.getElementById("key-volume-slider").value = value.volume;
    const now = value.now_playing || {};
    const labels = {
      playing: uiCopy("Wiedergabe läuft", "Playing"), paused: uiCopy("Pausiert", "Paused"),
      stopped: uiCopy("Gestoppt", "Stopped"), buffering: uiCopy("Wird gepuffert", "Buffering"),
      standby: "Standby", invalid: uiCopy("Quelle nicht verfügbar", "Source unavailable"),
      unknown: uiCopy("Unbekannt", "Unknown"),
    };
    const status = labels[controlsModule.playbackStatusKey(value)];
    const inputLabel = window.BasswiesnLabels?.display(value.device_id,value.source);
    document.getElementById("key-now-playing").textContent = [status, inputLabel, now.stationName || now.itemName, now.artist, now.track].filter(Boolean).join(" · ");
  }

  function renderControlsOutcome(outcome) {
    if (outcome.readback) renderControlsReadback(outcome.readback);
    else if (outcome.kind !== "blocked") controlsIdle();
    const status = document.getElementById("key-command-status");
    const success = ["read", "observed"].includes(outcome.kind);
    const messages = {
      read: ["Aktueller Zustand zurückgelesen.", "Current state read back."],
      observed: ["Befehl gesendet; aktueller Zustand zurückgelesen.", "Command sent; current state read back."],
      external: ["Der Radiostand kann sich geändert haben. Bitte aktualisieren.", "The radio may have changed. Please refresh."],
      diverged: ["Lautstärke oder Stummschaltung weicht von der Bestätigung ab. Bitte aktualisieren.", "Volume or mute state differs from the confirmation. Please refresh."],
      volume_changed: ["Die Lautstärke wurde anderweitig geändert. Kein Lautstärkebefehl gesendet. Bitte aktualisieren.", "Volume changed elsewhere. No volume command was sent. Refresh before adjusting."],
      audio_locked: ["Wiedergabe gesperrt. Bitte zuerst die Audio-Sicherheitsprüfung im Setup ausführen.", "Playback is locked. Run the audio safety check in Setup before trying again."],
      ceiling_wake: ["Kein Start aus Standby: Das Radio kann beim Aufwachen das Abendlimit überschreiten.", "Start blocked: waking the radio could exceed the evening limit."],
      ceiling_exceeded: ["Abendlimit überschritten. Lautstärke am Radio prüfen und Zustand neu einlesen.", "Evening limit exceeded. Check the volume on the radio and refresh its state."],
      uncertain: ["Befehl nicht bestätigt; aktueller Zustand gelesen. Nicht erneut senden. Vor weiteren Befehlen Zustand aktualisieren.", "Command not confirmed; current state read. Do not resend. Refresh state before further commands."],
      blocked: ["Vor weiteren Befehlen Zustand aktualisieren. Der letzte Befehl wird nicht wiederholt.", "Refresh state before further commands. The last command will not be repeated."],
      readback_failed: ["Befehl möglicherweise ausgeführt, Rücklesen fehlgeschlagen. Nicht erneut senden; Zustand aktualisieren.", "Command may have executed, readback failed. Do not resend; refresh state."],
      read_failed: ["Zustand nicht bestätigt. Details aufklappen und Zustand erneut lesen.", "State not confirmed. Expand details and read the state again."],
    };
    status.textContent = uiCopy(...messages[outcome.kind]);
    const note = controlsModule.smartVolumeNote(outcome, isGerman());
    if (note) status.append(" " + note);
    status.className = `friendly-status ${success ? "is-ok" : "is-error"}`;
    // Text, never HTML. Error objects stringify to {} unless explicitly rendered.
    document.getElementById("key-command-output").textContent = JSON.stringify({ ...outcome,
      error: outcome.error === undefined ? undefined : String(outcome.error),
      actionError: outcome.actionError === undefined ? undefined : String(outcome.actionError),
    }, null, 2);
    if (outcome.kind === "external") updateControlsAvailability();
  }

  async function runControls(action) {
    if (controlsState.busy) return;
    const deviceId = selectedDeviceId();
    if (!deviceId || !devices().some(item => item.device_id === deviceId && !item.protected) || isLeaving()) return;
    // A native form restoration can change the select without dispatching
    // change. Never send a command for a different room than the visible tile.
    const selected = document.querySelector('#key-command-form [data-radio-value][aria-pressed="true"]');
    if (action && selected?.dataset.radioValue !== deviceId) {
      document.getElementById("key-device-select").value = selected?.dataset.radioValue ?? "";
      invalidateControlsSelection(true);
      return;
    }
    const revision = controlsSelectionRevision;
    // Lock before yielding: simultaneous clicks cannot queue two commands.
    controlsState.busy = true;
    updateControlsAvailability();
    const status = document.getElementById("key-command-status");
    status.textContent = uiCopy("Bitte warten …", "Please wait …");
    status.className = "friendly-status is-working";
    try {
      // A room-picker update in this event must invalidate the captured target.
      await Promise.resolve();
      if (controlsSelectionRevision === revision) await controlsCoordinator.run(deviceId, action);
    } catch (error) {
      if (controlsSelectionRevision === revision && !isLeaving()) renderControlsOutcome({kind: "read_failed", deviceId, error});
    } finally {
      controlsState.busy = false;
      updateControlsAvailability();
    }
  }

  async function sendKeyCommand(key) {
    if (!key || controlsState.busy) return;
    const deviceId = selectedDeviceId();
    if (!controlsModule.sourceAllows(key, controlsState.deviceId === deviceId ? controlsState.playback?.transport : null)) return;
    const device = devices().find(item => item.device_id === deviceId);
    if (!device || device.protected || controlsCoordinator.blocked(deviceId)) return;
    const revision = controlsSelectionRevision;
    // Local validation did not send a command. Do not mark the radio uncertain
    // or request a readback for an input that never left this browser.
    let safe = null;
    try {
      if (controlsModule.startsPlayback(key)) {
        safe = key.startsWith("PRESET_") ? stationStartVolume(deviceId) : startPreference.exact(deviceId);
      }
      if (key === "POWER") {
        if (!window.confirm(uiCopy("Ein / Standby senden: ", "Send on / standby: ") + text(device?.name, deviceId) + "?")) return;
        // Another tab can change this radio's start level during the dialog.
        if (safe !== startPreference.exact(deviceId)) throw new Error(uiCopy(
          "Startlautstärke geändert. Bitte erneut prüfen.", "Start volume changed. Review it before starting."));
      }
    } catch (error) {
      const status = document.getElementById("key-command-status");
      const ceiling = error.message === "invalid_evening_limit";
      status.textContent = ceiling ? uiCopy("Bitte das Abendlimit neu wählen.", "Please choose the evening limit again.") : error.message;
      status.className = "friendly-status is-error";
      document.getElementById(ceiling ? "key-safe-volume-field-ceiling" : "key-safe-volume")?.focus();
      return;
    }
    if (revision !== controlsSelectionRevision || deviceId !== selectedDeviceId()) return;
    await runControls(async (target) => {
      const payload = {key, trigger: "webui"};
      if (key === "POWER") payload.confirmation = "YES";
      if (safe !== null) payload.safe_volume = safe;
      const result = await postJson(`/api/devices/${encodeURIComponent(target)}/key`, payload);
      return controlsModule.checkedCommand(target, result, { key, ceiling: safe?.ceiling, exact: safe });
    });
    // The backend's observed playback lifecycle owns session history. In
    // particular PLAY_PAUSE is not proof that a session was stopped.
  }

  document.getElementById("view-controls")?.addEventListener("click", event => {
    const button = event.target.closest("[data-key-command]");
    if (button) sendKeyCommand(button.dataset.keyCommand);
  });
  document.getElementById("key-volume-slider")?.addEventListener("change", event => {
    const value = Number(event.currentTarget.value);
    if (controlsState.volume === null || controlsState.deviceId !== selectedDeviceId()) return;
    const body = controlsModule.volumeRequest(value, controlsState.volume);
    runControls(async target => {
      const result = await postJson(`/api/devices/${encodeURIComponent(target)}/settings/volume`, body);
      return controlsModule.checkedCommand(target, result, { volume: value });
    });
  });
  function refresh(reloadStations = false) {
    if (!controlsState.busy && !isLeaving()) void readPresets(reloadStations);
    return runControls();
  }
  document.getElementById("reload-controls")?.addEventListener("click", () => refresh(true));

  // A catalog refresh can remove a room before the controller is imported.
  // Never unlock a replacement just because the panel is finally ready.
  renderPresetLabels();
  for (const id of requireReadFor) controlsCoordinator.invalidate(id);
  if (requireReadFor.has(selectedDeviceId())) renderControlsOutcome({kind: "external", deviceId: selectedDeviceId()});
  else updateControlsAvailability();

  return {
    startPreference, syncEveningLimit, sendKeyCommand,
    invalidate: invalidateControlsSelection,
    updateAvailability: updateControlsAvailability,
    bindingChanged: () => controlsState.binding !== controlsBinding(),
    syncReachability(previous) {
      if (previous.device_id === selectedDeviceId() && controlsState.binding === controlsModule.controlBinding(previous))
        controlsState.binding = controlsBinding();
    },
    isBusy: () => controlsState.busy,
    refresh, renderPresetLabels, refreshOtherRoomPresets: () => readPresets(),
    zoneChanged(ids) {
      controlsCoordinator.announceChanges(ids);
      // The first read for a newly selected member may still be in flight.
      // It predates the group result even if nothing is displayed yet.
      if (ids.includes(selectedDeviceId())) invalidateControlsSelection(true);
    },
  };
}
