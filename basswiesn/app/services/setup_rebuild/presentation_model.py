"""Exact-image composition and archive validation, with no radio IO.

Only authored payloads and short owned patch ranges ship in the recipe. Whole
firmware images are acquired from the explicitly selected radio and stay private.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import tarfile
from typing import Any

from basswiesn.app.services import radio_patch_policy as policy
from .presentation_oled import OLED_NAME, OLED_SHA, render_controller
from .presentation_selection import BOTH, FLAGS, Components, components

ASSETS = Path(__file__).with_name("presentation_assets")
BASE = "/mnt/nv/basswiesn-standard-presentation"
OLD_BASES = ("/mnt/nv/basswiesn-radio-patches", "/mnt/nv/basswiesn-display-installed")
FILES = ("opt/Bose/BoseApp", "opt/Bose/BatteryMonitor", "usr/bin/splash-write", "opt/Bose/splash-write")
LIMIT = 20 * 1048576
MIN_NV_KIB = 24000
MIN_ROOT_KIB = 1024
HASH = re.compile(r"[a-f0-9]{64}")
BOOT_ID = re.compile(r"(?!0{8}(?:-0{4}){3}-0{12}$)[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")


class PresentationError(RuntimeError):
    """Stable, non-secret error code; no remote stderr forwarded to the browser."""


def digest(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def recipe() -> dict[str, Any]:
    value: dict[str, Any] = json.loads((ASSETS / "recipe.json").read_text())
    return value


def compose(raw: bytes, kind: str) -> bytes:
    spec = recipe()[kind]
    target = spec["results"].get(digest(raw))
    if target is None or len(raw) != spec["original_size"]:
        raise PresentationError("PRESENTATION_UNKNOWN_BASE")
    payload = bytes.fromhex(spec["payload_hex"])
    if digest(payload) != spec["payload_sha256"]:
        raise PresentationError("PRESENTATION_PAYLOAD_CORRUPT")
    return policy.compose_image(raw, expected=digest(raw), result=target,
        changes=tuple(policy.ImageChange(p["offset"], bytes.fromhex(p["before"]), bytes.fromhex(p["after"])) for p in spec["changes"]),
        tail=bytes(spec["padding"]) + payload)


@dataclass(frozen=True)
class Target:
    identity: str
    variant: str
    model: str
    platform: str
    firmware: str
    protected: tuple[str, ...] = ()

    def validate(self) -> None:
        if not re.fullmatch(r"[A-F0-9]{12}", self.identity) or self.identity in self.protected:
            raise PresentationError("PRESENTATION_IDENTITY_REFUSED")
        if (self.model, self.variant, self.platform) not in policy.PROFILES or not self.firmware.split() or self.firmware.split()[0] != policy.FIRMWARE:
            raise PresentationError("PRESENTATION_PROFILE_UNSUPPORTED")
        if any(not re.fullmatch(r"[A-F0-9]{12}", item) for item in self.protected):
            raise PresentationError("PRESENTATION_PROTECTION_CONFIGURATION_INVALID")


def require_space(snap: dict[str, str], *, nv_kib: int = MIN_NV_KIB, root_kib: int = MIN_ROOT_KIB) -> None:
    for key, needed in (("space", nv_kib), ("root_space", root_kib)):
        value = snap.get(key, "")
        if not re.fullmatch(r"[0-9]{1,15}", value):
            raise PresentationError("PRESENTATION_SPACE_UNVERIFIED")
        if int(value) < needed:
            raise PresentationError("PRESENTATION_INSUFFICIENT_SPACE")


def staging_kib(archive_size: int, backup_size: int = 0) -> int:
    # incoming.tar coexists with the extracted files and the startup/bootlogo
    # copies. The uncompressed tar bounds the extracted payload size.
    if not 0 < archive_size <= LIMIT or not 0 <= backup_size <= LIMIT:
        raise PresentationError("PRESENTATION_STAGING_SIZE_INVALID")
    return max(MIN_NV_KIB, (2 * archive_size + backup_size + 1023) // 1024 + 1024)


def require_tar_end(raw: bytes, offset: int, *, code: str = "PRESENTATION_BACKUP_TRUNCATED") -> None:
    # tarfile accepts EOF after the last member, even if an interrupted
    # transfer lost the end marker. Require both zero blocks and clean padding.
    block = tarfile.BLOCKSIZE
    if len(raw) % block or len(raw) - offset < 2 * block or raw[offset:].strip(b"\0"):
        raise PresentationError(code)


def unpack_backup(raw: bytes) -> dict[str, bytes]:
    if len(raw) > LIMIT:
        raise PresentationError("PRESENTATION_BACKUP_TOO_LARGE")
    try:
        return _unpack_members(raw)
    except (tarfile.TarError, EOFError) as exc:
        raise PresentationError("PRESENTATION_BACKUP_UNREADABLE") from exc


def _unpack_members(raw: bytes) -> dict[str, bytes]:
    allowed = set(FILES) | {"mnt/nv/rc.local"}
    for base in (BASE, *OLD_BASES):
        allowed.update(base.lstrip("/") + "/" + part for part in (
            "control.sh", "rc.installed", "SHA256SUMS", "backup/splash.original", "backup/rc.original", "backup/SHA256SUMS", "backup.receipt"))
    files: dict[str, bytes] = {}
    total = 0
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        for item in archive:
            if not item.isfile() or item.name not in allowed or item.name in files or not 0 <= item.size <= LIMIT:
                raise PresentationError("PRESENTATION_BACKUP_MEMBER_INVALID")
            total += item.size
            if total > LIMIT:
                raise PresentationError("PRESENTATION_BACKUP_TOO_LARGE")
            stream = archive.extractfile(item)
            if stream is None:
                raise PresentationError("PRESENTATION_BACKUP_UNREADABLE")
            files[item.name] = stream.read()
        require_tar_end(raw, archive.offset)
    if not set(FILES) <= files.keys():
        raise PresentationError("PRESENTATION_BACKUP_INCOMPLETE")
    return files


def parse_snapshot(raw: bytes) -> dict[str, str]:
    if len(raw) > 16000:
        raise PresentationError("PRESENTATION_OBSERVATION_TOO_LARGE")
    result: dict[str, str] = {}
    for line in raw.decode("ascii").splitlines():
        key, sep, value = line.partition("=")
        if not sep or key in result or not re.fullmatch(r"[a-z_]+", key):
            raise PresentationError("PRESENTATION_OBSERVATION_INVALID")
        result[key] = value
    required = {"boot", "app", "battery", "splash_a", "splash_b", "rc", "root_ro", "base", "control", "rc_installed", "healthy", "pending", "bind_ro", "space", "root_space"}
    if not required <= result.keys() or result["root_ro"] != "yes":
        raise PresentationError("PRESENTATION_OBSERVATION_INCOMPLETE")
    if result.get("interrupted", "no") != "no":
        raise PresentationError("PRESENTATION_INTERRUPTED_STAGING_MANUAL_REVIEW_REQUIRED")
    # The kernel ID must be an actual value. Two missing identifiers (the
    # live boot and the guard marker) must never be treated as confirmation.
    if not BOOT_ID.fullmatch(result["boot"]) or (
        result["healthy"] != "none" and not BOOT_ID.fullmatch(result["healthy"])
    ):
        raise PresentationError("PRESENTATION_BOOT_ID_INVALID")
    for name in ("app", "battery", "splash_a", "splash_b"):
        if not HASH.fullmatch(result[name]):
            raise PresentationError("PRESENTATION_HASH_INVALID")
    return result


def active_components(receipt: dict[str, Any]) -> Components:
    # Earlier receipts only existed for the combined installation.
    if "components" not in receipt:
        return BOTH
    try:
        return components(receipt["components"])
    except ValueError as exc:
        raise PresentationError("PRESENTATION_RECEIPT_CORRUPT") from exc


def matches_runtime(snap: dict[str, str], parts: Components, *, legacy: bool) -> bool:
    """Compare both writers and the actual display binding, not just the selection marker."""
    display = "display" in parts
    active = "yes" if display else "no"
    expected_logo = policy.SPLASH_LOGO if "bootlogo" in parts else policy.SPLASH_STOCK
    legacy_pair = legacy and parts == BOTH
    marker = snap.get("selection", "none")
    return (
        (marker == FLAGS[parts] or (legacy_pair and marker == "none"))
        and snap.get("enabled", "yes" if legacy_pair else "") == active
        and snap.get("mounted", "yes" if legacy_pair else "") == active
        and snap["bind_ro"] == active and snap["pending"] == "no"
        and snap["healthy"] == (snap["boot"] if display else "none")
        and snap["splash_a"] == snap["splash_b"] == expected_logo
        and (not display or snap["rc_installed"] == snap["rc"])
    )


def classify(target: Target, snap: dict[str, str], managed: dict[str, Any] | None = None) -> str:
    target.validate()
    expected_oled = (managed or {}).get("oled_sha256") if snap["base"] == BASE else None
    if (expected_oled not in (None, OLED_SHA)
            or snap.get("oled", "none") != ("active" if expected_oled else "none")
            or (expected_oled and (target.platform != "scm" or not managed
                                   or "display" not in active_components(managed)))):
        raise PresentationError("PRESENTATION_OLED_REVIEW_REQUIRED")
    check = policy.compatibility(model=target.model, variant=target.variant, platform=target.platform,
        firmware=target.firmware, app=snap["app"], battery=snap["battery"],
        splash=(snap["splash_a"], snap["splash_b"]), framebuffer=(128, 100, 8, 128))
    if not check["eligible_for_private_trial"]:
        raise PresentationError("PRESENTATION_INCOMPATIBLE_IMAGE")
    spec = recipe()
    if snap["base"] == BASE and managed and "components" in managed:
        parts = active_components(managed)
        if (managed.get("identity") != target.identity or managed.get("verified") is not True
                or not HASH.fullmatch(snap["control"]) or not HASH.fullmatch(snap["rc_installed"])
                or any(managed.get(key) != snap[key] for key in ("control", "rc", "rc_installed", "app"))):
            raise PresentationError("PRESENTATION_EXISTING_INSTALL_REVIEW_REQUIRED")
        if "display" in parts:
            valid_app = snap["app"] in policy.ADOPTABLE_DISPLAY_IMAGES
        else:
            valid_app = snap["app"] in spec["app"]["results"] and snap["rc"] in {"absent", *spec["reviewed_startups"]}
        if not valid_app or not matches_runtime(snap, parts, legacy=False):
            raise PresentationError("PRESENTATION_EXISTING_INSTALL_UNVERIFIED")
        return "existing"
    if snap["app"] in policy.ADOPTABLE_DISPLAY_IMAGES:
        approved = any(item["base"] == snap["base"] and item["control"] == snap["control"]
                       and item["rc"] == snap["rc"] for item in spec["legacy_installations"])
        if managed and managed.get("identity") == target.identity and managed.get("verified") is True and snap["base"] == BASE:
            approved = managed.get("control") == snap["control"] and managed.get("rc") == snap["rc"] and managed.get("app") == snap["app"]
        # New-controller approval is against the off-device job receipt instead,
        # never merely an arbitrary on-radio manifest or hash-shaped string.
        if not approved:
            raise PresentationError("PRESENTATION_EXISTING_INSTALL_REVIEW_REQUIRED")
        if not matches_runtime(snap, BOTH, legacy=True):
            raise PresentationError("PRESENTATION_EXISTING_INSTALL_UNVERIFIED")
        return "existing"
    if snap["base"] != "none" or snap["app"] not in spec["app"]["results"] or snap["splash_a"] != policy.SPLASH_STOCK or snap["splash_b"] != policy.SPLASH_STOCK:
        raise PresentationError("PRESENTATION_UPGRADE_REVIEW_REQUIRED")
    if snap["rc"] not in {"absent", *spec["reviewed_startups"]}:
        raise PresentationError("PRESENTATION_STARTUP_REVIEW_REQUIRED")
    if (snap.get("enabled", "no"), snap.get("mounted", "no"), snap.get("selection", "none")) != ("no", "no", "none"):
        raise PresentationError("PRESENTATION_INCONSISTENT_BASELINE")
    if (snap["pending"], snap["bind_ro"], snap["healthy"], snap["control"], snap["rc_installed"]) != (
        "no", "no", "none", "absent", "absent"
    ):
        raise PresentationError("PRESENTATION_INCONSISTENT_BASELINE")
    require_space(snap)
    return "install"


def package(
    target: Target, snap: dict[str, str], files: dict[str, bytes], *, oled: bytes | None = None,
) -> tuple[bytes, dict[str, str]]:
    if classify(target, snap) != "install":
        raise PresentationError("PRESENTATION_NOT_A_FRESH_INSTALL")
    for name, field in zip(FILES, ("app", "battery", "splash_a", "splash_b")):
        if digest(files[name]) != snap[field]:
            raise PresentationError("PRESENTATION_BACKUP_DIVERGED")
    startup = files.get("mnt/nv/rc.local")
    if ("absent" if startup is None else digest(startup)) != snap["rc"]:
        raise PresentationError("PRESENTATION_STARTUP_BACKUP_DIVERGED")
    app, splash = compose(files[FILES[0]], "app"), compose(files[FILES[2]], "splash")
    values = {"APP": snap["app"], "PATCH": digest(app), "BATTERY": snap["battery"], "RC_BEFORE": snap["rc"],
              "IDENTITY": target.identity, "VARIANT": target.variant, "PROTECTED": " ".join(target.protected)}
    control = (ASSETS / "control.sh.in").read_text()
    if oled is not None:
        if target.platform != "scm" or target.variant not in {"mojo", "taigan"}:
            raise PresentationError("PRESENTATION_OLED_PROFILE_UNREVIEWED")
        control = render_controller(control, oled)
    for name, value in values.items():
        control = control.replace("@" + name + "@", value)
    if re.search(r"@[A-Z_]+@", control):
        raise PresentationError("PRESENTATION_TEMPLATE_INVALID")
    rc = f'#!/bin/sh\n/bin/sh {BASE}/control.sh cold >> {BASE}/boot.log 2>&1 || :\n'
    if snap["rc"] != "absent":
        rc += f'if [ "$(sha256sum {BASE}/backup/rc.original | cut -d\' \' -f1)" = {snap["rc"]} ]; then\n /bin/sh {BASE}/backup/rc.original\nfi\n'
    data = {"control.sh": control.encode(), "rc.installed": (rc + "exit 0\n").encode(),
            "BoseApp.candidate": app, "splash.candidate": splash}
    if oled is not None:
        data[OLED_NAME] = oled
    hashes = {name: digest(value) for name, value in data.items()}
    data["SHA256SUMS"] = "".join(f"{value}  {name}\n" for name, value in sorted(hashes.items())).encode()
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for name, raw_value in sorted(data.items()):
            member = tarfile.TarInfo(name); member.size = len(raw_value)
            member.mode = 0o400 if name == OLED_NAME else 0o700
            archive.addfile(member, io.BytesIO(raw_value))
    return output.getvalue(), hashes
