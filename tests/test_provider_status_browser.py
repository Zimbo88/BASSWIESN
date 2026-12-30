"""Provider observations are bound to one explicit read in one room."""

import pytest
from playwright.sync_api import expect

from test_ui_consistency_browser import session

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("language,engine", [("de", "chromium"), ("en", "webkit")])
def test_provider_read_is_bound_to_the_room_and_request(language, engine):
    with session(language, engine) as (page, url):
        page.set_default_timeout(7000)
        devices = [
            {"device_id": "A", "name": "Room A", "ip_address": "192.0.2.41"},
            {"device_id": "B", "name": "Room B", "ip_address": "192.0.2.42"},
        ]
        page.route(url + "/api/devices", lambda route: route.fulfill(json=devices))
        # Deliberately ignore abort, as if parsing began before the room changed.
        page.add_init_script("""
          window.reads = [];
          const realFetch = window.fetch.bind(window);
          window.fetch = (input, options) => {
            const path = new URL(input.url || input, location.href).pathname;
            if (!path.endsWith('/provider-status')) return realFetch(input, options);
            return new Promise((resolve, reject) => {
              reads.push({path, fail: () => reject(new Error("Late error")),
                complete: (id, value) => resolve(new Response(JSON.stringify({
                  device_id: id, runtime_state: {room: id, marker: value}, providers: [
                    {name:'SPOTIFY', service_available:true, source_available:false, ready:false},
                    {name:'TUNEIN', service_available:null, source_available:null, ready:null}
                  ]}), {headers: {'Content-Type': 'application/json'}}))});
            });
          };
        """)
        # Background UI requests may still be in flight when the selected
        # room is ready. Wait for the app, not an unrelated idle window.
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        page.locator("#ui-mode-switch").select_option("lab")
        page.locator("#mobile-pages").select_option("telemetry")
        room = page.locator("#telemetry-device-select")
        expect(room).to_have_value("A")
        load = page.locator("#provider-status-load")
        grid = page.locator("#provider-status-grid")
        message = page.locator("#provider-status-message")
        runtime = page.locator("#runtime-state-output")
        expect(load).to_be_enabled()
        assert page.evaluate("reads.length") == 0
        load.click()
        expect(load).to_be_disabled()
        room.select_option("B")
        load.click()
        room.select_option("A")
        load.click()
        page.wait_for_function("reads.length === 3")
        assert page.evaluate("reads.map(r=>r.path)") == [
            f"/api/devices/{device}/provider-status" for device in "ABA"
        ]
        page.evaluate("reads[2].complete('A', 'current')")
        expect(grid.locator("article").first).to_contain_text(
            "Dienst verfügbar: Ja" if language == "de" else "Service available: Yes")
        expect(grid.locator("article").first).to_contain_text(
            "Quelle bereit: Nein" if language == "de" else "Source ready: No")
        expect(grid.locator("article").last).to_contain_text("Unbekannt" if language == "de" else "Unknown")
        page.evaluate("reads[0].complete('A', 'obsolete')")
        page.evaluate("reads[1].fail()")
        expect(message).to_contain_text("Room A")
        expect(runtime).to_contain_text("current")
        room.select_option("B")
        expect(grid).to_be_empty()
        expect(runtime).not_to_contain_text("current")
        load.click()
        page.wait_for_function("reads.length === 4")
        page.evaluate("reads[3].complete('A', 'wrong room')")
        expect(message).to_contain_text("Keine passende" if language == "de" else "No matching")
        expect(grid).to_be_empty()
        load.click()
        page.wait_for_function("reads.length === 5")
        page.evaluate("reads[4].complete('B', 'valid')")
        expect(runtime).to_contain_text("valid")
        # A late language change is not a request for fresh radio data.
        page.evaluate("""lang => {
            state.systemSettings.web_language = lang;
            BasswiesnI18n.setLanguage(lang);
            document.documentElement.lang = lang;
        }""", "en" if language == "de" else "de")
        expect(grid.locator("article").first).to_contain_text(
            "Service available: Yes" if language == "de" else "Dienst verfügbar: Ja")
        expect(runtime).to_contain_text("valid")
        assert page.evaluate("reads.length") == 5
        devices.pop()
        page.evaluate("state.devices = state.devices.slice(0, 1); renderDevices()")
        expect(grid).to_be_empty()
        expect(runtime).not_to_contain_text("valid")
        assert page.evaluate("reads.length") == 5
