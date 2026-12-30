"""Browser -> live FastAPI -> SoundTouchClient -> simulated XML HTTP, no audio."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

import httpx
import pytest
from playwright.sync_api import expect
from test_maintenance_reboot_safety import BUILD, info
from test_ui_consistency_browser import session

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, Preset, Station

pytestmark = [pytest.mark.browser, pytest.mark.integration, pytest.mark.slow]

LOCATION = "http://example.invalid/virtual.mp3"
ITEM = (f'<ContentItem source="LOCAL_INTERNET_RADIO" sourceAccount="" type="stationurl" location="{LOCATION}">'
        '<itemName>Morning FM</itemName></ContentItem>')


@dataclass
class Receiver:
    identity: str
    level: int
    on: bool = False
    muted: bool = False
    writes: list[str] = field(default_factory=list)
    reads: list[str] = field(default_factory=list)
    lost_response: bool = False
    ignore_changes: bool = False

    def snapshot(self, path: str) -> str:
        self.reads.append(path)
        key = f'deviceID="{self.identity}"'
        return {
            "/info": info(self.identity),
            "/getZone": "<zone/>",
            "/volume": (f'<volume {key}><actualvolume>{self.level}</actualvolume><targetvolume>{self.level}</targetvolume>'
                        f'<muteenabled>{str(self.muted).lower()}</muteenabled></volume>'),
            "/now_playing": (f'<nowPlaying {key} source="LOCAL_INTERNET_RADIO"><playStatus>PLAY_STATE</playStatus>'
                             f'{ITEM}<stationName>Morning FM</stationName></nowPlaying>') if self.on else (
                             f'<nowPlaying {key} source="STANDBY"><ContentItem source="STANDBY"/></nowPlaying>'),
            "/presets": f'<presets {key}><preset id="1">{ITEM}</preset></presets>',
            "/sources": (f'<sources {key}><sourceItem source="LOCAL_INTERNET_RADIO" sourceAccount="" '
                         'status="READY" multiroomallowed="true"/></sources>'),
        }[path]

    def act(self, req: httpx.Request) -> str:
        path = req.url.path
        if self.ignore_changes and (req.method != "GET" or path == "/standby"):
            self.writes.append(path)
            return "<status>OK</status>"
        if path == "/standby":
            self.on = False
            self.writes.append("STANDBY")
        elif req.method == "GET":
            return self.snapshot(path)
        else:
            body = ET.fromstring(req.content)
            if path == "/volume":
                self.level = int(body.text or "-1")
                self.writes.append(f"volume:{self.level}")
            else:
                assert path == "/key"
                key = body.text or ""
                self.writes.append(f"{key}:{body.get('state')}")
                if body.get("state") == "press":
                    if key == "MUTE":
                        self.muted = not self.muted
                    elif key == "POWER":
                        self.on = not self.on
                    elif key == "PRESET_1":
                        self.on = True
                    elif key == "VOLUME_DOWN":
                        self.level -= 1
                    else:
                        raise AssertionError(f"unplanned {key}")
        if self.lost_response:
            self.lost_response = False
            raise httpx.ReadTimeout("Virtual radio accepted a command but did not reply", request=req)
        return "<status>OK</status>"


@pytest.fixture
def rooms(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Receiver]]:
    inventory = {f"192.168.50.{i}": Receiver(f"AA11BB2200{i:02X}", i - 197) for i in range(201, 205)}
    unexpected: list[str] = []

    async def transport(_self: object, request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.host == "127.0.0.1" and request.url.path == "/live":
            return httpx.Response(503)
        try:
            assert request.url.port == 8090
            payload = inventory[request.url.host].act(request)
        except (KeyError, AssertionError):
            unexpected.append(f"{request.method} {request.url.path}")
            raise
        return httpx.Response(200, content=payload.encode(), headers={"Content-Type": "application/xml"})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", transport)
    with app_db.SessionLocal() as db:
        station = Station(name="Morning FM", stream_url=LOCATION)
        db.add(station)
        db.flush()
        for address, radio in inventory.items():
            db.add(Device(device_id=radio.identity, name="Room " + address.split(".")[-1], ip_address=address,
                          model="SoundTouch 30", firmware=BUILD, info_xml=info(radio.identity),
                          identity_verified=True, reachable=True))
            db.add(Preset(device_id=radio.identity, button=1, source="LOCAL_INTERNET_RADIO",
                          location=LOCATION, content_item_xml=ITEM, station_id=station.id))
        db.commit()
    yield list(inventory.values())
    assert not unexpected


@pytest.mark.parametrize(("engine", "language", "room"), [("chromium", "de", 0), ("webkit", "en", 3)])
def test_end_to_end_remote_exclusive_target(rooms: list[Receiver], engine: str, language: str, room: int) -> None:
    target = rooms[room]
    with session(language, engine) as (page, url):
        page.on("dialog", lambda dialog: dialog.accept())
        page.goto(f"{url}/remote/{target.identity}", wait_until="networkidle")
        label = page.locator("#remote-volume-label")
        preset = page.locator('[data-preset="1"]')
        expect(label).to_have_text(f"{target.level}%")
        expect(preset).to_have_text("Morning FM")
        expect(preset).to_be_enabled()
        page.locator("#remote-safe-start-enabled").uncheck()
        preset.click()
        expect(preset).to_be_enabled(timeout=12000)
        assert target.on, (page.locator("#remote-message").inner_text(), target)
        for key in ("MUTE", "MUTE", "POWER"):
            previous = target.muted
            button = page.locator(f'[data-key="{key}"]')
            button.click()
            expect(button).to_be_enabled(timeout=12000)
            if key == "MUTE":
                assert previous != target.muted, (target, page.locator("#remote-message").inner_text())
        assert not target.on and not target.muted
        assert target.writes.count("PRESET_1:press") == 1
        assert target.writes.count("MUTE:press") == 2
        assert target.writes.count("POWER:press") + target.writes.count("STANDBY") == 1
        assert [r.level for r in rooms] == [4, 5, 6, 7]
        assert all(not r.writes and not r.reads for r in rooms if r is not target)


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("event", ["lost_response", "physical_knob", "other_receiver"])
def test_virtual_slider_is_bound_to_the_last_readback(rooms: list[Receiver], engine: str, event: str) -> None:
    target = rooms[1]
    target.on = True
    with session("en", engine) as (page, url):
        page.goto(f"{url}/remote/{target.identity}", wait_until="networkidle")
        slider = page.locator("#remote-volume")
        label = page.locator("#remote-volume-label")
        expect(label).to_have_text("5%")
        expect(slider).to_be_enabled()
        if event == "lost_response":
            target.lost_response = True
        elif event == "physical_knob":
            target.level = 8
        else:
            target.identity = "BB22FF773344"
        with page.expect_response(lambda r: r.url.endswith("/settings/volume")):
            slider.press("ArrowRight")
        expect(page.locator("#remote-message")).not_to_contain_text("Loading", timeout=10000)
        expected = ["volume:6"] if event == "lost_response" else []
        assert target.writes == expected, (target, page.locator("#remote-message").inner_text())
        if event == "other_receiver":
            expect(slider).to_be_disabled()
            expect(label).to_have_text("—")
        else:
            expect(label).to_have_text(f"{target.level}%")
            page.locator("#remote-refresh").click()
            expect(slider).to_be_enabled()
            expect(label).to_have_text("6%" if event == "lost_response" else "8%")
        assert target.writes == expected
        assert all(not r.writes and not r.reads for r in rooms if r is not target)


@pytest.mark.parametrize(("engine", "compact"), [("chromium", False), ("webkit", True)])
@pytest.mark.parametrize("event", ["ignored", "confirmed"])
def test_virtual_remote_reports_actual_volume_not_transport_success(
    rooms: list[Receiver], engine: str, compact: bool, event: str,
) -> None:
    target = rooms[2]
    target.on = True
    target.ignore_changes = event == "ignored"
    with session("en", engine) as (page, url):
        if compact:
            page.goto(f"{url}/remote/{target.identity}", wait_until="networkidle")
            slider = page.locator("#remote-volume")
            label = page.locator("#remote-volume-label")
            message = page.locator("#remote-message")
        else:
            page.goto(url, wait_until="networkidle")
            page.locator("#mobile-pages").select_option("controls")
            page.locator(f'#key-command-form [data-radio-value="{target.identity}"]').click()
            slider = page.locator("#key-volume-slider")
            label = page.locator("#key-volume-label")
            message = page.locator("#key-command-status")
        expect(label).to_have_text("6%")
        # Rendering a confirmed value precedes releasing the control. A
        # keyboard press on a disabled range produces no change event.
        expect(slider).to_be_enabled()
        with page.expect_response(lambda r: r.url.endswith("/settings/volume")):
            slider.press("ArrowRight")
        if target.ignore_changes:
            expect(message).to_contain_text("refresh", ignore_case=True, timeout=12000)
            expect(slider).to_be_disabled()
            expect(label).to_have_text("6%")
            page.locator("#remote-refresh" if compact else "#reload-controls").click()
        expect(slider).to_be_enabled(timeout=12000)
        expected = 6 if target.ignore_changes else 7
        assert target.level == expected
        expect(label).to_have_text(f"{expected}%")
        expect(slider).to_have_value(str(expected))
        assert len(target.writes) == 1
        if not target.ignore_changes:
            assert target.writes == ["volume:7"]
        assert all(not r.writes for r in rooms if r is not target)
