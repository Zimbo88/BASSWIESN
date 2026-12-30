"""Identity-bound station selection, shared by manual, timer and zone callers.

The local provider gate prevents audio URL release until post-select safe volume
and mute have actually been observed. No command is replayed on a lost reply.
Snapshots reuse the established parsers/policies, not a new hardware allowlist.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from typing import Any, Literal, get_args
from urllib.parse import unquote
from uuid import uuid4

import httpx
from sqlalchemy.orm import Session

from basswiesn.app.models import ConfigBackup, Device, Station, utc_now
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.core.redaction import redact_text
from basswiesn.app.services.action_journal import record_action, record_transport_attempt
from basswiesn.app.services.device_policy import policy_for_device
from basswiesn.app.services.device_settings_writer import IdentityMismatch, XmlClient, verify_settings_identity
from basswiesn.app.services.device_state import (
    load_runtime_state, pending_recovery, recover_verified_endpoint, runtime_from_now_playing, save_runtime_state,
)
from basswiesn.app.services.device_transactions import device_fingerprint, device_transaction
from basswiesn.app.services.station_reserve import StreamOffer, catalog_revision
from basswiesn.app.services.direct_selection import Selection, _source_ready
from basswiesn.app.services.radio_snapshot import (
    CEILING_PATHS, PATHS, RadioSnapshot, finish_ceiling_snapshot, snapshot_root,
)
from basswiesn.app.services.network_security import validate_outbound_http_url
from basswiesn.app.services.playback_safety_gate import (
    arm_playback_safety_gate, clear_playback_safety_gate, fail_playback_safety_gate,
    verify_playback_safety_gate,
)
from basswiesn.app.services.playback_state import close_open_sessions
from basswiesn.app.services.radio_signals import blocks_automatic_restart
from basswiesn.app.services.release_scope import require_lab
from basswiesn.app.services.room_topology import compare as compare_topology
from basswiesn.app.services.setup_rebuild.audio_safety import load_audio_safety, lock_audio_safety
from basswiesn.app.services.smart_volume import (
    unmuted_above_ceiling, unsafe_ceiling_wake, volume_observation, wake_bounds,
)
from basswiesn.app.services.zone_changes import ZoneChangeError, require_selected_scope


class StationPlaybackError(Exception):
    def __init__(self, detail: dict[str, Any]) -> None:
        self.detail = detail
        super().__init__(str(detail["code"]))


# Static firmware control flow gives source deactivation and source activation
# their own five-second acknowledgement timers.  Confirmation must span both
# phases plus scheduler/HTTP margin; this changes only readback duration, never
# the single-shot /select write policy.
SOURCE_ACK_PHASE_TIMEOUT_SECONDS = 5.0
STATION_READBACK_INTERVAL_SECONDS = 0.5
STATION_READBACK_MARGIN_SECONDS = 2.0
STATION_READBACK_ATTEMPTS = int(
    (2 * SOURCE_ACK_PHASE_TIMEOUT_SECONDS + STATION_READBACK_MARGIN_SECONDS)
    / STATION_READBACK_INTERVAL_SECONDS
)


class _SelectionRejected(Exception):
    """Only the selection POST itself can authorize rejection handling."""


TimedReadbackPhase = Literal["NORMALIZATION", "CORRECTION", "SELECTION_POLL"]
TimedSourceClass = Literal["STANDBY", "INVALID_SOURCE", "OTHER_SOURCE", "INCOMPLETE_ITEM", "ITEM_CONFLICT"]
TimedConflict = Literal[
    "ACCOUNT", "LOCATION_PREFIX", "LOCATION_ENCODING", "OTHER_LOCATION", "ROOT_ATTRIBUTES",
    "PRESET_LOCATION", "SAME_ORION_ENDPOINT", "PRIVATE_REFERENCE",
]
TimedObservedState = Literal["BUFFERING", "BUFFERING_STATE", "STOP_STATE", "UNCONFIRMED_STATE", "PLAY_STATE", "PAUSE_STATE"]


def _timed_conflict(
    selection: Selection, desired: Selection, *, preset: bool = False, reference: str = "",
) -> TimedConflict:
    """Report a difference after rejection. Never use a relaxed match to admit audio."""
    if selection.source_account != desired.source_account:
        return "ACCOUNT"
    if selection.location == desired.location:
        return "ROOT_ATTRIBUTES"
    if selection.location and desired.location.startswith(selection.location):
        return "LOCATION_PREFIX"
    if unquote(selection.location) == unquote(desired.location):
        return "LOCATION_ENCODING"
    if preset:
        return "PRESET_LOCATION"
    if reference and selection.location == reference:
        return "PRIVATE_REFERENCE"
    endpoint, marker, _ = desired.location.partition("?data=")
    if endpoint and marker and selection.location.startswith(endpoint + marker):
        return "SAME_ORION_ENDPOINT"
    return "OTHER_LOCATION"


def _timed_source_class(selection: Selection, desired: Selection) -> TimedSourceClass:
    """Describe a rejected observation, never publish its account, location or raw source."""
    if selection.source == "STANDBY":
        return "STANDBY"
    if selection.source == "INVALID_SOURCE":
        return "INVALID_SOURCE"
    if selection.source != desired.source:
        return "OTHER_SOURCE"
    # Selection.read can discard incomplete item data. This describes the
    # available identity only, not whether the radio is still transitioning.
    if not selection.location:
        return "INCOMPLETE_ITEM"
    return "ITEM_CONFLICT"


def _timed_activation_matches(observed: RadioSnapshot, desired: Selection) -> bool:
    """Only for guarded normalization; a sparse reply never proves playback."""
    selection = observed.selection
    if selection.source != desired.source or (
        not selection.same_content(desired) and selection.play_status != "UNCONFIRMED_STATE"
    ):
        return False
    # SCM can report the local source before its ContentItem. Selection.read
    # drops incomplete item identity, so reject any visible conflicting fields
    # even if the item's own source attribute is absent.
    root = snapshot_root(observed.raw["/now_playing"], "nowPlaying")
    return all(
        node.get("location") in (None, "", desired.location)
        and node.get("sourceAccount", "") == desired.source_account
        for node in (root, *root.findall("ContentItem"))
    )


async def read_timed_pair(client: XmlClient, *, topology: bool) -> dict[str, str]:
    """Only these GETs can overlap. The calling owner fences the pair."""
    left, right = ("/getZone", "/presets") if topology else ("/now_playing", "/volume")
    tasks = (asyncio.create_task(client.get_xml(left)), asyncio.create_task(client.get_xml(right)))
    try:
        first, second = await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise
    return {left: first, right: second}


async def read_timed_fields(
    client: XmlClient, guard: Callable[[], None],
) -> dict[str, str]:
    """Read only the four independent fields after a verified /info.

    The owner retains the device lock and performs all DB checks. Child
    tasks are confined to one pair of read-only requests; neither a failed
    nor a cancelled read may outlive the snapshot and race restoration.
    """
    result: dict[str, str] = {}
    for topology in (False, True):
        guard()
        result.update(await read_timed_pair(client, topology=topology))
    guard()
    return result


_Snapshots = dict[str, RadioSnapshot]
_BUFFERING = frozenset({"BUFFERING", "BUFFERING_STATE"})
_ACCEPTED = _BUFFERING | {"PLAY_STATE"}
_IN_PROGRESS = _ACCEPTED | {"UNCONFIRMED_STATE"}


@dataclass(frozen=True, slots=True, kw_only=True)
class _StartPolicy:
    """Immutable caller intent; never substitute a stale browser volume for START."""

    xml: str
    safe_volume: int | None
    target_volume: int | None
    volume_ceiling: int | None
    explicit_scope: bool
    trigger: str
    trigger_type: str
    internal_event: bool
    attempts: int
    interval: float
    timed_station_key: str | None
    stream_offer: StreamOffer | None
    return_history_id: int | None
    recall_revision: str | None
    favorite_current: Callable[[], bool] | None = None
    expected_unmuted: tuple[Selection, int] | None = None
    timed_response: Callable[[], Awaitable[None]] | None = None
    silent_descriptor: Callable[[str], Awaitable[None]] | None = None

    def validate(self, db: Session, station: Station, count: int, result: dict[str, Any]) -> None:
        for value, upper in ((self.safe_volume, 5), (self.target_volume, 100)):
            if value is not None and (type(value) is not int or not 0 <= value <= upper):
                raise ValueError("invalid volume")
        if self.safe_volume is not None and self.target_volume is not None:
            raise ValueError("ambiguous volume policy")
        if self.stream_offer is not None:
            if (self.explicit_scope or self.internal_event or self.timed_station_key is not None
                    or self.trigger != "webui" or self.trigger_type != "station" or self.stream_offer.primary != station.id):
                raise ValueError("stream offer requires an explicit standalone selection")
            self.stream_offer.available(db)
            result["stream_candidates_checked"] = 1 if self.stream_offer.tuning else 2
            if self.stream_offer.tuning:
                result["stream_fields_requested"] = self.stream_offer.tuning.fields()
                result["firmware_effect_verified"] = False
        if self.volume_ceiling is not None and (
            type(self.volume_ceiling) is not int or not 0 <= self.volume_ceiling <= 5
            or self.safe_volume is not None or self.target_volume is not None
            or self.explicit_scope or self.timed_station_key is not None
            or self.internal_event or station.internal
        ):
            raise ValueError("unsupported volume ceiling")
        self._validate_timed_owner(station, count)

    def _validate_timed_owner(self, station: Station, count: int) -> None:
        if self.timed_response is not None and self.timed_station_key is None:
            raise ValueError("provider confirmation requires a timed AirPlay owner")
        if self.silent_descriptor is not None and self.timed_response is None:
            raise ValueError("held descriptor requires a verified timed callback")
        if self.timed_station_key is not None and (
            count != 1 or self.safe_volume is None or not self.internal_event
            or self.trigger != "explicit_airplay_test" or not station.internal or not station.lab_only
            or station.purpose != "airplay_bridge" or self.timed_station_key != station.provider_station_id
        ):
            raise ValueError("timed AirPlay requires the exact private station and target")


def _station_selection(xml: str) -> Selection:
    content = snapshot_root(xml, "ContentItem")
    desired = Selection.content(content)
    if desired.source != "LOCAL_INTERNET_RADIO" or desired.source_account or content.get("type") != "stationurl":
        raise ValueError("unsupported station contract")
    if not desired.location or any(url and not validate_outbound_http_url(url).ok for url in
        [desired.location, *(child.text or "" for child in content.findall("containerArt"))]):
        raise ValueError("invalid media or artwork URI")
    return desired


def _owned_progress(prior: Selection, observed: Selection, desired: Selection) -> bool:
    # Only the selected station can legitimately re-buffer after our command.
    return (
        prior.play_status in _IN_PROGRESS and observed.play_status in _IN_PROGRESS
        and prior.same_content(desired) and observed.same_content(desired)
    )


def _changed_fields(current: _Snapshots, observed: _Snapshots, foreign_source: bool) -> list[str]:
    # The timed owner needs bounded categories, not private radio XML.
    return sorted({
        field
        for target, old in current.items()
        for field, differs in (
            ("source", foreign_source or old.selection != observed[target].selection),
            ("volume", old.volume[0] != observed[target].volume[0]),
            ("mute", old.volume[1] != observed[target].volume[1]),
            ("presets", old.presets != observed[target].presets),
            ("topology", old.zone != observed[target].zone),
        )
        if differs
    })


async def play_station(
    db: Session, device: Device, station: Station, xml: str, *,
    client_factory: Callable[[Device], XmlClient], guard: Callable[[Session, Device], None],
    safe_volume: int | None = None, target_volume: int | None = None,
    participants: Sequence[Device] | None = None, trigger: str = "stream",
    trigger_type: str = "station", internal_event: bool = False,
    attempts: int = STATION_READBACK_ATTEMPTS,
    interval: float = STATION_READBACK_INTERVAL_SECONDS,
    timed_station_key: str | None = None,
    timed_response: Callable[[], Awaitable[None]] | None = None,
    silent_descriptor: Callable[[str], Awaitable[None]] | None = None,
    volume_ceiling: int | None = None,
    stream_offer: StreamOffer | None = None,
    return_history_id: int | None = None,
    recall_revision: str | None = None,
    favorite_current: Callable[[], bool] | None = None,
    expected_unmuted: tuple[Selection, int] | None = None,
) -> dict[str, Any]:
    devices = list(participants) if participants is not None else [device]
    if device not in devices or len({item.device_id for item in devices}) != len(devices):
        raise ValueError("invalid server-selected participant scope")
    for item in devices:
        guard(db, item)  # All affected radios, before any transport construction.
    policy = _StartPolicy(
        xml=xml, safe_volume=safe_volume, target_volume=target_volume, volume_ceiling=volume_ceiling,
        explicit_scope=participants is not None, trigger=trigger, trigger_type=trigger_type,
        internal_event=internal_event, attempts=attempts, interval=interval, timed_station_key=timed_station_key,
        stream_offer=stream_offer, return_history_id=return_history_id, recall_revision=recall_revision,
        favorite_current=favorite_current, expected_unmuted=expected_unmuted,
        timed_response=timed_response,
        silent_descriptor=silent_descriptor,
    )
    transaction = _StationTransaction(db, device, station, devices, policy, guard)
    async with device_transaction(transaction.targets):
        return await transaction.run(client_factory)


class _StationTransaction:
    """One locked selection. No mutable state is shared between transactions.

    Preflight establishes the clients and desired station. START is made durable
    before any command. The only radio-write path is write(), which fences the
    intent twice and takes a fresh snapshot after dispatch.
    """

    def __init__(
        self, db: Session, device: Device, station: Station, devices: list[Device],
        policy: _StartPolicy, guard: Callable[[Session, Device], None],
    ) -> None:
        self.db = db
        self.device = device
        self.station = station
        self.devices = devices
        self.guard = guard
        self.policy = policy
        self.identity = self.device.device_id
        self.targets = {item.device_id: item.ip_address for item in self.devices}
        self.frozen = {item.device_id: device_fingerprint(item) for item in self.devices}
        self.recovery = pending_recovery(db, device)
        self.catalog = catalog_revision(self.station)
        self.result: dict[str, Any] = {
            "dry_run": False, "device_id": self.identity, "station_id": self.station.id, "path": "/select",
            "job_id": f"station-{uuid4().hex}", "verified": False, "confirmed_volume": None,
            "response": "", "audible_audio_verified": False, "automatic_retry": False,
            "automatic_rollback": False, "transport_uncertain": False,
            "playback_history": "pending_live_confirmation",
        }
        self.backup_ref = ""
        self.attempted = False
        self.armed = False
        self._timed_gate_id: str | None = None
        self.selected = False
        self.scheduled_restriction = False
        self.prewake_level: int | None = None
        self.prewake_drift = False
        self.ceiling_excursion: int | None = None
        self.code = "STATION_PREFLIGHT_FAILED"
        self.safe_volume = policy.safe_volume
        self.volume_target = policy.safe_volume if policy.safe_volume is not None else policy.target_volume
        self.report_volume = not (policy.internal_event or station.internal or policy.timed_station_key is not None)
        self.activation: tuple[int, bool] | None = None

    async def run(self, client_factory: Callable[[Device], XmlClient]) -> dict[str, Any]:
        try:
            self.preflight(client_factory)
            self.before = await self.snapshot()
            start = self.before[self.identity]
            await self.check_start(start)
            self.save_start()
            await self.arm()
            await self.select(start)
            await self.normalize(start)
            actual = await self.confirm(start)
            return self.complete(actual)
        except (Exception, asyncio.CancelledError) as exc:
            detail = self.fail(exc)
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise StationPlaybackError(detail) from None

    @property
    def primary(self) -> RadioSnapshot:
        return self.current[self.identity]

    @property
    def client(self) -> XmlClient:
        return self.clients[self.identity]

    def unchanged(self) -> None:
        self.db.refresh(self.station)
        if catalog_revision(self.station) != self.catalog:
            raise ValueError("station changed during playback transaction")
        for item in self.devices:
            self.db.refresh(item)
            if device_fingerprint(item) != self.frozen[item.device_id]:
                raise IdentityMismatch("stored playback target changed")
            self.guard(self.db, item)

    def preflight(self, client_factory: Callable[[Device], XmlClient]) -> None:
        self.check_favorite()
        self.policy.validate(self.db, self.station, len(self.devices), self.result)
        self.unchanged()
        for item in self.devices:
            if load_audio_safety(self.db, item.device_id).locked:
                self.code = "audio_safety_locked"
                raise ValueError("explicit audio safety check required")
            snapshot_root(item.info_xml, "info", item.device_id)
            verify_settings_identity(item, item.info_xml)
        self.desired = _station_selection(self.policy.xml)
        self.clients = {item.device_id: client_factory(item) for item in self.devices}

    async def snapshot(self, *, wait_for_state: bool = False) -> _Snapshots:
        observations: _Snapshots = {}
        for item in self.devices:
            self.unchanged()
            client = self.clients[item.device_id]
            raw = await self.read_fields(item, client, wait_for_state)
            if item.device_id == self.identity:
                raw["/sources"] = await client.get_xml("/sources")
                _source_ready(raw["/sources"], self.identity, self.desired)
            self.unchanged()
            if self.policy.volume_ceiling is not None:
                await finish_ceiling_snapshot(raw, item, client, self.unchanged)
            observed = RadioSnapshot.parse(
                raw, item.device_id,
                allow_pending=self.armed and self.selected and item.device_id == self.identity,
                require_settled_volume=(self.safe_volume is not None or self.policy.expected_unmuted is not None)
                and item.device_id == self.identity,
            )
            # START may legitimately be louder than the requested maximum.
            # After /select, however, remember even a transient unmuted jump
            # across buffering, corrective writes and the final MUTE pair.
            if self.selected and item.device_id == self.identity and unmuted_above_ceiling(
                self.policy.volume_ceiling, self.safe_volume, observed.volume,
            ):
                self.ceiling_excursion = max(self.ceiling_excursion or 0, observed.volume[0])
            # Selection intentionally omits transient stop markers. Keep
            # them for the whole scheduled transaction, even if a later
            # snapshot no longer contains them.
            if self.policy.expected_unmuted is not None and blocks_automatic_restart(
                snapshot_root(raw["/now_playing"], "nowPlaying", item.device_id)
            ):
                self.scheduled_restriction = True
            if (self.prewake_level is not None and self.attempted and item.device_id == self.identity
                    and observed.volume != (self.prewake_level, False)):
                # Even a transient jump during POWER press/release matters.
                self.prewake_drift = True
                self.result["confirmed_volume"] = None
            self.check_zone(observed)
            observations[item.device_id] = observed
        if len(self.devices) > 1:
            # A room may leave between successful /setZone and this START.
            # A subset of the authorized radios is not the requested group.
            readings = {key: state.raw["/getZone"] for key, state in observations.items()}
            if compare_topology(self.identity, self.targets, readings).state != "MATCHED":
                self.code = "STATION_GROUP_CHANGED"
                raise ValueError("station group no longer matches the requested rooms")
        return observations

    def check_zone(self, observed: RadioSnapshot) -> None:
        try:
            require_selected_scope(observed.zone, self.targets)
        except ZoneChangeError:
            # A contradictory sender invalidates the earlier group receipt
            # just like disagreement between the individual room snapshots.
            if len(self.devices) > 1:
                self.code = "STATION_GROUP_CHANGED"
            raise
        if len(self.devices) == 1 and not observed.zone.standalone(self.identity):
            raise ValueError("server-selected zone participants required")

    async def read_fields(
        self, item: Device, client: XmlClient, wait_for_state: bool,
    ) -> dict[str, str]:
        raw = {"/info": await client.get_xml("/info")}
        snapshot_root(raw["/info"], "info", item.device_id)
        profile_key = verify_settings_identity(item, raw["/info"])
        if item.device_id == self.identity:
            self.profile_key = profile_key
        paths = CEILING_PATHS if self.policy.volume_ceiling is not None else tuple(PATHS)
        if self.policy.timed_station_key is not None:
            raw.update(await read_timed_fields(client, self.unchanged))
        else:
            for path in paths:
                self.unchanged()
                raw[path] = await client.get_xml(path)
        # Some receivers briefly omit playStatus after selection.
        # Only observe; missing state can never authorize a command.
        if item.device_id == self.identity and wait_for_state and not (self.armed and self.selected):
            for _ in range(max(0, self.policy.attempts - 1)):
                playing = snapshot_root(raw["/now_playing"], "nowPlaying", self.identity)
                if playing.findall("playStatus"):
                    break
                await asyncio.sleep(self.policy.interval)
                self.unchanged()
                raw["/info"] = await client.get_xml("/info")
                snapshot_root(raw["/info"], "info", self.identity)
                verify_settings_identity(item, raw["/info"])
                for path in paths:
                    self.unchanged()
                    raw[path] = await client.get_xml(path)
        return raw

    async def check_recall(self) -> None:
        # The last radio selection may change independently of our
        # history, including after the browser confirmation dialog.
        from basswiesn.app.services.smart_profile import last_station
        from basswiesn.app.services.radio_notifications import bound_xml

        self.unchanged()
        require_lab(self.db)
        directory = bound_xml(await self.client.get_xml("/supportedURLs"), self.identity, "supportedURLs")
        if sum(node.get("location") == "/recents" for node in directory.findall("URL")) != 1:
            raise ValueError("recents not offered")
        self.unchanged()
        recall = last_station(self.db, await self.client.get_xml("/recents"), self.identity)
        if not recall or recall.revision != self.policy.recall_revision or recall.station_id != self.station.id:
            raise ValueError("radio selection changed")
        self.unchanged()

    async def check_start(self, start: RadioSnapshot) -> None:
        policy = self.policy
        # A listener can operate a physical key between the scheduler's last
        # observation and this transaction. Never adopt their change as START.
        if policy.expected_unmuted is not None:
            selection, level = policy.expected_unmuted
            if self.scheduled_restriction or start.selection != selection or start.volume != (level, False):
                self.code = "STATION_PRECONDITION_CHANGED"
                raise ValueError("scheduled playback no longer matches radio")
        if policy.recall_revision is not None:
            self.code = "SOURCE_MEMORY_CHANGED"
            if (policy.return_history_id is not None or policy.volume_ceiling not in (0, 1)
                    or policy.trigger != "lab_radio_recall" or policy.stream_offer is not None
                    or policy.explicit_scope or start.selection.source != "STANDBY"
                    or start.selection.play_status != "STOP_STATE"):
                raise ValueError("recall needs a single idle radio")
            await self.check_recall()
        if policy.return_history_id is not None:
            # Never replace an active phone session or someone else's music.
            # A confirmed historical choice alone does not authorize this start.
            from basswiesn.app.services.lab_workbench import last_radio_id
            if (start.selection.source != "STANDBY" or start.selection.play_status != "STOP_STATE"):
                self.code = "SOURCE_MEMORY_BUSY"
                raise ValueError("return requires standby")
            if (policy.volume_ceiling not in (0, 1) or policy.explicit_scope or policy.stream_offer is not None
                    or policy.trigger != "lab_source_memory" or last_radio_id(self.db, self.identity, utc_now()) != policy.return_history_id):
                self.code = "SOURCE_MEMORY_CHANGED"
                raise ValueError("station history changed")
        if policy.volume_ceiling is not None:
            # Only the locked, identity-checked START is authoritative.
            self.safe_volume = self.volume_target = min(policy.volume_ceiling, start.volume[0])
            self.result.update(volume_ceiling=policy.volume_ceiling, effective_ceiling=self.safe_volume)
            if unsafe_ceiling_wake(start.selection.source, policy.volume_ceiling):
                self.code = "STATION_CEILING_WAKE_UNSAFE"
                bounds = wake_bounds(self.profile_key)
                self.result["wake_floor"] = bounds[0] if bounds is not None else None
                raise ValueError("firmware can raise the level and clear mute on wake")

    def save_start(self) -> None:
        self.code = "STATION_BACKUP_FAILED"
        intent: dict[str, Any] = {
            "xml": self.policy.xml, "safe_volume": self.safe_volume, "target_volume": self.policy.target_volume,
        }
        if self.policy.volume_ceiling is not None:
            intent["volume_ceiling"] = self.policy.volume_ceiling
        serialized = json.dumps({
            "schema": 1, "devices": {key: item.raw for key, item in self.before.items()}, "intent": intent,
        }, sort_keys=True)
        self.digest = sha256(serialized.encode()).hexdigest()
        backup = ConfigBackup(device_id=self.identity, path="http8090:station-start", content=serialized)
        self.db.add(backup)
        self.db.flush()
        self.backup_id = backup.id
        self.backup_ref = f"config-backup:{self.backup_id}:sha256:{self.digest}"
        self.result["backup_ref"] = self.backup_ref

        if self.policy.favorite_current is None:
            from basswiesn.app.services.live_radio_ledger import cancel
            cancel(self.db, self.identity)
        self.ledger("STATION_START", {"source": self.desired.source, "location": self.desired.location})
        self.integrity()

    async def arm(self) -> None:
        self.code = "WRITE_PRECONDITION_FAILED"
        self.current = await self.snapshot()
        if not self.equal(self.before, self.current):
            raise ValueError("START changed while persisted")
        if self.policy.favorite_current is None:
            self.arm_provider()

    def check_favorite(self) -> None:
        if self.policy.favorite_current is not None and not self.policy.favorite_current():
            self.code = "SCENARIO_CHANGED" if self.policy.explicit_scope else "FAVORITE_CHANGED"
            raise ValueError("saved selection changed")

    def arm_provider(self) -> None:
        if self.safe_volume is not None:
            gate = arm_playback_safety_gate(self.db, self.identity, safe_volume=self.safe_volume,
                                            station_id=self.station.id, timed_station_key=self.policy.timed_station_key)
            self.armed = True
            if self.policy.silent_descriptor is not None:
                token = gate.get("gate_id")
                if not isinstance(token, str) or not token:
                    raise ValueError("missing private gate identity")
                self._timed_gate_id = token

    def ledger(self, phase: str, requested: object = None, verified: bool = False) -> None:
        record_action(self.db, job_id=self.result["job_id"], device_id=self.identity, ip_address=self.frozen[self.identity][1],
            action="station_playback", trigger=self.policy.trigger, phase=phase, requested_state=requested,
            backup_ref=self.backup_ref, rollback_ref=self.backup_ref, verified=verified,
            result="VERIFIED" if verified else "PENDING_READBACK")
        self.db.commit()

    def integrity(self) -> None:
        self.unchanged()
        saved = self.db.get(ConfigBackup, self.backup_id, populate_existing=True)
        digest = self.digest
        if saved is None or saved.device_id != self.identity or sha256(saved.content.encode()).hexdigest() != digest:
            raise ValueError("station START missing or changed")

    def stable(self, observations: _Snapshots) -> None:
        for target, item in observations.items():
            if (item.zone, item.presets) != (self.before[target].zone, self.before[target].presets):
                raise ValueError("topology or presets changed")
            if target != self.identity and item.volume != self.before[target].volume:
                raise ValueError("unrequested member volume change")

    def timed_activation_matches(self, observed: RadioSnapshot) -> bool:
        if self.policy.silent_descriptor is not None:
            # After a held handoff, a sparse update cannot authorize a correction.
            return self.selection_observed(observed)
        return _timed_activation_matches(observed, self.desired)

    def require_timed_activation(self, observed: RadioSnapshot, phase: TimedReadbackPhase) -> None:
        if self.policy.timed_station_key is not None and not self.timed_activation_matches(observed):
            self.code = "STATION_READBACK_MISMATCH"
            self.result["changed_fields"] = ["source"]
            self.result["readback_phase"] = phase
            self.result["source_class"] = _timed_source_class(observed.selection, self.desired)
            if self.result["source_class"] == "ITEM_CONFLICT":
                self.result["item_conflict"] = _timed_conflict(
                    observed.selection, self.desired, preset=observed.preset_id is not None,
                    reference=self.station.stream_url,
                )
                state = observed.selection.play_status
                if state in get_args(TimedObservedState):
                    self.result["item_state"] = state
            raise ValueError("timed station activation changed")

    def equal(self, left: _Snapshots, right: _Snapshots) -> bool:
        for target, old in left.items():
            new = right[target]
            if old.same_state(new):
                continue
            forward = (old.selection.play_status in _BUFFERING
                       and new.selection.play_status == "PLAY_STATE" and new.selection.same_content(old.selection))
            if self.selected and target == self.identity:
                forward = _owned_progress(old.selection, new.selection, self.desired)
            if not forward or not old.same_state(replace(new, selection=old.selection)):
                return False
        return True

    def check_intent_state(self, observed: _Snapshots, path: str, correcting: bool, reason: str,
                           *, releasing_key: bool) -> None:
        self.stable(observed)
        # A scheduled wake can already have acknowledged POWER press.
        # Complete that pair, but do not follow it with volume or /select.
        if self.scheduled_restriction and not releasing_key:
            self.code = "STATION_PRECONDITION_CHANGED"
            raise ValueError("radio restriction during automatic playback")
        foreign_source = (
            correcting and self.policy.timed_station_key is not None
            and not self.timed_activation_matches(observed[self.identity])
        )
        if correcting and self.ceiling_excursion is not None and not self.selection_observed(observed[self.identity]):
            raise ValueError("cannot correct an unrelated or unconfirmed source")
        if foreign_source or not self.matches_intent(observed, correcting):
            if self.policy.timed_station_key is not None:
                self.code = "STATION_PRE_DISPATCH_STATE_CHANGED"
                self.result["undispatched_path"] = path
                self.result["changed_fields"] = _changed_fields(self.current, observed, foreign_source)
            raise ValueError(reason)
        self.integrity()
        if self.prewake_level is not None and not releasing_key:
            require_lab(self.db)
            if (load_audio_safety(self.db, self.identity).locked
                    or not policy_for_device(self.device, self.db).allow_auto_wakeup):
                self.code = "STATION_PRECONDITION_CHANGED"
                raise ValueError("alarm wake no longer permitted")

    def matches_intent(self, observed: _Snapshots, correcting: bool) -> bool:
        if not correcting:
            return self.equal(self.current, observed)
        return all(
            (self.current[t].volume, self.current[t].zone, self.current[t].presets)
            == (observed[t].volume, observed[t].zone, observed[t].presets)
            for t in self.targets
        )

    async def write(
        self, path: str, body: str = "", *, selection: bool = False,
        paired_release: str | None = None,
        paired_mute_readback: RadioSnapshot | None = None,
        normalization_readback: RadioSnapshot | None = None,
    ) -> None:
        correcting = self.selected and self.armed and (path == "/volume" or (
            path == "/key" and ">MUTE</key>" in body and not self.primary.volume[1]))
        # Only the standalone timed path hands a full readback straight
        # to the next command, without intervening I/O. It can cover
        # the pre-intent check, never dispatch: after the ledger commit
        # always re-read the actual radio.
        just_muted = (
            selection and self.policy.timed_station_key is not None
            and paired_mute_readback is self.primary
            and self.primary.volume == (self.safe_volume, True)
        )
        just_normalized = (
            correcting and self.policy.timed_station_key is not None
            and normalization_readback is self.primary
            and self.selection_observed(self.primary)
        )
        latest = self.current if just_muted or just_normalized else await self.snapshot()
        releasing_key = self.attempted and path == "/key" and 'state="release"' in body
        self.check_intent_state(latest, path, correcting, "state changed before command", releasing_key=releasing_key)
        self.save_intent(path, selection, paired_release)
        # The last selection can change after lowering the volume.
        # Never split an already-started press/release pair for this check.
        mute_press = path == "/key" and 'state="press"' in body and ">MUTE</key>" in body
        if self.policy.recall_revision is not None and not self.selected and (selection or mute_press or not self.attempted):
            await self.check_recall()
        latest = await self.snapshot()
        self.check_intent_state(latest, path, correcting, "state changed while intent persisted", releasing_key=releasing_key)
        if selection and self.policy.stream_offer is not None:
            self.policy.stream_offer.available(self.db)

        if not self.attempted and self.policy.favorite_current is not None:
            # A stale shortcut must not leave the current station's provider
            # locked or cancel its recovery. Arm before the first command
            # (possibly volume or mute), never between paired key actions.
            from basswiesn.app.services.live_radio_ledger import cancel
            self.check_favorite()
            cancel(self.db, self.identity)
            self.arm_provider()
            if not self.armed:
                self.db.commit()
        await self.dispatch(path, body, selection, paired_release)
        await self.readback(path, body, selection, correcting)

    def save_intent(self, path: str, selection: bool, paired_release: str | None) -> None:
        intent = {"path": path}
        if paired_release is not None:
            intent["operation"] = "MUTE_PRESS_RELEASE"
        if selection and self.policy.stream_offer is not None:
            self.policy.stream_offer.stage(self.db, self.device, self.station, self.desired.location)
            intent["stream_offer"] = "lab_stream_settings" if self.policy.stream_offer.tuning else "two_checked_candidates"
        self.ledger("STATION_WRITE_INTENT", intent)

    async def dispatch(self, path: str, body: str, selection: bool, paired_release: str | None) -> None:
        self.attempted, self.code = True, "STATION_OUTCOME_UNKNOWN"
        try:
            if path == "/standby":
                await self.client.get_xml(path)
            else:
                await self.client.post_xml(path, body)
                if paired_release is not None:
                    # Finish the same logical key action promptly.
                    # Re-fence identity/protection/held PCM, not
                    # mutable playback state between the two halves.
                    self.unchanged()
                    info = await self.client.get_xml("/info")
                    verify_settings_identity(self.device, info)
                    self.unchanged()
                    await self.client.post_xml(path, paired_release)
            if selection:
                self.selected = True
        except httpx.HTTPStatusError as exc:
            if selection:
                raise _SelectionRejected from exc
            raise  # Explicit rejection is not proof of success.
        except Exception:
            self.result["transport_uncertain"] = True
            if not selection or self.safe_volume is not None:
                raise  # Never continue a composite after an uncertain step.

    async def readback(self, path: str, body: str, selection: bool, correcting: bool) -> None:
        prior = self.primary.selection
        self.current = await self.snapshot(wait_for_state=selection)
        self.stable(self.current)
        if selection:
            self.observe_activation()
        if correcting:
            self.require_timed_activation(self.primary, "CORRECTION")
        preserves_source = path == "/volume" or (path == "/key" and ">MUTE</key>" in body)
        observed = self.primary.selection
        own_progress = self.selected and _owned_progress(prior, observed, self.desired)
        if preserves_source and observed != prior and not correcting and not own_progress and not (
            prior.play_status in _BUFFERING
            and observed.play_status == "PLAY_STATE" and observed.same_content(prior)):
            raise ValueError("unrequested selection change")

    def observe_activation(self) -> None:
        # A standby reply immediately after /select is not a wake. Preserve
        # the first actual activation, before any authorized correction.
        if self.report_volume and self.activation is None and self.primary.selection.source not in {
            "STANDBY", "INVALID_SOURCE",
        }:
            self.activation = self.primary.volume

    def describe_volume(self, *, verified: bool) -> dict[str, Any]:
        if self.activation is None:
            return {}
        start = self.before[self.identity]
        receipt = volume_observation(
            profile_key=self.profile_key,
            before=start.volume,
            requested=self.prewake_level if self.prewake_level is not None else self.safe_volume,
            activation=self.activation,
            final=self.primary.volume if verified else None,
            woke=start.selection.source == "STANDBY",
        )
        # Ordinary targets are applied after POWER. Only a verified
        # standby reduction counts towards the wake threshold comparison.
        receipt["requested"] = self.volume_target
        return {"smart_volume": receipt}

    async def press(self, key: str, *, normalization_readback: RadioSnapshot | None = None) -> None:
        if key == "MUTE" and self.policy.timed_station_key is not None:
            await self.write(
                "/key", '<key state="press" sender="Gabbo">MUTE</key>',
                paired_release='<key state="release" sender="Gabbo">MUTE</key>',
                normalization_readback=normalization_readback,
            )
            return
        for state in ("press", "release"):
            await self.write("/key", f'<key state="{state}" sender="Gabbo">{key}</key>')

    async def volume_once(self, *, normalization_readback: RadioSnapshot | None = None) -> None:
        if self.policy.volume_ceiling is not None and self.volume_target is not None and self.primary.volume[0] < self.volume_target:
            self.code = "STATION_VOLUME_MISMATCH"
            raise ValueError("volume fell below START; never raise to the ceiling")
        # A user adjustment and a firmware wake floor are indistinguishable.
        # Never repeat the standby reduction on activation or selection.
        may_adjust = self.prewake_level is None or not self.attempted
        if may_adjust and self.primary.volume[0] != self.volume_target:
            await self.write("/volume", f"<volume>{self.volume_target}</volume>",
                        normalization_readback=normalization_readback)
        if self.prewake_level is not None:
            self.check_alarm_level()
        elif self.primary.volume[0] != self.volume_target:
            self.code = "STATION_VOLUME_MISMATCH"
            raise ValueError("actual volume not confirmed")
        self.result["confirmed_volume"] = self.volume_target

    def check_alarm_level(self) -> None:
        if self.prewake_drift or self.primary.volume != (self.prewake_level, False):
            self.code = "STATION_VOLUME_MISMATCH"
            raise ValueError("alarm standby reduction no longer confirmed")

    async def mute_once(
        self, enabled: bool, *, normalization_readback: RadioSnapshot | None = None,
    ) -> RadioSnapshot | None:
        changed = self.primary.volume[1] != enabled
        if changed:
            await self.press("MUTE", normalization_readback=normalization_readback)
        if self.primary.volume[1] != enabled:
            raise ValueError("actual mute not confirmed")
        return self.primary if changed and enabled and self.policy.timed_station_key is not None else None

    async def select(self, start: RadioSnapshot) -> None:
        if self.policy.target_volume is not None and start.selection.source == "STANDBY":
            if not policy_for_device(self.device, self.db).allow_auto_wakeup:
                raise ValueError("automatic wake denied by device policy")
            # Only the internal routine supplies expected_unmuted. A public
            # trigger label cannot opt in. Never raise a level before wake.
            if self.policy.expected_unmuted is not None and start.volume[0] > self.policy.target_volume:
                self.prewake_level = self.policy.target_volume
                await self.volume_once()
            await self.press("POWER")
            if self.primary.selection.source == "STANDBY" or (
                self.prewake_level is not None and self.primary.selection.source == "INVALID_SOURCE"
            ):
                raise ValueError("wake not confirmed")
            self.observe_activation()
        if self.volume_target is not None:
            await self.volume_once()
        paired_mute = await self.mute_once(True) if self.safe_volume is not None else None
        if self.safe_volume is not None and self.primary.volume != (self.safe_volume, True):
            raise ValueError("volume changed during mute")
        try:
            await self.write("/select", self.policy.xml, selection=True, paired_mute_readback=paired_mute)
        except _SelectionRejected:
            # Preserve the established safety shutdown, but only after
            # fresh identity/topology/START checks, never after a lost reply.
            if self.safe_volume is not None:
                await self.safety_shutdown()
            raise

    async def safety_shutdown(self) -> None:
        self.current = await self.snapshot(wait_for_state=True)
        self.stable(self.current)
        bound_source = self.policy.timed_station_key is not None or self.policy.recall_revision is not None
        if bound_source and not self.primary.selection.same_content(self.desired):
            # A rejected request gives no authority to stop a different source.
            return
        observed = self.primary.volume[0]
        await self.press("STOP")
        if bound_source and not self.primary.selection.same_content(self.desired):
            return  # STOP may have been followed by a manual source change.
        await self.write("/standby")
        if bound_source and self.primary.selection.source != "STANDBY":
            return
        await self.volume_once()
        stopped = self.primary.selection.source == "STANDBY"
        self.result["audio_safety"] = {"required": True, "observed_before_cleanup": observed,
            "confirmed_volume": self.primary.volume[0], "stopped_and_standby": stopped, "locked": True}

    async def observe_timed_transition(self) -> None:
        # A nonplaying local item can remain visible during a source handoff.
        # A conflicting identity never permits a correction or provider release.
        pending = self.primary.selection
        if (self.policy.timed_station_key is None or not self.armed or not self.selected
                or pending.source != self.desired.source or pending.source_account != self.desired.source_account
                or pending.play_status not in _BUFFERING | {"STOP_STATE", "UNCONFIRMED_STATE"}
                or not pending.location or pending.location == self.desired.location):
            return
        level = self.primary.volume
        for index in range(min(3, self.policy.attempts - 1)):
            await asyncio.sleep(min(0.2, self.policy.interval))
            self.integrity()
            self.current = await self.snapshot()
            self.stable(self.current)
            self.check_ceiling()
            self.result["handoff_reads"] = index + 1
            if self.primary.volume != level:
                self.code = "STATION_READBACK_MISMATCH"
                self.result["changed_fields"] = [
                    key for key, old, new in zip(("volume", "mute"), level, self.primary.volume, strict=True)
                    if old != new
                ]
                raise ValueError("level changed during source handoff")
            if self.primary.selection.same_content(self.desired):
                return
            if self.primary.selection != pending:
                break
        # Do not let a subsequent sparse response supersede a known conflict.
        self.code = "STATION_READBACK_MISMATCH"
        self.result["changed_fields"] = ["source"]
        self.require_timed_activation(self.primary, "NORMALIZATION")
        raise ValueError("timed station handoff unconfirmed")

    async def identify_held_station(self) -> None:
        # A player can report PLAY_STATE on its *previous* item throughout
        # the pending Orion GET. Never touch that item. First let the player
        # resolve the zero-only endpoint, then require the exact new identity.
        callback = self.policy.silent_descriptor
        if callback is None:
            return
        if (not self.armed or not self.selected or not self._timed_gate_id
                or self.before[self.identity].selection.source != "STANDBY"
                or self.primary.selection.source not in {self.desired.source, "INVALID_SOURCE"}
                or self.primary.selection.source_account != self.desired.source_account):
            self.require_timed_activation(self.primary, "NORMALIZATION")
            raise ValueError("unexpected held source")
        pending = self.primary.selection
        level = self.primary.volume
        # A known wake threshold can explain a jump from the staged
        # volume. Reject other changes before the descriptor is delivered.
        bounds = wake_bounds(self.profile_key)
        if level[0] != self.safe_volume and (bounds is None or level[0] != bounds[0]):
            self.code = "STATION_READBACK_MISMATCH"
            self.result["changed_fields"] = ["volume"]
            raise ValueError("unexpected wake level during silent handoff")
        self.code = "AIRPLAY_STATION_RESPONSE_UNCONFIRMED"
        await callback(self._timed_gate_id)
        self.code = "STATION_READBACK_MISMATCH"
        for index in range(min(4, self.policy.attempts)):
            if index:
                await asyncio.sleep(min(.15, self.policy.interval))
            self.integrity()
            self.current = await self.snapshot()
            self.stable(self.current)
            self.check_ceiling()
            if self.primary.volume != level:
                self.result["changed_fields"] = [
                    key for key, old, new in zip(("volume", "mute"), level, self.primary.volume, strict=True)
                    if old != new
                ]
                raise ValueError("level changed during silent handoff")
            if self.selection_observed(self.primary):
                self.require_timed_activation(self.primary, "NORMALIZATION")
                return
            # HTTP send completion precedes the device's XML update. Wait
            # only on the same pending item, never a new, unrelated source.
            if self.primary.selection != pending:
                break
        self.result["changed_fields"] = ["source"]
        self.require_timed_activation(self.primary, "NORMALIZATION")
        raise ValueError("held station identity unconfirmed")

    async def normalize(self, start: RadioSnapshot) -> None:
        if self.volume_target is not None and not self.result["transport_uncertain"]:
            if self.armed and start.selection.source == "STANDBY":
                for _ in range(self.policy.attempts):
                    if self.primary.selection.source != "STANDBY":
                        break
                    await asyncio.sleep(self.policy.interval)
                    self.current = await self.snapshot()
                    self.stable(self.current)
                    self.observe_activation()
                if self.primary.selection.source == "STANDBY":
                    raise ValueError("source activation not observed")
            if self.policy.silent_descriptor is not None:
                await self.identify_held_station()
            else:
                await self.observe_timed_transition()
            self.require_timed_activation(self.primary, "NORMALIZATION")
            # Use only the immediate /select (or activation poll) readback.
            # If volume changes, write() replaces it with a full new
            # snapshot before the mute correction. Neither crosses the
            # subsequent gate commit or authorizes the final unmute.
            await self.volume_once(normalization_readback=self.primary)
        if self.safe_volume is not None:
            await self.mute_once(True, normalization_readback=self.primary)
            # The normal guarded reduction/mute above may contain the jump.
            # It cannot authorize opening the provider or restoring sound.
            self.check_ceiling()
            verify_playback_safety_gate(self.db, self.identity, volume=self.primary.volume[0],
                                        muted=self.primary.volume[1], timed_station_key=self.policy.timed_station_key)
        elif self.primary.volume[1] != start.volume[1]:
            raise ValueError("unrequested mute change")
        if self.volume_target is None and self.primary.volume != start.volume:
            raise ValueError("unrequested volume change")

    def check_ceiling(self) -> None:
        if self.ceiling_excursion is not None:
            raise ValueError("unmuted station level exceeded the agreed maximum")

    def selection_observed(self, snapshot: RadioSnapshot) -> bool:
        # A matching buffering state can allow the next verification step.
        # Only PLAY_STATE is a verified playback in complete().
        current = snapshot.selection
        return current.same_content(self.desired) and current.play_status in _ACCEPTED

    async def wait_for_selection(self) -> bool:
        for index in range(self.policy.attempts):
            if self.selection_observed(self.primary):
                return True
            if index + 1 < self.policy.attempts:
                await asyncio.sleep(self.policy.interval)
                self.current = await self.snapshot(wait_for_state=True)
                self.stable(self.current)
                self.check_ceiling()
                self.observe_activation()
                self.require_timed_activation(self.primary, "SELECTION_POLL")
        return False

    async def confirm(self, start: RadioSnapshot) -> RadioSnapshot:
        accepted = await self.wait_for_selection()
        self.code = "STATION_READBACK_MISMATCH"
        if self.prewake_level is not None:
            self.check_alarm_level()
        if not accepted:
            raise ValueError("requested station not observed")
        # A delayed /now_playing transition can arrive with a new
        # source level. Never discover this only after releasing mute.
        if self.safe_volume is not None and self.primary.volume != (self.safe_volume, True):
            raise ValueError("volume or mute changed before release")
        if self.policy.timed_response is not None:
            # A quick radio can already report PLAY while the callback is
            # still reading the VERIFIED row. Do not clear it or start an
            # unmute on that observation alone. mute_once re-reads on dispatch.
            self.code = "AIRPLAY_STATION_RESPONSE_UNCONFIRMED"
            await self.policy.timed_response()
            self.integrity()
            self.code = "STATION_READBACK_MISMATCH"
        if self.safe_volume is not None:
            await self.mute_once(start.volume[1])
            self.check_ceiling()
        # A delayed wake can also change the volume *after* normalize().
        # Preserve means verify START, not accept whatever arrives later.
        expected = start.volume[0] if self.volume_target is None else self.volume_target
        if self.primary.volume[0] != expected:
            raise ValueError("final volume differs")
        if self.primary.volume[1] != start.volume[1]:
            raise ValueError("final mute differs")
        actual = self.primary
        if not self.selection_observed(actual):
            raise ValueError("selection changed during final steps")
        self.integrity()
        return actual

    def complete(self, actual: RadioSnapshot) -> dict[str, Any]:
        self.code = "STATION_RESULT_COMMIT_FAILED"
        if self.armed:
            clear_playback_safety_gate(self.db, self.identity, timed_station_key=self.policy.timed_station_key)
            self.armed = False
        # The new selection cannot extend the previous source's listening time.
        previous_seen = self.device.last_seen
        # A matched selection proves connectivity even while audio is buffering.
        recover_verified_endpoint(self.db, self.device, self.recovery)
        _, runtime = load_runtime_state(self.db, self.identity)
        runtime.update(runtime_from_now_playing(actual.raw["/now_playing"]))
        runtime["current_preset"] = None
        close_open_sessions(self.db, self.identity, reason="source_command_pending", device_last_seen=previous_seen)
        runtime["playback_pending"] = {"station_id": self.station.id, "station_name": self.station.name,
            "stream_url": self.station.stream_url, "source": self.desired.source, "trigger": self.policy.trigger,
            "trigger_type": self.policy.trigger_type, "internal_event": self.policy.internal_event or self.station.internal,
            "created_at": utc_now().isoformat()}
        save_runtime_state(self.db, self.identity, runtime, commit=False)
        verified = actual.selection.play_status == "PLAY_STATE"
        self.ledger("STATION_COMPLETED" if verified else "STATION_BUFFERING", verified=verified)
        return {**self.result, **self.describe_volume(verified=verified), "ok": verified, "verified": verified,
                "status": "VERIFIED" if verified else "PENDING_READBACK",
                "selection_verified": True, "readback": actual.summary(self.identity),
                "reconciliation_required": not verified}

    def fail(self, exc: BaseException) -> dict[str, Any]:
        self.db.rollback()
        if self.ceiling_excursion is not None and not isinstance(exc, IdentityMismatch):
            self.code = "STATION_CEILING_EXCEEDED"
            self.result.update(confirmed_volume=None, unmuted_volume_observed=self.ceiling_excursion)
        write_masterlog("station_transaction_failed", device_id=self.identity, code=self.code,
            exception_type=type(exc).__name__,
            reason=redact_text(str(exc))[:300] if isinstance(exc, ValueError) else "details withheld")
        if isinstance(exc, IdentityMismatch):
            self.code = "IDENTITY_MISMATCH"
            self.result["confirmed_volume"] = None
        else:
            self.result.update(self.describe_volume(verified=False))
        if self.safe_volume is not None and (self.armed or self.attempted):
            try:
                fail_playback_safety_gate(self.db, self.identity, self.code, timed_station_key=self.policy.timed_station_key)
                if self.policy.timed_station_key is None:
                    lock_audio_safety(self.db, self.identity, self.code)
            except Exception:
                self.db.rollback()
        detail = {**self.result, "ok": False, "verified": False, "code": self.code,
            "status": "DIVERGED" if self.attempted else "BLOCKED", "reconciliation_required": self.attempted,
            "message": "Station state not confirmed. No automatic retry; inspect actual state and saved START."}
        if self.code == "STATION_CEILING_WAKE_UNSAFE":
            detail["message"] = (
                "Kein Start: Beim Aufwachen kann das Radio die Stummschaltung aufheben und das Limit "
                "überschreiten. Radio manuell einschalten, Lautstärke prüfen und den Sender direkt auswählen."
            )
        elif self.code == "STATION_CEILING_EXCEEDED":
            detail["message"] = (
                "Lautstärkegrenze bei ausgeschalteter Stummschaltung überschritten. Wiedergabe nicht "
                "bestätigt. Lautstärke, Stummschaltung und Quelle am Radio prüfen."
            )
        # A successful restore has no outer reconciliation record. Keep the
        # failed source check here too, without persisting any item identity.
        observation = None
        if (self.policy.timed_station_key is not None and self.code == "STATION_READBACK_MISMATCH"
                and detail.get("changed_fields") == ["source"] and "readback_phase" in detail):
            observation = {key: detail[key] for key in ("readback_phase", "source_class")}
        record_transport_attempt(device_id=self.identity, ip_address=self.frozen[self.identity][1], action="station_playback",
            trigger=self.policy.trigger, phase=detail["status"], result=detail["status"], job_id=self.result["job_id"],
            backup_ref=self.backup_ref, rollback_ref=self.backup_ref, error_category=self.code, verified=False,
            readback=observation)
        return detail
