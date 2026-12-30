"""Durable setup-owned presentation transaction. No warm BoseApp replacement.

A lost SSH reply leaves intent on disk. Resuming never replays a write; the
explicit recovery path inspects the actual device before deciding what to undo.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import stat
from typing import Any

from basswiesn.app.config import get_settings
from basswiesn.app.services import radio_patch_policy as policy
from basswiesn.app.services.protected_devices import protected_device_ids
from .backup import write_artifact, write_json_artifact
from .display_package import verified_bundle
from .presentation_oled import OLED_NAME, OLED_SHA
from .presentation_model import (
    BASE, FILES, LIMIT, PresentationError, Target, classify, digest, package, parse_snapshot,
    require_space, staging_kib, unpack_backup, active_components, matches_runtime,
)
from .presentation_selection import BOTH, Components, components
from .presentation_transport import PresentationTransport

CONFIGURED = b"CONFIGURED; REBOOT_REQUIRED; NOT_RUNTIME_ACCEPTANCE\n"


def baseline_digest(value: dict[str, Any]) -> str:
    """Bind the fields used for undo, independently of later transaction phases."""
    baseline = {key: value[key] for key in (
        "identity", "mode", "before", "backup_sha256", "hashes", "package_sha256", "backup_bytes", "components"
    ) if key in value}
    return digest(json.dumps(baseline, sort_keys=True, separators=(",", ":")).encode())


def _record(root: Path, name: str, value: dict[str, Any]) -> str:
    written = write_json_artifact(root, name, value)
    if digest(read_private(root / name, written.size)) != written.sha256:
        raise PresentationError("PRESENTATION_RECEIPT_CORRUPT")
    return written.sha256


def read_private(path: Path, limit: int = LIMIT) -> bytes:
    """Reject symlinks in every path component, including backup directories."""
    path = path.absolute()
    if ".." in path.parts:
        raise PresentationError("PRESENTATION_BACKUP_PATH_INVALID")
    directory = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    fd = None
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        # A FIFO must not block setup before fstat can reject it.
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_size > limit:
            raise PresentationError("PRESENTATION_PRIVATE_FILE_UNSAFE")
        output = bytearray()
        while chunk := os.read(fd, 65536):
            output.extend(chunk)
            if len(output) > limit:
                raise PresentationError("PRESENTATION_PRIVATE_FILE_TOO_LARGE")
        return bytes(output)
    finally:
        if fd is not None:
            os.close(fd)
        os.close(directory)


class SetupPresentation:
    def __init__(
        self, adapter: Any, by_device: dict[str, list[str]] | None = None, *,
        private_oled: dict[str, tuple[Path, str]] | None = None,
    ):
        # A lab operator supplies local private material per identity, never
        # an HTTP path. A normal setup must not silently acquire this option.
        self._oled = dict(private_oled or {})
        if self._oled and (not by_device or any(
            k != k.upper() or "display" not in by_device.get(k, []) for k in self._oled
        )):
            raise PresentationError("PRESENTATION_OLED_DISPLAY_REQUIRED")
        self.adapter = adapter
        self._selection = None if by_device is None else {
            key: components(value, allow_empty=True) for key, value in by_device.items()
        }

    def selection(self, row: Any) -> Components:
        if self._selection is None:
            return BOTH
        chosen = self._selection.get(str(row.device_id).upper())
        if not chosen:
            raise PresentationError("PRESENTATION_TARGET_NOT_SELECTED")
        return chosen

    def _inspection(
        self, target: Target, snapshot: dict[str, str], parts: Components | None,
    ) -> tuple[str, Components]:
        managed = self.managed(target)
        mode = classify(target, snapshot, managed)
        if target.identity in self._oled:
            if target.platform != "scm" or target.variant not in {"mojo", "taigan"}:
                raise PresentationError("PRESENTATION_OLED_PROFILE_UNREVIEWED")
            if mode == "existing" and snapshot.get("oled") != "active":
                raise PresentationError("PRESENTATION_DIFFERENT_SELECTION_RESTORE_ORIGINAL_FIRST")
        if mode != "existing":
            return mode, ()
        current = active_components(managed) if snapshot["base"] == BASE else BOTH
        if parts is not None and current != parts:
            raise PresentationError("PRESENTATION_DIFFERENT_SELECTION_RESTORE_ORIGINAL_FIRST")
        return mode, current

    async def transport(self, row: Any) -> PresentationTransport:
        facts = await self.adapter.identify(row)
        target = Target(str(row.device_id).upper(), facts["variant"], facts["model"], facts["platform"],
                        facts["firmware"], tuple(sorted(protected_device_ids())))
        target.validate()
        return PresentationTransport(str(row.ip_address), target, self.adapter.ssh_config)

    def root(self, row: Any) -> Path:
        raw = str(getattr(row, "backup_path", "") or "")
        if not raw:
            raise PresentationError("PRESENTATION_BASELINE_REQUIRED")
        path = Path(raw).absolute()
        expected = (get_settings().data_dir / "setup-rebuild").absolute()
        if not path.is_relative_to(expected) or ".." in path.parts:
            raise PresentationError("PRESENTATION_BASELINE_PATH_INVALID")
        return path / "presentation"

    def registry(self, identity: str) -> Path:
        return get_settings().data_dir / "setup-rebuild" / "presentation-receipts" / identity

    def managed(self, target: Target) -> dict[str, Any]:
        try:
            value: dict[str, Any] = json.loads(read_private(self.registry(target.identity) / "receipt.json", 16000))
            return value
        except FileNotFoundError:
            return {}

    def state(self, row: Any, *, expected_sha256: str | None = None) -> dict[str, Any]:
        try:
            raw = read_private(self.root(row) / "transaction.json", 65536)
            if expected_sha256 is not None and digest(raw) != expected_sha256:
                raise PresentationError("PRESENTATION_INTENT_CHANGED")
            value: dict[str, Any] = json.loads(raw)
        except ValueError as exc:
            raise PresentationError("PRESENTATION_RECEIPT_CORRUPT") from exc
        if not isinstance(value, dict) or value.get("mode") not in ("existing", "install"):
            raise PresentationError("PRESENTATION_RECEIPT_CORRUPT")
        if value.get("identity") != str(row.device_id).upper():
            raise PresentationError("PRESENTATION_RECEIPT_IDENTITY_MISMATCH")
        return value

    def save(self, row: Any, value: dict[str, Any], phase: str) -> str:
        checksum = _record(self.root(row), "transaction.json", {**value, "phase": phase})
        value["phase"] = phase
        return checksum

    def validate_backup(self, row: Any, *, expected: dict[str, Any] | None = None) -> None:
        value = self.state(row)
        if expected is not None and value != expected:
            raise PresentationError("PRESENTATION_INTENT_CHANGED")
        if digest(read_private(self.root(row) / "firmware.private.tar")) != value["backup_sha256"]:
            raise PresentationError("PRESENTATION_BACKUP_CORRUPT")

    async def preflight(self, row: Any) -> dict[str, Any]:
        transport = await self.transport(row)
        snap = parse_snapshot(await transport.exchange("inspect"))
        # Restore has no new patch selection. It must also accept a verified
        # single component, not insist the display and logo both be present.
        parts = self.selection(row)
        mode, installed = self._inspection(transport.target, snap, parts if self._selection is not None else None)
        return {"presentation_preflight": mode, "presentation_required": list(parts),
                "presentation_installed_before": list(installed)}

    async def prepare(self, row: Any) -> dict[str, Any]:
        root = self.root(row)

        def require_fresh_capture() -> None:
            # PREPARED is deliberately last. A partial capture is not a blank
            # slot, even if the server lost power before recording that phase.
            if any(os.path.lexists(root / name) for name in (
                "transaction.json", "firmware.private.tar", "candidate.private.tar"
            )):
                raise PresentationError("PRESENTATION_EXISTING_INTENT_REVIEW_REQUIRED")

        require_fresh_capture()
        transport = await self.transport(row)
        before = parse_snapshot(await transport.exchange("inspect"))
        parts = self.selection(row)
        mode, _ = self._inspection(transport.target, before, parts)
        raw = await transport.exchange("backup")
        files = unpack_backup(raw)
        for name, field in zip(FILES, ("app", "battery", "splash_a", "splash_b")):
            if digest(files[name]) != before[field]:
                raise PresentationError("PRESENTATION_BACKUP_DIVERGED")
        after = parse_snapshot(await transport.exchange("inspect"))
        if any(before[key] != after[key] for key in before if key not in {"space", "root_space"}):
            raise PresentationError("PRESENTATION_BASELINE_CHANGED")
        if mode == "install":
            classify(transport.target, after)
        require_fresh_capture()
        backup = write_artifact(root, "firmware.private.tar", raw, max_bytes=LIMIT)
        if digest(read_private(root / "firmware.private.tar")) != backup.sha256 or backup.sha256 != digest(raw):
            raise PresentationError("PRESENTATION_OFFDEVICE_BACKUP_FAILED")
        value: dict[str, Any] = {
            "identity": transport.target.identity, "mode": mode, "before": before, "components": list(parts),
            "backup_sha256": backup.sha256, "hashes": {}, "package_sha256": "",
        }
        if mode == "install":
            private = self._oled.get(transport.target.identity)
            if private:
                archive, hashes = package(transport.target, before, files, oled=verified_bundle(*private))
            else:
                archive, hashes = package(transport.target, before, files)
            backup_bytes = len(files[FILES[2]]) + len(files.get("mnt/nv/rc.local", b""))
            require_space(after, nv_kib=staging_kib(len(archive), backup_bytes))
            artifact = write_artifact(root, "candidate.private.tar", archive, max_bytes=LIMIT)
            if digest(read_private(root / "candidate.private.tar")) != artifact.sha256 or artifact.sha256 != digest(archive):
                raise PresentationError("PRESENTATION_PACKAGE_CORRUPT")
            value.update(hashes=hashes, package_sha256=artifact.sha256, backup_bytes=backup_bytes)
        checksum = self.save(row, value, "PREPARED")
        return {"presentation_prepared": True, "presentation_mode": mode,
                "presentation_baseline_sha256": baseline_digest(value),
                "presentation_transaction_sha256": checksum,
                "presentation_backup_sha256": backup.sha256, "presentation_receipt": str(root / "transaction.json")}

    async def activate(self, row: Any) -> dict[str, Any]:
        value = self.state(row)
        parts = self.selection(row)
        if active_components(value) != parts:
            raise PresentationError("PRESENTATION_SELECTION_CHANGED")
        if value["phase"] != "PREPARED":
            raise PresentationError("PRESENTATION_NO_AUTOMATIC_WRITE_REPLAY")
        transport = await self.transport(row)
        current = parse_snapshot(await transport.exchange("inspect"))
        before = value["before"]
        # A preceding expert SSH reboot can change boot ID and free space.
        for key in ("app", "battery", "splash_a", "splash_b", "rc", "base", "control"):
            if current[key] != before[key]:
                raise PresentationError("PRESENTATION_PRECONDITION_CHANGED")
        mode, _ = self._inspection(transport.target, current, parts)
        if mode != value["mode"]:
            raise PresentationError("PRESENTATION_PRECONDITION_CHANGED")
        self.validate_backup(row, expected=value)
        value["activation_boot"] = current["boot"]
        # All three writes must see the same radio boot as this inspection,
        # even if routing had already required a restart after preparation.
        before = {**before, "boot": current["boot"]}
        if value["mode"] == "existing":
            checksum = self.save(row, value, "ADOPTED_REBOOT_REQUIRED")
            return {"presentation_activation": "existing_preserved", "presentation_changed": False,
                    "presentation_transaction_sha256": checksum}
        archive = read_private(self.root(row) / "candidate.private.tar")
        approved = self._oled.get(transport.target.identity)
        if (OLED_NAME in value["hashes"]) != (approved is not None) or (
            approved is not None and (value["hashes"][OLED_NAME] != OLED_SHA or
                                      digest(verified_bundle(*approved)) != OLED_SHA)
        ):
            raise PresentationError("PRESENTATION_OLED_APPROVAL_CHANGED")
        if digest(archive) != value["package_sha256"]:
            raise PresentationError("PRESENTATION_PACKAGE_CORRUPT")
        require_space(current, nv_kib=staging_kib(len(archive), value.get("backup_bytes", 0)))
        self.save(row, value, "STAGE_INTENT")
        receipt = await transport.exchange("stage", before=before, hashes=value["hashes"], data=archive, archive_sha=value["package_sha256"])
        expected = f'{before["splash_a"]}  splash.original\n'
        if before["rc"] != "absent":
            expected += f'{before["rc"]}  rc.original\n'
        if receipt != expected.encode():
            raise PresentationError("PRESENTATION_RADIO_BACKUP_MISMATCH")
        self.validate_backup(row, expected=value)
        self.save(row, value, "RECEIPT_INTENT")
        proof = await transport.exchange("receipt", before=before, hashes=value["hashes"], archive_sha=digest(receipt))
        if proof != f"{digest(receipt)}\n".encode():
            raise PresentationError("PRESENTATION_BACKUP_RECEIPT_UNCONFIRMED")
        self.validate_backup(row, expected=value)
        self.save(row, value, "ACTIVATION_INTENT")
        if await transport.exchange("activate", before=before, hashes=value["hashes"], components=parts) != CONFIGURED:
            raise PresentationError("PRESENTATION_ACTIVATION_REPLY_UNCERTAIN")
        self.validate_backup(row, expected=value)
        checksum = self.save(row, value, "CONFIGURED_REBOOT_REQUIRED")
        return {"presentation_activation": "cold_boot_pending", "presentation_changed": True,
                "presentation_transaction_sha256": checksum}

    async def verify(self, row: Any) -> dict[str, Any]:
        value = self.state(row)
        parts = self.selection(row)
        if active_components(value) != parts:
            raise PresentationError("PRESENTATION_SELECTION_CHANGED")
        display = "display" in parts
        if value["phase"] not in {"CONFIGURED_REBOOT_REQUIRED", "ADOPTED_REBOOT_REQUIRED"}:
            raise PresentationError("PRESENTATION_VERIFY_PHASE_INVALID")
        transport = await self.transport(row)
        before = value["before"]
        deadline = asyncio.get_running_loop().time() + 180
        observed_boot: str | None = None
        while True:
            snap = parse_snapshot(await transport.exchange("inspect"))
            if snap["boot"] == value["activation_boot"]:
                raise PresentationError("PRESENTATION_NEW_BOOT_NOT_OBSERVED")
            if observed_boot is not None and observed_boot != snap["boot"]:
                raise PresentationError("PRESENTATION_BOOT_CHANGED_DURING_GUARD")
            observed_boot = snap["boot"]
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise PresentationError("PRESENTATION_BOOT_GUARD_UNCONFIRMED")
            if not display or (snap["pending"] == "no" and snap["healthy"] == snap["boot"]):
                break
            await asyncio.sleep(min(5, remaining))
            if asyncio.get_running_loop().time() >= deadline:
                raise PresentationError("PRESENTATION_BOOT_GUARD_UNCONFIRMED")
        expected_app = value["hashes"].get("BoseApp.candidate", before["app"]) if display else before["app"]
        installed = value["hashes"].get("rc.installed", before["rc"] if display else before["rc_installed"])
        expected_rc = installed if display else before["rc"]
        expected_control = value["hashes"].get("control.sh", before["control"])
        oled = OLED_NAME in value["hashes"] or before.get("oled") == "active"
        if (oled and (not display or transport.target.platform != "scm"
                      or transport.target.variant not in {"mojo", "taigan"}
                      or value["hashes"].get(OLED_NAME, OLED_SHA) != OLED_SHA)
                or snap.get("oled", "none") != ("active" if oled else "none")):
            raise PresentationError("PRESENTATION_OLED_READBACK_MISMATCH")
        legacy = "components" not in value or (value["mode"] == "existing" and before.get("selection", "none") == "none")
        if (snap["app"] != expected_app or snap["battery"] != before["battery"] or
            not matches_runtime(snap, parts, legacy=legacy) or
            snap["rc"] != expected_rc or snap["rc_installed"] != installed or
            snap["control"] != expected_control or snap["base"] != (BASE if value["mode"] == "install" else before["base"])):
            raise PresentationError("PRESENTATION_RUNTIME_READBACK_MISMATCH")
        # A reboot may outlast the availability of the saved recovery
        # image. Do not mark the installation verified without that image.
        await self.adapter.identify(row)
        self.validate_backup(row, expected=value)
        value["after"] = snap
        # If publishing the device receipt fails, the job must still allow
        # read-only verification, never another activation.
        if snap["base"] == BASE:
            _record(self.registry(transport.target.identity), "receipt.json", {
                "identity": transport.target.identity, "verified": True,
                **({"oled_sha256": OLED_SHA} if oled else {}),
                **({} if legacy else {"components": list(parts), "rc_installed": installed}),
                "control": expected_control, "rc": expected_rc, "app": expected_app})
        checksum = self.save(row, value, "VERIFIED")
        return {"presentation_verified": True, "presentation_battery_unchanged": True,
                **({"presentation_oled": "32_FILES_VERIFIED_VISUAL_ACCEPTANCE_REQUIRED"} if oled else {}),
                "presentation_transaction_sha256": checksum,
                "presentation_zone_labels": "INSTALLED_VISUAL_ACCEPTANCE_REQUIRED" if expected_app in {
                    policy.APP_DISPLAY, policy.APP_COMBINED} else "NOT_INSTALLED_EXISTING_LAYOUT_PRESERVED",
                "presentation_visual_acceptance": "MANUAL_REQUIRED", "presentation_boot": snap["boot"]}

    async def undo(self, row: Any, *, expected_sha256: str | None = None) -> bool:
        try:
            value = self.state(row, expected_sha256=expected_sha256)
        except FileNotFoundError as exc:
            if expected_sha256 is not None:
                raise PresentationError("PRESENTATION_RECEIPT_MISSING") from exc
            return False
        if value["mode"] == "existing" or value["phase"] in {"PREPARED", "ROLLED_BACK"}:
            return False
        if value["phase"] in {"STAGE_INTENT", "RECEIPT_INTENT"}:
            raise PresentationError("PRESENTATION_INTERRUPTED_STAGING_MANUAL_REVIEW_REQUIRED")
        if value["phase"] not in {
            "ACTIVATION_INTENT", "CONFIGURED_REBOOT_REQUIRED", "VERIFIED", "ROLLBACK_INTENT", "ROLLBACK_REBOOT_REQUIRED"
        }:
            raise PresentationError("PRESENTATION_ROLLBACK_PHASE_INVALID")
        self.validate_backup(row)
        transport = await self.transport(row)
        snap = parse_snapshot(await transport.exchange("inspect"))
        if snap["base"] != BASE or snap["control"] != value["hashes"]["control.sh"]:
            raise PresentationError("PRESENTATION_ROLLBACK_OWNER_MISMATCH")
        self.validate_backup(row, expected=value)
        if snap["battery"] != value["before"]["battery"]:
            raise PresentationError("PRESENTATION_ROLLBACK_BATTERY_CHANGED")
        parts = active_components(value)
        if parts != BOTH:
            untouched = ("app", "rc") if "display" not in parts else ("splash_a", "splash_b")
            if any(snap[key] != value["before"][key] for key in untouched):
                raise PresentationError("PRESENTATION_UNSELECTED_COMPONENT_CHANGED")
            if "display" not in parts and (snap.get("enabled"), snap.get("mounted")) != ("no", "no"):
                raise PresentationError("PRESENTATION_UNSELECTED_COMPONENT_CHANGED")
        if value["phase"] in {"ROLLBACK_INTENT", "ROLLBACK_REBOOT_REQUIRED"}:
            # Explicit recovery may observe a lost reply, but must not blindly
            # issue the same firmware write twice. Only finish an observed undo.
            if any(snap[k] != value["before"][k] for k in ("rc", "splash_a", "splash_b")):
                raise PresentationError("PRESENTATION_ROLLBACK_UNCERTAIN_MANUAL_REVIEW_REQUIRED")
            self.save(row, value, "ROLLBACK_REBOOT_REQUIRED")
            return True
        value["rollback_boot"] = snap["boot"]
        self.save(row, value, "ROLLBACK_INTENT")
        reply = await transport.exchange("undo", before={**value["before"], "boot": snap["boot"]},
                                         hashes=value["hashes"], components=parts)
        if reply != CONFIGURED:
            raise PresentationError("PRESENTATION_ROLLBACK_REPLY_UNCERTAIN")
        self.validate_backup(row, expected=value)
        self.save(row, value, "ROLLBACK_REBOOT_REQUIRED")
        return True

    async def verify_undo(self, row: Any) -> None:
        value = self.state(row)
        transport = await self.transport(row)
        snap = parse_snapshot(await transport.exchange("inspect"))
        if value["phase"] != "ROLLBACK_REBOOT_REQUIRED" or snap["boot"] == value["rollback_boot"]:
            raise PresentationError("PRESENTATION_ROLLBACK_REBOOT_UNCONFIRMED")
        if (
            any(snap[k] != value["before"][k] for k in ("app", "battery", "rc", "splash_a", "splash_b"))
            or snap.get("oled", "none") != ("stock" if OLED_NAME in value["hashes"] else "none")
            or snap["base"] != BASE
            or snap["control"] != value["hashes"]["control.sh"]
            or snap["pending"] != "no"
            or snap["healthy"] != "none"
            or snap["bind_ro"] != "no"
            or snap.get("enabled", "no") != "no" or snap.get("mounted", "no") != "no"
            or ("components" in value and snap.get("selection") != "00")
        ):
            raise PresentationError("PRESENTATION_ROLLBACK_READBACK_MISMATCH")
        await self.adapter.identify(row)
        self.validate_backup(row, expected=value)
        value["rollback_observed"] = snap
        _record(self.registry(transport.target.identity), "receipt.json", {
            "identity": transport.target.identity, "verified": False, "state": "REMOVED_BY_SETUP_RECOVERY",
            "rollback_boot": value["rollback_boot"], "observed_boot": snap["boot"],
            "baseline_sha256": baseline_digest(value)})
        self.save(row, value, "ROLLED_BACK")
