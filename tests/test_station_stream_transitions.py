"""Synthetic ICY blocks, programme records and readers; no upstream I/O."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, Station
from basswiesn.app.services import antenne_metadata, station_metadata as metadata, stream_compat
from basswiesn.app.services.network_security import UrlValidation
from test_antenne_metadata import NOW, fixture
from test_station_metadata import Chunks, block, transport

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("mime,update,expected", [
    ("audio/aac", "", ("EMPTY_METADATA", "", "", "")),
    ("audio/mpeg", "Moderation: Im Studio", ("AVAILABLE", "", "", "Moderation: Im Studio")),
    ("audio/aacp", "Team B: Zweiter Test", ("AVAILABLE", "Team B", "Zweiter Test", "")),
])
def test_last_complete_icy_update_in_received_bytes_wins(monkeypatch, mime, update, expected):
    interval = 2048
    old = block("Team A: Erster Test", interval)
    latest = block(update, interval)
    unchanged = bytes(interval + 1)

    def serve(_request):
        # A partial read, then the end of one frame and a newer complete
        # update together. A zero-length frame means no further change.
        return httpx.Response(200, headers={"icy-metaint": str(interval), "content-type": mime},
                              stream=Chunks([old[:-3], old[-3:] + latest + unchanged]))

    transport(monkeypatch, serve)
    result = asyncio.run(metadata.probe_icy("https://d1.rndfnk.com/live", "Example"))
    assert tuple(result[key] for key in ("status", "artist", "track", "other_info")) == expected
    display = metadata.display_fields(metadata.DisplayPreference("TRACK_ARTIST"), "Example", result)
    assert display == {"track": expected[2] or "Example", "artist": expected[1]}


def test_budget_ends_after_clear_not_before_it_or_inside_following_song(monkeypatch):
    first, clear, outside = block("Station information"), block(""), block("Team A: Too late")
    monkeypatch.setattr(metadata, "MAX_BYTES", len(first) + len(clear))
    transport(monkeypatch, lambda _: httpx.Response(
        200, headers={"icy-metaint": "8"}, stream=Chunks([first, clear + outside]),
    ))
    result = asyncio.run(metadata.probe_icy("https://d1.rndfnk.com/live", "Example"))
    assert result["status"] == "EMPTY_METADATA" and result["probe_stop_reason"] == "BYTE_LIMIT"
    assert not result["track"] and not result["artist"] and not result["other_info"]


def test_station_switch_and_delayed_programme_do_not_revive_a_cleared_title(monkeypatch):
    clock = NOW
    monkeypatch.setattr(metadata, "time", SimpleNamespace(time=lambda: clock, monotonic=lambda: clock))

    def programme(generated, kind, title):
        record = fixture()
        record["generatedon"] = datetime.fromtimestamp(generated, UTC).isoformat()
        record["data"].update({"class": kind, "title": title})
        return antenne_metadata.parse(record, now=clock)

    async def run():
        nonlocal clock
        mp3 = Station(name="First", stream_url="https://radio.invalid/first.mp3")
        aac = Station(name="Second", stream_url="https://radio.invalid/second.aac")
        device = Device(device_id="VIRTUAL-ROOM", name="Room", ip_address="192.0.2.61")
        pending = asyncio.Event()
        release = asyncio.Event()
        replies = iter([(NOW, "Moderation", ""), (NOW - 20, "Music", "Old"), (NOW + 120, "Music", "New")])
        calls = []

        async def probe(url, name):
            calls.append(name)
            if url == mp3.stream_url:
                pending.set()
                await release.wait()
                return {"status": "AVAILABLE", "source": "ICY", "artist": "Test", "track": "Other channel"}
            return programme(*next(replies))

        collector = metadata.StationMetadataCollector(app_db.SessionLocal, probe)

        def schedule(station):
            collector.schedule(db, device, station, peer=device.ip_address, event_type="START")
            return collector.tasks[metadata.cache_key(station.stream_url)]

        try:
            with app_db.SessionLocal() as db:
                db.add_all([mp3, aac, device])
                db.commit()
                metadata.save_display_preference(db, device.device_id, metadata.DisplayPreference("TRACK_ARTIST"))
                earlier = schedule(mp3)
                await asyncio.wait_for(pending.wait(), 1)
                current = schedule(aac)
                assert schedule(mp3) is earlier and schedule(aac) is current
                await current
                release.set()
                await earlier
                assert metadata.cached_metadata(db, mp3.stream_url)["track"] == "Other channel"
                cleared = metadata.cached_metadata(db, aac.stream_url)
                assert cleared["status"] == "EMPTY_METADATA"

                # The older response is still within the provider's 120s
                # freshness bound, but predates explicit moderation.
                clock += 60
                await schedule(aac)
                assert metadata.cached_metadata(db, aac.stream_url) == cleared
                assert metadata.station_cache_evidence(db, aac.stream_url, now=clock)["status"] == "NO_SONG"
                clock += 60
                await schedule(aac)
                assert metadata.cached_metadata(db, aac.stream_url)["track"] == "New"
                assert calls == ["First", "Second", "Second", "Second"] and not collector.tasks
        finally:
            await collector.shutdown()

    asyncio.run(run())


def test_station_reader_stall_honours_whole_probe_deadline_and_closes(monkeypatch):
    events = []

    class StalledStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            events.append("waiting for preview")
            await asyncio.Future()
            yield b""

        async def aclose(self):
            events.append("closed")

    def approve(url, **kwargs):
        assert kwargs == {"public_only": True}
        return UrlValidation(True, "ok", hostname="radio.invalid", scheme="https",
                             port=443, addresses=("192.0.2.55",))

    transport(monkeypatch, lambda _: httpx.Response(
        200, headers={"content-type": "audio/mpeg"}, stream=StalledStream(),
    ))
    monkeypatch.setattr(stream_compat, "validate_outbound_http_url", approve)

    async def run():
        # The independent watchdog must never be the thing stopping the reader.
        return await asyncio.wait_for(stream_compat.probe_stream_reachability(
            "https://radio.invalid/live.mp3", timeout=0.1, public_only=True,
        ), timeout=1)

    result = asyncio.run(run())
    assert result["reason_code"] == "TIMEOUT" and result["reachable"] is False
    assert events == ["waiting for preview", "closed"]
