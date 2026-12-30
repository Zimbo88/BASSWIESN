"""Eligibility for renaming a disabled package immediately after verified setup undo.

Never infer ownership from a directory name or the on-device selection alone.
An earlier installation or an interrupted recovery stays available for inspection.
"""
from __future__ import annotations

import json
from typing import Any

from basswiesn.app.services import radio_patch_policy as policy
from .presentation import SetupPresentation, baseline_digest, read_private
from .presentation_model import (
    BASE, BOOT_ID, FILES, PresentationError, Target, classify, digest, unpack_backup,
)
from .presentation_oled import OLED_NAME, valid_members
from .presentation_selection import BOTH, components
from .states import SetupState


def undo_receipt(service: SetupPresentation, row: Any) -> dict[str, Any]:
    """Keep the original setup checkpoint independent of the later undo receipt."""
    state = service.state(row)
    evidence = json.loads(getattr(row, "evidence_json", "{}"))
    if (getattr(row, "state", None) != SetupState.ROLLBACK_PENDING or state.get("phase") != "ROLLED_BACK"
            or state.get("mode") != "install" or not isinstance(evidence, dict)
            or evidence.get("presentation_prepared") is not True
            or evidence.get("presentation_write_started") is not True
            or evidence.get("presentation_changed") is False
            or evidence.get("presentation_baseline_sha256") != baseline_digest(state)
            or evidence.get("presentation_backup_sha256") != state["backup_sha256"]):
        raise PresentationError("UNDO_ARCHIVE_JOB_UNVERIFIED")
    # Older jobs did not persist components at all. Never assume they owned
    # today's package. An explicit old API 'patched' request may omit the map,
    # but a new transaction must still prove the combined selection.
    parts = components(state["components"])
    if evidence.get("requested_patches", list(BOTH)) != list(parts):
        raise PresentationError("UNDO_ARCHIVE_COMPONENTS_UNVERIFIED")
    return state


def archive_plan(service: SetupPresentation, row: Any, state: dict[str, Any],
                 target: Target, current: dict[str, str]) -> dict[str, str]:
    observed = state["rollback_observed"]
    before = state["before"]
    hashes = state["hashes"]
    if (not all(isinstance(d, dict) for d in (before, observed, hashes))
            or not valid_members(hashes)
            or (OLED_NAME in hashes and (target.platform != "scm" or "display" not in components(state["components"])))
            or classify(target, before) != "install" or state["identity"] != target.identity):
        raise PresentationError("UNDO_ARCHIVE_OWNER_UNVERIFIED")
    registry = service.managed(target)
    if (not isinstance(registry, dict) or registry.get("verified") is not False
            or registry.get("identity") != target.identity or registry.get("state") != "REMOVED_BY_SETUP_RECOVERY"
            or registry.get("rollback_boot") != state["rollback_boot"]
            or registry.get("observed_boot") != current["boot"]
            or registry.get("baseline_sha256") != baseline_digest(state)):
        raise PresentationError("UNDO_ARCHIVE_RECEIPT_CHANGED")
    for boot in (before["boot"], state["activation_boot"], state["rollback_boot"]):
        if not BOOT_ID.fullmatch(boot) or boot == current["boot"]:
            raise PresentationError("UNDO_ARCHIVE_REBOOT_UNVERIFIED")
    expected_oled = "stock" if OLED_NAME in hashes else "none"
    if (current.get("oled", "none") != expected_oled or observed.get("oled", "none") != expected_oled
            or any(current.get(key) != observed.get(key) for key in current.keys() | observed.keys()
                   if key not in {"space", "root_space", "oled"})):
        raise PresentationError("UNDO_ARCHIVE_READBACK_CHANGED")

    root = service.root(row)
    original = read_private(root / "firmware.private.tar")
    if (digest(original) != state["backup_sha256"]
            or digest(read_private(root / "candidate.private.tar")) != state["package_sha256"]):
        raise PresentationError("UNDO_ARCHIVE_BACKUP_CORRUPT")
    files = unpack_backup(original)
    for field, path in zip(("app", "battery", "splash_a", "splash_b"), FILES):
        if digest(files[path]) != before[field]:
            raise PresentationError("UNDO_ARCHIVE_BACKUP_DIVERGED")
    startup = files.get("mnt/nv/rc.local")
    if (digest(startup) if startup is not None else "absent") != before["rc"]:
        raise PresentationError("UNDO_ARCHIVE_STARTUP_DIVERGED")
    if (current["base"] != BASE or current["control"] != hashes["control.sh"]
            or current["rc_installed"] != hashes["rc.installed"]):
        raise PresentationError("UNDO_ARCHIVE_PACKAGE_CHANGED")
    plan = {
        "base": BASE, "boot": state["rollback_boot"], "selection": "00",
        "app": before["app"], "battery": before["battery"], "rc": before["rc"],
        "control": hashes["control.sh"], "rc_installed": hashes["rc.installed"],
        "app_candidate": hashes["BoseApp.candidate"], "splash_candidate": hashes["splash.candidate"],
    }
    if OLED_NAME in hashes:
        plan["oled_candidate"] = hashes[OLED_NAME]
    return plan


def inactive_checks(current: dict[str, str], plan: dict[str, str]) -> str:
    """Re-check immutable files and inactivity on the device before the rename."""
    if (plan["base"] != BASE or plan["selection"] != "00" or current["base"] != BASE
            or current["control"] != plan["control"] or current["rc_installed"] != plan["rc_installed"]):
        raise PresentationError("UNDO_ARCHIVE_PACKAGE_CHANGED")
    candidates = {
        "BoseApp.candidate": plan["app_candidate"], "control.sh": plan["control"],
        "rc.installed": plan["rc_installed"], "splash.candidate": plan["splash_candidate"],
    }
    if "oled_candidate" in plan:
        candidates[OLED_NAME] = plan["oled_candidate"]
    if not valid_members(candidates) or plan["splash_candidate"] != policy.SPLASH_LOGO:
        raise PresentationError("UNDO_ARCHIVE_HASH_INVALID")
    if current.get("oled", "none") != ("stock" if OLED_NAME in candidates else "none"):
        raise PresentationError("UNDO_ARCHIVE_PACKAGE_CHANGED")
    backup = f"{policy.SPLASH_STOCK}  splash.original\n"
    if plan["rc"] != "absent":
        backup += f'{plan["rc"]}  rc.original\n'
    checksums = "".join(f"{candidates[name]}  {name}\n" for name in sorted(candidates))
    expected = {
        "SHA256SUMS": digest(checksums.encode()),
        **candidates,
        "backup/splash.original": policy.SPLASH_STOCK,
        "backup/SHA256SUMS": digest(backup.encode()),
        "backup.receipt": digest((digest(backup.encode()) + "\n").encode()),
    }
    script = '''regular "$base/selection"
printf '0 0\\n' | cmp -s - "$base/selection"
[ -d "$base/backup" ] && [ ! -L "$base/backup" ] || exit 73
for p in pending lock selection.next enabled.next rc.restore backup.receipt.next; do
 [ ! -e "$base/$p" ] && [ ! -L "$base/$p" ] || exit 73
done
'''
    if plan["rc"] != "absent":
        expected["backup/rc.original"] = plan["rc"]
    else:
        script += '[ ! -e "$base/backup/rc.original" ] && [ ! -L "$base/backup/rc.original" ] || exit 73\n'
    for name, value in expected.items():
        script += f'regular "$base/{name}" && [ "$(hash "$base/{name}")" = {value} ] || exit 73\n'
    return script
