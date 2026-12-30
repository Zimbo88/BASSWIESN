"""Explicit display/logo removal; never replace a running application image.

The original application is underneath the read-only cold-boot bind mount.
Disable only the owned startup hook, restore the verified splash writers, then
require a new boot and original hashes before archiving the inactive package.
Other application modifications and BatteryMonitor remain byte-identical.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
from typing import Any
from xml.etree.ElementTree import ParseError

import httpx

from basswiesn.app.services import radio_patch_policy as policy
from .backup import write_artifact, write_json_artifact
from .presentation import SetupPresentation, read_private
from .presentation_model import (
    BASE, BOOT_ID, OLD_BASES, FILES, HASH, LIMIT, PresentationError, classify,
    digest, matches_runtime, parse_snapshot, require_space, unpack_backup,
)
from .presentation_oled import OLED_NAME, OLED_SHA, require_unmounted
from .presentation_selection import BOTH, FLAGS, Components
from .presentation_transport import startup_check
from .presentation_undo_archive import archive_plan, inactive_checks, undo_receipt


# Small journal and directory updates, plus the old rc.local when present.
_NV_RESERVE_KIB = 128


def _write_checked(root: Path, name: str, value: dict[str, Any]) -> None:
    write_json_artifact(root, name, value)
    observed = json.loads(read_private(root / name, 65536))
    if json.dumps(observed, sort_keys=True) != json.dumps(value, sort_keys=True):
        raise PresentationError("RESTORE_RECEIPT_UNCONFIRMED")


def _selection(before: dict[str, str]) -> Components:
    # classify() has already matched the running installation to the approved
    # controller / off-device receipt. Never infer a partial install from a
    # missing hook or a single original writer.
    flags = before.get("selection", "none")
    if flags == "none":
        return BOTH  # historical combined package, no selection marker
    for parts, marker in FLAGS.items():
        if marker == flags and (before["base"] == BASE or parts == BOTH):
            return parts
    raise PresentationError("RESTORE_SELECTION_INVALID")


def restoration_plan(before: dict[str, str], files: dict[str, bytes]) -> dict[str, str]:
    base = before["base"]
    if base not in (BASE, *OLD_BASES):
        raise PresentationError("RESTORE_OWNED_INSTALLATION_REQUIRED")
    prefix = base.lstrip("/") + "/"
    control = files.get(prefix + "control.sh", b"")
    selection = _selection(before)
    current_rc = files.get("mnt/nv/rc.local")
    observed_rc = "absent" if current_rc is None else digest(current_rc)
    if (digest(control) != before["control"] or observed_rc != before["rc"]
            or (current_rc is None and "display" in selection)):
        raise PresentationError("RESTORE_CONTROLLER_BACKUP_DIVERGED")
    if selection != BOTH:
        # A logo-only package has a staged hook but no active display hook.
        # The archive must agree with the receipt on both files individually.
        staged = files.get(prefix + "rc.installed")
        if staged is None or digest(staged) != before["rc_installed"]:
            raise PresentationError("RESTORE_CONTROLLER_BACKUP_DIVERGED")
    # Parse data from a previously hash-approved controller, never source/eval it.
    values = dict(re.findall(rb"^(APP|RC_BEFORE)=([a-z0-9]+)$", control, re.M))
    app = values.get(b"APP", b"").decode("ascii")
    rc = values.get(b"RC_BEFORE", b"absent").decode("ascii")
    if app not in (policy.APP_STOCK, policy.APP_LEGACY):
        raise PresentationError("RESTORE_ORIGINAL_APP_UNKNOWN")
    original = files.get(prefix + "backup/splash.original", b"")
    if digest(original) != policy.SPLASH_STOCK:
        raise PresentationError("RESTORE_ORIGINAL_SPLASH_CORRUPT")
    previous_rc = files.get(prefix + "backup/rc.original")
    if rc == "absent":
        if previous_rc is not None:
            raise PresentationError("RESTORE_STARTUP_BACKUP_CONFLICT")
    elif not HASH.fullmatch(rc) or previous_rc is None or digest(previous_rc) != rc:
        raise PresentationError("RESTORE_ORIGINAL_STARTUP_CORRUPT")
    plan = {"app": app, "rc": rc, "battery": before["battery"], "base": base,
            "control": before["control"], "boot": before["boot"]}
    if before.get("oled", "none") != "none":
        if before["oled"] != "active" or base != BASE or "display" not in selection:
            raise PresentationError("RESTORE_OLED_STATE_DIVERGED")
        plan["oled_candidate"] = OLED_SHA
    if "display" not in selection and (before["app"] != app or before["rc"] != rc):
        raise PresentationError("RESTORE_UNCHANGED_STARTUP_DIVERGED")
    if selection != BOTH:
        plan["selection"] = FLAGS[selection]
    return plan


def restored(plan: dict[str, str], snap: dict[str, str]) -> bool:
    # A missing archive is not evidence that the underlying assets are stock.
    # Require the full stock readback while the package is still inspectable.
    if "oled_candidate" in plan and (plan["oled_candidate"] != OLED_SHA or plan["base"] != BASE):
        return False
    expected_oled = "stock" if "oled_candidate" in plan and snap["base"] != "none" else "none"
    if snap.get("oled", "none") != expected_oled:
        return False
    # Before archival an inactive package remains visible. Afterwards its
    # controller and installed hook must disappear together with the base.
    if snap["base"] == "none" and (snap["control"] != "absent" or snap["rc_installed"] != "absent"):
        return False
    # While the inactive package still exists, its selection identifies which
    # files we restored. Only archival removes that marker.
    if "selection" in plan:
        expected = "none" if snap["base"] == "none" else plan["selection"]
        if snap.get("selection") != expected:
            return False
    missing = "" if "selection" in plan else "no"
    if snap.get("enabled", missing) != "no" or snap.get("mounted", missing) != "no":
        return False
    return (snap["boot"] != plan["boot"] and snap["app"] == plan["app"]
            and snap["battery"] == plan["battery"] and snap["rc"] == plan["rc"]
            and snap["splash_a"] == snap["splash_b"] == policy.SPLASH_STOCK
            and snap["bind_ro"] == "no" and snap["root_ro"] == "yes"
            and snap.get("pending") == "no" and snap["healthy"] == "none")


def _marker_check(before: dict[str, str], plan: dict[str, str]) -> str:
    parts = _selection(before)
    if FLAGS[parts] != plan.get("selection", FLAGS[BOTH]):
        raise PresentationError("RESTORE_SELECTION_MISMATCH")
    if before.get("selection", "none") == "none":
        return ""
    return f'''regular "$base/selection"
printf '%s\\n' '{" ".join(FLAGS[parts])}' | cmp -s - "$base/selection"
'''


def restore_command(operation: str, before: dict[str, str], plan: dict[str, str]) -> str:
    if plan.get("base") not in (BASE, *OLD_BASES):
        raise PresentationError("RESTORE_BASE_INVALID")
    for field in ("app", "battery", "control"):
        if not HASH.fullmatch(plan.get(field, "")):
            raise PresentationError("RESTORE_HASH_INVALID")
    if plan.get("rc") != "absent" and not HASH.fullmatch(plan.get("rc", "")):
        raise PresentationError("RESTORE_HASH_INVALID")
    if not BOOT_ID.fullmatch(plan.get("boot", "")):
        raise PresentationError("RESTORE_BOOT_INVALID")
    base = plan["base"]
    cmd = f'''base={base}
[ -d "$base" ] && [ ! -L "$base" ] || exit 73
regular "$base/control.sh"
[ "$(hash "$base/control.sh")" = {plan['control']} ]
[ "$(hash /opt/Bose/BatteryMonitor)" = {plan['battery']} ]
'''
    if "oled_candidate" in plan:
        expected = "stock" if operation == "restore_archive" else "active"
        if (plan["oled_candidate"] != OLED_SHA or base != BASE or before.get("oled") != expected
                or plan.get("selection") == "01"):
            raise PresentationError("RESTORE_OLED_STATE_DIVERGED")
        cmd += f'regular "$base/{OLED_NAME}" && [ "$(hash "$base/{OLED_NAME}")" = {OLED_SHA} ] || exit 73\n'
    else:
        if before.get("oled", "none") != "none":
            raise PresentationError("RESTORE_OLED_STATE_DIVERGED")
        cmd += f'[ ! -e "$base/{OLED_NAME}" ] && [ ! -L "$base/{OLED_NAME}" ] || exit 73\n'
    if operation == "restore_archive" and plan.get("selection") == "00":
        if not restored(plan, before):
            raise PresentationError("UNDO_ARCHIVE_NOT_INACTIVE")
        cmd += inactive_checks(before, plan)
    else:
        cmd += _marker_check(before, plan)
    if operation == "restore_archive":
        if not BOOT_ID.fullmatch(before.get("boot", "")):
            raise PresentationError("RESTORE_BOOT_INVALID")
        cmd += f'''[ "$(cat /proc/sys/kernel/random/boot_id)" = {before['boot']} ]
[ "$(cat /proc/sys/kernel/random/boot_id)" != {plan['boot']} ]
[ ! -e "$base/enabled" ] && [ ! -L "$base/enabled" ] || exit 73
[ ! -e "$base/pending" ]
[ "$(hash /opt/Bose/BoseApp)" = {plan['app']} ]
awk '$2=="/opt/Bose/BoseApp" {{bad=1}} END {{exit bad}}' /proc/mounts
[ "$(hash /usr/bin/splash-write)" = {policy.SPLASH_STOCK} ]
[ "$(hash /opt/Bose/splash-write)" = {policy.SPLASH_STOCK} ]
'''
        cmd += startup_check(plan["rc"]) + require_unmounted()
        return cmd + f'''archive="$base.restored-{plan['boot']}"
[ ! -e "$archive" ] && [ ! -L "$archive" ] || exit 73
mv "$base" "$archive"
sync
[ ! -e "$base" ] && [ ! -L "$base" ] || exit 73
regular "$archive/control.sh" && [ "$(hash "$archive/control.sh")" = {plan['control']} ] || exit 73
printf 'ARCHIVED\\n'
'''
    if operation != "restore_original":
        raise PresentationError("RESTORE_OPERATION_INVALID")
    parts = _selection(before)
    display = "display" in parts
    logo = "bootlogo" in parts
    if parts != BOTH and not matches_runtime(before, parts, legacy=False):
        raise PresentationError("RESTORE_DISPLAY_STATE_DIVERGED")
    if not display:
        if before["app"] != plan["app"] or before["rc"] != plan["rc"]:
            raise PresentationError("RESTORE_UNCHANGED_STARTUP_DIVERGED")
        cmd += '''[ ! -e "$base/enabled" ] && [ ! -L "$base/enabled" ] || exit 73
awk '$2=="/opt/Bose/BoseApp" {bad=1} END {exit bad}' /proc/mounts
'''
    for field, path in zip(("app", "battery", "splash_a", "splash_b"), FILES):
        if not HASH.fullmatch(before.get(field, "")):
            raise PresentationError("RESTORE_BASELINE_INVALID")
        cmd += f'regular /{path} && [ "$(hash /{path})" = {before[field]} ] || exit 73\n'
    if display and before.get("rc") == "absent":
        raise PresentationError("RESTORE_BASELINE_INVALID")
    cmd += startup_check(before.get("rc", ""))
    cmd += f'''[ "$(cat /proc/sys/kernel/random/boot_id)" = {plan['boot']} ]
[ ! -e "$base/pending" ]
regular "$base/backup/splash.original"
[ "$(hash "$base/backup/splash.original")" = {policy.SPLASH_STOCK} ]
nv_needed={_NV_RESERVE_KIB}
'''
    if plan['rc'] != 'absent':
        cmd += f'regular "$base/backup/rc.original" && [ "$(hash "$base/backup/rc.original")" = {plan["rc"]} ] || exit 73\n'
        cmd += '''rc_bytes=$(stat -c %s "$base/backup/rc.original")
nv_needed=$((nv_needed + (rc_bytes + 1023) / 1024))
'''
    cmd += '''curl -fsS --max-time 5 http://127.0.0.1:8090/now_playing | grep -q 'source="STANDBY"'
root_ro() { awk '$1=="ubi0:rootfs" && $2=="/" && $3=="ubifs" && $4 ~ /^ro(,|$)/ {ok=1} END {exit !ok}' /proc/mounts; }
root_ro
awk '$2=="/usr/bin/splash-write" || $2=="/opt/Bose/splash-write" {bad=1} END {exit bad}' /proc/mounts
[ "$(df -Pk / | awk 'NR==2 {print $4}')" -ge 1024 ]
[ "$(df -Pk /mnt/nv | awk 'NR==2 {print $4}')" -ge "$nv_needed" ]
for p in /usr/bin/splash-write /opt/Bose/splash-write; do
 [ ! -e "$p.basswiesn-restore" ] && [ ! -L "$p.basswiesn-restore" ] || exit 73
 [ "$(stat -c %u:%g:%a:%h "$p")" = 0:0:755:1 ]
done
[ ! -e /mnt/nv/rc.local.basswiesn-restore ] && [ ! -L /mnt/nv/rc.local.basswiesn-restore ] || exit 73
[ ! -e "$base/restore-disabled" ] && [ ! -L "$base/restore-disabled" ] || exit 73
[ ! -e "$base/restore-rc" ] && [ ! -L "$base/restore-rc" ] || exit 73
'''
    if display:
        cmd += 'regular "$base/enabled"\n'
    cmd += '''mkdir "$base/lock"
dirty=no
finish() {
 code=$?
 trap '' HUP INT TERM
 if [ "$dirty" = yes ]; then
  sync || code=81
  mount -o remount,ro / && root_ro || code=81
 fi
 rmdir "$base/lock" || code=82
 exit "$code"
}
trap finish 0
trap 'exit 83' HUP INT TERM
printf 'RESTORE_ORIGINAL_INTENT\n' >> "$base/journal"; sync
'''
    if display and plan['rc'] != 'absent':
        cmd += '''cp -p "$base/backup/rc.original" /mnt/nv/rc.local.basswiesn-restore
cmp /mnt/nv/rc.local.basswiesn-restore "$base/backup/rc.original"
'''
    # Stage and check both copies before changing any active file. If a copy
    # fails, keep the temporary evidence and leave the installed hook intact.
    if logo:
        cmd += f'''sync
dirty=yes; mount -o remount,rw /
for p in /usr/bin/splash-write /opt/Bose/splash-write; do
 cp "$base/backup/splash.original" "$p.basswiesn-restore"
 chmod 755 "$p.basswiesn-restore"
 [ "$(hash "$p.basswiesn-restore")" = {policy.SPLASH_STOCK} ]
done
sync
'''
    if display:
        cmd += 'mv "$base/enabled" "$base/restore-disabled"\n'
        if plan['rc'] == 'absent':
            cmd += 'mv /mnt/nv/rc.local "$base/restore-rc"\n'
        else:
            cmd += 'mv /mnt/nv/rc.local.basswiesn-restore /mnt/nv/rc.local\n'
    cmd += startup_check(plan["rc"])
    if logo:
        cmd += f'''sync
for p in /usr/bin/splash-write /opt/Bose/splash-write; do
 mv "$p.basswiesn-restore" "$p"; sync
 [ "$(hash "$p")" = {policy.SPLASH_STOCK} ]
done
mount -o remount,ro /; root_ro; dirty=no
'''
    cmd += f'''sync
root_ro
[ "$(hash /usr/bin/splash-write)" = {policy.SPLASH_STOCK} ]
[ "$(hash /opt/Bose/splash-write)" = {policy.SPLASH_STOCK} ]
[ "$(hash /opt/Bose/BatteryMonitor)" = {plan['battery']} ]
printf 'RESTORE_CONFIGURED_REBOOT_REQUIRED\\n'
'''
    return cmd


async def archive_undone(service: SetupPresentation, row: Any) -> dict[str, Any]:
    """Release the active installation slot after explicit, verified job rollback.

    An archive is retained, never deleted. Keep a separate durable intent so
    a lost reply cannot trigger a second move or invalidate the verified undo.
    """
    review = {"archive_verified": False, "status": "MANUAL_REVIEW_REQUIRED"}
    try:
        root = service.root(row)
        name = "undo-archive.json"
        if os.path.lexists(root / name):
            return review
        state = undo_receipt(service, row)
        transport = await service.transport(row)
        current = parse_snapshot(await transport.exchange("inspect"))
        if undo_receipt(service, row) != state or os.path.lexists(root / name):
            return review
        plan = archive_plan(service, row, state, transport.target, current)
        if not restored(plan, current):
            return review
        evidence = {"identity": transport.target.identity, "before": current, "plan": plan}
        _write_checked(root, name, {**evidence, **review, "phase": "ARCHIVE_INTENT"})
        reply = await transport.exchange("restore_archive", before=current, hashes=plan)
        if reply != b"ARCHIVED\n":
            return review
        final = parse_snapshot(await transport.exchange("inspect"))
        if final["base"] != "none" or final["boot"] != current["boot"] or not restored(plan, final):
            return review
        result = {"archive_verified": True, "status": "ARCHIVED"}
        _write_checked(root, name, {**evidence, **result, "phase": "VERIFIED", "after": final})
        return result
    except (RuntimeError, OSError, ValueError, TypeError, KeyError, httpx.HTTPError, ParseError):
        return review


class PresentationRestore:
    def __init__(self, service: SetupPresentation):
        self.service = service

    def state(self, row: Any) -> dict[str, Any]:
        value: dict[str, Any] = json.loads(read_private(self.service.root(row) / "restore.json", 65536))
        if value["identity"] != row.device_id:
            raise PresentationError("RESTORE_IDENTITY_MISMATCH")
        return value

    def save(self, row: Any, value: dict[str, Any], phase: str) -> None:
        _write_checked(self.service.root(row), "restore.json", {**value, "phase": phase})
        value["phase"] = phase

    def _backup(self, row: Any, value: dict[str, Any]) -> bytes:
        raw = read_private(self.service.root(row) / "restore.private.tar")
        if digest(raw) != value["backup_sha256"]:
            raise PresentationError("RESTORE_BACKUP_CORRUPT")
        return raw

    def _record_intent(self, row: Any, value: dict[str, Any], phase: str, current: dict[str, str]) -> None:
        # Inspection yielded to the event loop: never overwrite a newer intent
        # with the state we loaded before the readback.
        if self.state(row) != value:
            raise PresentationError("RESTORE_PHASE_REVIEW_REQUIRED")
        files = unpack_backup(self._backup(row, value))
        if restoration_plan(value["before"], files) != value["plan"]:
            raise PresentationError("RESTORE_PLAN_BACKUP_MISMATCH")
        if phase == "WRITE_INTENT":
            hook = value["plan"]["base"].lstrip("/") + "/backup/rc.original"
            require_space(current, nv_kib=_NV_RESERVE_KIB + (len(files.get(hook, b"")) + 1023) // 1024)
        self.save(row, value, phase)

    async def prepare(self, row: Any) -> dict[str, Any]:
        root = self.service.root(row)

        def require_fresh_capture() -> None:
            if any(os.path.lexists(root / name) for name in ("restore.json", "restore.private.tar")):
                raise PresentationError("RESTORE_EXISTING_INTENT_REVIEW_REQUIRED")

        require_fresh_capture()
        transport = await self.service.transport(row)
        before = parse_snapshot(await transport.exchange("inspect"))
        if classify(transport.target, before, self.service.managed(transport.target)) != "existing":
            raise PresentationError("RESTORE_OWNED_INSTALLATION_REQUIRED")
        raw = await transport.exchange("backup")
        files = unpack_backup(raw)
        for path, field in zip(FILES, ("app", "battery", "splash_a", "splash_b")):
            if digest(files[path]) != before[field]:
                raise PresentationError("RESTORE_BACKUP_DIVERGED")
        plan = restoration_plan(before, files)
        after = parse_snapshot(await transport.exchange("inspect"))
        if (before.get("oled", "none") != after.get("oled", "none")
                or any(before[k] != after[k] for k in before if k not in ("space", "root_space", "oled"))):
            raise PresentationError("RESTORE_BASELINE_CHANGED")
        require_fresh_capture()
        artifact = write_artifact(root, "restore.private.tar", raw, max_bytes=LIMIT)
        if digest(read_private(root / "restore.private.tar")) != artifact.sha256 or artifact.sha256 != digest(raw):
            raise PresentationError("RESTORE_OFFDEVICE_BACKUP_FAILED")
        self.save(row, {"identity": row.device_id, "before": before, "plan": plan, "backup_sha256": artifact.sha256}, "PREPARED")
        return {"restore_prepared": True, "restore_backup_sha256": artifact.sha256}

    async def activate(self, row: Any) -> dict[str, Any]:
        value = self.state(row)
        if value["phase"] != "PREPARED":
            raise PresentationError("RESTORE_NO_AUTOMATIC_WRITE_REPLAY")
        self._backup(row, value)
        transport = await self.service.transport(row)
        current = parse_snapshot(await transport.exchange("inspect"))
        if (current.get("oled", "none") != value["before"].get("oled", "none")
                or any(current[k] != value["before"][k] for k in value["before"] if k not in ("space", "root_space", "oled"))):
            raise PresentationError("RESTORE_PRECONDITION_CHANGED")
        # A newer setup can supersede an earlier job's per-device receipt.
        # Do not let a stale plan perform a write against that new authority.
        if classify(transport.target, current, self.service.managed(transport.target)) != "existing":
            raise PresentationError("RESTORE_OWNED_INSTALLATION_REQUIRED")
        self._record_intent(row, value, "WRITE_INTENT", current)
        result = await transport.exchange("restore_original", before=value["before"], hashes=value["plan"])
        if result != b"RESTORE_CONFIGURED_REBOOT_REQUIRED\n":
            raise PresentationError("RESTORE_REPLY_UNCERTAIN")
        self.save(row, value, "REBOOT_REQUIRED")
        return {"restore_configured": True, "original_verified": False}

    async def verify(self, row: Any) -> dict[str, Any]:
        value = self.state(row)
        if value["phase"] != "REBOOT_REQUIRED":
            raise PresentationError("RESTORE_PHASE_REVIEW_REQUIRED")
        transport = await self.service.transport(row)
        snap = parse_snapshot(await transport.exchange("inspect"))
        if snap["rc_installed"] != value["before"]["rc_installed"] or not restored(value["plan"], snap) or any(
            snap[field] != value["plan"][field] for field in ("base", "control")
        ):
            raise PresentationError("RESTORE_READBACK_MISMATCH")
        # A reboot separates activation from archiving; require the same
        # durable backup immediately before releasing the on-radio package.
        self._record_intent(row, value, "ARCHIVE_INTENT", snap)
        if await transport.exchange("restore_archive", before=snap, hashes=value["plan"]) != b"ARCHIVED\n":
            raise PresentationError("RESTORE_ARCHIVE_UNCERTAIN")
        final = parse_snapshot(await transport.exchange("inspect"))
        if final["base"] != "none" or final["boot"] != snap["boot"] or not restored(value["plan"], final):
            raise PresentationError("RESTORE_FINAL_READBACK_MISMATCH")
        value["after"] = final
        _write_checked(self.service.registry(row.device_id), "receipt.json", {
            "identity": row.device_id, "verified": False, "state": "ORIGINAL_PRESENTATION_RESTORED"})
        pending = {"cleanup_verified": False, "status": "MANUAL_REVIEW_REQUIRED"}
        value["cleanup"] = pending
        self.save(row, value, "VERIFIED")
        # Cleanup failure must not disguise a verified firmware restore as a
        # rollback failure. Keep its independent evidence and private backup.
        from .presentation_cleanup import cleanup
        try:
            result = await cleanup(self.service, row, value["plan"],
                                   value["plan"]["base"] + ".restored-" + value["plan"]["boot"])
            value["cleanup"] = result
            self.save(row, value, "VERIFIED")
        except (RuntimeError, OSError, ValueError, httpx.HTTPError, ParseError):
            # The original state is already durable. Never claim cleanup
            # success without its own confirmed completion receipt.
            value["cleanup"] = pending
        return {"original_verified": True, "battery_preserved": True,
                "presentation_mode": "original", "new_patches_installed": False,
                "presentation_cleanup": value["cleanup"]}
