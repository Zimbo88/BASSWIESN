// The setup journal, not the current checkboxes, owns a rollback.
export function setupRollbackTargets(job) {
  if (!job?.job_id || job.plan?.options?.presentation_mode === "original"
      || !["completed", "partial_failure", "failed", "cancelled", "rollback_failed"].includes(job.status)) return [];
  // Match the exact prior rows the coordinator examines, including failed
  // ones without an archive. Only its persisted journal can rule out a write.
  return (job.devices || []).filter(row => ["VERIFIED", "FAILED"].includes(row.state));
}

function setupProblemText(message, uiCopy) {
  const reasons = [
    ["Geräte-ID wurde noch nicht am Radio bestätigt", "Device ID not yet verified on the radio"],
    ["keine geeignete LAN-IP gespeichert", "No suitable LAN address saved"],
    ["Identität muss über die Radio-Informationen bestätigt werden", "Verify the identity using the radio's device information"],
    ["Radio ist nach der letzten Prüfung nicht erreichbar", "Radio unreachable at the last check"],
    ["Firmwareversion fehlt", "Firmware version missing"],
    ["Gerätemodell ist keinem bestätigten Profil zugeordnet", "No verified profile for this model"],
    ["Modellfamilie nicht unterstützt", "model family is not supported by a setup profile"],
    ["Firmwareversion für kritische Änderungen nicht freigegeben", "exact firmware build is not approved for critical writes"],
    ["Firmwarevariante fehlt", "live firmware variant is missing"],
    ["Firmwarevariante passt nicht zum Modellprofil", "firmware variant does not match the approved model profile"],
    ["Plattform fehlt", "live platform/moduleType is missing"],
    ["Plattform ist keinem eindeutigen Schreibprofil zugeordnet", "platform does not identify one approved write profile"],
    ["Produkt-ID passt nicht zum Profil", "observed product ID conflicts with the approved profile"],
    ["Früherer Wiedergabestart nicht bestätigt. Audio-Sperre sicher prüfen.", "Previous playback not confirmed. Check the audio lock."],
    ["Persistenter Audio-Sicherheitszustand ist unlesbar.", "The saved audio safety state is unreadable."],
    ["Früherer Audio-Sicherheitstest wurde gesperrt.", "A previous audio safety check was blocked."],
  ];
  return [...new Set(String(message || "").split("; ").map(part => {
    const reason = part === "exact firmware build is missing" ? "Firmwareversion fehlt" : part;
    const pair = reasons.find(values => values.includes(reason));
    return pair ? uiCopy(...pair) : part;
  }))].join("; ");
}

