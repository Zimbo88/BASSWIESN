// A job contains checkpoints from before and after the reboot. Never use a
// selected checkbox, the current server form or an accepted command as proof.
const stages = new Map([
  ["identity", ["UNKNOWN", "DISCOVERED"]],
  ["backup", ["IDENTIFIED", "PRESENTATION_PREFLIGHT", "BACKUP_PENDING"]],
  ["route", [
    "BACKUP_COMPLETE", "SSH_STATUS_PENDING", "SSH_ALREADY_ACTIVE", "SSH_ACTIVATION_PENDING",
    "SSH_TEMPORARY_ACTIVE", "SSH_PERSISTENCE_PENDING", "SSH_REBOOT_PENDING", "SSH_VERIFIED",
    "ROUTING_BACKUP_COMPLETE", "BASSWIESN_ROUTE_PENDING", "BASSWIESN_ROUTE_ACTIVE",
    "PRESENTATION_PREPARED", "PRESENTATION_CONFIGURED", "ORIGINAL_PREPARED", "ORIGINAL_CONFIGURED",
    "ROLLBACK_PENDING",
  ]],
  ["verify", [
    "RADIO_REBOOT_PENDING", "RADIO_REBOOTED", "RADIO_RECONNECT_PENDING", "RADIO_REACHABLE",
    "PRESENTATION_RUNTIME_VERIFIED", "PRESENTATION_VERIFIED", "ORIGINAL_VERIFIED",
    "MARGE_ACCOUNT_PENDING", "MARGE_ACCOUNT_ACTIVE", "PRESETS_READABLE", "PLAYBACK_READY",
    "RECOVERY_PENDING", "ROLLBACK_NOT_REQUIRED",
  ]],
  ["done", ["VERIFIED", "ROLLED_BACK"]],
  [null, ["FAILED"]],
].flatMap(([step, states]) => states.map(state => [state, step])));

// Completion is evaluated separately: even a failed job can report 100%.
export function setupProgress(value) {
  return Number.isFinite(value) && value >= 0 && value <= 100 ? `${value}%` : "—";
}

export function setupStage(state, verified) {
  const stage = stages.get(state);
  return stage === "done" && verified !== true ? "verify" : stage;
}

function targetMatches(expected, observed) {
  return typeof expected?.host === "string" && expected.host.trim() !== ""
    && expected.host === observed?.host
    && ["cloud", "web", "debug"].every(key => {
      const port = expected.ports?.[key];
      return Number.isInteger(port) && port > 0 && port <= 65535 && port === observed.ports?.[key];
    });
}

function matchingSelection(options, id, evidence) {
  const mapped = Object.hasOwn(options, "presentation_by_device");
  const mode = options.presentation_mode;
  if (mode !== "patched" && (mode !== "normal" || mapped)) return null;
  // Old jobs omitted the per-radio fields. A patched job then meant the
  // complete pair. Never override an explicit, conflicting readback.
  const both = ["display", "bootlogo"];
  const parts = mapped ? options.presentation_by_device?.[id] : mode === "patched" ? both : [];
  if (!Array.isArray(parts) || parts.some(part => !both.includes(part))
      || new Set(parts).size !== parts.length || (parts.length && evidence.model === "SoundTouch 10")) return null;
  if ((mapped || Object.hasOwn(evidence, "presentation_mode"))
      && evidence.presentation_mode !== (parts.length ? "patched" : "normal")) return null;
  if (mapped || Object.hasOwn(evidence, "presentation_required")) {
    const observed = evidence.presentation_required;
    if (!Array.isArray(observed) || observed.length !== parts.length
        || parts.some((part, i) => observed[i] !== part)) return null;
  }
  return parts;
}

