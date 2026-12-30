/* Standalone remote: explicit actions, readable state, opt-in diagnostics. */
const shell = document.querySelector(".remote-shell");
const deviceId = shell.dataset.deviceId;
const byId = (id) => document.getElementById(id);
const volume = byId("remote-volume");
const safeStartEnabled = byId("remote-safe-start-enabled");
const safeStartField = byId("remote-safe-start-field");
const safeStartVolume = byId("remote-safe-start-volume");
const messages = {
  en: {
    reboots: "Radio restarts",
    home: "Home", loading: "Loading…", refresh: "Refresh", safeStart: "Safe start volume",
    volumeBefore: "Volume before playback", safeHelp: "Off keeps the radio's current volume. On verifies this value before playback.",
    previous: "Previous", next: "Next", playPause: "Play / pause", stop: "Stop", mute: "Mute", power: "Power",
    playStation: "Play station", multiroom: "Play radios together", members: "Choose additional radios",
    multiroomHelp: "Share this radio's current playback. BASSWIESN sends no volume commands; the radio firmware may adjust volumes when grouping.",
    startGroup: "Start group", cancel: "Cancel", details: "Technical details / XML", master: "Main radio",
    empty: "No additional online, unprotected radios are available.", noStations: "No stations saved",
    noState: "Playback state unavailable", failed: "Action or readback failed. See technical details.",
    external: "The radio may have changed. Please refresh.",
    unavailable: "This radio is missing or protected. Refresh when it is available again.",
    diverged: "Volume or mute state differs from the confirmation. Please refresh.",
    volumeChanged: "Volume changed elsewhere. No volume command was sent. Refresh before adjusting.",
    audioLocked: "Playback is locked. Run the audio safety check in Setup before trying again.",
    ceilingWake: "Start blocked: waking the radio could exceed the evening limit.",
    ceilingExceeded: "Evening limit exceeded. Check the volume on the radio and refresh its state.",
    uncertain: "Command not confirmed. Do not send it again. Refresh the radio state first.",
    sent: "Command sent; current state has been read back.", groupOK: "Group confirmed by every selected radio.",
    volumeWarning: "The firmware changed one or more volumes. Review technical details before continuing.",
    confirmGroup: "Share the current playback with these radios? The radio firmware may change participant volumes when joining; this does not guarantee a volume limit.", unverified: "Group not confirmed by every selected radio.",
    groupSafetyUnavailable: "Group not started: the enabled safe start volume cannot yet be guaranteed during grouping. Radio firmware may restore a louder volume. No group command was sent.",
    playing: "Playing", paused: "Paused", stopped: "Stopped", buffering: "Buffering", standby: "Standby",
    unknown: "Unknown", invalid: "Source unavailable", volume: "Volume", station: "Station", preset: "Preset",
    displayHeading: "Radio display", displayFields: "Fields and order",
    metadataNotRequested: "Song collection is off for this layout.",
    metadataNotObserved: "No stored song observation yet. Data is collected during BASSWIESN internet-radio playback.",
    metadataStale: "Stored station data has expired. Old song titles are not reused.",
    metadataUnavailable: "The last stream check returned no usable metadata. Playback can still work.",
    metadataSong: "Last station observation: artist and title available. This is not a live display check.",
    metadataInformation: "Last station observation: station information only, no separate artist/title.",
    metadataNoSong: "Last station observation: no song information. Missing fields are skipped.",
    displayHelp: "Choose the fields and their order on the radio. Missing station data is skipped; it is never invented.",
    displayStation: "Station name", displayArtist: "Artist", displayTitle: "Song title", displayClock: "Time", displayOther: "Other station information",
    displayUp: "Move up", displayDown: "Move down", displaySave: "Save display",
    displayPreview: "Example preview (not live data)", displayEmpty: "No additional title text. The radio may still show its native station header.",
    exampleStation: "Example Station", exampleArtist: "Example Artist", exampleTitle: "Example Song", exampleOther: "Station information",
    clockSaved: "Display preference saved. It takes effect with the next metadata update; no playback restart is needed.",
    clockUnavailable: "The display preference could not be loaded. Playback controls remain available.",
    metadataHelp: "For BASSWIESN internet radio only. Selected fields share the title line; the radio controls its native station header, font and scrolling. Long fields are shortened. No source, preset or volume changes. Checks for artist and title are at least {seconds} seconds apart per stream.",
    reconnect: "Reconnect live radio after stream end",
    reconnectHelp: "Opt in, then start a station. Reconnect only after confirmed unexpected stream end, never from standby or in a group. No volume commands.",
    reconnectSaved: "Reconnect preference saved. Applies to the next manually started internet-radio session.",
    reconnectUnavailable: "Reconnect setting unknown. Refresh the saved status before making changes.",
    reconnectRefresh: "Refresh saved reconnect status",
    reconnectOff: "Automatic reconnect is off.",
    reconnectIdle: "Waiting for a new station start.",
    reconnectArmed: "Monitoring this session for a stream end.",
    reconnectBuffer: "Waiting for the radio to finish buffering.",
    reconnectPending: "Stream ended. Checking whether reconnect is allowed.",
    reconnectAttempted: "Reconnect in progress. Waiting for confirmation.",
    reconnectExpired: "Confirmation timed out. Check the radio before restarting.",
    reconnectCancelled: "Monitoring stopped for this session.",
    reconnectFinished: "Reconnect check finished.",
    reconnectCooldown: "Last decision: skipped to avoid repeated starts.",
    reconnectSkipped: "No reconnect attempt was made for this session.",
    reconnectPrevious: "Last attempt (previous session)",
    reconnectLast: "Last attempt",
    reconnectVerified: "The radio reported playback then. This does not confirm current sound.",
    reconnectStandby: "The radio reported standby.",
    reconnectInterrupted: "Check interrupted. Outcome unknown.",
    reconnectDiverged: "Radio settings differed on readback.",
    reconnectUnconfirmed: "Playback was not confirmed.",
    reconnectReview: "Check the radio before trying again.",
    groupVolumes: "Group volume readback", unchanged: "unchanged", changedByFirmware: "changed by firmware",
  },
  de: {
    reboots: "Radios neu starten",
    home: "Startseite", loading: "Wird geladen…", refresh: "Aktualisieren", safeStart: "Sichere Startlautstärke",
    volumeBefore: "Lautstärke vor der Wiedergabe", safeHelp: "Aus lässt die aktuelle Radiolautstärke unverändert. Ein setzt und prüft diesen Wert vor der Wiedergabe.",
    previous: "Zurück", next: "Weiter", playPause: "Wiedergabe / Pause", stop: "Stopp", mute: "Stumm", power: "Ein / Standby",
    playStation: "Sender abspielen", multiroom: "Radios gemeinsam abspielen", members: "Weitere Radios auswählen",
    multiroomHelp: "Die aktuelle Wiedergabe dieses Radios teilen. BASSWIESN sendet keine Lautstärkebefehle; die Radio-Firmware kann beim Gruppieren Lautstärken anpassen.",
    startGroup: "Gruppe starten", cancel: "Abbrechen", details: "Technische Details / XML", master: "Hauptradio",
    empty: "Keine weiteren erreichbaren, ungeschützten Radios verfügbar.", noStations: "Keine Sender gespeichert",
    noState: "Wiedergabestatus nicht verfügbar", failed: "Aktion oder Rückprüfung fehlgeschlagen. Siehe technische Details.",
    external: "Der Radiostand kann sich geändert haben. Bitte aktualisieren.",
    unavailable: "Dieses Radio fehlt oder ist geschützt. Aktualisiere, sobald es wieder verfügbar ist.",
    diverged: "Lautstärke oder Stummschaltung weicht von der Bestätigung ab. Bitte aktualisieren.",
    volumeChanged: "Die Lautstärke wurde anderweitig geändert. Kein Lautstärkebefehl gesendet. Bitte aktualisieren.",
    audioLocked: "Wiedergabe gesperrt. Bitte zuerst die Audio-Sicherheitsprüfung im Setup ausführen.",
    ceilingWake: "Kein Start aus Standby: Das Radio kann beim Aufwachen das Abendlimit überschreiten.",
    ceilingExceeded: "Abendlimit überschritten. Lautstärke am Radio prüfen und Zustand neu einlesen.",
    uncertain: "Befehl nicht bestätigt. Nicht erneut senden. Bitte zuerst den Radiostand aktualisieren.",
    sent: "Befehl gesendet; aktueller Zustand zurückgelesen.", groupOK: "Gruppe von allen ausgewählten Radios bestätigt.",
    volumeWarning: "Die Firmware hat mindestens eine Lautstärke verändert. Vor dem Fortfahren technische Details prüfen.",
    confirmGroup: "Die aktuelle Wiedergabe mit diesen Radios teilen? Beim Beitritt kann die Radio-Firmware Teilnehmerlautstärken ändern; eine Lautstärkegrenze ist damit nicht garantiert.", unverified: "Gruppe nicht von allen ausgewählten Radios bestätigt.",
    groupSafetyUnavailable: "Gruppe nicht gestartet: Die eingeschaltete sichere Startlautstärke kann beim Gruppieren noch nicht garantiert werden. Die Radio-Firmware kann einen lauteren Wert wiederherstellen. Es wurde kein Gruppenbefehl gesendet.",
    playing: "Wiedergabe läuft", paused: "Pausiert", stopped: "Gestoppt", buffering: "Wird gepuffert", standby: "Standby",
    unknown: "Unbekannt", invalid: "Quelle nicht verfügbar", volume: "Lautstärke", station: "Sender", preset: "Preset",
    displayHeading: "Radioanzeige", displayFields: "Angaben und Reihenfolge",
    metadataNotRequested: "Für diese Anzeige ist das Sammeln von Songdaten aus.",
    metadataNotObserved: "Noch keine gespeicherte Songbeobachtung. Daten werden während der BASSWIESN-Internetradio-Wiedergabe gesammelt.",
    metadataStale: "Die gespeicherten Senderdaten sind veraltet. Alte Songtitel werden nicht wiederverwendet.",
    metadataUnavailable: "Die letzte Streamprüfung lieferte keine nutzbaren Metadaten. Die Wiedergabe kann trotzdem funktionieren.",
    metadataSong: "Letzte Senderbeobachtung: Interpret und Titel vorhanden. Das ist keine Live-Prüfung des Displays.",
    metadataInformation: "Letzte Senderbeobachtung: nur Senderinformationen, kein getrennter Interpret und Titel.",
    metadataNoSong: "Letzte Senderbeobachtung: keine Songdaten. Fehlende Angaben werden ausgelassen.",
    displayHelp: "Wähle die Angaben und ihre Reihenfolge auf dem Radio. Fehlende Senderdaten werden ausgelassen und nicht erfunden.",
    displayStation: "Sendername", displayArtist: "Interpret", displayTitle: "Songtitel", displayClock: "Uhrzeit", displayOther: "Sonstige Senderinformationen",
    displayUp: "Nach oben", displayDown: "Nach unten", displaySave: "Anzeige speichern",
    displayPreview: "Beispielvorschau (keine Live-Daten)", displayEmpty: "Kein zusätzlicher Titeltext. Die eingebaute Senderzeile kann weiterhin sichtbar sein.",
    exampleStation: "Beispielsender", exampleArtist: "Beispielinterpret", exampleTitle: "Beispieltitel", exampleOther: "Senderhinweis",
    clockSaved: "Anzeigeeinstellung gespeichert. Sie gilt ab der nächsten Metadatenaktualisierung; kein Wiedergabeneustart nötig.",
    clockUnavailable: "Die Anzeigeeinstellung konnte nicht geladen werden. Die Fernbedienung bleibt verfügbar.",
    metadataHelp: "Nur für BASSWIESN-Internetradio. Ausgewählte Angaben stehen gemeinsam in der Titelzeile; die eingebaute Senderzeile, Schrift und Laufschrift bestimmt das Radio. Lange Angaben werden gekürzt. Keine Sender-, Preset- oder Lautstärkeänderung. Zwischen zwei Abfragen von Interpret und Titel liegen pro Stream mindestens {seconds} Sekunden.",
    reconnect: "Live-Radio nach Streamende neu verbinden",
    reconnectHelp: "Einschalten, dann einen Sender starten. Neuverbindung nur nach bestätigtem unerwartetem Streamende, nie aus Standby oder in einer Gruppe. Keine Lautstärkebefehle.",
    reconnectSaved: "Neuverbindungseinstellung gespeichert. Sie gilt für die nächste manuell gestartete Internetradio-Sitzung.",
    reconnectUnavailable: "Einstellung unbekannt. Vor Änderungen den gespeicherten Status aktualisieren.",
    reconnectRefresh: "Gespeicherten Verbindungsstatus aktualisieren",
    reconnectOff: "Automatische Neuverbindung ist aus.",
    reconnectIdle: "Wartet auf den nächsten Senderstart.",
    reconnectArmed: "Diese Sitzung wird auf ein Streamende überwacht.",
    reconnectBuffer: "Wartet, bis das Radio wieder genug Daten gepuffert hat.",
    reconnectPending: "Stream beendet. Voraussetzungen für eine Neuverbindung werden geprüft.",
    reconnectAttempted: "Neuverbindung läuft. Bestätigung steht noch aus.",
    reconnectExpired: "Prüffrist abgelaufen. Vor einem Neustart den Radiostatus prüfen.",
    reconnectCancelled: "Überwachung für diese Sitzung beendet.",
    reconnectFinished: "Prüfung der Neuverbindung abgeschlossen.",
    reconnectCooldown: "Kein erneuter Start während der Wartezeit.",
    reconnectSkipped: "In dieser Sitzung gab es keinen Verbindungsversuch.",
    reconnectPrevious: "Letzter Versuch (frühere Sitzung)",
    reconnectLast: "Letzter Versuch",
    reconnectVerified: "Das Radio meldete damals Wiedergabe. Das bestätigt keinen aktuellen Ton.",
    reconnectStandby: "Das Radio meldete Standby.",
    reconnectInterrupted: "Prüfung abgebrochen. Ergebnis unklar.",
    reconnectDiverged: "Die rückgelesenen Radioeinstellungen wichen ab.",
    reconnectUnconfirmed: "Wiedergabe wurde nicht bestätigt.",
    reconnectReview: "Vor einem neuen Versuch den Radiostatus prüfen.",
    groupVolumes: "Zurückgelesene Gruppenlautstärken", unchanged: "unverändert", changedByFirmware: "von der Firmware geändert",
  },
};
let language = "en";
let devices = [];
let busy = false;
let leaving = false;
let pageRevision = 0;
let coordinator;
let controlsModule;
let eveningLab = false;
let confirmedVolume = null;
let startPreference;
let currentTransport;
let reconnectPreference = null;
let reconnectRefresh = null;
let displayPreference = null;
let displayDraft = null;
let nativePanel;
const displayFieldOrder = ["station", "artist", "title", "clock", "other"];
const displayLabels = { station: "displayStation", artist: "displayArtist", title: "displayTitle", clock: "displayClock", other: "displayOther" };
function displayPayload() {
  return { mode: "CUSTOM", fields: displayDraft.field_order.filter((field) => displayDraft.fields.includes(field)), field_order: [...displayDraft.field_order] };
}
const t = (key) => window.BasswiesnI18n.scoped(messages)[key];
const path = (suffix) => `/api/devices/${encodeURIComponent(deviceId)}/${suffix}`;
function details(value) { byId("remote-output").textContent = typeof value === "string" ? value : JSON.stringify(value, null, 2); }
function message(key) { byId("remote-message").textContent = key ? t(key) : ""; }
function localize() {
  byId("remote-reboots").href = `/reboots?device=${encodeURIComponent(deviceId)}`;
  document.documentElement.lang = language;
  document.querySelectorAll("[data-remote-text]").forEach((node) => { node.textContent = t(node.dataset.remoteText); });
  volume.setAttribute("aria-label", t("volume"));
  byId("remote-station").setAttribute("aria-label", t("station"));
  byId("remote-volume-readback").setAttribute("aria-label", t("groupVolumes"));
}
async function request(url, body, method = "POST", signal) {
  const response = await (window.BasswiesnAuth?.fetch || window.fetch)(url, body === undefined ? { cache: "no-store", signal } : {
    method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const result = await response.json().catch(() => ({ error: "invalid_server_response" }));
  if (!response.ok) {
    const error = new Error(`HTTP ${response.status}`);
    error.status = response.status;
    error.detail = result;
    throw error;
  }
  return result;
}
function setVolumeLabel() { byId("remote-volume-label").textContent = confirmedVolume !== null ? `${volume.value}%` : "—"; }
function confirmVolume(value) {
  confirmedVolume = value;
  if (value !== null) volume.value = value;
  setVolumeLabel();
}
function targetAllowed() {
  return !leaving && devices.some(d => d.device_id === deviceId && !d.protected);
}
function canControl() {
  return targetAllowed() && confirmedVolume !== null && coordinator && !coordinator.blocked(deviceId);
}
function updateControls() {
  shell.querySelectorAll("button").forEach((node) => { node.disabled = busy; });
  safeStartEnabled.disabled = safeStartVolume.disabled = !startPreference;
  const blocked = busy || !canControl();
  volume.disabled = blocked;
  shell.querySelectorAll("[data-key],[data-preset],#remote-play-station,#remote-multiroom-open")
    .forEach(node => { node.disabled = blocked || !controlsModule.sourceAllows(node.dataset.key, currentTransport); });
  updateReconnectControls();
  nativePanel?.sync(busy);
  byId("remote-display-fields").disabled = busy || !targetAllowed() || displayDraft === null;
  byId("remote-display-save").disabled = busy || !targetAllowed() || displayDraft === null || displayPreference === null || (
    JSON.stringify(displayPayload()) === JSON.stringify({ mode: "CUSTOM", fields: displayPreference.fields, field_order: displayPreference.field_order }));
  byId("remote-display-rows").querySelectorAll("[data-move]").forEach((node) => {
    const index = displayDraft?.field_order.indexOf(node.dataset.field);
    node.disabled = busy || displayDraft === null || (node.dataset.move === "up" ? index === 0 : index === 4);
  });
  byId("remote-multiroom-start").disabled = blocked || !byId("remote-members").querySelector("input:checked");
}
function renderRemoteOutcome(outcome) {
  if (outcome.kind === "dlna_blocked") {
    // Keep the previous observation: no radio state changed or was read.
    byId("remote-message").textContent = controlsModule.dlnaStartMessage(outcome.code, language);
    details(outcome);
    return;
  }
  const state = outcome.readback;
  currentTransport = state?.transport;
  controlsModule.renderPlayback(shell, byId("remote-play-status"), state, language === "de");
  if (state) {
    const now = state.now_playing || {};
    const station = now.stationName || now.itemName || "";
    byId("remote-now").textContent = station || state.source || t("noState");
    byId("remote-track").textContent = [now.artist, now.track !== station ? now.track : ""].filter(Boolean).join(" — ");
    byId("remote-play-status").textContent = t(controlsModule.playbackStatusKey(state));
    confirmVolume(state.volume);
  } else {
    confirmVolume(null);
    byId("remote-now").textContent = t("noState");
    byId("remote-track").textContent = "";
    byId("remote-play-status").textContent = "";
  }
  details({ ...outcome, error: outcome.error?.detail || outcome.error?.message,
    actionError: outcome.actionError?.detail || outcome.actionError?.message });
  const status = { read: "", observed: "sent", external: "external", diverged: "diverged",
    ceiling_wake: "ceilingWake", ceiling_exceeded: "ceilingExceeded",
    volume_changed: "volumeChanged", audio_locked: "audioLocked", blocked: "uncertain", uncertain: "uncertain", readback_failed: "uncertain", read_failed: "failed" };
  message(status[outcome.kind] ?? "failed");
  const note = controlsModule.smartVolumeNote(outcome, language === "de");
  if (note) byId("remote-message").append(" " + note);
  if (outcome.kind === "external") updateControls();
}
async function readState() {
  if (!targetAllowed() || !coordinator) throw new Error("remote_target_unavailable");
  return (await coordinator.run(deviceId)).kind === "read";
}
async function run(action) {
  if (busy) return;
  busy = true;
  updateControls();
  message("loading");
  try { await action(); }
  catch (error) { message("failed"); details(error.detail || String(error)); }
  finally { busy = false; updateControls(); }
}
function safeVolumePayload(stationOrPreset) {
  const value = startPreference.exact(deviceId);
  const requested = controlsModule.startVolume(deviceId, value, eveningLab && stationOrPreset);
  return requested === null ? {} : { safe_volume: requested };
}
async function command(url, body, expected) {
  if (!canControl()) { message("uncertain"); return; }
  await coordinator.run(deviceId, async id => controlsModule.checkedCommand(id, await request(url, body),
    { ...expected, ceiling: body.safe_volume?.ceiling, exact: body.safe_volume }), expected);
}
async function sendKey(key) {
  if (!controlsModule?.sourceAllows(key, currentTransport)) return;
  const payload = { key };
  if (controlsModule.startsPlayback(key)) Object.assign(payload, safeVolumePayload(key.startsWith("PRESET_")));
  // POWER is policy-gated on the server just like the main remote. The
  // dedicated radio button is an explicit action, not automatic wake-up.
  if (key === "POWER") payload.confirmation = "YES";
  await command(path("key"), payload, { key });
}
async function setVolume(value) {
  const body = controlsModule.volumeRequest(value, confirmedVolume);
  await command(path("settings/volume"), body, {volume: value});
}
function renderMembers(selected = []) {
  const fieldset = byId("remote-members");
  fieldset.replaceChildren();
  const legend = document.createElement("legend");
  legend.textContent = t("members");
  fieldset.append(legend);
  const members = devices.filter((item) => item.device_id !== deviceId && item.reachable === true && !item.protected);
  for (const device of members) {
    const label = document.createElement("label");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.value = device.device_id;
    input.checked = selected.includes(device.device_id);
    input.addEventListener("change", updateControls);
    label.append(input, document.createTextNode(device.name || device.device_id));
    fieldset.append(label);
  }
  if (!members.length) {
    const empty = document.createElement("p");
    empty.textContent = t("empty");
    fieldset.append(empty);
  }
  const master = devices.find((item) => item.device_id === deviceId);
  byId("remote-master").textContent = `${t("master")}: ${master?.name || deviceId}`;
}
function showGroupVolumes(result) {
  const list = byId("remote-volume-readback");
  list.replaceChildren();
  for (const item of result.volume_observations || []) {
    const row = document.createElement("li");
    const name = devices.find((device) => device.device_id === item.device_id)?.name || item.device_id;
    const known = Number.isInteger(item.before) && Number.isInteger(item.after);
    const values = known ? `${item.before}% → ${item.after}% (${t(item.before === item.after ? "unchanged" : "changedByFirmware")})` : t("unknown");
    row.textContent = `${name}: ${values}`;
    list.append(row);
  }
  list.hidden = !list.children.length;
}
document.querySelectorAll("[data-key]").forEach((button) => button.addEventListener("click", () => run(() => sendKey(button.dataset.key))));
volume.addEventListener("input", setVolumeLabel);
volume.addEventListener("change", () => run(() => setVolume(Number(volume.value))));
byId("remote-presets").addEventListener("click", (event) => {
  const button = event.target.closest("[data-preset]");
  if (button) run(() => sendKey(`PRESET_${button.dataset.preset}`));
});
byId("remote-play-station").addEventListener("click", () => run(async () => {
  const stationId = byId("remote-station").value;
  if (!stationId) { message("noStations"); return; }
  await command(path(`stations/${encodeURIComponent(stationId)}/play`), { dry_run: false, ...safeVolumePayload(true) }, { station: stationId });
}));
async function loadRemoteCatalogue() {
  const [stations, presets] = await Promise.all([
    request("/api/stations").catch(() => []),
    request(`/api/presets/${encodeURIComponent(deviceId)}`).catch(() => []),
  ]);
  if (leaving) return;
  const select = byId("remote-station");
  const previous = select.options.length ? select.value : null;
  const choices = Array.isArray(stations) ? stations.filter(item => item?.id != null && typeof item.name === "string") : [];
  select.replaceChildren();
  for (const station of choices) select.add(new Option(station.name, String(station.id)));
  if (!choices.length) select.add(new Option(t("noStations"), ""));
  // Don't select an unrelated station when the previous choice disappears.
  if (previous !== null && choices.length) select.value = previous;
  const names = controlsModule.presetNames(deviceId, presets, choices);
  const grid = byId("remote-presets");
  for (const slot of [1, 2, 3, 4, 5, 6]) {
    let button = grid.querySelector(`[data-preset="${slot}"]`);
    if (!button) {
      button = document.createElement("button");
      button.dataset.preset = slot;
      grid.append(button);
    }
    button.textContent = names.get(slot) || `${t("preset")} ${slot}`;
  }
}
// A room removed from a previous inventory can return. Only the URL's exact
// identity can be read again; a name or address is not a replacement.
async function refreshInventory() {
  const previous = devices;
  const rows = await request("/api/devices").catch(() => null); // Local list, never a scan.
  if (leaving) return;
  const valid = Array.isArray(rows) && rows.every(item => typeof item?.device_id === "string" && item.device_id)
    && new Set(rows.map(item => item.device_id)).size === rows.length;
  devices = valid ? rows : [];
  const radio = devices.find(item => item.device_id === deviceId);
  const changed = id => controlsModule.controlBinding(previous.find(item => item.device_id === id)) !==
    controlsModule.controlBinding(devices.find(item => item.device_id === id));
  const reset = !targetAllowed() || (previous.length > 0 && changed(deviceId));
  byId("remote-title").textContent = radio?.name || deviceId;
  const selected = selectedRemoteMembers();
  if (reset || selected.some(changed)) {
    byId("remote-multiroom").hidden = true;
    byId("remote-members").replaceChildren();
    showGroupVolumes({});
  } else if (!byId("remote-multiroom").hidden) renderMembers(selected);
  if (reset) invalidateRemote();
  if (!valid) throw new Error("remote_inventory_unavailable");
  if (!targetAllowed()) message("unavailable");
}
byId("remote-refresh").addEventListener("click", () => run(async () => {
  // A failed startup has no per-radio safety preferences yet. Retry the
  // initialization reads, never a playback action.
  if (!startPreference) return initializeRemote();
  await refreshInventory();
  if (!targetAllowed()) return;
  void refreshReconnect();
  const [read] = await Promise.all([readState(), loadRemoteCatalogue()]);
  if (read) await refreshDisplay();
}));

async function refreshDisplay() {
  if (!targetAllowed() || devices.find(item => item.device_id === deviceId)?.model === "SoundTouch 10") return;
  const panel = byId("remote-display-panel");
  // Recover a missing editor after startup trouble. Existing editors may
  // have unsaved drafts, so only update their cached observation.
  const loadEditor = panel.hidden || (!nativePanel && displayDraft === null);
  try {
    const value = await request(path("metadata/display"));
    if (!loadEditor) return showDisplayObservation(value);
    await showDisplayPreference(value);
    if (location.hash === "#remote-display-panel") panel.scrollIntoView();
  } catch (error) {
    // Display settings are optional. Never replace a failed radio read or
    // a newer invalidation with "Playback controls remain available".
    if (!loadEditor) byId("remote-display-observation").textContent = t("clockUnavailable");
    else if (canControl()) { message("clockUnavailable"); details(error.detail || String(error)); }
  }
}
function updateReconnectControls() {
  const blocked = busy || !targetAllowed();
  byId("remote-reconnect").disabled = blocked || reconnectPreference === null;
  byId("remote-reconnect-refresh").disabled = blocked || reconnectRefresh !== null;
}
function reconnectStatus(value) {
  if (!value.enabled) return t("reconnectOff");
  const phases = { IDLE: "reconnectIdle", ARMED: "reconnectArmed", PENDING: "reconnectPending",
    ATTEMPTED: "reconnectAttempted", BUFFER_PAUSED: "reconnectBuffer", BUFFER_RESUMING: "reconnectBuffer",
    CANCELLED: "reconnectCancelled", EXPIRED: "reconnectExpired", FINISHED: "reconnectFinished" };
  const status = t(Object.hasOwn(phases, value.state) ? phases[value.state] : "unknown");
  if (value.current_decision === "COOLDOWN") return status + " " + t("reconnectCooldown");
  if (value.current_decision) return status + " " + t("reconnectSkipped");
  return status;
}
function reconnectHistory(attempt) {
  if (!attempt) return "";
  const heading = t(attempt.current_session === false ? "reconnectPrevious" : "reconnectLast");
  const date = new Date(attempt.finished_at);
  const when = attempt.finished_at && Number.isFinite(date.getTime()) ? date.toLocaleString(language) : "";
  const outcomes = { PLAYBACK_VERIFIED: "reconnectVerified", USER_STANDBY: "reconnectStandby",
    OUTCOME_UNKNOWN_AFTER_CANCELLATION: "reconnectInterrupted", READBACK_DIVERGED: "reconnectDiverged" };
  const outcome = t(Object.hasOwn(outcomes, attempt.result) ? outcomes[attempt.result] : "reconnectUnconfirmed");
  const review = attempt.manual_review_required ? t("reconnectReview") : "";
  return [heading, when, outcome, review].filter(Boolean).join(" · ");
}
function showReconnectPreference(value) {
  if (typeof value?.enabled !== "boolean") throw new Error("invalid_reconnect_preference");
  reconnectPreference = value;
  byId("remote-reconnect").indeterminate = false;
  byId("remote-reconnect").checked = value.enabled;
  byId("remote-reconnect-state").textContent = reconnectStatus(value);
  byId("remote-reconnect-attempt").textContent = reconnectHistory(value.last_attempt);
}
function reconnectUnavailable() {
  reconnectPreference = null;
  byId("remote-reconnect").indeterminate = true;
  byId("remote-reconnect-state").textContent = t("reconnectUnavailable");
  byId("remote-reconnect-attempt").textContent = "";
}
// Only the saved preference and journal. Never trigger a device read or
// replace a user's newer change with a delayed status response.
async function refreshReconnect() {
  if (!targetAllowed() || reconnectRefresh) return;
  const controller = new AbortController();
  reconnectRefresh = controller;
  updateReconnectControls();
  try {
    const saved = await request(path("live-reconnect"), undefined, "GET", controller.signal);
    if (!controller.signal.aborted && targetAllowed()) showReconnectPreference(saved);
  } catch {
    if (!controller.signal.aborted) reconnectUnavailable();
  } finally {
    if (reconnectRefresh === controller) reconnectRefresh = null;
    updateReconnectControls();
  }
}
byId("remote-reconnect-refresh").addEventListener("click", refreshReconnect);
async function showDisplayPreference(value) {
  const panel = byId("remote-display-panel");
  const classic = byId("remote-classic-display");
  const radio = devices.find(item => item.device_id === deviceId);
  if (!targetAllowed() || radio?.model === "SoundTouch 10" || value.display_evidence?.state === "unavailable") {
    panel.hidden = true;
    displayDraft = displayPreference = null;
    return;
  }
  if (value.display_evidence) {
    if (!nativePanel) {
      const {nativeDisplay} = await import("./js/display-options.mjs");
      nativePanel = nativeDisplay(byId("remote-native-display"), {
        deviceId, language, t, allowed:targetAllowed, show:showDisplayPreference,
        inspectable:["SoundTouch Portable","SoundTouch 20","SoundTouch 30"].includes(radio?.model),
        request:(suffix, body, method) => request(path(suffix), body, method),
        run:action => run(async () => { await action(); message(""); }),
      });
    }
    if (!targetAllowed()) return;
    classic.hidden = !nativePanel.display(value);
    panel.hidden = false;
    if (classic.hidden) {
      displayDraft = displayPreference = null;
      showDisplayObservation(value);
      byId("remote-display-observation").hidden = value.display_evidence.state !== "patched";
      return;
    }
  }
  panel.hidden = classic.hidden = byId("remote-display-observation").hidden = false;
  if (!["STATION", "TRACK_ARTIST", "CUSTOM"].includes(value.mode)
      || !Array.isArray(value.fields) || !Array.isArray(value.field_order)
      || new Set(value.fields).size !== value.fields.length || value.fields.some((field) => !displayFieldOrder.includes(field))
      || value.field_order.length !== 5 || new Set(value.field_order).size !== 5
      || value.field_order.some((field) => !displayFieldOrder.includes(field))) throw new Error("invalid_display_preference");
  displayPreference = value;
  displayDraft = { fields: [...value.fields], field_order: [...value.field_order] };
  showDisplayObservation(value);
  renderDisplayFields();
}

function showDisplayObservation({ observation, probe_interval_seconds: interval }) {
  const seconds = Number.isSafeInteger(interval) && interval > 0 ? interval : 10;
  byId("remote-display-help").textContent = t("metadataHelp").replace("{seconds}", seconds);
  const observationKeys = { NOT_REQUESTED: "metadataNotRequested", NOT_OBSERVED: "metadataNotObserved",
    STALE: "metadataStale", UNAVAILABLE: "metadataUnavailable", SONG_AVAILABLE: "metadataSong",
    INFORMATION_ONLY: "metadataInformation", NO_SONG: "metadataNoSong" };
  byId("remote-display-observation").textContent = t(observationKeys[observation?.status] || "metadataNotObserved");
}

function showDisplayPreview() {
  const values = { station: t("exampleStation"), artist: t("exampleArtist"), title: t("exampleTitle"), clock: "20:15", other: t("exampleOther") };
  let preview = "";
  for (const field of displayDraft.field_order) {
    if (!displayDraft.fields.includes(field)) continue;
    preview += (preview ? (field === "clock" ? " " : " — ") : "") + values[field];
  }
  byId("remote-display-preview").textContent = preview || t("displayEmpty");
}
function renderDisplayFields() {
  const rows = byId("remote-display-rows");
  rows.replaceChildren();
  for (const field of displayDraft.field_order) {
    const row = document.createElement("div");
    row.className = "remote-display-row";
    row.dataset.field = field;
    const label = document.createElement("label");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.id = `remote-display-${field}`;
    input.checked = displayDraft.fields.includes(field);
    input.addEventListener("change", () => {
      displayDraft.fields = displayDraft.field_order.filter((item) => item === field ? input.checked : displayDraft.fields.includes(item));
      showDisplayPreview(); updateControls(); message("");
    });
    label.append(input, document.createTextNode(t(displayLabels[field])));
    row.append(label);
    for (const direction of ["up", "down"]) {
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.move = direction;
      button.dataset.field = field;
      button.textContent = direction === "up" ? "↑" : "↓";
      button.setAttribute("aria-label", `${t(displayLabels[field])}: ${t(direction === "up" ? "displayUp" : "displayDown")}`);
      button.addEventListener("click", () => {
        const index = displayDraft.field_order.indexOf(field);
        const next = index + (direction === "up" ? -1 : 1);
        if (next < 0 || next >= 5) return;
        [displayDraft.field_order[index], displayDraft.field_order[next]] = [displayDraft.field_order[next], displayDraft.field_order[index]];
        renderDisplayFields(); updateControls(); message("");
        const moved = rows.querySelector(`[data-field="${field}"][data-move="${direction}"]`);
        (moved.disabled ? byId(`remote-display-${field}`) : moved).focus();
      });
      row.append(button);
    }
    rows.append(row);
  }
  showDisplayPreview();
}
byId("remote-display-save").addEventListener("click", () => run(async () => {
  if (!targetAllowed() || displayDraft === null) return;
  const payload = displayPayload();
  try {
    await request(path("metadata/display"), payload, "PUT");
    const saved = await request(path("metadata/display"));
    await showDisplayPreference(saved);
    if (saved.mode !== "CUSTOM" || JSON.stringify(displayPayload()) !== JSON.stringify(payload)) throw new Error("display_preference_readback_mismatch");
    message("clockSaved");
  } catch (error) {
    try { await showDisplayPreference(await request(path("metadata/display"))); }
    catch { displayPreference = null; displayDraft = null; }
    throw error;
  }
}));
async function saveReconnect(enabled) {
  try {
    await request(path("live-reconnect"), { enabled }, "PUT");
    const saved = await request(path("live-reconnect"));
    showReconnectPreference(saved);
    if (saved.enabled !== enabled) throw new Error("reconnect_preference_readback_mismatch");
    message("reconnectSaved");
  } catch (error) {
    try { showReconnectPreference(await request(path("live-reconnect"))); }
    catch { reconnectUnavailable(); }
    throw error;
  }
}
byId("remote-reconnect").addEventListener("change", event => {
  if (!targetAllowed() || reconnectPreference === null || busy) return;
  const enabled = event.currentTarget.checked;
  reconnectRefresh?.abort();
  run(() => saveReconnect(enabled));
});
byId("remote-multiroom-open").addEventListener("click", () => run(async () => {
  await refreshInventory();
  if (!canControl()) return;
  showGroupVolumes({});
  renderMembers();
  byId("remote-multiroom").hidden = false;
  message("");
}));
byId("remote-multiroom-cancel").addEventListener("click", () => { byId("remote-multiroom").hidden = true; });
function selectedRemoteMembers() {
  return [...byId("remote-members").querySelectorAll("input:checked")].map(input => input.value);
}
function groupHasVolumeLimit() {
  return safeStartEnabled.checked || startPreference.enabled(deviceId)
    || controlsModule.startVolume(deviceId, null, eveningLab) !== null;
}
byId("remote-multiroom-start").addEventListener("click", () => run(async () => {
  if (!canControl()) { message("uncertain"); return; }
  if (groupHasVolumeLimit()) {
    message("groupSafetyUnavailable"); return;
  }
  const ids = selectedRemoteMembers();
  if (!ids.length) { message("empty"); return; }
  const names = ids.map((id) => devices.find((item) => item.device_id === id)?.name || id);
  if (!window.confirm(`${t("confirmGroup")}\n${byId("remote-master").textContent}\n${names.join("\n")}`)) { message(""); return; }
  const payload = { master_device_id: deviceId, member_device_ids: ids, preserve_volumes: true, set_start_volumes: false };
  const preview = await request("/api/multiroom/preview", payload);
  const members = new Set(ids);
  if (preview.blocked !== false || preview.dry_run !== true || preview.master !== deviceId
      || preview.preserve_volumes !== true || preview.set_start_volumes !== false
      || (preview.protected_devices !== undefined &&
          (!Array.isArray(preview.protected_devices) || preview.protected_devices.length))
      || Object.keys(preview.start_volumes ?? {}).length
      || !Array.isArray(preview.members) || !preview.members.every(id => members.delete(id)) || members.size) {
    throw new Error("group_preview_not_confirmed");
  }
  if (!canControl()) { message("external"); return; }
  // The preview can take seconds. Never start the old group after an edit
  // or after a browser tab has enabled a ceiling that zones cannot enforce.
  if (groupHasVolumeLimit()) { message("groupSafetyUnavailable"); return; }
  if (byId("remote-multiroom").hidden || JSON.stringify(ids) !== JSON.stringify(selectedRemoteMembers())) {
    message("external"); return;
  }
  // This endpoint performs a real identity / before-state backup preflight.
  const targets = [deviceId, ...ids];
  let result;
  coordinator.announceChanges(targets);
  try {
    result = await request("/api/multiroom/remote-start", payload);
  } catch (error) {
    invalidateRemote();
    details(error.detail || String(error));
    message("uncertain");
    return;
  } finally { coordinator.announceChanges(targets); }
  if (!canControl()) return;
  // Older compact replies omit the zone detail. When present it must
  // agree with the selected master, even if summary flags say "ok".
  const verified = result?.dry_run === false && result.preserve_volumes === true
    && !result.reconciliation_required && result.automatic_volume_action === "NONE"
    && (result.set_start_volumes === undefined || result.set_start_volumes === false)
    && !Object.keys(result.start_volumes ?? {}).length
    && controlsModule.completeReceipts(targets, result.verification, item => item.zone_ok === true
      && (item.zone === undefined || item.zone?.master_device_id === deviceId)
      && Number.isInteger(item.volume) && item.volume >= 0 && item.volume <= 100);
  if (!verified) { invalidateRemote(); details(result); message("unverified"); return; }
  // The firmware may normalize the master. Keep the next slider write's
  // expected_previous guard in sync with the level actually displayed.
  confirmVolume(result.verification.find(item => item.device_id === deviceId).volume);
  details(result);
  showGroupVolumes(result);
  message(result.volume_warnings?.length ? "volumeWarning" : "groupOK");
}));

function installDisplayProfiles() {
  const word=key=>window.BasswiesnI18n.word302(key);
  const panel=document.createElement("details");panel.id="remote-display-profiles";panel.dataset.authoredCopy="true";
  const heading=document.createElement("summary");heading.textContent=word("profiles")+" · LAB";
  const note=document.createElement("p");note.textContent=word("profile_note");
  const list=document.createElement("select");list.id="remote-profile-select";list.setAttribute("aria-label",word("saved"));
  const load=document.createElement("button");load.type="button";load.id="remote-profile-load";load.textContent=word("load");
  const copy=document.createElement("button");copy.type="button";copy.id="remote-profile-copy";copy.textContent=word("draft");
  let profiles=[];
  load.addEventListener("click",()=>run(async()=>{
    const value=await request("/api/lab/learning/display-profiles");
    profiles=Array.isArray(value.items)?value.items:[];list.replaceChildren();
    for(const [index,p] of profiles.entries()) list.add(new Option(p.name,String(index)));
    if(!profiles.length) list.add(new Option(word("no_profiles"),""));
    message("");
  }));
  copy.addEventListener("click",()=>{
    if(busy||displayDraft===null||list.value==="") return;
    const p=profiles[Number(list.value)];
    if(!p||!Array.isArray(p.fields)||!Array.isArray(p.field_order)||p.field_order.length!==5
      ||new Set(p.field_order).size!==5||new Set(p.fields).size!==p.fields.length
      ||p.fields.some(k=>!displayFieldOrder.includes(k))||p.field_order.some(k=>!displayFieldOrder.includes(k))) return;
    displayDraft={fields:[...p.fields],field_order:[...p.field_order]};
    renderDisplayFields();updateControls();
    byId("remote-message").textContent=word("copied");
    byId("remote-display-save").focus();
  });
  panel.append(heading,note,load,list,copy);byId("remote-classic-display").append(panel);
}

function invalidateRemote() {
  coordinator?.invalidate(deviceId);
  renderRemoteOutcome({ kind: "external", deviceId });
}
window.addEventListener("pagehide", () => {
  leaving = true;
  pageRevision += 1;
  reconnectRefresh?.abort();
  if (coordinator) invalidateRemote();
});
window.addEventListener("pageshow", () => { leaving = false; updateReconnectControls(); });

async function initializeRemote() {
  // Dynamic imports outlive navigation. A restored document must not
  // resume pre-navigation startup in place of an explicit refresh.
  const revision = pageRevision;
  controlsModule = await import("./js/control-state.mjs");
  if (revision !== pageRevision || leaving) return message("external");
  coordinator = controlsModule.createControlState({
    selectedDeviceId: () => deviceId,
    allowed: targetAllowed,
    readState: (_, {signal}) => request(path("remote-state"), undefined, "GET", signal),
    watch: controlsModule.watchRemoteChanges,
    commit: renderRemoteOutcome,
  });
  const settings = await request("/api/system/settings");
  if (revision !== pageRevision || leaving) return;
  if (!["easy", "standard", "lab"].includes(settings?.ui_mode)) throw new Error("remote_settings_unavailable");
  language = window.BasswiesnI18n.normalizeLanguage(settings.web_language);
  window.BasswiesnI18n.setLanguage(language);
  localize();
  if(settings.ui_mode === "lab") installDisplayProfiles();
  byId("remote-version").textContent = `BASSWIESN Remote · v${shell.dataset.version}`;
  startPreference = controlsModule.installStartVolume({
    current: () => deviceId, toggle: safeStartEnabled, field: safeStartField, input: safeStartVolume,
    suggested: () => settings.safe_startup_volume, isGerman: () => language === "de",
  });
  eveningLab = settings.ui_mode === "lab";
  if (eveningLab) controlsModule.installEveningLimit(safeStartField, () => deviceId, () => eveningLab, () => language === "de");
  await refreshInventory();
  if (revision !== pageRevision || !targetAllowed()) return;
  await loadRemoteCatalogue();
  if (revision !== pageRevision) return;
  await readState();
  await refreshReconnect();
  await refreshDisplay();
}
run(initializeRemote);
