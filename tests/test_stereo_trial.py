"""Two simulated radios plus a real local PCM encoder, Unix hand-off and HTTP app."""

import asyncio
import base64
import math
import shutil
import struct
import subprocess
import sys
import time
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET

import httpx
import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.config import get_settings
from basswiesn.app.main import create_cloud_app, create_web_app
from basswiesn.app.models import Device, Setting, Station
from basswiesn.app.routers import stereo_lab as routes
from basswiesn.app.services.orion import StationDescriptor, decode_orion_data, station_location
from basswiesn.app.services.xml import content_item_xml
from test_announcement_lab import Speaker
from test_direct_select_transaction import BUILD, ID, info

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(sys.platform != "linux", reason="Linux abstract socket"),
]
IDS = [ID, "AA11BB22CC44"]
IPS = ["192.0.2.42", "192.0.2.43"]
CHECK = "/api/lab/stereo/check"
RUN = "/api/lab/stereo/run"
BODY = {"device_ids": IDS, "confirm": True}
CODEC = pytest.mark.skipif(
    not shutil.which("ffmpeg"), reason="Integration uses the actual FFmpeg MP3 encoder"
)


def pulse():
    # Test tones only. A silent opposite channel exposes accidental mixing.
    return b"".join(struct.pack("<hh", round(8000 * math.sin(math.pi * i / 40)), 0) for i in range(24000))


class Room(Speaker):
    def __init__(self, number, item):
        super().__init__(item)
        self.index = number
        self.fail = False

    async def get_xml(self, path):
        return (await super().get_xml(path)).replace(ID, IDS[self.index])

    async def post_xml(self, path, xml):
        assert path == "/select"
        self.writes.append(xml)
        if self.fail:
            self.now = '<ContentItem source="LOCAL_INTERNET_RADIO" location="external"/>'
            raise TimeoutError
        self.now = xml
        if xml != self.original:
            location = ET.fromstring(xml).attrib["location"]
            data = decode_orion_data(parse_qs(urlsplit(location).query)["data"][0])
            self.consumer = asyncio.create_task(self.receive(data["streamUrl"]))
        return "<ok/>"

    async def receive(self, url):
        for index in (1 - self.index, self.index):
            transport = httpx.ASGITransport(app=create_cloud_app(), client=(IPS[index], 1234))
            async with httpx.AsyncClient(transport=transport) as cloud:
                result = await cloud.get(url)
                self.transfers.append((result.status_code, result.content))


@pytest.fixture
def rig(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "lan_host", "192.0.2.200")
    monkeypatch.setattr(cfg, "lan_host_configured", True)
    monkeypatch.setattr(routes, "encoder_available", lambda: True)
    rooms, calls = [], []
    with app_db.SessionLocal() as db:
        db.add(Setting(key="ui_mode", value="lab"))
        for index, key in enumerate(IDS):
            station = Station(name=f"Room {index}", stream_url=f"http://192.0.2.80/live{index}.mp3")
            location = station_location(StationDescriptor(station.name, station.stream_url), db)
            rooms.append(Room(index, content_item_xml(station, location, include_container_art=False)))
            db.add_all(
                [
                    station,
                    Device(
                        device_id=key,
                        ip_address=IPS[index],
                        name=f"Speaker {index}",
                        model="SoundTouch 30",
                        firmware=BUILD,
                        info_xml=info(key),
                        identity_verified=True,
                        reachable=True,
                    ),
                ]
            )
        db.commit()

    def factory(ip_address, **kw):
        assert kw["request_purpose"] == "stereo_lab"
        index = IDS.index(kw["device_id"])
        assert IPS[index] == ip_address
        calls.append(index)
        return rooms[index]

    monkeypatch.setattr(routes, "SoundTouchClient", factory)
    with TestClient(create_web_app(background_tasks=False)) as web:
        yield web, rooms, calls


def command(web):
    result = web.post(CHECK, json=BODY)
    assert result.status_code == 200, result.text
    return {
        **BODY,
        "revision": result.json()["revision"],
        "pcm": base64.b64encode(pulse()).decode(),
        "rate": 48000,
    }


