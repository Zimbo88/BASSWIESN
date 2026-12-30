"""Exercise both remotes using only an isolated web UI and fake receivers."""
import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration, pytest.mark.release]


@pytest.mark.parametrize("engine,language", [("chromium", "de"), ("webkit", "en")])
def test_evening_choice_is_scoped_and_never_raises_a_quiet_radio(engine, language):
    radios = [
        {"device_id": f"ROOM-{name}", "name": name, "reachable": True, "ip_address": f"192.0.2.{i}"}
        for i, name in enumerate(("A", "B"), 42)
    ]
    posts, errors = [], []
    with _LiveServer() as server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": language, "show_startup_warning": "false",
            "first_run_warning_required": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        context = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
        context.on("weberror", lambda e: errors.append(str(e.error)))

        def routes(route):
            request = route.request
            if not request.url.startswith(server.url + "/"):
                return route.abort()
            path = request.url.removeprefix(server.url)
            if path == "/api/devices":
                return route.fulfill(json=radios)
            if path == "/api/stations":
                return route.fulfill(json=[{"id": 42, "name": "Example Station"}])
            if path in {"/api/devices/health", "/api/presets/ROOM-A", "/api/presets/ROOM-B"}:
                return route.fulfill(json=[])
            if not path.startswith("/api/devices/ROOM-"):
                return route.continue_()
            identity = path.split("/")[3]
            if path.endswith("/live-reconnect"):
                return route.fulfill(json={"enabled": False})
            if path.endswith("/metadata/display"):
                return route.fulfill(json={"mode": "CUSTOM", "fields": ["station"],
                    "field_order": ["station", "clock", "title", "artist", "other"]})
            if path.endswith("/remote-state"):
                return route.fulfill(json={
                    "device_id": identity, "verified": True, "volume": 0, "source": "LOCAL_INTERNET_RADIO",
                    "play_status": "PLAY_STATE", "now_playing": {"stationName": "Example Station"},
                })
            assert request.method == "POST"
            body = request.post_data_json
            posts.append((identity, body))
            receipt = {"device_id": identity, "verified": True, "ok": True, "dry_run": False,
                       "status": "VERIFIED", "readback": {"volume": 0}, "confirmed_volume": 0}
            if isinstance(body.get("safe_volume"), dict):
                receipt["volume_ceiling"] = body["safe_volume"]["ceiling"]
            if path.endswith("/key"):
                return route.fulfill(json={**receipt, "key": body["key"]})
            assert path.endswith("/stations/42/play")
            return route.fulfill(json={**receipt, "station_id": 42})

        context.route("**/*", routes)
        main = context.new_page()
        main.goto(server.url, wait_until="networkidle")
        main.locator('[data-view="controls"]').click()
        limit = main.locator("#key-safe-volume-field-ceiling")
        expect(limit).to_be_visible()
        expect(limit).to_have_value("")
        expect(limit.locator("..")).to_contain_text("Abendlimit" if language == "de" else "Evening limit")
        limit.select_option("4")
        assert not posts
        main.locator('[data-key-command="PRESET_1"]').click()
        expect(main.locator("#key-volume-label")).to_have_text("0%")
        assert posts[-1][1]["safe_volume"] == {"ceiling": 4}
        main.locator("#key-device-select").select_option("ROOM-B")
        expect(limit).to_have_value("")
        main.locator('[data-key-command="PRESET_1"]').click()
        expect(main.locator('[data-key-command="PRESET_1"]')).to_be_enabled()
        assert posts[-1][0] == "ROOM-B" and "safe_volume" not in posts[-1][1]
        main.locator("#key-device-select").select_option("ROOM-A")
        expect(limit).to_have_value("4")
        other = context.new_page()
        other.goto(server.url + "/remote/ROOM-A", wait_until="networkidle")
        compact = other.locator("#remote-safe-start-field-ceiling")
        expect(compact).to_have_value("4")
        compact.select_option("0")
        expect(limit).to_have_value("0")
        other.locator("#remote-play-station").click()
        expect(other.locator("#remote-play-station")).to_be_enabled()
        assert posts[-1] == ("ROOM-A", {"dry_run": False, "safe_volume": {"ceiling": 0}})
        expect(other.locator("#remote-volume-label")).to_have_text("0%")
        # A manual value belongs to the chosen room, never to the next
        # selection in the same form. In particular zero is not "empty".
        exact = main.locator("#key-safe-volume")
        main.locator("#key-safe-volume-enabled").check()
        default = exact.input_value()
        chosen = "0" if default != "0" else "1"
        exact.fill(chosen)
        main.locator("#key-device-select").select_option("ROOM-B")
        expect(exact).to_have_value(default)
        main.locator("#key-device-select").select_option("ROOM-A")
        expect(exact).to_have_value(chosen)
        main.locator('[data-view="stations"]').click()
        station_volume = main.locator("#station-play-safe-volume")
        station_volume.fill("3")
        main.locator("#station-play-device").select_option("ROOM-B")
        expect(station_volume).to_have_value("")
        assert len(posts) == 3
        assert other.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors
        browser.close()
