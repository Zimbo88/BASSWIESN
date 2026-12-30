"""Use the real dashboard code on loopback; no physical devices or live probes."""

import pytest
from playwright.sync_api import expect

from test_ui_consistency_browser import session

pytestmark = [pytest.mark.browser, pytest.mark.integration]

OLD = {"id": 41, "name": "Office", "stream_url": "https://example.invalid/a"}
NEW = {"id": 42, "name": "Studio", "stream_url": "https://example.invalid/b"}


@pytest.mark.parametrize("engine,language", [("chromium", "de"), ("webkit", "en")])
def test_station_refresh_is_scoped_preserves_edits_and_distinguishes_empty(engine, language):
    with session(language, engine) as (page, url):
        body, status = [OLD], 200
        page.route(url + "/api/stations", lambda r: r.fulfill(json=body, status=status))
        page.route(url + "/api/stations/*/artwork/image", lambda r: r.fulfill(status=404))
        page.goto(url, wait_until="networkidle")
        page.locator("#mobile-pages").select_option("stations")
        button = page.locator("#reload-stations")
        table = page.locator("#stations-table")
        expect(table).to_contain_text("Office")
        page.locator("#profile-slot-2").select_option("41", force=True)
        page.locator("#scenario-station").select_option("41", force=True)
        calls = []
        page.on("request", lambda r: calls.append(r.url[len(url):])
                if r.url.startswith(url + "/api/") and not r.url.endswith("/artwork/image") else None)
        for body, status in (({}, 503), ({"invalid": True}, 200), ([None], 200)):
            calls.clear()
            button.click()
            expect(button).to_be_enabled()
            assert calls == ["/api/stations"]
            expect(table).to_contain_text("Office")
            expect(page.locator("#station-refresh-warning")).to_be_visible()
            expect(page.locator("#app-toast.error")).to_be_visible()
            assert page.locator("#profile-slot-2").input_value() == "41"

        body = [OLD, NEW]
        button.click()
        expect(table).to_contain_text("Studio")
        expect(page.locator("#station-refresh-warning")).to_be_hidden()
        assert page.locator("#profile-slot-2").input_value() == "41"
        assert page.locator("#scenario-station").input_value() == "41"
        body = []
        button.click()
        expect(table.locator("[data-play-station]")).to_have_count(0)
        expect(page.locator("#app-toast.ok")).to_be_visible()
        assert page.locator("#profile-slot-2").input_value() == ""
        assert page.locator("#scenario-station").input_value() == ""


def test_global_refresh_reports_partial_failure_and_keeps_stations():
    with session("de", "chromium") as (page, url):
        status = 200
        page.route(url + "/api/stations", lambda r: r.fulfill(status=status, json=[OLD]))
        page.goto(url, wait_until="networkidle")
        status = 503
        page.evaluate("refreshAll()")
        expect(page.locator("#stations-table")).to_contain_text("Office")
        expect(page.locator("#app-toast.error")).to_be_visible()
        expect(page.locator("#app-toast")).not_to_contain_text("Daten wurden aktualisiert.")
        status = 200
        page.evaluate("refreshAll()")
        expect(page.locator("#app-toast.ok")).to_be_visible()
        expect(page.locator("#station-refresh-warning")).to_be_hidden()


def test_refresh_target_determines_requests_and_does_not_repeat_live_inventory():
    with session("en", "chromium") as (page, url):
        page.route(url + "/api/devices?live=true", lambda r: r.fulfill(json=[]))
        page.goto(url, wait_until="networkidle")
        calls = []
        page.on("request", lambda r: calls.append(r.url[len(url):]) if r.url.startswith(url + "/api/") else None)
        for button, expected in {
            "reload-devices": {"/api/devices?live=true", "/api/devices/status-badges", "/api/devices/health",
                               "/api/devices/ui-capabilities", "/api/devices/live-comparison"},
            "reload-features": {"/api/features/status"},
            "reload-telemetry": {"/api/telemetry", "/api/telemetry/summary",
                                 "/api/diagnostics/telemetry/summary?range=1h", "/api/diagnostics/emulation-gaps"},
            "reload-schedules": {"/api/schedules"},
        }.items():
            calls.clear()
            page.evaluate("""id => {
                document.querySelector("#telemetry-range").value = "1h";
                return refreshAll({currentTarget:document.getElementById(id)});
            }""", button)
            assert sorted(calls) == sorted(expected)
            expect(page.locator("#app-toast.ok")).to_be_visible()