export function setupChecks(job, row, copy) {
  const options = job.plan?.options || {};
  const defaults = job.plan?.radio_defaults;
  const e = row.evidence || {};
  const confirmed = [], open = [], notes = [];
  let verified = false;
  let noRoutingWrite = false;
  const check = (label, ok) => (ok ? confirmed : open).push(label);
  const simulated = job.plan?.dry_run || options.simulation || e.dry_run
    || e.evidence === "SIMULATED_NOT_HARDWARE" || e.presentation_evidence === "SIMULATED_NOT_HARDWARE";
  const restoring = job.status === "rolled_back" || job.status?.startsWith("rollback_");
  if (simulated) {
    notes.push(copy("Simulation · kein Radio geprüft", "Simulation · no radio checked"));
  } else if (restoring && row.recovery_status === "ROLLBACK_REVIEW_REQUIRED") {
    const reason = row.last_error;
    open.push(reason === "ROLLBACK_ROUTING_DIVERGED"
      ? copy("Serverziele wurden zwischenzeitlich geändert. Aktuelle Werte mit der Sicherung vergleichen.",
        "Server settings changed since setup. Compare current values with the backup.")
      : reason === "ROLLBACK_DEVICE_MISMATCH"
      ? copy("Radio nicht eindeutig erkannt. Gerät und Sicherung abgleichen.",
        "Radio identity not confirmed. Match the device to its backup.")
      : copy("Sicherung nicht bestätigt. Vor einem weiteren Versuch Sicherung und Radio prüfen.",
        "Backup not verified. Check the backup and the radio before retrying."));
  } else if (!row.device_id || e.device_id !== row.device_id || job.plan?.dry_run !== false) {
    open.push(copy("Keine eindeutig zugeordneten Gerätedaten", "No matching radio evidence"));
  } else if (restoring) {
    // Historical jobs could mistake a missing route file for a skipped write.
    // Neither those status flags nor the old setup checks prove a restore.
    const undo = e.rollback;
    noRoutingWrite = row.state === "ROLLBACK_NOT_REQUIRED" && row.recovery_status === "NO_ROUTING_WRITE"
      && e.routing_write_started === false && !e.route_verified
      && undo?.preflight_verified === true && undo.rollback_scope === "NO_ROUTING_WRITE"
      && undo.rolled_back === false && undo.fully_restored === false
      && undo.route_changed === false && undo.routing_readback === false;
    if (noRoutingWrite) {
      notes.push(copy("Keine Änderung der Serverziele im Setup. Kein Rücklesen beim Rückbau.",
        "No routing change during setup. Routing was not read back during restore."));
    } else {
      const readback = row.state === "ROLLED_BACK" && undo?.preflight_verified === true
        && e.routing_write_started === true && undo.rollback_scope !== "NO_ROUTING_WRITE"
        && undo.rolled_back === true && undo.routing_readback === true;
      check(copy("Gesicherte Serverziele beim Rückbau", "Saved server settings at restore"), readback);
      verified = readback && row.recovery_status === "ROLLED_BACK" && undo.fully_restored === true
        && undo.persistence_validation !== "OPEN_AFTER_LATER_REBOOT";
      if (readback && !verified) notes.push(copy("Dauerhafte Übernahme offen.", "Persistence is unverified."));
      if (undo?.presentation_restored === true && undo.presentation_archive) {
        const archived = undo.presentation_archive.archive_verified === true;
        notes.push(archived
          ? copy("Inaktives Patchpaket auf dem Radio archiviert.", "Inactive patch package archived on the radio.")
          : copy("Archivierung offen. Vor einer Neuinstallation Paket und Sicherung prüfen.",
            "Archiving unconfirmed. Check the package and backup before reinstalling."));
      }
    }
  } else if (options.presentation_mode === "original") {
    check(copy("Originalanzeige und Bootlogo", "Original display and boot logo"), e.original_verified === true);
    if (e.original_verified === true) {
      check(copy("Speicherbereinigung", "Storage cleanup"), e.presentation_cleanup?.cleanup_verified === true);
    }
    notes.push(copy("Serverziele nicht Teil des Rückbaus", "Server settings outside this restore"));
    verified = e.verified === true && row.state === "VERIFIED";
  } else {
    const target = job.target_server;
    const route = e.route_verified === true && targetMatches(target, e.target);
    const afterRestart = route && (options.pair_account === false ? e.routing_verified_after_reboot === true
      : e.account_paired === true && e.routing_restored_after_pairing === true);
    check(copy("Serverziele nach Neustart", "Server settings after reboot")
      + (afterRestart ? " (" + target.host + ":" + target.ports.cloud + ")" : ""), afterRestart);
    if (route && !afterRestart) {
      notes.push(copy("Serverziele nur vor Neustart bestätigt", "Server settings verified only before reboot"));
    }
    if (options.pair_account !== false) check(copy("Lokales Konto", "Local account"), e.account_paired === true);

    const parts = matchingSelection(options, row.device_id, e);
    const patched = parts?.length > 0;
    const normal = parts?.length === 0;
    if (!parts) open.push(copy("Patch-Auswahl nicht bestätigt", "Patch selection not confirmed"));
    const settings = patched ? e.presentation_preferences_verified === true
      : normal && e.radio_defaults_verified === true;
    const language = defaults?.language;
    const languageKnown = settings && typeof language === "string" && /^[a-z]{2}(?:_[a-z]{4})?$/.test(language);
    check(copy("Sprache", "Language") + (languageKnown ? " (" + language.toUpperCase() + ")" : ""), languageKnown);
    if (e.model === "SoundTouch 10") {
      notes.push(copy("Keine Uhr · kein Display", "No clock · no display"));
    } else {
      check(copy("Standby-Uhr an", "Standby clock on"), !!e.model && settings && defaults?.clockDisplay === true);
      if (patched) {
        const label = parts.length === 2 ? copy("Display- und Bootlogo-Dateien", "Display and boot logo files")
          : parts.includes("display") ? copy("Display", "Display") : copy("Startlogo", "Boot logo");
        check(label, e.presentation_verified === true);
        if (e.presentation_verified === true) {
          notes.push(copy("Anzeige am Radio ansehen", "Check the display on the radio"));
        }
      } else if (normal) {
        notes.push(copy("Kein Patch angefordert", "No patch requested"));
      }
    }
    check(copy("Presets lesbar", "Presets readable"), e.presets_readable === true && e.presets_validated === true
      && Number.isInteger(e.count) && e.count >= 0 && e.count <= 6
      && typeof e.presets_sha256 === "string" && /^[a-f0-9]{64}$/.test(e.presets_sha256));
    if (options.playback_test === true) {
      const playback = e.playback_ready === true && e.volume_verified === 1 && e.muted_during_select === true
        && typeof e.station === "string" && e.station.trim() !== "" && e.source_volume_changed_while_muted === false
        && typeof e.muted_before === "boolean" && e.unmuted_at_volume_one === !e.muted_before
        && e.stopped === true && e.standby === true && e.audible_at_volume_one === null;
      check(copy("Wiedergabestatus", "Playback state"), playback);
      if (playback) notes.push(e.muted_before
        ? copy("Das Radio blieb stummgeschaltet.", "The radio stayed muted.")
        : copy("Ton nur durch Hören am Radio prüfbar.", "Check the sound by listening at the radio."));
    }
    verified = e.verified === true && row.state === "VERIFIED" && e.reachable === true
      && typeof options.playback_test === "boolean"
      && e.playback_test === (options.playback_test ? "passed" : "not_requested");
  }
  return {confirmed, open, notes, noRoutingWrite, verified:verified && !open.length && !row.last_error};
}

export function renderSetupChecks(container, assessments, copy) {
  const heading = document.createElement("strong");
  heading.textContent = copy("Abschlussprüfung pro Radio", "Final checks by radio");
  const grid = document.createElement("div");
  grid.className = "setup-rebuild-status-grid";
  for (const [row, {confirmed, open, notes}] of assessments) {
    const card = document.createElement("div");
    const label = document.createElement("strong");
    const name = row.evidence?.device_id === row.device_id && row.evidence?.name;
    label.textContent = name ? name + " · " + row.device_id : row.device_id;
    card.append(label);
    function line(text, warning = false) {
      const item = document.createElement("span");
      if (warning) item.className = "setup-rebuild-error";
      item.textContent = text;
      card.append(item);
    }
    if (row.state === "FAILED" || row.last_error) line(copy("Fehler · siehe Details", "Failed · see details"), true);
    if (confirmed.length) line(copy("Bestätigt: ", "Verified: ") + confirmed.join(" · "));
    if (open.length) line(copy("Nicht bestätigt: ", "Not verified: ") + open.join(" · "));
    if (notes.length) line(notes.join(" · "));
    grid.append(card);
  }
  container.replaceChildren(heading, grid);
}
