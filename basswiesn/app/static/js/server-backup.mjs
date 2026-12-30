// A creation receipt authorizes a preview by basename only, never a restore.
export function validBackupReceipt(archive) {
  return archive?.ok === true && typeof archive.filename === "string"
    && /^basswiesn-system-backup-[0-9]{8}_[0-9]{6}-[a-f0-9]{32}\.zip$/.test(archive.filename)
    && typeof archive.path === "string" && archive.path.split(/[\\/]/).pop() === archive.filename
    && typeof archive.sha256 === "string" && /^[a-f0-9]{64}$/.test(archive.sha256);
}

export function matchingBackupPreview(archive, preview) {
  // The server reopens the ZIP and validates SQLite. Bind that result to
  // this creation receipt, not just another valid archive with the same name.
  const manifest = archive.manifest;
  const reviewed = preview?.manifest;
  if (preview?.ok !== true || preview.path !== archive.path || !manifest || !reviewed
      || (Object.hasOwn(preview, "sha256") && preview.sha256 !== archive.sha256)
      || manifest.format !== "basswiesn-backup-v1" || manifest.schema_baseline !== 2
      || manifest.restore_mode !== "prepare_and_restart" || manifest.quick_check !== "ok"
      || !manifest.version || !manifest.created_at
      || !["format","schema_baseline","restore_mode","quick_check","version","created_at"]
        .every(key => reviewed[key] === manifest[key])) return false;
  const components = ["database.sqlite", "settings.json"];
  const lists = [manifest.files, reviewed.files, preview.checks];
  if (!lists.every(list => Array.isArray(list) && list.length === components.length)) return false;
  return components.every(name => {
    const [original, stored, check] = lists.map(list => list.find(file => file?.path === name));
    return typeof original?.sha256 === "string" && /^[a-f0-9]{64}$/.test(original.sha256)
      && stored?.sha256 === original.sha256 && check?.sha256 === original.sha256 && check.ok === true;
  });
}

export function bindLocalBackup(button, {postJson, uiCopy}) {
  if (!button) return;
  const output = document.createElement("p");
  output.id = "local-backup-result";
  button.dataset.authoredCopy = "true";
  button.setAttribute("aria-describedby", output.id);
  output.dataset.authoredCopy = "true";
  output.setAttribute("role", "status");
  output.style.overflowWrap = "anywhere";
  button.parentElement.after(output);
  let note;
  function render() {
    button.textContent = uiCopy("Serverdaten sichern", "Back up server data");
    const scope = uiCopy(
      "Datenbank und Einstellungen, keine Mediendateien oder Radio-Firmware. Die ZIP-Datei bleibt im Datenordner des Servers unter backups/system. Vertraulich aufbewahren.",
      "Database and settings only, no media files or radio firmware. The ZIP stays in the server data directory under backups/system. Keep it private.");
    output.textContent = note ? uiCopy(note.de, note.en) : "";
    if (note?.filename) output.append(document.createElement("br"), note.filename);
    if (note?.digest) {
      const digest = document.createElement("span");
      digest.textContent = note.digest;
      output.append(document.createElement("br"),
        uiCopy("ZIP-SHA-256 bei Erstellung: ", "ZIP SHA-256 at creation: "), digest);
    }
    if (note) output.append(document.createElement("br"));
    output.append(scope);
  }
  function report(de, en, filename, digest) {
    note = {de, en, filename, digest};
    render();
  }
  new MutationObserver(render).observe(document.documentElement, {attributeFilter:["lang"]});
  render();
  button.addEventListener("click", async () => {
    if (button.disabled || !document.body.classList.contains("lab-mode")) return;
    if (!window.confirm(uiCopy(
      "Serverdaten sichern und prüfen? Die ZIP-Datei mit Datenbank und Einstellungen bleibt auf dem Server. Sie kann private Daten enthalten. Kein Radio wird geändert, nichts wird wiederhergestellt.",
      "Back up and verify server data? The ZIP archive with the database and settings stays on the server. It may contain private data. No radio changes or restore."))) return;
    button.disabled = true;
    let filename = "";
    report("Sicherung wird erstellt …", "Creating backup…");
    try {
      const archive = await postJson("/api/backups/create", {});
      if (!validBackupReceipt(archive)) throw new Error("Unconfirmed backup receipt");
      filename = archive.filename;
      report("Sicherung erstellt. Prüfe Datenbank und Einstellungen …", "Backup created. Checking database and settings…");
      const preview = await postJson("/api/restore/preview", {path: filename});
      if (preview?.code === "BACKUP_CAPACITY") {
        report("Sicherung erstellt, aber zu wenig Platz für die Prüfung. Speicherplatz prüfen:",
          "Backup created, but not enough space to verify it. Check free disk space:", filename);
        return;
      }
      if (!matchingBackupPreview(archive, preview)) throw new Error("Backup preview mismatch");
      report(
        "Sicherung geprüft. Datenbank und Einstellungen gelesen. Nichts wiederhergestellt.",
        "Backup verified. Database and settings read back. Nothing restored.",
        filename, archive.sha256);
    } catch (error) {
      if (!filename && error?.status === 503 && error.backupStatus === "ARCHIVE_CREATED_RECEIPT_UNCONFIRMED") report(
        "ZIP erstellt, aber Protokolleintrag nicht bestätigt. Bitte das vorhandene Archiv prüfen, bevor du erneut sicherst.",
        "ZIP created, but the log entry was not confirmed. Check the existing archive before creating another backup.");
      else if (!filename && error?.status === 507) report(
        "Sicherung nicht erstellt. Freien Speicher und Größenlimit prüfen.",
        "Backup not created. Check free space and the size limit.");
      else if (filename) report(
        "Sicherung erstellt, Prüfung nicht bestätigt. Vor einer Wiederherstellung das Archiv prüfen:",
        "Backup created. Verification not confirmed. Check this archive before restoring:", filename);
      else report("Erstellung nicht bestätigt. Vor einem neuen Versuch den Sicherungsordner auf dem Server prüfen.",
        "Creation not confirmed. Check the server backup folder before trying again.");
    } finally {
      button.disabled = false;
    }
  });
}
