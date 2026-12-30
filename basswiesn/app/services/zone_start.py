"""Start a verified SoundTouch zone from either a UI request or a saved timer.

The creation scope owns every zone read and write. Playback borrows that same
participant set under the existing station/key transactions. A verified group
is not evidence that each room has started playing audio.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import Any, Literal

from basswiesn.app.core import rejections as reject
from sqlalchemy.orm import Session

from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.models import Device
from basswiesn.app.services import radio_commands, station_activation
from basswiesn.app.services.action_journal import record_action
from basswiesn.app.services.device_settings_writer import XmlClient
from basswiesn.app.services.device_transactions import device_transaction
from basswiesn.app.services.radio_client_factory import radio_client_for
from basswiesn.app.services.radio_notifications import check_observation_ids
from basswiesn.app.services.write_guard import enforce_ip_write_guard
from basswiesn.app.services.zone_changes import Zone, ZonePorts, require_selected_scope
from basswiesn.app.services.zone_creation import Creation, creation_client, creation_scope, read_zone_value
from basswiesn.app.services.zone_request import (
    ZoneRequest, prepare_zone, require_unprotected_devices, zone_summary,
)

RadioFactory = Callable[..., SoundTouchClient]


def shareable_source(identity: str, now_xml: str, sources_xml: str) -> str | None:
    """A playing source needs unambiguous permission to share it from this radio."""
    now, sources = parse_xml(now_xml), parse_xml(sources_xml)
    if now.tag != "nowPlaying" or sources.tag != "sources":
        return None
    check_observation_ids(now, identity)
    check_observation_ids(sources, identity)
    source = now.get("source", "")
    if not source or [node.text for node in now.findall("playStatus")] != ["PLAY_STATE"]:
        return None
    matching = [node for node in sources.findall("sourceItem") if node.get("source") == source]
    if not matching or any(node.get("multiroomallowed") != "true" or node.get("status", "READY") != "READY"
                           for node in matching):
        return None
    return source


async def _check_remote_source(creation: Creation, expected: str) -> None:
    identity = creation.master.device_id
    sources = await creation.read(identity, "/sources")
    now = await creation.read(identity, "/now_playing")
    if shareable_source(identity, now, sources) != expected:
        raise creation.fail("ZONE_REMOTE_SOURCE_CHANGED")


class IdentityCheckedClient:
    """The remote's initial per-room snapshot needs an additional identity check."""

    def __init__(self, client: XmlClient, device: Device) -> None:
        self.client, self.device = client, device

    async def _verify(self) -> None:
        root = parse_xml(await self.client.get_xml("/info"))
        if root.tag != "info" or root.get("deviceID", "").upper() != self.device.device_id.upper():
            raise reject.StateConflict({"error": "identity_mismatch"})

    async def get_xml(self, path: str) -> str:
        await self._verify()
        return await self.client.get_xml(path)

    async def post_xml(self, path: str, xml: str) -> str:
        await self._verify()
        return await self.client.post_xml(path, xml)


def zone_change_ports(
    factory: RadioFactory, *, remote_identity_guard: bool = False, trigger: str = "webui",
) -> ZonePorts:
    """Construct no transport until the guarded transaction asks for that device."""
    def client(device: Device) -> XmlClient:
        radio = radio_client_for(device, purpose="zone_transaction", trigger=trigger, factory=factory)
        return creation_client(device, IdentityCheckedClient(radio, device) if remote_identity_guard else radio)

    return ZonePorts(client=client, guard=enforce_ip_write_guard)


async def _actual_volume(creation: Creation, device: Device) -> int:
    raw = await creation.read(device.device_id, "/volume")
    # Never substitute a target for missing or ambiguous actual volume.
    level = read_zone_value("/volume", raw, device)
    if type(level) is not int:
        raise creation.fail("ZONE_VOLUME_UNCONFIRMED")
    return level


async def _set_volume(creation: Creation, device: Device, volume: int) -> None:
    await creation.post(device.device_id, "/volume", f"<volume>{volume}</volume>")
    if await _actual_volume(creation, device) != volume:
        raise creation.fail("ZONE_VOLUME_UNCONFIRMED")