function setupFailureHint(code, uiCopy) {
  if (["PRESENTATION_UPLOAD_INTERRUPTED_READBACK_REQUIRED", "PRESENTATION_TIMEOUT_READBACK_REQUIRED",
       "PRESENTATION_SSH_REFUSED_READBACK_REQUIRED"].includes(code)) {
    return uiCopy("Übertragung nicht bestätigt. Keine automatische Wiederholung. Prüfe den Radiozustand und die Sicherung vor einem neuen Versuch.",
      "Transfer not confirmed. No automatic retry. Check the radio and its backup before trying again.") + " (" + code + ")";
  }
  const hints = new Map([
    ["PRESENTATION_DIFFERENT_SELECTION_RESTORE_ORIGINAL_FIRST", ["Eine andere Kombination ist bereits installiert. Stelle vor einem Wechsel die Originalanzeige wieder her. Für die Einrichtung ohne Änderung wähle Normal.", "A different combination is already installed. Restore the original before switching, or choose Normal to leave it untouched."]],
    ["PRESENTATION_UNSELECTED_COMPONENT_CHANGED", ["Ein nicht ausgewählter Teil hat sich geändert. Der Rückbau wurde gestoppt. Prüfe den Zustand und die Sicherung.", "An unselected component changed. Restore stopped. Check the current state and backup."]],
    ["SETUP_PRESETS_READBACK_UNVERIFIED", ["Die Presetliste ließ sich nicht bestätigen. Bitte zuerst die gespeicherten Tasten am Radio prüfen.", "Preset readback not confirmed. Check the stored presets on the radio first."]],
    ["SETUP_PLAYBACK_READBACK_UNVERIFIED", ["Der Audiotest ist nicht bestätigt. Bitte Lautstärke und Standby am Radio prüfen.", "Audio test not confirmed. Check volume and standby on the radio."]],
    ["SETUP_ROUTING_BACKUP_UNVERIFIED", ["Die Sicherung der Serverziele ist nicht bestätigt. Bitte vor einem neuen Versuch die Sicherung prüfen.", "Server settings backup not confirmed. Check the backup before retrying."]],
    ["SETUP_ROUTING_AFTER_REBOOT_UNVERIFIED", ["Die Serverziele wurden nach dem Neustart nicht bestätigt. Bitte am Radio neu einlesen.", "Server settings not confirmed after reboot. Read the radio settings again."]],
    ["PRESENTATION_PINNED_ROOT_SSH_REQUIRED", ["Geprüfter SSH-Zugang fehlt. Prüfe den Hostschlüssel oder wähle Normal ohne Displayänderungen.", "Verified SSH access is missing. Check the host key or choose Normal without display changes."]],
    ["PRESENTATION_STANDALONE_RADIO_REQUIRED", ["Trenne das Radio vor der Anzeigeänderung von der Multiroom-Gruppe.", "Remove the radio from its multiroom group before changing the display."]],
    ["PRESENTATION_STANDBY_READBACK_REQUIRED", ["Standby nicht bestätigt. Prüfe das Radio und seinen aktuellen Zustand.", "Standby not confirmed. Check the radio and its current state."]],
    ["RESTORE_OWNED_INSTALLATION_REQUIRED", ["Keine eindeutig zugeordnete BASSWIESN-Installation. Prüfe die vorhandene Sicherung vor einem Rückbau.", "No matching BASSWIESN installation. Check the existing backup before restoring."]],
  ]);
  const words = hints.get(code);
  return words ? uiCopy(...words) + " (" + code + ")" : setupProblemText(code, uiCopy);
}

