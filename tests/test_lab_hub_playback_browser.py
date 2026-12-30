"""Real LAB UI and SQLite diary. Only the radio XML transport is simulated."""
from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import pytest
from playwright.sync_api import Locator, Route, expect, sync_playwright

from basswiesn.app import db as app_db
from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.config import get_settings
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device, Station
from basswiesn.app.routers import lab_tools

if TYPE_CHECKING:
    from tests.test_lab_tools_browser import DESK, OTHER, _tab, _tools
    from tests.test_maintenance_reboot_safety import BUILD, info
    from tests.test_mobile_release import _LiveServer
else:
    from test_lab_tools_browser import DESK, OTHER, _tab, _tools
    from test_maintenance_reboot_safety import BUILD, info
    from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration]
ADDRESS = "192.0.2.42"
LOCATION = "https://stream.invalid/private-path"
READBACK = ["/info", "/now_playing", "/info"]
identity_xml: Callable[[str], str] = info


class Radio:
    def __init__(self) -> None:
        self.targets: list[tuple[str, str]] = []
        self.reads: list[str] = []
        self.writes: list[str] = []
        self.title = "Before consent"
        self.swap = False
        self.advertisement = False

    def factory(self, address: str, device_id: str) -> Radio:
        self.targets.append((address, device_id))
        return self

    async def get_xml(self, path: str) -> str:
        self.reads.append(path)
        if path == "/info":
            return identity_xml(OTHER if self.swap and self.reads[-2:] == ["/now_playing", "/info"] else DESK)
        assert path == "/now_playing"
        return (
            f'<nowPlaying source="LOCAL_INTERNET_RADIO" deviceID="{DESK}">'
            f'<ContentItem source="LOCAL_INTERNET_RADIO" location="{LOCATION}">'
            "<itemName>Studio FM</itemName></ContentItem><playStatus>PLAY_STATE</playStatus>"
            f"{'<isAdvertisement/>' if self.advertisement else ''}"
            f"<track>{self.title}</track><artist>Klang &amp; Licht</artist><album>Übergang</album>"
            "<time total=\"205\">62</time><codec>AAC</codec><sampleRateHz>44100</sampleRateHz>"
            "<art>https://cover.invalid/private-art</art></nowPlaying>"
        )

    async def post_xml(self, path: str, xml: str) -> str:
        self.writes.append(path)
        raise AssertionError("A LAB observation must not write to the radio")


def _read(host: Locator, expected: int = 200) -> None:
    with host.page.expect_response(f"**/api/lab/tools/{DESK}/observe") as observed:
        host.locator("[data-sample]").click()
    response = observed.value
    assert response.status == expected, response.text()
    assert response.request.post_data_json == {"confirm": True, "diagnostics": False}
    assert "private-path" not in response.text() and "private-art" not in response.text()
    if expected == 200:
        data = response.json()
        assert data["device_id"] == DESK and data["playing"] and data["radio_write"] is False
        assert data["origin"] == "https://stream.invalid" and data["art"] is None
        assert data["catalog_codec"] == "MP3" and data["codec"] == "AAC"
    else:
        assert response.json()["detail"]["code"] == "ROOM_CHANGED"
    expect(host.locator("[data-sample]")).to_be_enabled()


def _diary(host: Locator) -> Locator:
    body = _tab(host, "diary", "input[type=search]:enabled")
    # Include the observed song even if the run crosses local midnight.
    with host.page.expect_response("**/api/lab/diary") as full:
        body.locator("select").first.select_option("all")
    assert full.value.status == 200 and full.value.json()["period"] == "all"
    expect(body.locator("input[type=search]")).to_be_enabled()
    return body


