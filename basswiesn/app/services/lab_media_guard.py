"""Shared preflight for direct, unattenuated media on a single radio."""

from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from basswiesn.app.models import Device, Setting
from basswiesn.app.services.device_settings_writer import XmlClient
from basswiesn.app.services.firmware_lab import bound_observation
from basswiesn.app.services.radio_snapshot import RadioSnapshot, finish_ceiling_snapshot


async def media_snapshot(
    raw: dict[str, str], device: Device, client: XmlClient, guard: Callable[[], None],
) -> RadioSnapshot:
    """Capture slower catalogue data before the final identity, zone and level reads."""
    identity = device.device_id
    for path, tag in (("/presets", "presets"), ("/now_playing", "nowPlaying")):
        guard()
        raw[path] = await client.get_xml(path)
        bound_observation(raw[path], identity, tag)
    await finish_ceiling_snapshot(raw, device, client, guard)
    bound_observation(raw["/volume"], identity, "volume")
    return RadioSnapshot.parse(raw, identity, require_settled_volume=True)


def quiet_level_allowed(db: Session, level: int, muted: bool) -> bool:
    if muted or not 1 <= level <= 5:
        return False
    limit = db.scalar(select(Setting.value).filter_by(key="safe_startup_volume"))
    return limit is None or (
        1 <= len(limit) <= 3 and limit.isascii() and limit.isdecimal() and level <= int(limit) <= 100
    )


def quiet_start_allowed(db: Session, snapshot: RadioSnapshot, identity: str) -> bool:
    # Legacy displays can show actual volume alone. Starting unattenuated
    # playback needs positive evidence that no volume ramp is pending.
    volume = bound_observation(snapshot.raw["/volume"], identity, "volume")
    return len(volume.findall("targetvolume")) == 1 and quiet_level_allowed(db, *snapshot.volume)
