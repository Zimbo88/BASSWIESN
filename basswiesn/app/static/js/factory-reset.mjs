import { controlBinding } from "./control-state.mjs";

// A reset is bound to the exact candidate, not its position in a select.
// Replacing a profile is significant even if the public name and IP stay put.
export function resetBinding(device) {
  return device && !device.protected ? JSON.stringify([
    controlBinding(device), device.model, device.product_id, device.variant, device.platform,
  ]) : "";
}

export function acceptsResetResponse(result, target, execute) {
  if (!resetBinding(target) || !target.device_id ||
      result?.device?.device_id !== target.device_id || result.device.ip_address !== target.ip_address ||
      result.dry_run !== !execute || typeof result.eligible !== "boolean") return false;
  for (const field of ["model", "variant", "platform", "product_id"]) {
    if (target[field] && target[field] !== result.device[field]) return false;
  }
  // device_summary reports only X.Y.Z. A reset reports the complete build.
  // This compares the two representations for display, never to permit a
  // write: the backend validates the exact build and live identity itself.
  if (target.firmware && target.firmware !== result.device.firmware &&
      target.firmware !== result.device.firmware?.match?.(/\d+\.\d+\.\d+/)?.[0]) return false;
  if ((execute || result.eligible) && !target.ip_address) return false;
  if (!execute) return true;
  return result.eligible && typeof result.job_id === "string" && result.job_id.trim().length > 0 &&
    result.status === "FACTORY RESET SENT" && result.verified === false &&
    result.reconciliation_required === true && result.automatic_retry === false &&
    result.automatic_follow_up_probe === false && result.automatic_rollback === false &&
    result.reachability === "NOT OBSERVED" && result.next_status === "WAITING FOR MANUAL READBACK";
}

