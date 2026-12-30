"""Cross-process safety gate between WebUI selection and the local provider.

Firmware can restore a remembered source volume while processing ``/select``.
The local BMX/Orion endpoint is the last point before the radio receives an
audio URL.  A human-triggered safe playback therefore arms a short-lived gate;
the provider withholds its response until the requested safe volume and mute have been read back
after selection.

Timed AirPlay uses a separate database row for its private callback. Its lease
must never replace the normal gate or make the ordinary provider's audio URL
depend on the lifetime of an unrelated LAB process.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import json
import re
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from sqlalchemy.orm import Session

from basswiesn.app.models import RuntimeState, Station, utc_now


GATE_TTL_SECONDS = 30.0
# A guarded key transaction reads identity, topology and volume before release.
# Permit these bounded LAN readbacks without requiring the player to start first.
PROVIDER_WAIT_SECONDS = 10.0
PROVIDER_POLL_SECONDS = 0.05
TIMED_AIRPLAY_REFERENCE_PREFIX = "/airplay-timed-reference/"
_TIMED_STATION_KEY = re.compile(r"airplay-timed-[A-Za-z0-9._-]{1,128}-[0-9a-f]{32}")


class PlaybackSafetyGateError(RuntimeError):
    pass


def _key(device_id: str, timed_station_key: str | None = None) -> str:
    scope = "playback_safety_gate"
    if timed_station_key is not None:
        if not isinstance(timed_station_key, str) or not _TIMED_STATION_KEY.fullmatch(timed_station_key):
            raise PlaybackSafetyGateError("invalid timed AirPlay gate owner")
        scope = "timed_airplay_playback_safety_gate"
    return f"device:{str(device_id or '').strip().upper()}:{scope}"


def _receipt_key(device_id: str) -> str:
    return _key(device_id) + ":last_verified"


def is_private_timed_airplay_reference(value: object) -> bool:
    """The ordinary provider must never return the private PCM transport or reference."""
    if not isinstance(value, str):
        return False
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    return parsed.scheme == "stream" or unquote(parsed.path).startswith(TIMED_AIRPLAY_REFERENCE_PREFIX)


def _decode(value: object) -> dict[str, object]:
    try:
        result = json.loads(str(value or "{}"))
    except (TypeError, ValueError):
        return {}
    return result if isinstance(result, dict) else {}


def _write(
    db: Session, device_id: str, payload: dict[str, object], timed_station_key: str | None = None,
) -> dict[str, object]:
    key = _key(device_id, timed_station_key)
    if timed_station_key is None and payload["state"] in {"ARMED", "FAILED"}:
        db.query(RuntimeState).filter_by(key=_receipt_key(device_id)).delete(synchronize_session="fetch")
    row = db.query(RuntimeState).filter(RuntimeState.key == key).one_or_none()
    if row is None:
        row = RuntimeState(key=key)
        db.add(row)
    value: dict[str, object] = {
        "device_id": str(device_id or "").strip().upper(),
        "updated_at": datetime.now(UTC).isoformat(),
        **payload,
    }
    if timed_station_key is not None:
        value["timed_station_key"] = timed_station_key
    row.value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    row.updated_at = utc_now()
    db.commit()
    return value


def arm_playback_safety_gate(
    db: Session,
    device_id: str,
    *,
    safe_volume: int,
    station_id: int,
    timed_station_key: str | None = None,
) -> dict[str, object]:
    if type(safe_volume) is not int or not 0 <= safe_volume <= 5:
        raise PlaybackSafetyGateError("safe volume must be an integer in 0..5")
    if timed_station_key is not None:
        key = _key(device_id, timed_station_key)
        station = db.get(Station, station_id, populate_existing=True) if type(station_id) is int else None
        if (station is None or station.id <= 0 or station.provider_station_id != timed_station_key
                or station.internal is not True or station.lab_only is not True
                or station.purpose != "airplay_bridge" or station.provider != "LOCAL_INTERNET_RADIO"
                or station.stream_url != station.stream_url_original
                or station.stream_url != station.stream_url_resolved):
            raise PlaybackSafetyGateError("timed AirPlay gate requires its exact private LAB station")
        try:
            reference = urlsplit(station.stream_url)
        except ValueError as exc:
            raise PlaybackSafetyGateError("invalid timed AirPlay station reference") from exc
        if (reference.scheme != "http" or not reference.hostname or reference.username is not None
                or reference.password is not None or reference.query or reference.fragment
                or reference.path != TIMED_AIRPLAY_REFERENCE_PREFIX + timed_station_key):
            raise PlaybackSafetyGateError("invalid timed AirPlay station reference")
        previous = db.query(RuntimeState).filter(RuntimeState.key == key).populate_existing().one_or_none()
        if previous is not None:
            # The transaction outside this helper owns the radio. Do not let
            # it overwrite another still-live owner if state is inconsistent.
            current = _snapshot(previous)
            if (not _is_timed_key(current.get("timed_station_key"))
                    or current.get("state") not in {"ARMED", "VERIFIED", "FAILED"}
                    or (not current["expired"] and current["state"] != "FAILED")):
                raise PlaybackSafetyGateError("timed AirPlay gate is already owned or invalid")
    return _write(
        db,
        device_id,
        {
            "state": "ARMED",
            "gate_id": uuid4().hex,
            "safe_volume": int(safe_volume),
            "station_id": int(station_id),
            "mute_required": True,
            "reason": "waiting for post-select volume and mute readback",
        },
        timed_station_key,
    )


def verify_playback_safety_gate(
    db: Session, device_id: str, *, volume: int, muted: bool, timed_station_key: str | None = None,
) -> dict[str, object]:
    gate = load_playback_safety_gate(db, device_id, timed_station_key=timed_station_key)
    expected = gate.get("safe_volume")
    if (gate.get("state") != "ARMED" or gate.get("expired") is not False
            or type(expected) is not int or not 0 <= expected <= 5
            or type(volume) is not int or volume != expected or muted is not True):
        raise PlaybackSafetyGateError("requested safe volume and mute must match the active gate")
    return _write(
        db,
        device_id,
        {
            "state": "VERIFIED",
            "gate_id": gate.get("gate_id"),
            "safe_volume": expected,
            "station_id": gate.get("station_id"),
            "mute_required": True,
            "volume_readback": int(volume),
            "mute_readback": bool(muted),
            "reason": "post-select safety readback verified",
        },
        timed_station_key,
    )


def fail_playback_safety_gate(
    db: Session, device_id: str, reason: str, *, timed_station_key: str | None = None,
) -> dict[str, object]:
    gate = load_playback_safety_gate(db, device_id, timed_station_key=timed_station_key)
    if timed_station_key is not None and not gate:
        # A pre-arm error never acquires the private callback. Its caller may
        # still need to record a radio lock if a write was attempted.
        return {}
    return _write(
        db,
        device_id,
        {
            "state": "FAILED",
            "gate_id": gate.get("gate_id"),
            "safe_volume": gate.get("safe_volume"),
            "station_id": gate.get("station_id"),
            "mute_required": True,
            "reason": str(reason or "playback safety verification failed")[:500],
        },
        timed_station_key,
    )


def clear_playback_safety_gate(db: Session, device_id: str, *, timed_station_key: str | None = None) -> None:
    query = db.query(RuntimeState).filter(RuntimeState.key == _key(device_id, timed_station_key))
    row = query.populate_existing().one_or_none()
    if row is not None:
        if timed_station_key is not None:
            if _decode(row.value).get("timed_station_key") != timed_station_key:
                return  # A newer or unprovable gate is not this owner's lease.
            if query.filter(RuntimeState.value == row.value).delete(synchronize_session="fetch"):
                db.commit()
            return
        # A successful selection can finish in less than one provider poll.
        # Retain exactly one bounded receipt, not a second active gate. Only
        # a request already waiting on this gate_id can use it, within the
        # original readback TTL. New attempts revoke it in the same commit.
        gate = _snapshot(row)
        if gate.get("state") == "VERIFIED" and gate.get("gate_id") and not gate["expired"]:
            row.key = _receipt_key(device_id)
        else:
            db.delete(row)
        db.commit()


def _is_timed_key(key: object) -> bool:
    return isinstance(key, str) and _TIMED_STATION_KEY.fullmatch(key) is not None


def _snapshot(row: RuntimeState) -> dict[str, object]:
    value = _decode(row.value)
    observed = value.get("updated_at")
    try:
        updated = datetime.fromisoformat(str(observed).replace("Z", "+00:00"))
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=UTC)
        age = (datetime.now(UTC) - updated.astimezone(UTC)).total_seconds()
    except (TypeError, ValueError, OverflowError):
        age = GATE_TTL_SECONDS + 1
    return {**value, "age_seconds": max(0.0, age), "expired": not 0 <= age <= GATE_TTL_SECONDS}


def _ordinary_gate(db: Session, device_id: str) -> RuntimeState | None:
    return db.query(RuntimeState).filter_by(key=_key(device_id)).populate_existing().one_or_none()


def needs_provider_recovery(db: Session, device_id: str) -> bool:
    """Display stale holds in Setup even if a key failure set no setup lock."""
    row = _ordinary_gate(db, device_id)
    if row is None:
        return False
    gate = _snapshot(row)
    return bool(gate["expired"] or gate.get("state") == "FAILED")


def capture_provider_hold(db: Session, device_id: str) -> str | None:
    """Fence an explicit non-playing recovery, not a provider request.

    An expired transaction is NOT a successful one. A shutdown may retire it
    only after live readback and only if it still owns this exact database row.
    """
    row = _ordinary_gate(db, device_id)
    if row is None:
        return None
    gate = _snapshot(row)
    if (gate.get("device_id") != device_id.strip().upper() or "timed_station_key" in gate
            or gate.get("state") not in ("ARMED", "VERIFIED", "FAILED")):
        raise PlaybackSafetyGateError("Ungültige Audio-Sperre: manuelle Prüfung erforderlich.")
    if not gate["expired"] and gate["state"] != "FAILED":
        raise PlaybackSafetyGateError("Laufenden Wiedergabestart zuerst abschließen.")
    return row.value


def retire_provider_hold(db: Session, device_id: str, expected: str | None) -> None:
    """Caller commits together with the audio lock after a verified shutdown."""
    if expected is None:
        if _ordinary_gate(db, device_id) is None:
            return
    elif db.query(RuntimeState).filter_by(key=_key(device_id), value=expected).delete(
        synchronize_session="fetch"
    ) == 1:
        return
    raise PlaybackSafetyGateError("Audio-Sperre während der Sicherheitsprüfung geändert.")


def load_playback_safety_gate(
    db: Session, device_id: str, *, timed_station_key: str | None = None,
) -> dict[str, object]:
    db.expire_all()
    row = db.query(RuntimeState).filter(RuntimeState.key == _key(device_id, timed_station_key)).one_or_none()
    if row is None:
        return {}
    gate = _snapshot(row)
    if gate.get("device_id") != device_id.strip().upper():
        raise PlaybackSafetyGateError("playback safety gate target changed")
    if gate.get("timed_station_key") != timed_station_key:
        raise PlaybackSafetyGateError("timed AirPlay gate scope changed")
    return gate


def provider_gate_result(gate: dict[str, object]) -> dict[str, object] | None:
    """Interpret a fresh gate snapshot; None means it is still pending."""
    if not gate:
        return {"required": False, "state": "NOT_ARMED"}
    if gate.get("expired"):
        raise PlaybackSafetyGateError("playback safety gate expired before provider release")
    state = str(gate.get("state") or "").upper()
    if state == "VERIFIED":
        expected = gate.get("safe_volume")
        if (type(expected) is not int or not 0 <= expected <= 5
                or type(gate.get("volume_readback")) is not int
                or gate["volume_readback"] != gate["safe_volume"]
                or gate.get("mute_readback") is not True):
            raise PlaybackSafetyGateError("invalid playback safety readback")
        return {"required": True, "state": state, "volume_readback": gate.get("volume_readback")}
    if state == "FAILED":
        raise PlaybackSafetyGateError(str(gate.get("reason") or "playback safety gate failed"))
    return None


async def wait_for_provider_release(db: Session, device_id: str) -> dict[str, object]:
    """Wait for a currently armed gate; absence means a non-WebUI selection."""

    deadline = asyncio.get_running_loop().time() + PROVIDER_WAIT_SECONDS
    waiting_for: str | None = None
    while True:
        gate = load_playback_safety_gate(db, device_id)
        # Absence means a manual selection only on the first observation.
        # A waiting request must never inherit a subsequent owner's readback.
        if waiting_for is not None and not gate:
            receipt = db.query(RuntimeState).filter_by(key=_receipt_key(device_id)).populate_existing().one_or_none()
            if receipt is not None:
                gate = _snapshot(receipt)
                if gate.get("device_id") != device_id.strip().upper() or "timed_station_key" in gate:
                    raise PlaybackSafetyGateError("playback safety receipt target changed")
        if waiting_for is not None and gate.get("gate_id") != waiting_for:
            raise PlaybackSafetyGateError("playback safety gate changed before release")
        if waiting_for is not None and asyncio.get_running_loop().time() >= deadline:
            raise PlaybackSafetyGateError("timed out waiting for post-select volume and mute readback")
        result = provider_gate_result(gate)
        if result is not None:
            return result
        owner = gate.get("gate_id")
        if not isinstance(owner, str) or not owner:
            raise PlaybackSafetyGateError("playback safety gate owner unavailable")
        waiting_for = owner
        await asyncio.sleep(PROVIDER_POLL_SECONDS)