export function renderSetupEvidence({
  document, list, job, devices, selectedIds, running, simulation, setupCompletion,
  setupStatusUnknown, checkingSetup, uiCopy, escapeHtml, statusPill,
}) {
  // Cards, progress and the summary must reflect the same evidence as the details.
  // A historical VERIFIED flag alone may describe a rejected preset readback.
  const rows = job?.devices || [];
  const jobDevices = new Map(rows.map(item => [item.device_id, item]));
  const checks = new Map(rows.map(row => [row, setupCompletion?.setupChecks(job, row, uiCopy)]));
  const verified = [...checks.values()].filter(result => result?.verified).length;
  if (!devices.length) {
    list.innerHTML = `<div class="empty"><strong>${escapeHtml(uiCopy("Noch kein geeignetes Radio vorhanden.", "No eligible radio is available yet."))}</strong><br>${escapeHtml(uiCopy("Verbinde jedes Radio zuerst selbst mit dem Heimnetz und klicke anschließend oben auf „Jetzt verbundene Radios suchen“.", "Connect each radio to the home network yourself, then select “Search connected radios now” above."))}</div>`;
  } else {
    list.innerHTML = devices.map((device) => {
      const job = jobDevices.get(device.device_id) || {};
      const stateName = job.state || device.setup_state || "UNKNOWN";
      const route = job.routing_status || "unknown";
      // SQLite job timestamps without an offset are UTC. Historical evidence
      // stays in the job, but a later verified shutdown supersedes that lock.
      const jobTime = job.updated_at || "";
      const jobUtc = /(?:Z|[+-]\d\d:\d\d)$/i.test(jobTime) ? jobTime : jobTime + "Z";
      const recovered = device.audio_safety_locked === false
        && device.audio_safety_source === "human_safety_verification"
        && Date.parse(device.audio_safety_observed_at) > Date.parse(jobUtc);
      const audioLocked = Boolean(device.audio_safety_locked || (job.evidence?.audio_test_locked && !recovered));
      const audioLabel = audioLocked ? uiCopy("Wiedergabe gesperrt", "Playback locked") : uiCopy("Lautstärkegrenze 1", "Volume limit 1");
      const audioReason = audioLocked ? setupProblemText(device.audio_safety_reason || job.evidence?.audio_lock_reason || uiCopy("Frühere Lautstärkeabweichung", "Previous volume mismatch"), uiCopy) : "";
      const blocked = device.eligible !== true;
      const audioTitle = audioLocked ? uiCopy("Audio-Sperre sicher prüfen", "Check audio lock safely") : uiCopy("Audiotest sicher vorbereiten", "Prepare audio test safely");
      const audioAction = blocked ? "" : `<button class="command" data-setup-audio-safety="${escapeHtml(device.device_id)}" type="button" ${running || setupStatusUnknown ? "disabled" : ""}>${escapeHtml(audioTitle)}</button>${audioReason ? `<small>${escapeHtml(audioReason)}</small>` : ""}`;
      const checked = selectedIds.includes(device.device_id);
      const profile = blocked ? setupProblemText(device.blocking_reason, uiCopy)
        : device.profile_key ? uiCopy("Profil bestätigt: ", "Profile verified: ") + device.profile_key
        : uiCopy("Profilname nicht verfügbar", "Profile name unavailable");
      const simulationLabel = device.simulated ? `<small>${escapeHtml(uiCopy("Testmodus · garantiert ohne Netzwerkzugriff", "Simulation · no radio contact"))}</small>` : "";
      const phase = job.phase || stateName;
      const lastSeen = device.last_seen_at ? new Date(device.last_seen_at).toLocaleString(document.documentElement.lang || undefined) : uiCopy("nicht in dieser Installation bestätigt", "not verified in this installation");
      const productEvidence = device.product_id_provenance === "RADIO_INFO" ? uiCopy("vom Radio", "from radio") : device.product_id_provenance === "PROFILE_DERIVED" ? uiCopy("aus eindeutigem Profil", "from unique profile") : uiCopy("unbekannte Herkunft", "unknown origin");
      const ready = checks.get(job)?.verified === true && !device.simulated && !setupStatusUnknown;
      const label = blocked ? uiCopy("Profil prüfen", "Check profile")
        : stateName === "FAILED" ? uiCopy("Fehler", "Error")
        : (device.simulated || (simulation && job.device_id)) && ["VERIFIED", "ROLLED_BACK"].includes(stateName) ? "Simulation"
        : stateName === "VERIFIED" ? (ready ? uiCopy("bereit", "ready") : uiCopy("Nicht bestätigt", "Not verified"))
        : stateName === "ROLLED_BACK" ? (ready ? uiCopy("Wiederhergestellt", "Restored") : uiCopy("Rückbau prüfen", "Check restore"))
        : stateName === "ROLLBACK_NOT_REQUIRED" ? (checks.get(job)?.noRoutingWrite
          ? uiCopy("Serverziele unverändert", "Server settings unchanged") : uiCopy("Rückbau prüfen", "Check restore")) : phase;
      return `<article class="setup-rebuild-device ${blocked ? "is-blocked" : ""}"><input type="checkbox" name="setup-rebuild-device" data-setup-rebuild-device="${escapeHtml(device.device_id)}" ${checked && !blocked ? "checked" : ""} ${blocked || running ? "disabled" : ""} aria-label="${escapeHtml(uiCopy(device.name + " auswählen", "Select " + device.name))}">
        <div><strong>${escapeHtml(device.name)}</strong><small>${escapeHtml(device.device_id)} · ${escapeHtml(device.ip_address)}</small><small>${escapeHtml(uiCopy("Zuletzt bestätigt", "Last verified"))}: ${escapeHtml(lastSeen)}</small>${simulationLabel}</div>
        <div><small>${escapeHtml(device.model || uiCopy("Modell unbekannt", "Unknown model"))} · ${escapeHtml(device.firmware || uiCopy("Firmware unbekannt", "Unknown firmware"))}</small><small>${escapeHtml(device.product_id || uiCopy("Produkt-ID unbekannt", "Unknown product ID"))} (${escapeHtml(productEvidence)}) · ${escapeHtml(device.variant || uiCopy("Variante unbekannt", "Unknown variant"))} · ${escapeHtml(device.platform || uiCopy("Plattform unbekannt", "Unknown platform"))}</small><small>${escapeHtml(profile)}</small></div>
        <div><small>HTTP · CLI 17000<span data-setup-ssh="${escapeHtml(device.device_id)}" hidden> · SSH</span></small><small>Routing: ${escapeHtml(route)} · ${escapeHtml(audioLabel)}</small>${audioAction}</div>
        <div class="setup-rebuild-device-status">${statusPill(label, blocked || stateName === "FAILED" ? "bad" : ready ? "ready" : "pending")}</div></article>`;
    }).join("");
  }
  const cancel = document.getElementById("setup-rebuild-cancel");
  const rollback = document.getElementById("setup-rebuild-rollback");
  if (cancel) cancel.disabled = !running || checkingSetup || setupStatusUnknown || job?.cancel_requested === true;
  if (rollback) rollback.disabled = running || checkingSetup || setupStatusUnknown || !setupRollbackTargets(job).length;
  const allVerified = !setupStatusUnknown && verified > 0 && verified === rows.length
    && verified === (job?.summary?.total ?? rows.length);
  const progress = rows.map(row => setupCompletion?.setupStage(row.state, checks.get(row)?.verified));
  const current = job?.current_device_id ? jobDevices.get(job.current_device_id) : rows[0];
  const currentStep = current && setupCompletion?.setupStage(current.state, checks.get(current)?.verified);
  document.querySelectorAll("[data-setup-rebuild-step]").forEach((node) => {
    const key = node.dataset.setupRebuildStep;
    const sequence = ["identity", "backup", "route", "verify", "done"];
    const done = key === "done" ? ["completed", "rolled_back"].includes(job?.status) && allVerified
      : !setupStatusUnknown && !simulation && progress.length > 0 && progress.every(step => sequence.indexOf(step) > sequence.indexOf(key));
    const activeStep = running && currentStep === key && !setupStatusUnknown;
    node.classList.toggle("is-current", activeStep);
    if (activeStep) node.setAttribute("aria-current", "step");
    else node.removeAttribute("aria-current");
    node.dataset.jobDone = String(done);
  });
  const status = document.getElementById("setup-rebuild-status");
  if (status) {
    status.dataset.authoredCopy = "true";
    if (setupStatusUnknown) {
      const warning = document.createElement("div");
      warning.className = "setup-rebuild-error";
      warning.setAttribute("role", "alert");
      warning.textContent = uiCopy("Auftragsstatus nicht bestätigt. Das Setup kann noch laufen. Seite neu laden und den Auftrag prüfen, nicht erneut starten.",
        "Job status not confirmed. Setup may still be running. Reload the page to check the job; do not start it again.");
      status.replaceChildren(warning);
    }
    else if (!job) status.innerHTML = `<div class="empty">${escapeHtml(uiCopy("Noch kein Setup gestartet.", "No setup started yet."))}</div>`;
    else {
      const errors = (job.devices || []).filter((item) => item.last_error).map((item) => `<div class="setup-rebuild-error"><strong>${escapeHtml(item.device_id)}</strong>: ${escapeHtml(setupFailureHint(item.last_error, uiCopy))}</div>`).join("");
      const limited = job.status === "rollback_limited" && !simulation
        ? `<div class="setup-rebuild-error">${escapeHtml(uiCopy("Kontozustand, Umgebung und dauerhafte Übernahme nach Neustart sind nicht vollständig bestätigt.", "Account state, environment and persistence after reboot are not fully verified."))}</div>`
        : "";
      const summary = job.summary || {};
      const cleanup = (job.devices || []).filter((item) => item.evidence?.presentation_cleanup).map((item) => {
        const result = item.evidence.presentation_cleanup;
        const message = item.evidence.original_verified !== true
          ? uiCopy("Originaldarstellung nicht bestätigt. Sicherung und Gerätezustand prüfen.", "Original presentation not verified. Check the backup and device state.")
          : result.cleanup_verified === true
          ? uiCopy("Altes Patchpaket gesichert und vom Radio entfernt.", "Old patch package backed up and removed from the radio.")
          : uiCopy("Originaldarstellung bestätigt. Speicherbereinigung benötigt eine gesonderte Prüfung; keine automatische Wiederholung.", "Original presentation verified. Storage cleanup needs separate review; no automatic retry.");
        return `<div class="setup-rebuild-cleanup" role="status"><strong>${escapeHtml(item.device_id)}</strong>: ${simulation ? "Simulation · " : ""}${escapeHtml(message)}</div>`;
      }).join("");
      const restored = job.status === "rolled_back" || job.status?.startsWith("rollback_");
      const total = summary.total ?? rows.length;
      const summaryText = simulation
        ? uiCopy("Simulation · kein Radio geprüft", "Simulation · no radio checked")
        : !setupCompletion ? uiCopy("Abschlussprüfung nicht verfügbar.", "Final checks unavailable.")
        : restored
        ? uiCopy(`${verified}/${total} Radios vollständig wiederhergestellt`, `${verified}/${total} radios fully restored`)
        : uiCopy(`${verified}/${total} Radios verifiziert`, `${verified}/${total} radios verified`);
      const failures = summary.failed ? uiCopy(` · ${summary.failed} fehlgeschlagen`, ` · ${summary.failed} failed`) : "";
      status.innerHTML = `<div class="setup-rebuild-status-grid"><div><small>Job</small><strong>${escapeHtml(job.status)}</strong></div>
        <div><small>${escapeHtml(uiCopy("Fortschritt", "Progress"))}</small><strong>${setupCompletion?.setupProgress(job.progress) ?? "—"}</strong></div>
        <div><small>${escapeHtml(uiCopy("Aktuelles Radio", "Current radio"))}</small><strong>${escapeHtml(job.current_device_id || "—")}</strong></div>
        <div><small>Phase</small><strong>${escapeHtml(job.phase || job.current_state || "QUEUED")}</strong></div></div>
        <div class="setup-rebuild-summary"><strong>${escapeHtml(summaryText)}</strong>${escapeHtml(failures)}</div>${limited}
        ${job.error ? `<div class="setup-rebuild-error">${escapeHtml(setupFailureHint(job.error, uiCopy))}</div>` : ""}
        ${errors ? `<details open><summary>${escapeHtml(uiCopy("Fehlerdetails pro Radio", "Errors by radio"))}</summary>${errors}</details>` : ""}`;
      status.insertAdjacentHTML("beforeend", cleanup);
      if (["completed", "partial_failure", "failed", "cancelled", "rolled_back", "rollback_failed", "rollback_limited", "rollback_not_required"].includes(job.status)
          && setupCompletion && checks.size) {
        const details = document.createElement("section");
        details.className = "event-list";
        details.style.overflowWrap = "anywhere";
        status.querySelector(".setup-rebuild-summary").after(details);
        setupCompletion.renderSetupChecks(details, checks, uiCopy);
      }
    }
  }
}
