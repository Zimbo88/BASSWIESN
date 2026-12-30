"""Radio-side gates for unattended LAB actions; no raw write primitive here."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256

from sqlalchemy.orm import Session

from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.models import Device, DeviceActionJournal
from basswiesn.app.services import station_reserve
from basswiesn.app.services.device_policy import policy_for_device
from basswiesn.app.services.device_power import execute_power
from basswiesn.app.services.device_settings_writer import (
    SettingsDispatchBlocked, XmlClient, apply_settings, verify_settings_identity,
)
from basswiesn.app.services.direct_selection import Selection
from basswiesn.app.services.firmware_lab import bound_observation, player_selection
from basswiesn.app.services.key_actions import execute_key
from basswiesn.app.services.lab_routines import Rule, permitted, station
from basswiesn.app.services.radio_signals import blocks_automatic_restart
from basswiesn.app.services.room_transfer_preview import station_location_matches
from basswiesn.app.services.settings_contract import plan_setting, read_actual_mute, read_actual_volume
from basswiesn.app.services.setup_rebuild.audio_safety import load_audio_safety
from basswiesn.app.services.zone_changes import Zone


@dataclass(frozen=True)
class Snapshot:
    choice: Selection
    level: int


class Radio:
    def __init__(self, db: Session, device: Device, rule: Rule) -> None:
        self.db, self.device, self.rule = db, device, rule
        self.identity = device.device_id

    def session_key(self, snap: Snapshot) -> str:
        # A listener can switch away and back between polls. Bind to the
        # latest local playback action as well as the current selection.
        # Buffering alone is not a new station; volume matters only to fades.
        actions = ["station_playback", "direct_select", "power_action", "key_command",
                   "native_station", "native_album", "ma_player", "multiroom_set"]
        if self.rule.plan.kind != "fallback":
            actions.append("setting:volume")
        latest = (self.db.query(DeviceActionJournal.id, DeviceActionJournal.job_id)
                  .filter(DeviceActionJournal.device_id == self.identity, DeviceActionJournal.action.in_(actions))
                  .order_by(DeviceActionJournal.id.desc()).first())
        choice = snap.choice
        facts: tuple[object, ...] = (choice.source, choice.source_account, choice.location)
        if latest:
            facts = (*facts, latest.id, latest.job_id)
        return sha256(repr(facts).encode()).hexdigest()

    def guard(self) -> None:
        self.db.refresh(self.device)
        permitted(self.db, self.device, self.rule)
        # A long-running stream probe may finish after strict mode was enabled.
        # Recheck on the station handoff, not only before sending the probe.
        if self.rule.plan.kind == "fallback" and not station_reserve._allowed(self.db):
            raise ValueError("OFFLINE_MODE")

    async def observe(self) -> Snapshot:
        self.guard()
        client = SoundTouchClient(self.device.ip_address, device_id=self.identity,
                                  request_purpose="firmware_lab", trigger="scheduler", get_timeout=2)
        verify_settings_identity(self.device, await client.get_xml("/info"))
        zone = Zone.parse(await client.get_xml("/getZone"), device_id=self.identity)
        if not zone.standalone(self.identity):
            raise ValueError("GROUP_ACTIVE")
        choice, player = player_selection(await client.get_xml("/now_playing"), self.identity)
        if self.rule.plan.kind != "sleep" and blocks_automatic_restart(player):
            raise ValueError("RADIO_RESTRICTION_PRESENT")
        volume = bound_observation(await client.get_xml("/volume"), self.identity, "volume")
        if read_actual_mute(volume):
            raise ValueError("MUTED")
        self.guard()
        return Snapshot(choice, read_actual_volume(volume, require_settled=True))

    def matches(self, snap: Snapshot, sid: int, *, monitoring: bool = False) -> bool:
        choice = snap.choice
        return (choice.source == "LOCAL_INTERNET_RADIO" and not choice.source_account and
                (choice.play_status == "PLAY_STATE" or (monitoring and choice.play_status in {"BUFFERING_STATE", "BUFFERING"})) and
                station_location_matches(choice.location, station(self.db, sid)))

    async def volume(self, snap: Snapshot, value: int) -> None:
        if snap.level == value:
            return

        def check(db: Session, device: Device) -> None:
            permitted(db, device, self.rule)
            if value > snap.level and load_audio_safety(db, device.device_id).locked:
                raise ValueError("AUDIO_LOCKED")

        check(self.db, self.device)

        owner = self
        plan = plan_setting("volume", value)

        class GuardedVolume:
            """The settings backup protects the level, not the current listener."""

            def __init__(self, ip_address: str, *, device_id: str, request_purpose: str, trigger: str) -> None:
                self.client: XmlClient = SoundTouchClient(ip_address, device_id=device_id,
                                                           request_purpose=request_purpose, trigger=trigger)
                self.sent = False

            async def get_xml(self, path: str) -> str:
                return await self.client.get_xml(path)

            async def post_xml(self, path: str, xml: str) -> str:
                # The settings writer backed up and journaled its intent.
                # Revalidate membership, source, mute and level at dispatch.
                try:
                    if self.sent or path != plan.path or xml != plan.xml or await owner.observe() != snap:
                        raise ValueError("USER_OVERRIDE")
                    check(owner.db, owner.device)
                except Exception:
                    raise SettingsDispatchBlocked("ROUTINE_VOLUME_NOT_DISPATCHED") from None
                self.sent = True
                return await self.client.post_xml(path, xml)

        result = await apply_settings(self.db, self.device, [plan],
                                      client_factory=GuardedVolume, guard=check,
                                      expected_previous={"volume": snap.level})
        if result.get("status") != "VERIFIED":
            raise ValueError("UNVERIFIED")

    async def start(self, sid: int, level: int, before: Snapshot) -> Snapshot:
        from basswiesn.app.services.station_activation import start_scheduled

        if await self.observe() != before:
            raise ValueError("CHANGED")
        result = await start_scheduled(
            self.db, self.identity, sid, level, expected_unmuted=(before.choice, before.level),
        )
        if result.get("verified") is not True:
            raise ValueError("UNVERIFIED")
        after = await self.observe()
        if after.level != level or not self.matches(after, sid):
            raise ValueError("UNVERIFIED")
        return after

    async def end(self, snap: Snapshot, standby: bool) -> None:
        if await self.observe() != snap:
            raise ValueError("CHANGED")

        def check(db: Session, device: Device) -> None:
            permitted(db, device, self.rule)

        expected = (snap.choice, snap.level)
        if standby:
            result = await execute_power(self.db, self.device, "standby", client_factory=SoundTouchClient,
                                         guard=check, expected_unmuted=expected)
        else:
            result = await execute_key(
                self.db, self.device, "STOP", safe_volume=None, trigger="scheduler",
                guard=check, expected_unmuted=expected,
                client_factory=lambda item: SoundTouchClient(
                    item.ip_address, device_id=item.device_id, request_purpose="key_command",
                    trigger="scheduler", policy_context=policy_for_device(item, self.db).to_dict()),
            )
        if result.get("verified") is not True:
            raise ValueError("UNVERIFIED")

    async def available(self, sid: int, *, buffering: bool = False) -> bool | None:
        self.guard()
        row = station(self.db, sid)
        address = station_reserve._address(row)
        try:
            proof = await station_reserve._check(address)
        except station_reserve.ReserveUnavailable:
            return None  # An inconclusive probe must not authorize a switch.
        if station_reserve._direct(proof) and proof.get("has_payload"):
            return True
        # A temporary upstream error can be specific to the Pi's request.
        # Count it only when the speaker is also stuck on this same station.
        if (buffering and proof.get("http_status") in {500, 502, 503, 504}
                and proof.get("status") == "BROKEN" and proof.get("reachable") is False
                and not proof.get("protected")):
            return False
        return False if station_reserve.confirmed_unavailable(proof) else None
