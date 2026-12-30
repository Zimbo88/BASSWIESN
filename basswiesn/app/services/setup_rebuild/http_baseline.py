"""Capture identity-bound routing evidence, independently of volatile playback."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import ParseError

import httpx

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services.radio_snapshot import SnapshotReader, snapshot_root

from .backup import write_artifact, write_baseline_metadata, write_json_artifact
from .reconnect import PERSISTENT_HANDLERS, read_persistent

_OPTIONAL = (
    "/capabilities", "/getZone", "/supportedURLs", "/bass", "/marge", "/serviceAvailability",
    "/language", "/clockDisplay", "/systemtimeout", "/rebroadcastlatencymode",
)


@dataclass(frozen=True)
class BaselineTarget:
    """Freeze the approved target before the first network await."""

    job_id: str
    device_id: str
    ip_address: str
    model: str
    firmware: str
    product_id: str
    variant: str
    platform: str

    @classmethod
    def from_evidence(
        cls, job_id: str, device_id: str, ip_address: str, model: str, evidence: Mapping[str, Any],
    ) -> BaselineTarget:
        return cls(job_id, device_id, ip_address, model, str(evidence.get("firmware") or ""),
                   str(evidence.get("product_id") or ""), str(evidence.get("variant") or ""),
                   str(evidence.get("platform") or ""))


async def _playback(reader: SnapshotReader, device_id: str) -> tuple[str | None, dict[str, Any]]:
    # Factory-fresh radios can return a 5xx without a playback session.
    # An unavailable observation is not proof of STANDBY or a restore point.
    try:
        raw = await reader.get_xml("/now_playing")
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status not in {404, 500, 502, 503, 504}:
            raise
        return None, {"captured": False, "status": "UNKNOWN", "http_status": status,
                      "error_type": type(exc).__name__, "restorable": False}
    root = snapshot_root(raw, "nowPlaying", device_id)
    if not root.get("deviceID"):
        raise ValueError("missing setup /now_playing identity")
    return raw, {"captured": True, "restorable": False}


async def _optional(
    reader: SnapshotReader, path: str, device_id: str,
) -> tuple[str | None, dict[str, Any]]:
    try:
        raw = await reader.get_xml(path)
        root = parse_xml(raw)
    except (httpx.HTTPError, TimeoutError, ConnectionError, ParseError) as exc:
        return None, {"captured": False, "error_type": type(exc).__name__}
    # Optional means unsupported handlers may be absent, not that a foreign
    # device or policy rejection can be ignored before the next write.
    if root.get("deviceID") is not None and root.get("deviceID", "").strip().upper() != device_id:
        raise ValueError("optional observation belongs to another radio")
    return raw, {"captured": True}


async def capture_http_baseline(
    reader: SnapshotReader, target: BaselineTarget, root: Path, redact: Callable[[str], str],
) -> dict[str, Any]:
    """Publish the manifest last. Hash precisely the bytes available to rollback."""
    artifacts: dict[str, str] = {}

    def store(path: str, raw: str) -> str:
        filename = f"{path[1:]}.xml"
        digest = write_artifact(root, filename, redact(raw)).sha256
        artifacts[filename] = digest
        return digest

    for path in PERSISTENT_HANDLERS:
        store(path, await read_persistent(reader, path, target.device_id))

    raw, observation = await _playback(reader, target.device_id)
    if raw is not None:
        observation["sha256"] = store("/now_playing", raw)
    optional: dict[str, dict[str, Any]] = {}
    for path in _OPTIONAL:
        raw, observation_detail = await _optional(reader, path, target.device_id)
        if raw is not None:
            observation_detail["sha256"] = store(path, raw)
        optional[path] = observation_detail

    # Setup uses HTTP and CLI; the baseline never negotiates SSH.
    shared = {
        "ssh_backup_status": "NOT_REQUIRED",
        "runtime_observations": {"/now_playing": observation},
        "rollback_scope": "ROUTING_ONLY",
    }
    metadata = {
        **shared,
        "job_id": target.job_id, "device_id": target.device_id, "ip_address": target.ip_address,
        "model": target.model, "firmware": target.firmware, "product_id": target.product_id,
        "variant": target.variant, "platform": target.platform,
        "http_endpoints": sorted(PERSISTENT_HANDLERS),
        "optional_http_endpoints": optional,
        "not_restorable": [
            "original account authentication token", "provider session/lease state",
            "runtime source/playback position",
        ],
        "secret_values": "not stored",
    }
    artifacts["baseline-metadata.json"] = write_baseline_metadata(root, metadata).sha256
    summary = {**shared, "optional_endpoints": optional}
    manifest = write_json_artifact(root, "backup-manifest.json", {**summary, "artifacts": artifacts})
    artifacts["backup-manifest.json"] = manifest.sha256
    return {**summary, "backup_path": str(root), "sha256": artifacts, "verified": True}
