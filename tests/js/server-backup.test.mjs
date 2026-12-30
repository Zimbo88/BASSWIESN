import assert from "node:assert/strict";
import test from "node:test";
import { validBackupReceipt, matchingBackupPreview } from "../../basswiesn/app/static/js/server-backup.mjs";

function backup() {
  const filename = "basswiesn-system-backup-20261220_133246-" + "a".repeat(32) + ".zip";
  const files = [
    {path: "database.sqlite", sha256: "1".repeat(64)},
    {path: "settings.json", sha256: "2".repeat(64)},
  ];
  const manifest = {
    format: "basswiesn-backup-v1", schema_baseline: 2, restore_mode: "prepare_and_restart",
    quick_check: "ok", version: "5.0.0", created_at: "2026-12-20T13:32:46Z", files,
  };
  const path = "/server/backups/system/" + filename;
  const archive = {ok: true, filename, path, sha256: "b".repeat(64), manifest};
  const preview = {ok: true, path, manifest: structuredClone(manifest), checks: files.map(f => ({...f, ok: true}))};
  return {archive, preview};
}

test("only a matching basename and ZIP digest permit requesting a preview", () => {
  const {archive} = backup();
  assert.equal(validBackupReceipt(archive), true);
  assert.equal(validBackupReceipt({...archive, path: "C:\\backups\\" + archive.filename}), true);
  for (const changes of [
    {ok: 1}, {filename: "../" + archive.filename}, {path: archive.path + ".old"},
    {sha256: "A".repeat(64)}, {sha256: "f".repeat(63)}, {sha256: null},
  ]) assert.equal(validBackupReceipt({...archive, ...changes}), false);
  assert.equal(validBackupReceipt(null), false);
});

test("preview compares the exact receipt, manifest, and both file checks regardless of order", () => {
  const {archive, preview} = backup();
  preview.checks.reverse();
  assert.equal(matchingBackupPreview(archive, preview), true);
  assert.equal(matchingBackupPreview(archive, {...preview, sha256: archive.sha256}), true);
  assert.equal(matchingBackupPreview(archive, {...preview, sha256: "9".repeat(64)}), false);
  for (const key of ["format", "schema_baseline", "restore_mode", "quick_check", "version", "created_at"]) {
    const changed = structuredClone(preview);
    changed.manifest[key] = "different";
    assert.equal(matchingBackupPreview(archive, changed), false, key);
  }
  for (const changes of [
    {path: "/another/" + archive.filename}, {ok: false}, {checks: [preview.checks[0], preview.checks[0]]},
    {checks: [...preview.checks, null]}, {checks: preview.checks.map(c => ({...c, ok: 1}))},
    {checks: preview.checks.map(c => ({...c, sha256: "e".repeat(64)}))},
  ]) assert.equal(matchingBackupPreview(archive, {...preview, ...changes}), false);
  preview.manifest.files[0].sha256 = "e".repeat(64);
  assert.equal(matchingBackupPreview(archive, preview), false);
});
