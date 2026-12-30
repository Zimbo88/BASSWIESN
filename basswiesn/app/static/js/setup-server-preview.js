import { supportsPresentation } from "./setup-patch-choice.mjs";

// This only compares cached addresses. It cannot authorize routing changes.
function samePatches(request, options) {
  const expected = request.presentation_by_device;
  const actual = options?.presentation_by_device;
  if (request.presentation_mode !== "patched") return expected === undefined && actual === undefined;
  const ids = request.device_ids;
  return [expected, actual].every(map => map && !Array.isArray(map) && typeof map === "object"
      && Object.keys(map).length === ids.length)
    && ids.every(id => {
      const choice = expected[id];
      return Array.isArray(choice) && Array.isArray(actual[id]) && choice.length === actual[id].length
        && new Set(choice).size === choice.length
        && choice.every((part, i) => ["display", "bootlogo"].includes(part) && part === actual[id][i]);
    }) && ids.some(id => expected[id].length > 0);
}

export function sameRequest(a, b) {
  return a.server_host === b.server_host && a.playback_test === b.playback_test
    && a.presentation_mode === b.presentation_mode && samePatches(a, b)
    && a.device_ids.length === b.device_ids.length
    && a.device_ids.every((id, i) => id === b.device_ids[i]);
}

// Use the last accepted plan, never the editable form, when polling a job.
function sameTargets(list, ids) {
  return Array.isArray(list) && list.length === ids.length && list.every((id, i) => ids[i] === id);
}

export function matchesPlan(expected, job) {
  const actual = job?.plan;
  const ids = expected?.device_ids;
  const target = expected?.target_server;
  if (!Array.isArray(ids) || !ids.length || !expected.options || !actual?.options || !target?.host) return false;
  const exactTargets = [job.selected_device_ids, actual.device_ids].every(list => sameTargets(list, ids));
  const exactServer = [job.target_server, actual.target_server].every(server =>
    server?.host === target.host && ["web", "cloud", "debug"].every(key =>
      Number.isInteger(target.ports?.[key]) && server.ports?.[key] === target.ports[key]));
  const options = expected.options;
  // Only previously submitted jobs can legitimately omit the map on both
  // sides. Never apply this compatibility rule to a new browser preview.
  const legacyPair = options.presentation_mode === "patched"
    && !Object.hasOwn(options, "presentation_by_device")
    && !Object.hasOwn(actual.options, "presentation_by_device");
  return exactTargets && exactServer
    && ["presentation_mode", "playback_test", "pair_account", "ssh_required", "simulation"]
      .every(key => options[key] === actual.options[key])
    && (expected.dry_run ?? options.simulation) === actual.dry_run
    && (legacyPair || samePatches({...options, device_ids:ids}, actual.options));
}

const plainLabel = value => String(value).replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, " ");

// Keep translated instructions separate from arbitrary, user-chosen radio
// names. A newline in a name must never look like a second instruction.
export function confirmationText(request, selected, lines, labels) {
  const restore = request.presentation_mode === "original";
  const patched = request.presentation_mode === "patched";
  const targets = selected.map(item => plainLabel(item.name || item.device_id)
    + " (" + plainLabel(item.device_id) + ")").join("\n");
  const sections = restore
    ? [labels.modeOriginal, targets, labels.confirmRestore]
    : [patched ? labels.modePatched : labels.modeNormal, targets, ...lines, labels.confirmSetup,
      patched ? labels.confirmPatch : labels.unchanged];
  if (!restore && request.playback_test) sections.push(labels.confirmAudio);
  sections.push(labels.confirmContinue);
  if (sections.some(line => typeof line !== "string" || !line.trim())) throw new Error("SETUP_CONFIRMATION_INCOMPLETE");
  return sections.join("\n");
}

export function serverSummary(plan, request, copy, labels) {
  const rows = new Map((Array.isArray(plan?.devices) ? plan.devices : []).map(row => [row?.device_id, row]));
  const target = plan?.target_server;
  const playback = request.presentation_mode !== "original" && request.playback_test;
  if (!request.device_ids.length || rows.size !== request.device_ids.length
      || (Object.hasOwn(plan, "device_ids") && !sameTargets(plan.device_ids, request.device_ids))
      || rows.size !== plan.devices.length || new Set(request.device_ids).size !== rows.size
      || !request.device_ids.every(id => typeof id === "string" && id.trim() && rows.has(id))
      || (plan.ready_for_start === true && (plan.audio_safety_blocked || plan.presentation_blocked
        || plan.devices.some(device => device.eligible === false || device.identity_verified === false
          || device.protected === true || (request.presentation_mode === "original" && !supportsPresentation(device)))))
      || !request.server_host || request.server_host !== target?.host || !Number.isInteger(target?.ports?.cloud)
      || target.ports.cloud < 1 || target.ports.cloud > 65535
      || !["normal","patched","original"].includes(request.presentation_mode)
      || request.presentation_mode !== plan.options?.presentation_mode
      || !samePatches(request, plan.options)
      || playback !== plan.options.playback_test) {
    throw new Error(copy("Vorschau passt nicht zur Auswahl. Bitte erneut prüfen.",
      "The preview does not match your selection. Please check again."));
  }
  if (request.presentation_mode === "original") return [];
  const heading = labels?.target ? labels.target + ": "
    : copy("Gespeicherte Serveradresse im Vergleich zu ", "Saved server address compared with ");
  const lines = [heading + target.host + ":" + target.ports.cloud];
  for (const id of request.device_ids) {
    const row = rows.get(id);
    const note = row.saved_marge_target === "DIFFERENT"
      ? labels?.different || copy("Adresse weicht ab – Ziel vor dem Wechsel prüfen", "Different address – check destination before switching")
      : row.saved_marge_target === "SAME"
        ? labels?.same || copy("Adresse stimmt überein", "Address matches")
        : labels?.unknown || copy("Kein verlässlicher Vergleich möglich", "No reliable comparison available");
    const name = plainLabel(row.name || id);
    lines.push(name + ": " + note);
    if (request.presentation_mode === "patched") {
      const choice = request.presentation_by_device[id];
      if (JSON.stringify(choice) !== JSON.stringify(row.presentation_required)
          || (choice.length && !supportsPresentation(row))) {
        throw new Error(copy("Patch-Auswahl nicht bestätigt.", "Patch selection not confirmed."));
      }
      lines.push("  " + id + ": " + (choice.length
        ? choice.map(part => labels?.[part] || part).join(" + ")
        : labels?.unchanged || copy("Keine Firmwareänderung", "No firmware changes")));
    }
  }
  lines.push(labels?.cached || copy("Nur der zuletzt gespeicherte Dienst (Marge), keine Live-Prüfung.",
    "Last saved service address (Marge) only, not a live check."));
  return lines;
}

export async function previewSelection(post, request, current, copy, labels) {
  const plan = await post("/api/setup/rebuild/preview", request);
  if (!sameRequest(request, current())) {
    throw new Error(copy("Auswahl wurde geändert. Bitte erneut prüfen.",
      "Selection changed. Please check again."));
  }
  return {plan, lines:serverSummary(plan, request, copy, labels)};
}
