"""Narrow transport for a routing-only re-enrolment exercise.

The only writes are a previously verified route set and one reboot. In
particular there is no fallback to a factory command, profile or key write.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any

from ..direct_selection import Selection
from ..factory_reset import verify_reset_baseline
from ..radio_snapshot import snapshot_root
from ..preset_observation import PresetObservation, validated_preset_count
from ..preset_transactions import _digest
from ..zone_changes import Zone
from . import cli17000
from .backup import decode_json_artifact, write_json_artifact
from .network_reset_source import STOCK_DIGEST
from .presentation import read_private
from .presentation_model import HASH, active_components, parse_snapshot
from .radio_adapter import RadioSetupAdapter
from .rollback import RestorePlan, RollbackReviewRequired

_GUARD_SECONDS = 180
_POLL_SECONDS = 5


@dataclass(frozen=True)
class Observation:
    routes: dict[str, str]
    network_hash: str
    presets_hash: str
    reference_binding: str = ""


def _network(xml: str, identity: str) -> str:
    """Compare the active link, not volatile RSSI/channel or credentials."""
    root = snapshot_root(xml, "networkInfo", identity)
    count = root.get("wifiProfileCount")
    if count is not None and (not count.isascii() or not count.isdecimal() or len(count) > 5):
        raise ValueError("Invalid profile count")
    connected: list[tuple[str, str]] = []
    for node in root.findall("./interfaces/interface"):
        kind, state = node.get("type"), node.get("state")
        if kind == "WIFI_INTERFACE" and state == "NETWORK_WIFI_CONNECTED":
            ssid = node.get("ssid", "")
            if not ssid or len(ssid) > 128 or count == "0":
                raise ValueError("Missing wireless link evidence")
            connected.append((kind, ssid))
        elif kind == "ETHERNET_INTERFACE" and state == "NETWORK_ETHERNET_CONNECTED":
            connected.append((kind, ""))
    if len(connected) != 1:
        raise ValueError("Expected one active network link")
    return _digest([connected, count])


def _presets(xml: str, identity: str) -> str:
    validated_preset_count(xml, identity)
    return _digest(PresetObservation.parse(xml, identity).slots)


def _idle(zone: str, now: str, identity: str) -> None:
    if not Zone.parse(zone, device_id=identity).standalone(identity):
        raise RollbackReviewRequired("NETWORK_RESET_STANDALONE_REQUIRED")
    current = Selection.read(now, identity)
    if current.source != "STANDBY" or current.play_status != "STOP_STATE":
        raise RollbackReviewRequired("NETWORK_RESET_STANDBY_REQUIRED")


class NetworkResetRadio:
    def __init__(self) -> None:
        self.adapter = RadioSetupAdapter()
        self._presentation: dict[str, str] | None = None

    def _no_display_receipt(self, row: Any) -> None:
        # A routing backup does not authorize an SSH session. If the local
        # registry records a display hook, require an explicit pinned source.
        registry = self.adapter.presentation.registry(row.device_id)
        try:
            data = read_private(registry / "receipt.json", 16000)
        except FileNotFoundError:
            return
        receipt = decode_json_artifact(data.decode("utf-8"))
        if receipt == {"identity": row.device_id, "verified": False, "state": "ORIGINAL_PRESENTATION_RESTORED"}:
            return
        if (not isinstance(receipt, dict) or receipt.get("identity") != row.device_id or receipt.get("verified") is not True
                or "display" in active_components(receipt)):
            raise RollbackReviewRequired("NETWORK_RESET_REVIEW_REQUIRED")

    async def _inspect(self, row: Any, *, rebooted: bool = False) -> None:
        if row.source == "backup":
            self._no_display_receipt(row)
            return
        service = self.adapter.presentation
        transport = await service.transport(row)
        before = self._presentation
        if rebooted and not before:
            raise RollbackReviewRequired("NETWORK_RESET_REVIEW_REQUIRED")
        # The HTTP listener returns before the cold-start guard has confirmed
        # a stable process. Another reboot while pending disables the display.
        # Only the pending marker may settle, never a second boot or rebind.
        observed_boot = None
        async with asyncio.timeout(_GUARD_SECONDS):
            while True:
                snap = parse_snapshot(await transport.exchange("inspect"))
                if not {"mounted", "enabled", "selection", "interrupted"} <= snap.keys():
                    raise RollbackReviewRequired("NETWORK_RESET_REVIEW_REQUIRED")
                if before:
                    volatile = {"space", "root_space", "boot", "healthy", "pending"}
                    if ((snap["boot"] != before["boot"]) != rebooted
                            or observed_boot not in (None, snap["boot"])
                            or any(snap.get(k) != v for k, v in before.items() if k not in volatile)):
                        raise RollbackReviewRequired("NETWORK_RESET_REVIEW_REQUIRED")
                    observed_boot = snap["boot"]
                    if rebooted and before["enabled"] == "yes" and snap["pending"] == "yes":
                        await asyncio.sleep(_POLL_SECONDS)
                        continue
                # Reuse setup's off-radio receipt, image and runtime checks.
                # Stock and logo-only radios never need an active display.
                mode, _ = service._inspection(transport.target, snap, None)
                if mode == "install":
                    self._no_display_receipt(row)
                self._presentation = snap
                return

    async def verify_firmware(self, row: Any) -> None:
        try:
            transport = await self.adapter.presentation.transport(row)
            if await transport.exchange("factory_route_digest") != STOCK_DIGEST:
                raise ValueError("unrecognised stock configuration")
        except Exception as exc:
            raise RollbackReviewRequired("NETWORK_RESET_FIRMWARE_UNVERIFIED") from exc

    async def _reference_binding(self, row: Any) -> str:
        """Check the build on every observation, including after the reboot."""
        try:
            transport = await self.adapter.presentation.transport(row)
            binding = (await transport.exchange("reference_route_digest")).decode("ascii")
            if not HASH.fullmatch(binding):
                raise ValueError("Invalid configuration fingerprint")
            return binding
        except Exception as exc:
            raise RollbackReviewRequired("NETWORK_RESET_REFERENCE_UNVERIFIED") from exc

    async def observe(self, row: Any, plan: RestorePlan) -> Observation:
        plan.check_identity(await self.adapter.identify(row))
        binding = await self._reference_binding(row) if row.source == "reference" else ""
        client = self.adapter._client(row)
        network = _network(await client.get_xml("/networkInfo"), row.device_id)
        presets = _presets(await client.get_xml("/presets"), row.device_id)
        routes = await cli17000.read_current_config(row.ip_address, row.device_id)
        values = cli17000.extract_route_values(routes.output)
        cli17000.route_commands_from_values(values)
        _idle(await client.get_xml("/getZone"), await client.get_xml("/now_playing"), row.device_id)
        plan.check_identity(await self.adapter.identify(row))
        await self._inspect(row)
        return Observation(values, network, presets, binding)

    async def snapshot(self, row: Any, plan: RestorePlan, observed: Observation) -> str:
        backup = await self.adapter.backup(row)
        captured = await self.adapter.backup_routing(row)
        raw = verify_reset_baseline(backup, row.device)
        _idle(raw["getZone.xml"], raw["now_playing.xml"], row.device_id)
        if (_presets(raw["presets.xml"], row.device_id) != observed.presets_hash
                or _network(raw["networkInfo.xml"], row.device_id) != observed.network_hash):
            raise ValueError("Observations changed during backup")
        root = Path(backup["backup_path"])
        routes = {}
        for name in ("route-before.txt", "route-before.json"):
            data = read_private(root / name, 1048576)
            if sha256(data).hexdigest() != captured["sha256"][name]:
                raise ValueError("Route checksum mismatch")
            content = data.decode("utf-8")
            routes[name] = (decode_json_artifact(content) if name.endswith(".json")
                            else cli17000.extract_route_values(content))
            if routes[name] != observed.routes:
                raise ValueError("Route changed during backup")
        receipt = write_json_artifact(root, "network-reset.json", {
            "operation": "ROUTING_ONLY", "job_id": row.job_id, "device_id": row.device_id,
            "source": row.source, "source_job_id": row.source_job_id, "target": plan.routes,
            "presentation_before_sha256": _digest(self._presentation) if self._presentation else "",
            "reference_config_sha256": observed.reference_binding,
            "reference_stock_sha256": STOCK_DIGEST.decode("ascii") if observed.reference_binding else "",
            "sha256": {**backup["sha256"], **captured["sha256"]},
        })
        if sha256(read_private(root / "network-reset.json", 1048576)).hexdigest() != receipt.sha256:
            raise ValueError("Invalid routing receipt")
        return f"{root}#{receipt.sha256}"

    async def restore(self, row: Any, plan: RestorePlan) -> None:
        await cli17000.apply_route_values(row.ip_address, row.device_id, plan.routes)

    async def reboot(self, row: Any, plan: RestorePlan) -> None:
        await self.adapter.reboot(row)
        plan.check_identity(await self.adapter._wait_for_reboot_identity(row))
        await self.adapter._wait_for_setup_control_readiness(row)
        await self.adapter._read_current_route_with_retry(row)
        await self._inspect(row, rebooted=True)
