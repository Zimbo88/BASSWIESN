"""One human-requested output check, never an acoustic test or a repair."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy.orm import Session

from basswiesn.app.models import DiagnosticEvent
from basswiesn.app.services.direct_selection import Selection
from basswiesn.app.services.firmware_lab import Reader, Reading, Report, bound_observation, player_selection, signal_readings
from basswiesn.app.services.playback_safety_gate import (
    PlaybackSafetyGateError,
    load_playback_safety_gate,
    provider_gate_result,
)
from basswiesn.app.services.radio_intelligence import volume_readings
from basswiesn.app.services.radio_notifications import bound_xml
from basswiesn.app.services.setup_rebuild.audio_safety import load_audio_safety


def recent_hold(db: Session, identity: str) -> Reading | None:
    """Same room and five-minute window, not proof of a shared session."""
    now = datetime.now(UTC)
    blocked = db.query(DiagnosticEvent.occurred_at).filter(
        DiagnosticEvent.device_id == identity,
        DiagnosticEvent.code == "PROVIDER_AUDIO_WITHHELD",
        DiagnosticEvent.domain == "PLAYBACK",
        DiagnosticEvent.occurred_at.between(now - timedelta(minutes=5), now),
    ).first()
    return Reading(topic="recentGate", state="HINT_ONLY", values={"http": 503}) if blocked else None


def _local_hints(db: Session, identity: str) -> list[Reading]:
    hints = []
    if load_audio_safety(db, identity).locked:
        hints.append(Reading(topic="setupAudioLock", state="HINT_ONLY"))
    try:
        # The ordinary provider gate is not an amplifier switch or the
        # separate scope for timed AirPlay. Never return the gate payload.
        if provider_gate_result(load_playback_safety_gate(db, identity)) is None:
            hints.append(Reading(topic="providerWaiting", state="HINT_ONLY"))
    except PlaybackSafetyGateError:
        hints.append(Reading(topic="providerHold", state="HINT_ONLY"))
    if event := recent_hold(db, identity):
        hints.append(event)
    return hints


async def _volume(client: Reader, identity: str) -> list[Reading]:
    try:
        node = bound_observation(await client.get_xml("/volume"), identity, "volume")
        return volume_readings(node)
    except (ValueError, httpx.HTTPError, OSError) as exc:
        if str(exc) == "IDENTITY_MISMATCH":
            raise
        return [Reading(topic="volume", state="UNCONFIRMED")]


def _diagnosis(player: Selection, levels: list[Reading]) -> str:
    if player.source in {"INVALID_SOURCE", "STANDBY"}:
        return player.source if player.play_status != "PLAY_STATE" else "outputUnknown"
    if player.play_status in {"BUFFERING_STATE", "BUFFERING"}:
        return "outputBuffering"
    if player.play_status in {"PAUSE_STATE", "STOP_STATE"}:
        return "outputIdle"
    if player.play_status != "PLAY_STATE":
        return "outputUnknown"
    if levels[0].state != "READ_BACK":
        return "outputLevelMissing"
    if any(r.topic == "volumeChanging" for r in levels):
        return "outputTransition"
    if levels[0].values["mute"] is True:
        return "outputMuted"
    if levels[0].values["volume"] == 0:
        return "outputZero"
    return "outputUnexplained"


async def inspect_output(client: Reader, identity: str, db: Session) -> Report:
    """The router has already checked /info. Bracket volume by player reads.

    PLAY_STATE is a player observation. AudioPathControl separates usermute
    and internalmute, but /volume does not expose a pair of those fields.
    """
    before, initial = player_selection(await client.get_xml("/now_playing"), identity)
    levels = await _volume(client, identity)
    after, current = player_selection(await client.get_xml("/now_playing"), identity)
    bound_xml(await client.get_xml("/info"), identity, "info")
    if before != after or initial.get("sourceAccount") != current.get("sourceAccount"):
        return Report(status="UNCONFIRMED", readings=[Reading(topic="outputChanged", state="UNCONFIRMED")])

    diagnosis = _diagnosis(after, levels)
    readings = [Reading(topic=diagnosis, state="HINT_ONLY")]
    if diagnosis not in {"STANDBY", "INVALID_SOURCE", "outputUnknown"}:
        readings.append(Reading(topic="playback", state="READ_BACK", values={"playStatus": after.play_status}))
    readings.extend(r for r in levels if r.topic == "volume")
    readings.extend(signal_readings(current, identity))
    readings.extend(_local_hints(db, identity))
    readings.append(Reading(topic="internalMuteUnknown", state="UNCONFIRMED"))
    return Report(status="OBSERVED", readings=readings)