@CODEC
def test_two_streams_and_operator_return(rig):
    web, rooms, calls = rig
    payload = command(web)
    assert not any(room.writes for room in rooms)
    result = web.post(RUN, json=payload)
    assert result.status_code == 200 and result.json()["status"] == "COMPLETED", (
        result.text,
        [[code for code, _ in room.transfers] for room in rooms],
        [repr(r.consumer.exception()) if r.consumer and r.consumer.done() else "-" for r in rooms],
    )
    assert not result.json()["acoustic_sync_verified"]
    assert result.json()["returned"] == [True, True]
    for _ in range(100):
        if all(len(r.transfers) == 2 for r in rooms):
            break
        time.sleep(0.01)
    peaks = []
    for room in rooms:
        assert len(room.writes) == 2 and room.now == room.original
        assert [code for code, _ in room.transfers] == [404, 200]
        audio = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-f",
                "mp3",
                "-i",
                "pipe:0",
                "-ac",
                "1",
                "-f",
                "s16le",
                "pipe:1",
            ],
            check=True,
            input=room.transfers[1][1],
            capture_output=True,
            timeout=5,
        )
        peaks.append(max(abs(v[0]) for v in struct.iter_unpack("<h", audio.stdout)))
    assert peaks[0] > 1000 and peaks[1] < 5
    assert web.post(RUN, json=payload).status_code == 409
    assert [len(r.writes) for r in rooms] == [2, 2]


def test_guard_all_rooms_before_the_first_transport(rig):
    web, rooms, calls = rig
    for changes in ({"confirm": False}, {"device_ids": [ID, ID]}, {"device_ids": [ID]}):
        assert web.post(CHECK, json={**BODY, **changes}).status_code == 422
    with app_db.SessionLocal() as db:
        db.add(Setting(key="protected_device_ids", value=IDS[1]))
        db.commit()
    assert web.post(CHECK, json=BODY).status_code == 403
    assert not calls and not any(room.writes for room in rooms)


def test_stale_preview_and_reordered_sides_never_write(rig):
    web, rooms, _ = rig
    payload = command(web)
    assert web.post(RUN, json={**payload, "device_ids": IDS[::-1]}).status_code == 409
    payload = command(web)
    rooms[1].goal = rooms[1].volume = 4
    assert web.post(RUN, json=payload).status_code == 409
    rooms[1].goal = rooms[1].volume = 3
    assert web.post(RUN, json=payload).status_code == 409
    assert not any(room.writes for room in rooms)


@CODEC
def test_partial_takeover_leaves_new_source_alone(rig):
    web, rooms, _ = rig
    payload = command(web)
    rooms[1].fail = True
    result = web.post(RUN, json=payload).json()
    assert result["status"] == "RECONCILE" and result["returned"] == [True, False]
    assert not result["programme_sent"]
    assert [len(r.writes) for r in rooms] == [2, 1]
    assert rooms[0].original == rooms[0].now and "external" in rooms[1].now


@CODEC
def test_disconnect_after_first_switch_cancels_the_pair_and_returns(rig, monkeypatch):
    web, rooms, _ = rig
    payload = command(web)
    original = routes.run_trial

    async def simulate(db, radios, pair, programme, disconnected):
        async def gone():
            return bool(rooms[0].writes)

        return await original(db, radios, pair, programme, gone)

    monkeypatch.setattr(routes, "run_trial", simulate)
    response = web.post(RUN, json=payload).json()
    assert response["status"] == "ABORTED"
    assert response["returned"] == [True, True] and not response["programme_sent"]
    assert rooms[0].writes and all(r.original == r.now for r in rooms)


@pytest.mark.parametrize("departure", ["return", "disconnect", "blocked"])
def test_departing_client_does_not_starve_remaining_client_during_return(departure, monkeypatch):
    from basswiesn.app.services.stereo_encoder import Programme
    from basswiesn.app.services.stereo_relay import StereoRelay, connect

    async def simulate():
        relay = StereoRelay(Programme(b"L" * 200, b"R" * 200, b"_"), tuple(IPS), lambda index: None)
        async with asyncio.timeout(3), relay.serve():
            reader, left = await connect(relay.tickets[0], IPS[0])
            _, right = await connect(relay.tickets[1], IPS[1])
            await relay.connected.wait()
            relay.start()
            await reader.readuntil(b"L")
            returning = departure == "return"
            if returning:
                relay.quiet()
            if departure == "blocked":
                async def blocked():
                    await asyncio.Event().wait()

                monkeypatch.setattr(relay._writers[1], "drain", blocked)
                assert await reader.readexactly(1) == b"L"
            else:
                right.close()
            if not returning:
                await relay.failure.wait()
            assert await reader.readexactly(3) == b"___"
            assert relay.failure.is_set() != returning and not relay.finished.is_set()
            with pytest.raises(ValueError):
                relay.start()
            left.close()
            right.close()

    asyncio.run(simulate())