async def _select_source(
    plan: ZoneRequest, creation: Creation, factory: RadioFactory,
) -> dict[str, Any] | None:
    identity = plan.master.device_id
    if plan.station_id is not None:
        # The catalogue is editable independently of radio ownership.
        if creation.scenario_current is not None and not creation.scenario_current():
            raise creation.fail("SCENARIO_CHANGED")
        try:
            return await station_activation.start_station(
                creation.db, identity, plan.station_id, {"dry_run": False}, participants=plan.devices,
                client=partial(radio_client_for, factory=factory), scenario_current=creation.scenario_current,
            )
        except station_activation.StartFailure as exc:
            code = exc.detail.get("code") if isinstance(exc.detail, dict) else None
            if code == "SCENARIO_CHANGED":
                raise creation.fail("SCENARIO_CHANGED") from None
            if code == "STATION_GROUP_CHANGED":
                creation.verification = []  # The earlier /setZone evidence is now stale.
                raise creation.fail("ZONE_CREATION_PRECONDITION_CHANGED") from None
            raise
    if plan.preset_button is not None:
        command: dict[str, Any] = {"key": f"PRESET_{plan.preset_button}"}
        if not plan.preserve_volumes:
            command["safe_volume"] = plan.start_volumes.get(identity, plan.volume)
        return await radio_commands.key_command(
            identity, command, creation.db, participants=plan.devices, client=factory,
        )
    return None


async def _apply(
    plan: ZoneRequest, creation: Creation, factory: RadioFactory, *, remote_source: str | None,
) -> tuple[str, dict[str, Any] | None]:
    # The remote shares a running source. Member backups and latency changes
    # can each take long enough for playback or its capability to change.
    if remote_source is not None:
        await _check_remote_source(creation, remote_source)
    if plan.start_volumes:
        for device in plan.devices:
            await _set_volume(creation, device, plan.start_volumes[device.device_id])
    for device in plan.devices:
        await creation.post(
            device.device_id, "/rebroadcastlatencymode", f'<rebroadcastlatencymode mode="{plan.latency_mode}" />',
        )
    if remote_source is not None:
        await _check_remote_source(creation, remote_source)
    response = await creation.post(plan.master.device_id, "/setZone", plan.xml)
    if plan.common_volume is not None:
        for device in plan.devices:
            await _set_volume(creation, device, plan.common_volume)
    playback = await _select_source(plan, creation, factory)
    if playback is not None:
        await asyncio.sleep(1.0)
    # Volume was already confirmed before playback. A later change may
    # be a listener's adjustment: compare it in the final read-back, never
    # replay an already confirmed command to force the expected result.
    if plan.common_volume is None:
        await asyncio.sleep(1.5)
    return response, playback


@dataclass
class _Readback:
    verification: list[dict[str, Any]] = field(default_factory=list)
    observations: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)

    @property
    def verified(self) -> bool:
        return bool(self.verification) and all(item["ok"] for item in self.verification)

    def report(self) -> dict[str, Any]:
        return {"verification": self.verification, "volume_observations": self.observations,
                "volume_warnings": self.warnings}

    def observe(
        self, plan: ZoneRequest, device: Device, zone: dict[str, Any],
        before: int, actual: int, attempt: int,
    ) -> None:
        identity = device.device_id
        start = plan.start_volumes.get(identity)
        changed = (plan.preserve_volumes and actual != before) or (start is not None and actual != start)
        levels: dict[str, Any] = {"device_id": identity, "before": before, "after": actual}
        if changed:
            warning = dict(levels)
            if start is not None:
                warning.update(requested_start_volume=start, origin="firmware_after_zone")
            if warning not in self.warnings:
                self.warnings.append(warning)
        if plan.preserve_volumes:
            self.observations.append({**levels, "changed": changed})
        elif start is not None:
            self.observations.append({**levels, "requested_start_volume": start, "changed_after_zone": changed})

        zone_ok = zone["master_device_id"] == plan.master.device_id
        if identity == plan.master.device_id:
            # Some firmware includes the coordinator in its own list.
            members = {item["device_id"] for item in zone["members"]} - {identity}
            zone_ok = zone_ok and members == {member.device_id for member in plan.members}
        self.verification.append({
            "device_id": identity, "name": device.name, "zone_ok": zone_ok, "zone": zone,
            "ok": zone_ok and (plan.common_volume is None or actual == plan.common_volume),
            "volume": actual, "volume_before": before,
            "expected_volume": None if plan.preserve_volumes else plan.start_volumes.get(identity, plan.volume),
            "volume_preserved": not changed if plan.preserve_volumes else None,
            "start_volume_verified_before_zone": start is not None,
            "firmware_volume_changed": changed if start is not None else None, "verify_attempt": attempt,
        })


