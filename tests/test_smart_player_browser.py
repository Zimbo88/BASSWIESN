"""Both real pages, with in-process API readback and no browser network."""

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from test_firmware_lab_api import ROOM, Radio, radio as radio, web as web
from test_remote_playback import URL, remote_target as remote_target
from test_smart_player import DIRECT, TRACK

pytestmark = [pytest.mark.integration, pytest.mark.browser]


@pytest.mark.parametrize("compact,language,engine", [(True, "en", "webkit"), (False, "de", "chromium")])
def test_preview_is_local_and_ad_break_replaces_song_until_fresh_readback(
    web: TestClient, radio: Radio, compact: bool, language: str, engine: str,
) -> None:
    web.post("/api/system/settings", json={
        "ui_mode": "lab", "web_language": language, "show_startup_warning": "false",
        "first_run_warning_required": "false",
    }).raise_for_status()
    radio.responses["/now_playing"] = DIRECT.replace(
        "</nowPlaying>", "<favoriteEnabled/><isFavorite/><rateEnabled/><rating>UP</rating></nowPlaying>"
    )
    origin = "http://127.0.0.1:8765"
    reads, writes, errors = [], [], []

    def intercept(route):
        request = route.request
        if not request.url.startswith(origin + "/"):
            return route.abort()
        path = request.url.removeprefix(origin)
        if path == "/api/setup/wizard/service-status":
            # Unrelated read-only startup POST on the main page.
            return route.fulfill(json={})
        if request.method != "GET":
            writes.append(path)
            return route.abort()
        if path == URL:
            reads.append(path)
        elif path == "/api/devices":
            return route.fulfill(json=[{"device_id": ROOM, "name": "Room", "reachable": True}])
        elif path.endswith("/live-reconnect"):
            return route.fulfill(json={"enabled": False})
        elif path.endswith("/metadata/display"):
            return route.fulfill(json={"mode": "CUSTOM", "fields": ["station"],
                                       "field_order": ["station", "clock", "title", "artist", "other"]})
        elif path.startswith("/api/devices/" + ROOM + "/"):
            return route.fulfill(json={})
        response = web.get(path)
        return route.fulfill(body=response.content, status=response.status_code,
                             content_type=response.headers.get("content-type", "text/plain"))

    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.route("**/*", intercept)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(origin + (f"/remote/{ROOM}" if compact else "/"), wait_until="networkidle")
        refresh = page.locator("#remote-refresh" if compact else "#reload-controls")
        if not compact:
            page.locator('[data-view="controls"]').click()
            refresh.click()
        track = page.locator("#remote-track" if compact else "#key-now-playing")
        preview = page.locator(".remote-seek-preview")
        position = preview.locator("input")
        progress = page.locator(".remote-progress")
        expect(track).to_contain_text("Song")
        expect(progress).to_contain_text("Radio reports: Preset 3" if compact else "Radio meldet: Preset 3")
        expect(position).to_have_value("155")
        expect(progress).to_contain_text("Favorite · Liked" if compact else "Favorit · Gefällt mir")
        expect(progress).to_contain_text("read only" if compact else "nur Anzeige")
        preview.get_by_text("+10 s").click()
        expect(position).to_have_value("159")
        preview.get_by_text("−10 s").click()
        expect(position).to_have_value("149")
        position.press("Home")
        preview.get_by_text("−10 s").click()
        expect(position).to_have_value("0")
        expect(preview.locator("output")).to_contain_text("0:00 / 2:40")
        expect(progress.locator("progress")).to_have_attribute("value", "155")
        assert reads == [URL] and not writes
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

        radio.responses["/now_playing"] = TRACK.replace("</nowPlaying>", "<isAdvertisement/></nowPlaying>")
        refresh.click()
        expect(progress).to_contain_text("Advertisement" if compact else "Werbung")
        expect(progress).not_to_contain_text("Favorite" if compact else "Favorit")
        expect(track).not_to_contain_text("Song")
        expect(preview).to_have_count(0)
        expect(progress.locator("progress")).to_have_count(0)
        radio.responses["/now_playing"] = TRACK.replace(">155</time>", ">23</time>")
        refresh.click()
        expect(track).to_contain_text("Song")
        expect(position).to_have_value("23")
        assert reads == [URL] * 3 and not writes and not errors
        browser.close()