export function bindFactoryReset({ form, devices, postJson, refreshInventory, uiCopy, showToast, text, escapeHtml, isLeaving }) {
  const { device_id: select, acknowledged, confirmation } = form.elements;
  const identity = document.getElementById("factory-reset-identity");
  const status = document.getElementById("factory-reset-status");
  const output = document.getElementById("factory-reset-output");
  status.setAttribute("role", "status");
  const buttons = form.querySelectorAll("[data-factory-reset-action]");
  const selected = () => devices().find(d => d.device_id === select.value && !d.protected);
  let binding = null;
  let revision = 0;
  let busy = false;

  function disarm() {
    acknowledged.checked = false;
    confirmation.value = "";
  }

  function availability() {
    form.setAttribute("aria-busy", String(busy));
    const locked = busy || !binding;
    for (const control of [...buttons, acknowledged, confirmation]) control.disabled = locked;
  }

  function refreshTarget() {
    const device = selected();
    const next = resetBinding(device);
    if (binding !== next) {
      binding = next;
      revision++;
      disarm();
      output.textContent = "";
      status.textContent = "";
    }
    identity.innerHTML = device
      ? `<div class="event-row"><span>${escapeHtml(text(device.ip_address))}</span><strong data-authored-copy>${escapeHtml(text(device.name, device.device_id))}</strong><small>${escapeHtml(text(device.model))} · ${escapeHtml(text(device.firmware))}<br>Device ID ${escapeHtml(device.device_id)}</small></div>`
      : `<div class="empty">${escapeHtml(uiCopy("Kein geeignetes Radio ausgewählt.", "No eligible radio selected."))}</div>`;
    availability();
  }

  function showResult(target, message, detail = "", result = null) {
    status.innerHTML = `<div class="event-row"><span>${escapeHtml(message)}</span><strong data-authored-copy>${escapeHtml(target.name || target.device_id)} · ${escapeHtml(target.device_id)}</strong><small>${escapeHtml(detail)}</small></div>`;
    output.textContent = result ? JSON.stringify(result, null, 2) : "";
  }

  function failure(target, execute, error) {
    const reason = error?.payload?.detail;
    const rejected = reason?.error === "FACTORY_RESET_NOT_SENT" && reason.reconciliation_required === false;
    const message = !execute
      ? uiCopy("Vorschau nicht bestätigt", "Preview not confirmed")
      : rejected
        ? uiCopy("FACTORY RESET NICHT GESENDET", "FACTORY RESET NOT SENT")
        : uiCopy("Reset unbestätigt. Nicht wiederholen. Radio manuell prüfen.",
          "Reset unconfirmed. Do not retry. Check the radio manually.");
    showResult(target, message, String(error), reason);
    showToast(message, "error");
  }

  async function submit(event) {
    event.preventDefault();
    if (busy || isLeaving()) return;
    const execute = event.submitter?.dataset.factoryResetAction === "execute";
    const radio = selected();
    if (!radio || resetBinding(radio) !== binding) {
      refreshTarget();
      showToast(uiCopy("Wähle zuerst ein Radio aus.", "Select a radio first."), "error");
      return;
    }
    const target = { ...radio };
    const payload = {
      dry_run: !execute, acknowledged: acknowledged.checked, confirmation: confirmation.value,
    };
    if (execute && (!payload.acknowledged || payload.confirmation !== "FACTORY RESET RADIO")) {
      showToast(uiCopy("Bestätige die Warnung und gib FACTORY RESET RADIO exakt ein.",
        "Acknowledge the warning and type FACTORY RESET RADIO exactly."), "error");
      return;
    }
    const ticket = revision;
    const current = () => !isLeaving() && ticket === revision && resetBinding(selected()) === binding;
    const question = uiCopy("Dieses Radio unwiderruflich auf Werkseinstellungen zurücksetzen?",
      "Factory-reset this radio? This cannot be undone.");
    if (execute && !window.confirm(question + "\n" + target.device_id + " · " + target.ip_address)) return;
    if (!current()) return;
    busy = true;
    if (execute) disarm();
    availability();
    showResult(target, execute
      ? uiCopy("Sicherung und Reset werden angefordert…", "Requesting backup and reset…")
      : uiCopy("Exaktes Profil und Reset-Plan werden geprüft…", "Reviewing exact profile and reset plan…"));
    try {
      let result;
      try {
        result = await postJson(`/api/lab/devices/${encodeURIComponent(target.device_id)}/factory-reset`, payload);
        if (!acceptsResetResponse(result, target, execute)) {
          throw new Error(uiCopy("Antwort nicht eindeutig zuordenbar.", "Response could not be verified."));
        }
      } catch (error) {
        if (current()) failure(target, execute, error);
        return;
      }
      if (!current()) return;
      if (!execute) {
        showResult(target,
          result.eligible ? uiCopy("PROFIL BESTÄTIGT", "PROFILE VERIFIED") : uiCopy("BLOCKIERT", "BLOCKED"),
          result.blocking_reason || uiCopy("Die Sicherung wird unmittelbar vor dem Reset-Befehl erstellt.",
            "Backup will be created immediately before the reset command."), result);
        return;
      }
      // A receipt confirms dispatch ONLY. A failed cached-list refresh must
      // not rewrite history as "not sent" or suggest another destructive POST.
      const sent = uiCopy("FACTORY RESET GESENDET", "FACTORY RESET SENT");
      const verify = uiCopy("Gerätezustand nicht bestätigt. Bitte manuell prüfen.",
        "Device state unverified. Please check manually.");
      showResult(target, sent, verify, result);
      let complete = false;
      try { complete = await refreshInventory(); } catch { /* cached list unavailable */ }
      const lostInventory = revision === ticket + 1 && !binding && !selected();
      if (!complete && !isLeaving() && (current() || lostInventory)) {
        const warning = uiCopy("Radioliste nicht bestätigt.", "Radio list not confirmed.");
        showResult(target, sent, verify + " " + warning, result);
      }
    } finally {
      busy = false;
      availability();
    }
  }

  select.addEventListener("change", refreshTarget);
  form.addEventListener("submit", submit);
  window.addEventListener("pagehide", () => {
    revision++;
    disarm();
  });
  refreshTarget();
  return { refreshTarget };
}
