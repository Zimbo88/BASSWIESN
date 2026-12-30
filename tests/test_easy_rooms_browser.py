"""Use the stored dashboard data, never a live device probe or a command."""
from datetime import UTC, datetime

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from basswiesn.app.models import PlayHistory
from test_mobile_release import _LiveServer
from test_room_observations import poll
from test_room_transfer_preview import A, B, STREAM, saved as saved

pytestmark = [pytest.mark.browser, pytest.mark.integration, pytest.mark.release]


@pytest.mark.parametrize("engine,language,width", [
    ("chromium", "de", 390), ("webkit", "en", 430), ("chromium", "fr", 1366),
])
def test_easy_rooms_are_passive_private_and_open_only_unambiguous_remotes(engine, language, width, saved):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    title, action, standby, stale, unconfirmed, protected = {
        "de": ("Deine Räume", "Fernbedienung öffnen", "Standby", "Stand veraltet", "Kein bestätigter Stand", "Geschütztes Radio"),
        "en": ("Your rooms", "Open remote", "Standby", "Out of date", "No confirmed state", "Protected radio"),
        "fr": ("Vos pièces", "Ouvrir la télécommande", "En veille", "État périmé", "État non confirmé", "Radio protégée"),
    }[language]
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "easy", "web_language": language,
            "show_startup_warning": "false", "first_run_warning_required": "false",
        }).raise_for_status()
        # Startup closes old sessions; record this one only after startup.
        now = datetime.now(UTC)
        saved.add(PlayHistory(device_id=A, station_id=1, stream_url=STREAM,
                              started_at=now, last_confirmed_playing_at=now))
        observed = poll(saved, age=0)
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 932}, is_mobile=width < 600,
                                has_touch=width < 600, timezone_id="UTC")
        errors, calls, opened, pending = [], [], [], []
        replacement = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def intercept(route):
            if not route.request.url.startswith(server.url + "/"):
                return route.abort()
            path = route.request.url[len(server.url):]
            calls.append(path)
            if path.startswith("/remote/"):
                opened.append(path)
                return route.fulfill(content_type="text/html", body="Remote")
            if replacement and path == "/api/devices":
                return route.fulfill(json=replacement)
            if replacement and path == "/api/devices/status-badges":
                pending.append(route)
                return
            return route.continue_()

        page.route("**/*", intercept)
        page.goto(server.url, wait_until="networkidle")
        panel = page.locator("#dashboard-rooms")
        cards = panel.locator("article")
        expect(panel).to_be_visible()
        expect(panel).to_have_attribute("lang", language)
        expect(panel.locator("h2")).to_have_text(title)
        expect(cards).to_have_count(2)
        expect(cards.first).to_contain_text("private station")
        expect(cards.first).to_contain_text("Snow · Clouds")
        expect(cards.first.locator("time")).to_contain_text(observed.strftime("%H:%M"))
        expect(cards.last).to_contain_text(standby)
        if width < 600:
            assert page.locator(".topnav").evaluate("""nav => {
                const edge = nav.getBoundingClientRect().right;
                return [...nav.children].every(item => {
                    const box = item.getBoundingClientRect();
                    return box.left >= edge - 1 || box.right <= edge + 1;
                });
            }""")
        expect(page.locator("#refresh-all")).to_be_hidden()
        assert all(value not in panel.inner_text() for value in (A, B, "192.0.2", STREAM))
        assert calls.count("/api/stats/playback") == 1
        assert not any("live=true" in path or "remote-state" in path or "/scan" in path for path in calls)
        remote = cards.first.get_by_role("link", name=action + ": private room A")
        assert remote.bounding_box()["height"] >= 44
        remote.focus()
        page.evaluate("renderPlayback()")
        expect(remote).to_be_focused()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        calls.clear()
        page.evaluate("""() => {
          window.originalRooms = structuredClone([state.devices, state.playStats]);
          state.playStats.room_observations.forEach(row => row.state = 'STALE');
          renderPlayback();
        }""")
        expect(cards.first).to_contain_text(stale)
        expect(panel).not_to_contain_text("Clouds")
        for state_code in ("PAUSED", "STOPPED", "UNKNOWN", "INVALID"):
            page.evaluate("""code => {
              state.playStats.room_observations.forEach(row => row.state = code);
              renderPlayback();
            }""", state_code)
            expect(panel).not_to_contain_text("private station")
            expect(panel).not_to_contain_text("Clouds")
        page.evaluate("state.playStats = null; renderPlayback()")
        expect(cards.first).to_contain_text(unconfirmed)
        expect(panel.locator("a")).to_have_count(0)
        # A newly protected radio must not keep an actionable link while
        # unrelated status badges are still in flight.
        page.evaluate("state.playStats = structuredClone(window.originalRooms[1]); renderPlayback()")
        expect(remote).to_be_visible()
        replacement.extend(page.evaluate("state.devices"))
        replacement[0]["protected"] = True
        replacement[1]["radio_device_id"] = "MISMATCH"
        with page.expect_request(server.url + "/api/devices/status-badges"):
            page.evaluate("""() => {
              window.roomsRefreshed = false;
              refreshDeviceState({ live: false }).then(() => { window.roomsRefreshed = true; });
            }""")
        try:
            expect(cards.first).to_contain_text(protected)
            expect(panel.locator("a")).to_have_count(0)
            expect(panel).not_to_contain_text("Clouds")
        finally:
            replacement.clear()
            pending.pop().fulfill(json=[])
        page.wait_for_function("window.roomsRefreshed")
        for conflict in ("b.ip_address = '::ffff:' + a.ip_address", "b.device_id = a.device_id.toLowerCase()",
                         "b.name = a.name", "state.playStats.room_observations.push(...state.playStats.room_observations)"):
            page.evaluate("""() => {
              [state.devices, state.playStats] = structuredClone(window.originalRooms);
              const [a, b] = state.devices;
              """ + conflict + """;
              renderDevices();
            }""")
            expect(panel.locator("a")).to_have_count(0)
        page.evaluate("""() => {
          [state.devices, state.playStats] = structuredClone(window.originalRooms);
          state.playStats.room_observations.forEach(row => row.artist = '<img src=x>' + 'a'.repeat(160));
          renderDevices();
        }""")
        expect(panel.locator("img")).to_have_count(0)
        expect(cards.first).to_contain_text("<img src=x>")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert "/api/stats/playback" not in calls and opened == []
        page.locator("#ui-mode-switch").select_option("standard")
        expect(page.locator("#refresh-all")).to_be_visible()
        expect(panel).to_be_visible()
        expect(remote).to_be_visible()
        expect(panel.locator("[data-guide-page=dashboard]")).to_have_count(1)
        assert not any("live=true" in path or "remote-state" in path or "/scan" in path for path in calls)
        page.locator("#ui-mode-switch").select_option("easy")
        expect(remote).to_be_visible()
        remote.press("Enter")
        expect(page).to_have_url(server.url + "/remote/" + A)
        assert opened == ["/remote/" + A] and errors == []
        browser.close()
