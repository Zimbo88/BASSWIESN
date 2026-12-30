import { bindSetupSelection, completeSelection, sameSetupTargets } from "./setup-selection.mjs";
import * as setupServer from "./setup-server-preview.js";
import * as setupCompletion from "./setup-completion.mjs";
import * as setupView from "./setup-job-view.mjs";
import * as monitor from "./setup-job-monitor.mjs";

export function mountSetup({
  document, state, clock, confirm, discovery, getLabels, uiCopy, escapeHtml, statusPill,
  getJson, postJson, showToast, showApiError,
}) {
  let setupRevision = 0;
  let checkingSetup = false;
  // A valid initial jobs/latest receipt is required even if inventory is available.
  let setupStatusUnknown = true;
  let setupNetworkReset;
  const selection = bindSetupSelection({
    document, state, uiCopy, escapeHtml, getLabels, forgetSetupPreview,
    locked: () => checkingSetup || setupStatusUnknown,
    updateReset: () => setupNetworkReset?.update(),
    resetDiscovery: () => discovery()?.reset(),
  });

  function forgetSetupPreview() {
    ++setupRevision;
    setupNetworkReset?.invalidate();
    selection.render();
    const box = document.getElementById("setup-server-check");
    if (box) { box.hidden = true; box.replaceChildren(); }
    if (state.setupRebuildPreview) {
      const output = document.getElementById("setup-rebuild-output");
      if (output) output.textContent = "";
      state.setupRebuildPreview = null;
    }
  }

  async function checkSetupSelection(request) {
    forgetSetupPreview();
    const revision = setupRevision;
    const result = await setupServer.previewSelection(postJson, request, selection.request, uiCopy, getLabels());
    if (revision !== setupRevision) throw new Error(uiCopy("Bitte Auswahl erneut prüfen.", "Check the selection again."));
    if (result.plan.ready_for_start === true && !sameSetupTargets(state.setupRebuildDevices, result.plan.devices)) {
      throw new Error(uiCopy("Radioprofil geändert. Bitte Liste aktualisieren.", "Radio profile changed. Refresh the list."));
    }
    const box = document.getElementById("setup-server-check");
    if (box && result.lines.length) {
      box.replaceChildren(...result.lines.map((line, i) => {
        const el = document.createElement(i === 0 ? "strong" : "div");
        el.textContent = line;
        return el;
      }));
      box.hidden = false;
    }
    return result;
  }

  function renderSetupRebuild(submitted = false) {
    const list = document.getElementById("setup-rebuild-devices");
    if (!list) return;
    const job = state.setupRebuildJob;
    const simulation = job?.plan?.dry_run === true || job?.plan?.options?.simulation === true;
    const running = monitor.activeJob(job);
    // Checkmarks belonging to an active job are progress, not the next draft.
    // A fast job may already be finished when the start response arrives.
    const clearDraft = !running && (submitted || list.dataset.activeJob === "true");
    if (running || clearDraft) selection.renderTargets();
    list.dataset.activeJob = String(running);
    const selectedIds = running ? job.selected_device_ids || [] : clearDraft ? [] : selection.selectedIds();
    if (clearDraft) selection.clear();
    list.dataset.authoredCopy = "true";
    setupView.renderSetupEvidence({
      document, list, job, devices: state.setupRebuildDevices, selectedIds, running, simulation,
      setupCompletion, setupStatusUnknown, checkingSetup, uiCopy, escapeHtml, statusPill,
    });
    selection.render();
    const output = document.getElementById("setup-rebuild-output");
    if (output && (state.setupRebuildJob || state.setupRebuildPreview || state.setupRebuildDevices.length)) {
      output.textContent = JSON.stringify(state.setupRebuildPreview || state.setupRebuildJob || { devices: state.setupRebuildDevices }, null, 2);
    }
    discovery()?.render();
  }

  async function refreshSetupRebuildDevices(current = () => true) {
    forgetSetupPreview();
    const [devices, targets] = await Promise.all([
      getJson("/api/setup/rebuild/devices"),
      getJson("/api/setup/rebuild/server-targets"),
    ]);
    if (!current()) return null;
    selection.replaceDevices(devices);
    state.setupRebuildTargets = targets.candidates || [];
    selection.renderTargets();
    renderSetupRebuild();
    return state.setupRebuildDevices;
  }

  const matchesSetupJob = (job, reply) => monitor.matchesJob(job, reply, setupServer.matchesPlan);
  const setupMonitor = monitor.createSetupMonitor({
    clock,
    current: () => state.setupRebuildJob,
    read: id => getJson(`/api/setup/rebuild/jobs/${encodeURIComponent(id)}`),
    matchesPlan: setupServer.matchesPlan,
    accept(current) {
      state.setupRebuildJob = current;
      renderSetupRebuild();
    },
    unconfirmed(error) {
      setupStatusUnknown = true;
      renderSetupRebuild();
      const output = document.getElementById("setup-rebuild-output");
      if (output) output.textContent = String(error);
    },
  });

  async function loadSetupRebuildState(read) {
    const previous = state.setupRebuildJob;
    const [devices, targets] = await Promise.all([
      read.list("/api/setup/rebuild/devices"), read.object("/api/setup/rebuild/server-targets"),
    ]);
    if (!read.current()) return false;
    try {
      const latest = await read.object("/api/setup/rebuild/jobs/latest");
      if (!read.current()) return false;
      // A concurrent refresh cannot replace a job accepted or polled in the meantime.
      if (checkingSetup || previous !== state.setupRebuildJob) return false;
      selection.replaceDevices(devices ?? []);
      state.setupRebuildTargets = targets?.candidates || [];
      const noJob = latest?.status === "none" && (latest.job_id === "" || latest.job_id == null);
      if (!noJob && !monitor.knownJob(latest)) throw new Error("SETUP_STATUS_MISSING");
      if (previous?.job_id && previous.job_id === latest.job_id && !matchesSetupJob(previous, latest)) {
        throw new Error("SETUP_JOB_MISMATCH");
      }
      setupStatusUnknown = false;
      state.setupRebuildJob = latest?.job_id ? latest : null;
      if (!setupNetworkReset) {
        // This separate LAB control must never block the ordinary setup flow.
        import("./setup-network-reset.mjs").then(({bindNetworkReset}) => {
          setupNetworkReset ??= bindNetworkReset(document.getElementById("setup-network-reset"), {
            postJson, copy: uiCopy, selection: selection.selectedIds, radios: () => state.setupRebuildDevices,
            available: () => document.body.classList.contains("lab-mode")
              && !setupStatusUnknown && !monitor.activeJob(state.setupRebuildJob),
            isBusy: () => checkingSetup,
            setBusy(active) {
              checkingSetup = active;
              document.getElementById("setup-rebuild-assistant").inert = active;
              if (!active) selection.render();
            },
          });
        }).catch(() => { document.getElementById("setup-network-reset").hidden = true; });
      }
      setupMonitor.watch(monitor.activeJob(state.setupRebuildJob) ? state.setupRebuildJob.job_id : null);
    } catch {
      if (!read.current() || checkingSetup || previous !== state.setupRebuildJob) return false;
      setupStatusUnknown = true;
    }
    selection.renderTargets();
    renderSetupRebuild();
    return !setupStatusUnknown;
  }

  document.getElementById("setup-rebuild-refresh")?.addEventListener("click", async function refreshSetupList(event) {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      await refreshSetupRebuildDevices();
      showToast(uiCopy("Radio- und Serverauswahl wurden aktualisiert.", "Radio and server lists refreshed."));
    } catch (error) {
      showApiError(error, uiCopy("Radios konnten nicht gelesen werden", "Could not read the radio list"));
    } finally { button.disabled = false; }
  });

  document.getElementById("setup-rebuild-devices")?.addEventListener("click", async function verifySetupAudio(event) {
    const button = event.target.closest("[data-setup-audio-safety]");
    if (!button) return;
    const deviceId = button.dataset.setupAudioSafety;
    const device = state.setupRebuildDevices.find((item) => item.device_id === deviceId);
    if (device?.eligible !== true || checkingSetup || setupStatusUnknown || button.disabled) return;
    if (!confirm(uiCopy(`${device.name} wird identifiziert, ohne Audiostart auf Lautstärke 1 gesetzt und anschließend mit STOP/STANDBY gesichert. Fortfahren?`,
      `Verify ${device.name}, set volume to 1 without starting playback, then stop playback or switch to standby. Continue?`))) return;
    button.disabled = true;
    checkingSetup = true;
    let verified = null;
    try {
      forgetSetupPreview();
      const result = await postJson(`/api/setup/rebuild/devices/${encodeURIComponent(deviceId)}/audio-safety/verify`, {
        confirm_stop_and_volume_one: true,
      });
      if (result?.device_id !== deviceId || result.identity_verified !== true || result.final_volume !== 1
          || result.final_muted !== false || result.stopped !== true || result.standby !== true) {
        throw new Error(uiCopy("Rückmeldung unvollständig oder abweichend. Prüfe den Zustand des Radios.", "Readback missing or inconsistent. Check the radio's current state."));
      }
      await refreshSetupRebuildDevices();
      verified = result;
      showToast(uiCopy("Audio-Sicherheitsprüfung bestanden: Identität, STOP/STANDBY und Lautstärke 1 bestätigt.", "Audio check passed: identity, STOP/STANDBY and volume 1 verified."));
    } catch (error) {
      showApiError(error, uiCopy("Audio-Sicherheitsprüfung fehlgeschlagen", "Audio safety check failed"));
    } finally {
      checkingSetup = false;
      renderSetupRebuild();
      const output = document.getElementById("setup-rebuild-output");
      if (output && verified) output.textContent = JSON.stringify(verified, null, 2);
    }
  });

  function setupPreviewProblem(result) {
    if (result.audio_safety_blocked) return uiCopy("Audiotest gesperrt. Prüfe die Audio-Sperre am betroffenen Radio oder wähle den Audiotest ab.", "Playback test locked. Check the audio lock on the affected radio or turn the test off.");
    if (result.presentation_blocked) return uiCopy("Nicht alle Radios unterstützen diese Anzeigeoption. Normal wählen oder getrennt einrichten.", "This display option is unavailable for some radios. Choose Normal or set them up separately.");
    return uiCopy("Setup nicht bereit. Prüfe die Geräteprofile.", "Setup not ready. Check the radio profiles.");
  }

  function reviewedSelection() {
    const request = selection.request();
    if (!request.device_ids.length) throw new Error(uiCopy("Bitte mindestens ein Radio auswählen.", "Select at least one radio."));
    if (!request.server_host) throw new Error(uiCopy("Keine geeignete BASSWIESN-LAN-Adresse verfügbar.", "No suitable BASSWIESN LAN address available."));
    return request;
  }

  document.getElementById("setup-rebuild-preview")?.addEventListener("click", async function previewSetup() {
    if (checkingSetup || setupStatusUnknown) return;
    try {
      const request = reviewedSelection();
      const deviceIds = request.device_ids;
      const {plan: result} = await checkSetupSelection(request);
      state.setupRebuildPreview = result;
      const output = document.getElementById("setup-rebuild-output");
      if (output) output.textContent = JSON.stringify(result, null, 2);
      const details = document.getElementById("setup-rebuild-details");
      if (details) details.open = true;
      const ready = result.ready_for_start === true;
      showToast(ready ? uiCopy(`Vorschau für ${deviceIds.length} Radio(s) bereit.`, `Preview ready for ${deviceIds.length} radio(s).`) : setupPreviewProblem(result), ready ? "ok" : "warning");
    } catch (error) { showApiError(error, uiCopy("Vorschau fehlgeschlagen", "Setup preview failed")); }
  });

  document.getElementById("setup-rebuild-start")?.addEventListener("click", async function startSetup(event) {
    const button = event.currentTarget;
    if (checkingSetup || setupStatusUnknown || button.disabled) return;
    checkingSetup = true;
    let submitted = false;
    try {
      const request = reviewedSelection();
      const deviceIds = request.device_ids;
      const {playback_test:playbackTest, presentation_mode:presentationMode} = request;
      const selected = state.setupRebuildDevices.filter((item) => deviceIds.includes(item.device_id));
      if (!completeSelection(deviceIds, selected)) throw new Error(setupPreviewProblem({}));
      if (presentationMode === "original" && selected.some(item => item.presentation_supported !== true)) throw new Error(setupPreviewProblem({presentation_blocked:true}));
      if (playbackTest && selected.some(item => item.audio_safety_locked)) throw new Error(setupPreviewProblem({audio_safety_blocked:true}));
      button.disabled = true;
      const {plan, lines} = await checkSetupSelection(request);
      if (plan.ready_for_start !== true) throw new Error(setupPreviewProblem(plan));
      const revision = setupRevision;
      const message = setupServer.confirmationText(request, selected, lines, getLabels());
      if (!confirm(message)) return;
      if (revision !== setupRevision || !setupServer.sameRequest(request, selection.request())) {
        throw new Error(uiCopy("Bitte Auswahl erneut prüfen.", "Check the selection again."));
      }
      forgetSetupPreview();
      submitted = true;
      const started = await postJson("/api/setup/rebuild/start", {
        ...request,
        presentation_acknowledged: presentationMode === "patched",
        restore_acknowledged: presentationMode === "original",
        dry_run: false,
      });
      if (!monitor.knownJob(started) || !setupServer.matchesPlan(plan, started)) {
        throw new Error("SETUP_JOB_MISMATCH");
      }
      state.setupRebuildJob = started;
      checkingSetup = false;
      renderSetupRebuild(true);
      if (monitor.activeJob(started)) setupMonitor.watch(started.job_id);
    } catch (error) {
      // A missing response does not imply the server failed to start the operation.
      if (submitted && ![400, 401, 403, 422].includes(error.status)) {
        setupStatusUnknown = true;
        renderSetupRebuild(true);
      } else submitted = false;
      showApiError(error, uiCopy("Setup nicht bestätigt", "Setup not confirmed"));
    } finally {
      checkingSetup = false;
      if (!submitted) selection.render();
    }
  });

  document.getElementById("setup-rebuild-cancel")?.addEventListener("click", async function cancelSetup(event) {
    const job = state.setupRebuildJob;
    if (!job?.job_id || checkingSetup || setupStatusUnknown || event.currentTarget.disabled) return;
    checkingSetup = true;
    renderSetupRebuild();
    try {
      const reply = await postJson(`/api/setup/rebuild/jobs/${encodeURIComponent(job.job_id)}/cancel`, {});
      // The status poll can finish the job while the cancellation is in flight.
      if (state.setupRebuildJob !== job || setupStatusUnknown) return;
      if (!matchesSetupJob(job, reply) || reply.cancel_requested !== true) throw new Error("SETUP_JOB_MISMATCH");
      // A request to cancel is not a terminal result. Keep polling for that.
      state.setupRebuildJob = {...job, cancel_requested: true};
    } catch (error) {
      if (state.setupRebuildJob === job) showApiError(error, uiCopy("Abbruch nicht bestätigt", "Cancellation not confirmed"));
    } finally {
      checkingSetup = false;
      renderSetupRebuild();
    }
  });

  document.getElementById("setup-rebuild-rollback")?.addEventListener("click", async function rollbackSetup(event) {
    const job = state.setupRebuildJob;
    const targets = setupView.setupRollbackTargets(job);
    if (!targets.length || checkingSetup || setupStatusUnknown || event.currentTarget.disabled) return;
    const names = targets.map(row => {
      const radio = state.setupRebuildDevices.find(item => item.device_id === row.device_id);
      return radio ? `${radio.name} (${row.device_id})` : row.device_id;
    });
    if (!confirm([
      uiCopy("Wiederherstellung aus dem letzten Auftrag, unabhängig von den aktuellen Häkchen:", "Restore from the last job, regardless of the current checkboxes:"),
      ...names,
      uiCopy("Gesicherte Serverziele und Anzeigeeinstellungen wiederherstellen? Jedes Radio wird einzeln geprüft. Fehlt ein erforderlicher Nachweis, wird dieses Radio übersprungen.", "Restore server settings and display preferences? Each radio is checked separately. Radios missing required evidence are skipped."),
      uiCopy("Nur neu installierte Display-/Bootlogo-Patches werden entfernt. Das geprüfte inaktive Paket wird auf dem Radio archiviert. Ein Neustart kann nötig sein. Konto und Umgebung lassen sich nicht vollständig wiederherstellen.", "Only newly installed display or boot logo patches will be removed. The verified inactive package will be archived on the radio. A reboot may be needed. The account and environment cannot be fully restored.")
    ].join("\n"))) return;
    checkingSetup = true;
    forgetSetupPreview();
    renderSetupRebuild();
    try {
      const restored = await postJson(`/api/setup/rebuild/jobs/${encodeURIComponent(job.job_id)}/rollback`, {});
      if (state.setupRebuildJob !== job) return;
      if (!matchesSetupJob(job, restored) ||
          !["rolled_back", "rollback_limited", "rollback_failed", "rollback_not_required"].includes(restored.status)) {
        throw new Error("SETUP_JOB_MISMATCH");
      }
      state.setupRebuildJob = restored;
    } catch (error) {
      if (state.setupRebuildJob !== job) return;
      setupStatusUnknown = true;
      showApiError(error, uiCopy("Rückbau nicht bestätigt. Auftrag vor einem weiteren Versuch neu laden.", "Restore not confirmed. Reload the job before trying again."));
    } finally {
      checkingSetup = false;
      renderSetupRebuild();
    }
  });

  function refreshLocale() {
    forgetSetupPreview();
    selection.renderTargets();
    renderSetupRebuild();
  }

  return {
    host: selection.host, updateChoice: selection.render, refreshLocale,
    forgetPreview: forgetSetupPreview, refreshInventory: refreshSetupRebuildDevices, load: loadSetupRebuildState,
  };
}
