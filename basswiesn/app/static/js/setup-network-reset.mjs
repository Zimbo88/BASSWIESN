import {resetLabels} from "./setup-network-reset-labels.mjs";

// Restore server routing only. Never fall back to factory reset or the
// job-wide undo, which may also remove display patches.
const base = "/api/setup/rebuild/network-reset/";
const confirmation = "RESET SETUP";
const sources = ["backup", "firmware", "reference"];

export function resetPlan(ids, preview, source = "backup") {
  const rows = preview?.devices;
  if (!sources.includes(source) || source !== preview?.source
      || !ids.length || ids.length > 4 || new Set(ids).size !== ids.length
      || !Array.isArray(rows) || rows.length !== ids.length) return null;
  const indexed = new Map(rows.map(row => [row?.device_id, row]));
  const devices = ids.map(id => indexed.get(id));
  if (devices.some(row => row?.source !== source || !["READY", "BLOCKED"].includes(row.status))) return null;
  const ready = preview.ready === true && devices.every(row =>
    row.status === "READY" && typeof row.revision === "string" && /^[a-f0-9]{64}$/.test(row.revision)
    && (source !== "backup" || typeof row.source_job_id === "string" && row.source_job_id.trim()));
  return {ready, devices, source};
}

export async function applyReset(plan, typed, {postJson, current, report}) {
  if (!plan?.ready || typed !== confirmation) return;
  for (const {device_id, revision} of plan.devices) {
    // Re-check the selection and LAB mode after every reboot. Never retry
    // ambiguous outcomes; losing an HTTP response may mean a write happened.
    if (!current()) return;
    report(device_id, "WORKING");
    let response;
    try {
      response = await postJson(base + "apply", {device_id, revision, confirmation, source:plan.source});
    } catch {
      report(device_id, "UNKNOWN");
      return;
    }
    const matches = response?.device_id === device_id && response.source === plan.source && response.scope === "ROUTING_ONLY"
      && response.automatic_retry === false;
    if (!matches || response.status !== "VERIFIED" || response.verified !== true) {
      const known = matches && response.verified === false
        && ["BLOCKED", "DIVERGED"].includes(response.status);
      report(device_id, known ? response.status : "UNKNOWN", known ? response.reason : null);
      return;
    }
    report(device_id, "VERIFIED");
  }
}

function reason(code, t) {
  const labels = {
    NO_BASELINE: t("Sicherung fehlt", "No backup"),
    HISTORY_UNCLEAR: t("Setup-Verlauf prüfen", "Review setup history"),
    ORIGINAL_UNCONFIRMED: t("Bose-Adressen nicht bestätigt", "Bose addresses unconfirmed"),
    FIRMWARE_UNVERIFIED: t("Herstellerziele nicht bestätigt. Gerätezugang und Prüfsumme prüfen.",
      "Manufacturer addresses unverified. Check device access and checksum."),
    REFERENCE_UNVERIFIED: t("Archivabgleich nicht bestätigt. Gerätezugang und Firmwarestand prüfen.",
      "Archive match unverified. Check device access and firmware build."),
    PROFILE_MISMATCH: t("Geräteprofil passt nicht", "Device profile mismatch"),
    BACKUP_INVALID: t("Sicherung nicht bestätigt", "Backup not verified"),
    STANDBY_REQUIRED: t("Bitte in Standby schalten", "Switch to standby"),
    STANDALONE_REQUIRED: t("Zuerst Multiroom beenden", "Leave multiroom first"),
    ROUTE_CHANGED: t("Serveradressen wurden geändert", "Server addresses changed"),
    STALE_PREVIEW: t("Vorschau nicht mehr gültig", "Preview no longer valid"),
    READBACK_FAILED: t("Radiozustand nicht bestätigt", "Radio state not verified"),
    REVIEW_REQUIRED: t("Zustand manuell prüfen", "Check state manually"),
    BUSY: t("Auftrag läuft bereits", "Job already running"),
    SIMULATION_ONLY: t("Nur Simulation", "Simulation only"),
  };
  const key = String(code || "").replace(/^NETWORK_RESET_/, "");
  return Object.hasOwn(labels, key) ? labels[key] : t("Gesperrt", "Blocked");
}

