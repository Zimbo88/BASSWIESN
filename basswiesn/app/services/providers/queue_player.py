"""A separate, narrowly scoped Music Assistant DLNA player; never a URL resolver."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
import re
from urllib.parse import urlsplit

from basswiesn.app.services.ssdp_discovery import _device_id_from_udn

from .contracts import MediaItem
from .music_assistant import MusicAssistantAdapter
from .transport import JSONValue

_LIBRARY = re.compile(r"library://track/[1-9][0-9]{0,17}")
_TARGET = re.compile(r"([0-9A-Fa-f]{12})=(uuid:[A-Za-z0-9._:-]{1,120})")


class NotReady(ValueError):
    """Only locally defined, non-sensitive failure codes reach the browser."""


def parse_targets(value: str) -> dict[str, str]:
    targets: dict[str, str] = {}
    if not value:
        return targets
    for part in value.split(","):
        match = _TARGET.fullmatch(part.strip())
        if not match:
            raise NotReady("TARGET_MAP_INVALID")
        device, player = match.groups()
        if _device_id_from_udn(player) != device.upper():
            raise NotReady("TARGET_MAP_INVALID")
        if device.upper() in targets or player.lower() in {v.lower() for v in targets.values()}:
            raise NotReady("TARGET_MAP_INVALID")
        targets[device.upper()] = player
    return targets


def _check_address(value: JSONValue, expected: str) -> None:
    if value == expected:
        return
    if isinstance(value, str) and not any(c.isspace() or c in "\\@" for c in value):
        # The DLNA provider reports presentation_url or description_url
        # rather than a bare address. Never dereference that field.
        url = urlsplit(value)
        if url.scheme in ("http", "https") and url.hostname == expected and not url.username:
            return
    raise NotReady("PLAYER_MISMATCH")


@dataclass(frozen=True)
class LocalTrack:
    item: MediaItem
    mapping: tuple[str, str]


@dataclass(frozen=True)
class QueuePlayer:
    adapter: MusicAssistantAdapter
    player: str
    address: str

    async def track(self, uri: str) -> LocalTrack:
        if not _LIBRARY.fullmatch(uri):
            raise NotReady("LOCAL_TRACK_REQUIRED")
        raw = await self.adapter._command("music/item_by_uri", {"uri": uri})
        item = self.adapter._item(raw)
        if not isinstance(raw, dict) or item.item_id != uri or item.media_type != "track":
            raise NotReady("TRACK_CHANGED")
        mappings = raw.get("provider_mappings")
        if not isinstance(mappings, list) or len(mappings) != 1 or not isinstance(mappings[0], dict):
            raise NotReady("LOCAL_TRACK_REQUIRED")
        entry = mappings[0]
        instance, source = entry.get("provider_instance"), entry.get("item_id")
        if (
            entry.get("provider_domain") != "filesystem_local"
            or entry.get("available") is not True
            or not isinstance(instance, str)
            or not instance
            or not isinstance(source, str)
            or not source
        ):
            raise NotReady("LOCAL_TRACK_REQUIRED")
        return LocalTrack(item, (instance, source))

    async def observe(self, uri: str | None = None) -> bool:
        raw = await self.adapter._verified_request("players/get", {"player_id": self.player})
        if not isinstance(raw, dict):
            raise NotReady("PLAYER_MISMATCH")
        provider, info = raw.get("provider"), raw.get("device_info")
        if (
            raw.get("player_id") != self.player
            or raw.get("type") != "player"
            or not isinstance(provider, str)
            or provider.split("--")[0] != "dlna"
            or not isinstance(info, dict)
            or raw.get("enabled") is not True
            or raw.get("available") is not True
        ):
            raise NotReady("PLAYER_MISMATCH")
        _check_address(info.get("ip_address"), self.address)
        if (
            raw.get("group_members") != []
            or raw.get("static_group_members") != []
            or "synced_to" not in raw
            or raw["synced_to"] is not None
            or "active_group" not in raw
            or raw["active_group"] is not None
        ):
            raise NotReady("SOLO_RADIO_REQUIRED")
        state = await self.adapter._verified_request("player_queues/get", {"queue_id": self.player})
        if (
            not isinstance(state, dict)
            or state.get("queue_id") != self.player
            or state.get("available") is not True
        ):
            raise NotReady("QUEUE_MISMATCH")
        if state.get("flow_mode") is not False:
            raise NotReady("DISCRETE_TRACKS_REQUIRED")
        if type(state.get("items")) is not int:
            raise NotReady("QUEUE_MISMATCH")
        if uri is None:
            if (
                state.get("state") != "idle"
                or raw.get("playback_state") != "idle"
                or state.get("items") != 0
                or state.get("current_item") is not None
                or state.get("repeat_mode") != "off"
                or state.get("dont_stop_the_music_enabled") is not False
                or state.get("shuffle_enabled") is not False
                or state.get("radio_source") != []
            ):
                raise NotReady("EMPTY_QUEUE_REQUIRED")
            return True
        item = state.get("current_item")
        media = item.get("media_item") if isinstance(item, dict) else None
        return bool(
            state.get("active") is True
            and state.get("items") == 1
            and state.get("state") == raw.get("playback_state") == "playing"
            and isinstance(item, dict)
            and item.get("queue_id") == self.player
            and isinstance(media, dict)
            and media.get("uri") == uri
        )

    async def play(self, track: LocalTrack, authorize: Callable[[], Awaitable[None]]) -> None:
        # PLAY inserts without clearing another user's queue if MA changed
        # after our last check. Never issue CLEAR, REPLACE or an automatic retry.
        await self.adapter._verified_request(
            "player_queues/play_media",
            {
                "queue_id": self.player,
                "media": track.item.item_id,
                "option": "play",
            },
            authorize=authorize,
        )
