import { PatchChoice, supportsPresentation } from "./setup-patch-choice.mjs";
import { activeJob } from "./setup-job-monitor.mjs";

// A repeated inventory row must never stand in for a missing selected radio.
export function completeSelection(ids, selected) {
  const available = new Set(selected.map(device => device.device_id));
  return ids.length === selected.length && new Set(ids).size === ids.length
    && ids.every(id => available.has(id)) && selected.every(device =>
      device.eligible === true && device.identity_verified !== false && device.protected !== true);
}

// Name, last-seen time and inventory order can change without altering a draft.
const targetFields = ["ip_address", "model", "firmware", "product_id", "variant", "platform",
  "profile_key", "presentation_supported", "presentation_unavailable_reason"];

export function sameSetupTargets(inventory, selected) {
  const known = new Map(inventory.map(device => [device.device_id, device]));
  return selected.every(row => {
    const original = known.get(row.device_id);
    return original && targetFields.every(key => original[key] === row[key]);
  });
}

export function bindSetupSelection({
  document, state, uiCopy, escapeHtml, getLabels, locked, forgetSetupPreview, updateReset, resetDiscovery,
}) {
  const control = document.getElementById("setup-rebuild-presentation");
  const list = document.getElementById("setup-patch-list");
  const setupPatches = new PatchChoice(control, list);
  let reselect = false;
  control.addEventListener("change", forgetSetupPreview);
  list.addEventListener("change", forgetSetupPreview);
  document.getElementById("setup-rebuild-devices")?.addEventListener("change", () => {
    reselect = false;
    forgetSetupPreview();
  });
  document.getElementById("setup-rebuild-playback")?.addEventListener("change", forgetSetupPreview);
  document.getElementById("setup-rebuild-host")?.addEventListener("change", () => {
    forgetSetupPreview();
    resetDiscovery();
  });

  function setupRebuildHost() {
    return String(document.getElementById("setup-rebuild-host")?.value || "").trim();
  }

  function setupRebuildSelectedIds() {
    return Array.from(document.querySelectorAll("[data-setup-rebuild-device]:checked")).map((node) => node.dataset.setupRebuildDevice).filter(Boolean);
  }

  function replaceDevices(devices) {
    // Reconcile before rendering drops missing/disabled checkboxes. A smaller
    // set of radios is a different operation, even if some choices survived.
    const ids = setupRebuildSelectedIds();
    const previous = state.setupRebuildDevices.filter(row => ids.includes(row.device_id));
    state.setupRebuildDevices = devices.map(row => row.identity_verified === false || row.protected === true
      ? {...row, eligible:false} : row);
    if (!ids.length || activeJob(state.setupRebuildJob)) return;
    const next = state.setupRebuildDevices.filter(row => ids.includes(row.device_id));
    if (completeSelection(ids, previous) && completeSelection(ids, next) && sameSetupTargets(previous, next)) return;
    reselect = true;
    for (const box of document.querySelectorAll("[data-setup-rebuild-device]:checked")) box.checked = false;
    document.getElementById("setup-rebuild-playback").checked = false;
    forgetSetupPreview();
  }

  const reselectHint = () => uiCopy("Radioauswahl geändert. Bitte neu auswählen.", "Radio selection changed. Please select again.");

  function setupSelection() {
    if (setupPatches.restoreBlocked) throw new Error(getLabels().restoreBlocked);
    const presentation = document.getElementById("setup-rebuild-presentation")?.value || "normal";
    const ids = setupRebuildSelectedIds();
    const selected = state.setupRebuildDevices.filter(device => ids.includes(device.device_id));
    if (reselect || !completeSelection(ids, selected)) throw new Error(reselectHint());
    if (presentation === "original" && selected.some(item => !supportsPresentation(item))) {
      throw new Error(getLabels().restoreBlocked);
    }
    const byDevice = presentation === "patched" ? setupPatches.selection(selected) : null;
    if (presentation === "patched" && (!byDevice || !Object.values(byDevice).some(parts => parts.length))) {
      throw new Error(getLabels().empty);
    }
    return {
      device_ids: ids,
      ...(byDevice ? {presentation_by_device: byDevice} : {}),
      server_host: setupRebuildHost(),
      playback_test: presentation !== "original" && Boolean(document.getElementById("setup-rebuild-playback")?.checked),
      presentation_mode: presentation,
    };
  }

  function updateSetupPresentationChoice() {
    const ids = setupRebuildSelectedIds();
    const selected = state.setupRebuildDevices.filter((device) => ids.includes(device.device_id));
    const complete = completeSelection(ids, selected);
    const labels = getLabels();
    setupPatches.update(complete ? selected : [], labels, state.setupRebuildJob);
    const restore = control.value === "original";
    const active = activeJob(state.setupRebuildJob);
    document.getElementById("setup-routing-policy").hidden = restore;
    const restorePolicy = document.getElementById("setup-restore-policy");
    restorePolicy.hidden = !restore;
    if (restorePolicy.textContent !== labels.restoreHelp) restorePolicy.textContent = labels.restoreHelp;
    // With no new selection the steps still describe the last job. A draft
    // must never inherit its green progress or relabel a restore as routing.
    const draft = !active && (ids.length > 0 || restore || reselect);
    const restoreStep = draft ? restore : state.setupRebuildJob?.plan?.options?.presentation_mode === "original";
    for (const step of document.querySelectorAll("[data-setup-rebuild-step]")) {
      step.classList.toggle("is-done", !draft && step.dataset.jobDone === "true");
      if (step.dataset.setupRebuildStep === "route") {
        const title = "3 " + (restoreStep ? labels.modeOriginal : labels.target);
        if (step.textContent !== title) step.textContent = title;
      }
    }
    const blocked = active || locked() || reselect || !complete || Boolean(setupPatches.restoreBlocked);
    updateReset();
    document.getElementById("setup-rebuild-start").disabled = blocked;
    document.getElementById("setup-rebuild-preview").disabled = blocked;
    const ssh = new Set();
    if ((restore && !setupPatches.restoreBlocked) || (active && state.setupRebuildJob.plan?.options?.ssh_required)) {
      for (const id of ids) ssh.add(id);
    } else if (control.value === "patched") {
      for (const input of document.querySelectorAll("#setup-patch-list input:checked")) ssh.add(input.dataset.radio);
    }
    for (const node of document.querySelectorAll("[data-setup-ssh]")) {
      node.hidden = !ssh.has(node.dataset.setupSsh);
    }
    const playback = document.getElementById("setup-rebuild-playback");
    if (playback) {
      if (active || restore) playback.checked = !restore && state.setupRebuildJob?.plan?.options?.playback_test === true;
      playback.disabled = restore || active;
    }
    renderSetupChoiceHint(control, selected, labels, complete);
  }

  function renderSetupChoiceHint(control, selected, labels, complete) {
    let note = document.getElementById("setup-mode-hint");
    if (!note) {
      note = document.createElement("p");
      note.id = "setup-mode-hint";
      note.setAttribute("role", "status");
      note.dataset.authoredCopy = "true";
      control.setAttribute("aria-describedby", note.id);
      control.closest("label").after(note);
    }
    const unavailable = selected.filter(device => !supportsPresentation(device)).map(device => {
      const reason = device.presentation_unavailable_reason === "NO_DISPLAY" || device.model === "SoundTouch 10"
        ? labels.noDisplay
        : labels.unverified;
      return `${device.name || device.device_id} (${reason})`;
    });
    const reason = unavailable.join(", ");
    let message;
    if (reselect) message = reselectHint();
    else if (setupPatches.restoreBlocked) message = [labels.restoreBlocked, reason].filter(Boolean).join("\n");
    else if (!complete) message = uiCopy("Auswahl unvollständig. Bitte neu laden.", "Incomplete selection. Please reload.");
    else if (!selected.length) message = labels.pick;
    else if (control.value === "original") message = labels.restoring;
    else {
      const status = control.value === "patched" ? setupPatches.summary(labels) : labels.normal;
      message = [status, reason && labels.normalOnly + " " + reason].filter(Boolean).join("\n");
    }
    if (message !== note.textContent) note.textContent = message;
    note.hidden = !message;
  }

  function renderSetupRebuildTargets() {
    const select = document.getElementById("setup-rebuild-host");
    const help = document.getElementById("setup-rebuild-host-help");
    if (!select) return;
    const previous = select.value;
    const job = state.setupRebuildJob;
    if (activeJob(job)) {
      const target = job.target_server?.host;
      select.replaceChildren(new Option(target || "—", target || ""));
      select.disabled = true;
      if (help) help.textContent = uiCopy("Serverziel des laufenden Auftrags.", "Server for the running setup.");
      return;
    }
    if (!state.setupRebuildTargets.length) {
      select.innerHTML = `<option value="">${escapeHtml(uiCopy("Keine geeignete LAN-Adresse erkannt", "No suitable LAN address detected"))}</option>`;
      select.disabled = true;
      if (help) help.textContent = uiCopy(
        "Verbinde BASSWIESN mit demselben LAN wie das Radio und aktualisiere die Auswahl.",
        "Connect BASSWIESN to the same LAN as the radio, then refresh the address list.",
      );
      return;
    }
    select.disabled = false;
    const configuredLabel = escapeHtml(uiCopy("konfiguriert", "configured"));
    select.innerHTML = state.setupRebuildTargets.map((item) => `<option value="${escapeHtml(item.host)}">${escapeHtml(item.host)} · ${escapeHtml(item.interface)}${item.configured ? ` · ${configuredLabel}` : ""}</option>`).join("");
    if (state.setupRebuildTargets.some((item) => item.host === previous)) select.value = previous;
    if (help) help.textContent = state.setupRebuildTargets.length > 1
      ? uiCopy(
        "Mehrere LAN-Adressen sind erreichbar. Wähle das Netz, in dem sich das Radio befindet.",
        "Multiple LAN addresses are available. Choose the network your radio is connected to.",
      )
      : uiCopy(
        "Diese LAN-Adresse wird dem Radio als BASSWIESN-Serverziel angezeigt.",
        "This LAN address is shown to the radio as its BASSWIESN server target.",
      );
  }

  function clear() {
    reselect = false;
    setupPatches.clear();
    document.getElementById("setup-rebuild-playback").checked = false;
    control.value = "normal";
  }

  return {
    host: setupRebuildHost, selectedIds: setupRebuildSelectedIds, request: setupSelection,
    render: updateSetupPresentationChoice, renderTargets: renderSetupRebuildTargets, clear, replaceDevices,
  };
}