export function bindNetworkReset(root, {postJson, copy: t, selection, radios, available, isBusy, setBusy}) {
  const find = name => root.querySelector("[data-reset-" + name + "]");
  const preview = find("preview");
  const source = find("source");
  source.replaceChildren(...sources.map(value => new Option("", value)));
  source.value = "backup";
  const approval = find("approval");
  const input = approval.querySelector("input");
  const apply = find("apply");
  const status = find("status");
  const rooms = find("rooms");
  const labels = () => resetLabels(window.BasswiesnI18n.normalizeLanguage(document.documentElement.lang));
  let generation = 0;
  let snapshot = null;
  let pending = false;

  function eligible(ids) {
    return available() && sources.includes(source.value)
      && ids.length > 0 && ids.length <= 4 && new Set(ids).size === ids.length
      && ids.every(id => {
        const matches = radios().filter(row => row.device_id === id);
        return matches.length === 1 && matches[0].eligible === true;
      });
  }

  function current(draft) {
    const ids = selection();
    return draft && draft.generation === generation && source.value === draft.source && ids.length === draft.ids.length
      && ids.every((id, i) => id === draft.ids[i]) && eligible(ids);
  }

  function invalidate() {
    ++generation;
    snapshot = null;
    input.value = "";
    approval.hidden = true;
    apply.disabled = true;
    if (!pending) {
      rooms.replaceChildren();
      status.textContent = "";
    }
  }

  function update() {
    if (snapshot && !current(snapshot)) invalidate();
    root.hidden = !available() && !pending;
    const copy = labels();
    root.querySelector("summary").textContent = "LAB · " + copy.title;
    find("help").textContent = copy.help;
    find("source-label").textContent = copy.source;
    for (const option of source.options) option.textContent = copy[option.value];
    source.disabled = isBusy();
    find("firmware").hidden = source.value === "backup";
    find("firmware").textContent = source.value === "reference" ? copy.referenceWarning : copy.warning;
    preview.textContent = copy.preview;
    preview.disabled = isBusy() || !eligible(selection());
    approval.querySelector("span").textContent = copy.confirm + ": " + confirmation;
    apply.textContent = copy.apply;
    apply.disabled = isBusy() || !current(snapshot) || input.value !== confirmation;
  }

  async function run(operation) {
    pending = true;
    setBusy(true);
    try {
      update();
      await operation();
    } finally {
      pending = false;
      setBusy(false);
      update();
    }
  }

  preview.addEventListener("click", async () => {
    if (isBusy() || !eligible(selection())) return;
    invalidate();
    const draft = {ids: selection(), generation, source:source.value};
    await run(async () => {
      status.textContent = t("Serverziele und Radios werden geprüft …", "Checking server addresses and radios …");
      let plan;
      try {
        const request = {device_ids:draft.ids, source:draft.source};
        plan = resetPlan(draft.ids, await postJson(base + "preview", request), draft.source);
      } catch (error) {
        status.textContent = reason(error?.payload?.detail?.code, t) + " · " + t("Kein Radio geändert.", "Nothing changed.");
        return;
      }
      if (!plan || !current(draft)) {
        status.textContent = t("Auswahl nicht bestätigt. Kein Radio geändert.", "Selection not verified. Nothing changed.");
        return;
      }
      for (const row of plan.devices) {
        const item = document.createElement("li");
        const radio = radios().find(device => device.device_id === row.device_id);
        const origin = plan.source === "backup"
          ? t("Sicherung aus Auftrag ", "Backup from job ") + row.source_job_id : labels()[plan.source];
        item.textContent = radio.name + " (" + row.device_id + ") · " + (row.status === "READY"
          ? origin : reason(row.reason, t));
        rooms.append(item);
      }
      if (!plan.ready) {
        status.textContent = t("Gesperrt. Kein Radio geändert.", "Blocked. Nothing changed.");
        return;
      }
      status.textContent = labels().sequence;
      snapshot = {...draft, plan};
      approval.hidden = false;
    });
  });

  apply.addEventListener("click", async () => {
    if (isBusy() || !current(snapshot) || input.value !== confirmation) return;
    const draft = snapshot;
    const typed = input.value;
    snapshot = null;
    input.value = "";
    approval.hidden = true;
    await run(async () => {
      let count = 0;
      const items = new Map(draft.ids.map((id, i) => {
        const progress = document.createElement("strong");
        progress.textContent = t("Nicht gestartet", "Not started");
        rooms.children[i].append(" · ", progress);
        return [id, progress];
      }));
      status.textContent = t("Bitte diese Seite geöffnet lassen.", "Keep this page open.");
      await applyReset(draft.plan, typed, {
        postJson, current: () => current(draft),
        report(id, state, code) {
          if (state === "VERIFIED") ++count;
          items.get(id).textContent = ({
            WORKING: t("Wird zurückgesetzt und geprüft …", "Resetting and verifying …"),
            VERIFIED: t("Serverziele bestätigt", "Server addresses verified"),
            UNKNOWN: t("Ergebnis unbekannt", "Outcome unknown"),
            BLOCKED: reason(code, t),
            DIVERGED: t("Nicht bestätigt", "Unverified") + " · " + reason(code, t),
          })[state];
        },
      });
      status.textContent = count + "/" + draft.ids.length + " · " + (count === draft.ids.length
        ? t("Serverziele bestätigt. Jetzt oben neu einrichten. Der bisherige Setup-Bericht ist historisch.",
          "Server addresses verified. Run setup above. The previous setup report is historical.")
        : t("Gestoppt. Zustand prüfen, nicht erneut senden. Keine automatische Wiederholung.",
          "Stopped. Check the state before taking further action. No automatic retry."));
    });
  });

  input.addEventListener("input", update);
  source.addEventListener("change", () => { invalidate(); update(); });
  // A stale browser history entry must not revive an old approval.
  window.addEventListener("pagehide", invalidate);
  root.addEventListener("toggle", () => { if (!root.open && !pending) invalidate(); });
  update();
  return {invalidate, update};
}