def _check_playback(host: Locator, radio: Radio) -> None:
    player = host.locator(".tools-body")
    expect(player.locator("[data-sample]")).to_be_visible()
    assert not radio.targets
    _read(host)
    expect(player.locator("[data-track]")).to_contain_text("Before consent")
    diary = _diary(host)
    expect(diary.locator("article")).to_have_count(0)
    diary.get_by_role("button", name="Enable archive", exact=True).click()
    expect(diary.get_by_role("button", name="Include playback monitoring")).to_be_visible()
    assert radio.reads == READBACK

    radio.title = "Morgenrot"
    _tab(host, "player", "[data-sample]")
    _read(host)
    track = player.locator("[data-track]")
    for label in ("Studio FM", "Morgenrot", "Klang & Licht", "Übergang", "00:01:02 / 00:03:25"):
        expect(track).to_contain_text(label)
    expect(player.locator("[data-format] dd")).to_have_text(
        ["AAC", "—", "44100 Hz", "MP3", "https://stream.invalid", re.compile(r"^\d+ ms$")]
    )

    radio.advertisement = True
    radio.title = "Sponsored segment"
    _read(host)
    expect(track).to_contain_text("Advertisement · marked by the provider")
    expect(track).not_to_contain_text("Morgenrot")
    expect(track).not_to_contain_text("Sponsored segment")
    expect(track).not_to_contain_text("Klang & Licht")
    radio.advertisement = False
    radio.swap = True
    radio.title = "Wrong room"
    _read(host, 409)
    expect(track).to_be_empty()
    expect(player.locator("[data-read-status]")).to_contain_text("identity changed")
    diary = _diary(host)
    expect(diary).to_contain_text("Confirmed track observations: 1")
    entry = diary.locator("article")
    expect(entry).to_have_count(1)
    expect(entry.locator("strong")).to_have_text("Morgenrot – Klang & Licht")
    expect(entry).to_contain_text("Album: Übergang")
    expect(entry).to_contain_text("Desk · Studio FM · LOCAL_INTERNET_RADIO")
    clear = diary.get_by_role("button", name="Clear title archive", exact=True)
    host.page.once("dialog", lambda dialog: dialog.dismiss())
    clear.click()
    expect(entry).to_be_visible()
    host.page.once("dialog", lambda dialog: dialog.accept())
    clear.click()
    expect(diary.get_by_role("button", name="Enable archive", exact=True)).to_be_visible()
    expect(entry).to_have_count(0)

    _tab(host, "player", "[data-sample]")
    expect(_diary(host)).to_contain_text("No entries for these filters.")
    assert radio.targets == [(ADDRESS, DESK)] * 4 and radio.reads == READBACK * 4
    assert not radio.writes


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_authorized_title_read_and_diary_clear(
    engine: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    radio = Radio()
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    errors: list[str] = []

    def reject_transport(*args: object, **kwargs: object) -> None:
        errors.append("Unexpected radio transport")
        raise AssertionError(errors[-1])

    def only_local(route: Route) -> None:
        if route.request.url.startswith(server.url + "/"):
            route.continue_()
        else:
            errors.append("External browser request")
            route.abort()

    monkeypatch.setattr(lab_tools, "_client", radio.factory)
    monkeypatch.setattr(SoundTouchClient, "__init__", reject_transport)
    with server, sync_playwright() as pw:
        with httpx.Client(base_url=server.url, trust_env=False) as client:
            client.post("/api/system/settings", json={
                "ui_mode": "easy", "web_language": "en", "show_startup_warning": "false",
                "first_run_warning_required": "false",
            }).raise_for_status()
        with app_db.SessionLocal() as db:
            db.add_all([
                Device(device_id=DESK, ip_address=ADDRESS, name="Desk", model="SoundTouch 30",
                       firmware=BUILD, info_xml=identity_xml(DESK), identity_verified=True, reachable=True),
                Station(name="Studio FM", stream_url=LOCATION, stream_codec="MP3", is_direct_audio=1),
            ])
            db.commit()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                                service_workers="block")
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", only_local)
        page.set_default_timeout(10000)
        page.goto(server.url, wait_until="networkidle")
        _check_playback(_tools(page), radio)
        browser.close()
        assert not errors
