// Server storage only. A preview never authorizes a background operation.
const count = n => Number.isSafeInteger(n) && n >= 0;
const number = n => count(n) ? String(n) : "—";
const previewLifetime = 60_000;
function size(bytes) {
  if (!count(bytes)) return "—";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let unit = 0;
  while (bytes >= 1024 && unit < units.length - 1) { bytes /= 1024; unit++; }
  return Number(bytes.toFixed(2)) + " " + units[unit];
}

function validPlan(plan, preview) {
  const fs = plan?.filesystem;
  return plan?.dry_run === preview && fs?.dry_run === preview &&
    [plan.request_logs, plan.telemetry_events, plan.config_backups, fs.deleted].every(count) &&
    Array.isArray(fs.errors) && Array.isArray(fs.planned) && fs.planned.every(item => count(item?.size_bytes)) &&
    fs.deleted <= fs.planned.length && (!preview || (fs.deleted === 0 && !fs.errors.length));
}

export function createStorageMonitor({getJson, postJson, uiCopy: t}) {
  const box = document.getElementById("storage-cleanup");
  if (!box) return;
  const check = document.getElementById("storage-check");
  const preview = document.getElementById("cleanup-dry-run");
  const run = document.getElementById("cleanup-run");
  let storage, previousDb, plan, timer, expires, error;
  let busy = false;

  function row(title, detail, note, warning = false) {
    const node = document.createElement("div");
    node.className = "event-row" + (warning ? " status-warning" : "");
    for (const [tag, value] of [["span", title], ["strong", detail], ["small", note]]) {
      if (!value) continue;
      const label = document.createElement(tag);
      label.textContent = value;
      node.append(label);
    }
    box.append(node);
  }

  function totals(data) {
    return number(data.request_logs) + t(" Anfragen", " requests") + " · " +
      number(data.telemetry_events) + t(" Diagnoseeinträge", " telemetry events") + " · " +
      number(data.config_backups) + t(" Konfigurationssicherungen", " configuration backups");
  }

  function describe(plan) {
    const files = plan.filesystem.planned;
    return totals(plan) + " · " + files.length + t(" Dateien", " files") +
      " (" + size(files.reduce((sum, item) => sum + item.size_bytes, 0)) + ")";
  }

  function warning() {
    return t("Auch ältere Support-Pakete können gelöscht werden. Beim Ausführen wird neu geprüft.",
      "Older support bundles may also be deleted. Retention is recalculated when cleanup runs.");
  }

  function render() {
    check.disabled = preview.disabled = busy;
    run.disabled = busy || plan?.dry_run !== true;
    box.replaceChildren();
    const p = storage?.pressure;
    const known = count(p?.free_bytes) && count(p?.total_bytes) && p.total_bytes > 0 && p.free_bytes <= p.total_bytes;
    const labels = new Map([
      ["critical", t("Kritisch: kaum freier Speicher", "Critical: very low free space")],
      ["warning", t("Warnung: wenig freier Speicher", "Warning: low free space")],
      ["ok", t("Ausreichend Platz", "Space available")],
    ]);
    const status = (known && labels.get(p.status)) || t("Freier Speicher unbekannt", "Free space unknown");
    row(t("Server", "Server"), status,
      known ? size(p.free_bytes) + t(" frei von ", " free of ") + size(p.total_bytes) : null,
      !known || p.status !== "ok");
    if (storage) {
      const delta = count(previousDb) && count(p?.db_bytes) ? p.db_bytes - previousDb : null;
      const change = delta == null ? "" : " (" + (delta < 0 ? "−" : delta > 0 ? "+" : "") +
        size(Math.abs(delta)) + t(" seit letzter Messung)", " since last check)");
      row(t("Datenbank", "Database"), size(p?.db_bytes) + change + " · WAL " + size(p?.wal_bytes),
        totals({request_logs: storage.request_log_count, telemetry_events: storage.telemetry_count,
          config_backups: storage.config_backup_count}));
      if (count(storage.db_reusable_bytes)) {
        row(t("In SQLite wiederverwendbar", "Reusable in SQLite"), size(storage.db_reusable_bytes),
          t("Bereinigen verkleinert die Datei nicht automatisch.",
            "Cleanup does not automatically shrink the database file."));
      }
      if (p && Object.hasOwn(p, "migration_bytes")) {
        row(t("Migrationssicherungen", "Migration backups"), size(p.migration_bytes),
          t("Sicherungen und Journal bleiben erhalten, wenn du den Speicher bereinigst.",
            "Includes snapshots and the migration journal. Cleanup keeps these files."),
          !count(p.migration_bytes));
      }
      const policy = storage.retention;
      if (policy?.request_log_days === 0) {
        row(t("HTTP-Protokolle", "HTTP logs"), t("Löschen gesperrt", "Deletion disabled"),
          t("Ungültige Aufbewahrungsfrist. Die Sperre gilt auch für die manuelle Bereinigung.",
            "Invalid retention period. Manual cleanup also preserves these logs."), true);
      } else if (typeof policy?.request_log_auto_prune === "boolean") {
        row(t("Automatische HTTP-Protokollpflege", "Automatic HTTP log cleanup"),
          policy.request_log_auto_prune ? t("Aktiviert", "Enabled") : t("Aus", "Off"),
          t("Aufbewahrung: ", "Retention: ") + number(policy.request_log_days) +
            t(" Tage · maximal ", " days · up to ") + number(policy.request_log_batch) +
            t(" Einträge je Durchgang", " entries per pass"));
      }
      const a = p?.areas;
      const partial = p?.partial !== false || ![a?.logs, a?.diagnostics, a?.support, a?.tmp].every(count);
      row(t("Dateien", "Files"), t("Protokolle ", "Logs ") + size(a?.logs) + " · " +
        t("Diagnose ", "Diagnostics ") + size(a?.diagnostics) + " · Support " + size(a?.support) +
        " · " + t("Temporär ", "Temporary ") + size(a?.tmp),
        partial && t("Messung unvollständig", "Measurement incomplete"), partial);
    }
    if (plan?.dry_run) {
      row(t("Vorschau – noch nichts gelöscht", "Preview – nothing deleted"), describe(plan), warning(), true);
    } else if (plan) {
      const fs = plan.filesystem;
      const partial = fs.errors.length > 0 || fs.deleted !== fs.planned.length || plan.has_more === true;
      row(partial ? t("Teilweise bereinigt", "Partial cleanup") : t("Bereinigung abgeschlossen", "Cleanup completed"),
        totals(plan), t("Dateien gelöscht: ", "Files deleted: ") + fs.deleted + "/" + fs.planned.length +
        t(" · Fehler: ", " · Errors: ") + fs.errors.length, partial);
    }
    if (plan?.has_more) row(null, t("Weitere alte Einträge vorhanden", "More expired entries remain"),
      t("Die Zahlen gelten für einen Durchgang. Für den nächsten bitte erneut prüfen.",
        "Counts cover one pass. Preview again before the next pass."));
    if (error) row(null, t(...error), null, true);
  }

  async function measure() {
    previousDb = storage?.pressure?.db_bytes;
    try { storage = await getJson("/api/maintenance/storage", {cache: "no-store"}); }
    catch { storage = null; }
  }

  function expire() {
    clearTimeout(timer);
    plan = null;
    error = ["Vorschau abgelaufen. Bitte erneut prüfen.", "Preview expired. Please check again."];
    render();
  }

  async function perform(action) {
    if (busy) return;
    if (action === run) {
      if (!plan?.dry_run) return;
      if (Date.now() >= expires) return expire();
      const accepted = window.confirm([
        t("Jetzt bereinigen?", "Run cleanup now?"), describe(plan), warning(),
      ].join("\n"));
      // Modal dialogs and background tabs can delay timers indefinitely.
      if (Date.now() >= expires) return expire();
      if (!accepted) return;
    }
    busy = true;
    clearTimeout(timer);
    plan = error = null;
    render();
    try {
      if (action === check) return await measure();
      const dry = action === preview;
      const reply = await postJson("/api/maintenance/cleanup/" + (dry ? "dry-run" : "run"), {});
      if (!validPlan(reply, dry)) throw new Error("Unconfirmed cleanup");
      plan = reply;
      if (dry) {
        expires = Date.now() + previewLifetime;
        timer = setTimeout(expire, previewLifetime);
      } else await measure();
    } catch {
      error = action === run
        ? ["Bereinigung nicht bestätigt. Bitte erneut prüfen.", "Cleanup not confirmed. Please check again."]
        : ["Vorschau unvollständig. Bitte erneut prüfen.", "Incomplete preview. Please check again."];
    } finally {
      busy = false;
      render();
    }
  }

  for (const action of [check, preview, run]) action.addEventListener("click", () => perform(action));
  new MutationObserver(render).observe(document.documentElement, {attributeFilter: ["lang"]});
  render();
  return { refresh: () => perform(check) };
}