def test_empty_inventory_survives_an_unknown_interval_and_recovers():
    with session("en", "chromium") as (page, url):
        body = []
        page.route(url + "/api/devices", lambda r: r.fulfill(json=body))
        page.goto(url, wait_until="networkidle")
        hero = page.locator("#dashboard-rooms")
        setup = hero.locator('.room-hero [data-view-jump="setup"]')
        expect(setup).to_have_count(1)
        expect(hero).to_have_js_property("hidden", False)
        body = [None]
        page.evaluate("loadAll()")
        expect(hero).to_have_js_property("hidden", True)
        for panel in ("devices-table", "dashboard-devices", "devices-cards", "device-readiness"):
            expect(page.locator(f"#{panel}")).to_contain_text("Radio list unavailable")
        body = []
        assert page.evaluate("loadAll()") is True
        expect(hero).to_have_js_property("hidden", False)
        expect(setup).to_have_count(1)
        expect(page.locator("#devices-table")).not_to_contain_text("unavailable")


def test_invalid_optional_badges_cannot_leave_controls_for_the_previous_inventory():
    with session("en", "chromium") as (page, url):
        devices = [{"device_id": "A", "name": "Office", "ip_address": "192.0.2.41"}]
        page.route(url + "/api/devices", lambda r: r.fulfill(json=devices))
        page.goto(url, wait_until="networkidle")
        options = page.locator("#preset-device-select option[value=A]")
        expect(options).to_have_count(1)
        devices.append(dict(devices[0], device_id="B", name="Studio", ip_address="192.0.2.42"))
        devices[0]["protected"] = True
        page.route(url + "/api/devices/status-badges", lambda r: r.fulfill(json=[None]))
        assert page.evaluate("refreshDeviceState({live:false})") is False
        expect(options).to_have_count(0)
        expect(page.locator("#preset-device-select option[value=B]")).to_have_count(1)
        expect(page.locator("#device-refresh-warning")).to_have_js_property("hidden", False)


def test_slow_boot_cannot_replace_newer_devices_or_stations():
    with session("en", "chromium") as (page, url):
        held = []
        device = {"device_id": "A", "name": "Room A", "ip_address": "192.0.2.41"}
        page.route(url + "/api/devices", lambda r: held.append(r) if not held
                   else r.fulfill(json=[dict(device, protected=True)]))
        page.route(url + "/api/stations", lambda r: r.fulfill(json=[NEW]))
        with page.expect_request(url + "/api/devices"):
            page.goto(url, wait_until="domcontentloaded")
        try:
            page.evaluate("refreshDeviceState({live:false})")
            page.evaluate("refreshStations()")
            page.route(url + "/api/stations", lambda r: r.fulfill(json=[OLD]))
        finally:
            held.pop().fulfill(json=[device])
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        assert page.evaluate("state.devices[0].protected") is True
        expect(page.locator("#stations-table")).to_contain_text("Studio")


def test_latest_station_request_wins_even_if_previous_read_finishes_last():
    with session("en", "chromium") as (page, url):
        page.goto(url, wait_until="networkidle")
        held = []
        page.route(url + "/api/stations", lambda r: held.append(r) if not held else r.fulfill(json=[NEW]))
        with page.expect_request(url + "/api/stations"):
            page.evaluate("() => {window.firstLoad = loadAll()}")
        try:
            page.evaluate("refreshStations()")
        finally:
            held.pop().fulfill(json=[OLD])
        # A newer focused refresh has ownership of the notification too.
        assert page.evaluate("window.firstLoad") is None
        expect(page.locator("#stations-table")).to_contain_text("Studio")