async def _readback(plan: ZoneRequest, creation: Creation, before: dict[str, int]) -> _Readback:
    result = _Readback()
    for attempt in range(1, 5):
        # Keep warnings across retries, but only the most recent complete
        # snapshot can verify a group. Never retry a write in this loop.
        result.verification.clear()
        result.observations.clear()
        # A previous successful /setZone check cannot attest a later, changed
        # topology. Attach only the current attempt to any divergence receipt.
        creation.verification = result.verification
        for device in plan.devices:
            try:
                raw = await creation.read(device.device_id, "/getZone")
                require_selected_scope(Zone.parse(raw), creation.targets)
                actual = await _actual_volume(creation, device)
                result.observe(plan, device, zone_summary(raw), before[device.device_id], actual, attempt)
            except Exception:
                result.verification.append({"device_id": device.device_id, "ok": False, "zone_ok": False,
                                            "error": "ZONE_FINAL_READBACK_UNCONFIRMED", "verify_attempt": attempt})
                raise
        if result.verified:
            if not creation.rejoin_matches():
                raise creation.fail("FAVORITE_TOPOLOGY_CHANGED")
            break
        if attempt < 4:
            await asyncio.sleep(0.5)
    return result


async def start_zone(
    payload: dict[str, Any],
    db: Session,
    *,
    scenario_current: Callable[[], bool] | None = None,
    factory: RadioFactory | None = None,
    remote_identity_guard: bool = False,
    remote_source: str | None = None,
    trigger: Literal["webui", "scheduler"] = "scheduler",
) -> dict[str, Any]:
    plan = prepare_zone(payload, db)
    if plan.dry_run:
        return plan.preview()

    devices = plan.devices
    require_unprotected_devices(devices, action="multiroom_set")
    client_factory = SoundTouchClient if factory is None else factory
    ports = zone_change_ports(client_factory, remote_identity_guard=remote_identity_guard, trigger=trigger)
    requested = plan.requested_state()
    async with device_transaction(device.device_id for device in devices), creation_scope(
        db, devices, ports=ports, favorite_current=plan.favorite_current,
        scenario_current=scenario_current, requested=requested, trigger=trigger,
    ) as creation:
        master = plan.master
        write_masterlog("multiroom_action", action="set", master_device_id=master.device_id,
                        member_count=len(plan.members))
        volumes = {d.device_id: await _actual_volume(creation, d) for d in devices}
        zones = {}
        for device in devices:
            zone = Zone.parse(await creation.read(device.device_id, "/getZone"))
            require_selected_scope(zone, creation.targets)
            if remote_source is not None and not zone.standalone(device.device_id):
                raise creation.fail("ZONE_REMOTE_ALREADY_GROUPED")
            zones[device.device_id] = zone.summary(device.device_id)
        response, playback = await _apply(plan, creation, client_factory, remote_source=remote_source)
        result = await _readback(plan, creation, volumes)
        if plan.common_volume is None:
            write_masterlog(
                "multiroom_volume_preserve_observation" if plan.preserve_volumes else "multiroom_start_volume_observation",
                master_device_id=master.device_id, volume_observations=result.observations,
                volume_warnings=result.warnings,
                automatic_volume_action="NONE" if plan.preserve_volumes else "SET_BEFORE_ZONE_ONLY",
            )
        record_action(
            db, job_id=creation.job_id, device_id=master.device_id, ip_address=master.ip_address,
            action="multiroom_set", trigger=trigger, phase="VERIFIED" if result.verified else "READBACK_MISMATCH",
            requested_state=requested, backup_ref=creation.backup_ref,
            before_state={"zones": zones, "volumes": volumes},
            result="zone_readback_verified" if result.verified else "zone_readback_not_verified",
            readback={"verification": result.verification, "volume_observations": result.observations},
            verified=result.verified,
        )
        db.commit()
        if not result.verified:
            raise creation.fail("ZONE_CREATION_FAILED")
        write_masterlog("multiroom_action_complete", action="set", master_device_id=master.device_id, verified=True)
        return {
            **result.report(), "dry_run": False, "target": master.ip_address, "master": master.name,
            "members": [m.name for m in plan.members], "volume": plan.common_volume,
            "preserve_volumes": plan.preserve_volumes, "set_start_volumes": bool(plan.start_volumes),
            "start_volumes": plan.start_volumes, "volume_rollbacks": [],
            "automatic_volume_action": ("NONE" if plan.preserve_volumes else
                                        "SET_INDIVIDUAL_START_VOLUMES_BEFORE_ZONE" if plan.start_volumes else
                                        "SET_REQUESTED_VOLUME"),
            "latency_mode": plan.latency_mode, "playback": playback, "xml": plan.xml, "response": response,
        }
