"""Evidence required before promoting setup readbacks to successful checkpoints."""
from __future__ import annotations

import re
from typing import Any

ROUTING_FILES = frozenset({"route-before.json", "route-before.txt"})


def initial_evidence() -> dict[str, bool]:
    return {"routing_write_started": False, "presentation_write_started": False,
            "preferences_write_started": False}


def is_digest(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value) is not None


def require_backup(result: dict[str, Any], *, simulated: bool) -> None:
    path = result.get("backup_path")
    hashes = result.get("sha256")
    if result.get("verified") is not True or not isinstance(path, str) or not path.strip():
        raise RuntimeError("SETUP_BACKUP_UNVERIFIED")
    if not simulated and (not isinstance(hashes, dict) or ROUTING_FILES.intersection(hashes)
                          or not is_digest(hashes.get("backup-manifest.json"))
                          or not is_digest(hashes.get("baseline-metadata.json"))):
        raise RuntimeError("SETUP_BACKUP_UNVERIFIED")


def require_routing_backup(result: dict[str, Any], *, simulated: bool) -> None:
    hashes = result.get("sha256")
    if result.get("routing_backup") is not True or not isinstance(hashes, dict):
        raise RuntimeError("SETUP_ROUTING_BACKUP_UNVERIFIED")
    if not simulated and (set(hashes) != ROUTING_FILES or not all(map(is_digest, hashes.values()))):
        raise RuntimeError("SETUP_ROUTING_BACKUP_UNVERIFIED")


def require_presentation_receipt(result: dict[str, Any], *, prepared: bool = False) -> None:
    keys = ["presentation_transaction_sha256"]
    if prepared:
        keys.extend(("presentation_backup_sha256", "presentation_baseline_sha256"))
    if not all(is_digest(result.get(key)) for key in keys):
        raise RuntimeError("PRESENTATION_BACKUP_UNVERIFIED")


def require_presets(result: dict[str, Any], *, simulated: bool) -> None:
    count = result.get("count")
    if not (
        result.get("presets_readable") is True
        and result.get("presets_validated") is True
        and type(count) is int and 0 <= count <= 6
        and (simulated or is_digest(result.get("sha256")))
    ):
        raise RuntimeError("SETUP_PRESETS_READBACK_UNVERIFIED")


def require_playback(result: dict[str, Any]) -> None:
    # A muted radio must stay muted. Neither PLAY_STATE nor an unmuted
    # amplifier establishes that the user actually heard the test station.
    muted = result.get("muted_before")
    if not (
        result.get("playback_ready") is True
        and isinstance(result.get("station"), str) and result["station"].strip()
        and type(result.get("volume_verified")) is int and result["volume_verified"] == 1
        and result.get("muted_during_select") is True
        and isinstance(muted, bool) and result.get("unmuted_at_volume_one") is (not muted)
        and result.get("source_volume_changed_while_muted") is False
        and "audible_at_volume_one" in result and result["audible_at_volume_one"] is None
        and result.get("stopped") is True and result.get("standby") is True
    ):
        raise RuntimeError("SETUP_PLAYBACK_READBACK_UNVERIFIED")
