"""The main remote must stay tied to a user's choice through inventory updates."""

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from test_mobile_release import _LiveServer


pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.fixture(params=[("easy", "chromium"), ("standard", "webkit"), ("lab", "chromium")])
def remote(request):
    mode, engine = request.param
    calls, held, errors = [], [], []
    with _LiveServer() as server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": mode, "web_language": "en", "show_startup_warning": "false",
            "first_run_warning_required": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 393, "height": 852}, is_mobile=True, has_touch=True)
        page.on("pageerror", lambda error: errors.append(str(error)))

        def intercept(route):
            if not route.request.url.startswith(server.url + "/"):
                return route.abort()
            path = route.request.url.removeprefix(server.url)
            if path == "/api/devices":
                return route.fulfill(json=[
                    {"device_id": "A", "name": "Office", "ip_address": "192.0.2.42", "protected": False},
                    {"device_id": "B", "name": "Kitchen", "ip_address": "192.0.2.43", "protected": False},
                ])
            if path == "/api/stations":
                return route.fulfill(json=[{"id": 42, "name": "Rock & <b>Roll</b>"}, {"id": 78, "name": "Jazz"}])
            if path == "/api/presets/A":
                return route.fulfill(json=[
                    {"button": 1, "station_id": 42}, {"button": 2, "station_id": 78, "diverged": True},
                    {"button": 3, "station_id": 78, "location": "local:old"},
                ])
            if path == "/api/presets/A/status":
                return route.fulfill(json={"device_id": "A", "radio_observed_at": "2026-01-01T10:00:00Z",
                    "slots": [{"button": 3, "local_location": "local:old", "radio_location": "radio:other",
                               "checks": [{"id": "location", "status": "BROKEN"}]}]})
            if path.startswith(("/api/devices/A/", "/api/devices/B/")):
                calls.append((route.request.method, path))
                if path.endswith("/key"):
                    held.append(route)
                    return
                assert path.endswith("/remote-state")
                return route.fulfill(json={
                    "device_id": path.split("/")[3], "verified": True, "volume": 17, "source": "STANDBY",
                })
            return route.continue_()

        page.route("**/*", intercept)
        page.goto(server.url, wait_until="networkidle")
        page.wait_for_function('document.querySelector("#local-test-summary")?.children.length > 0')
        expect(page.locator(f"body.{mode}-mode")).to_be_visible()
        page.locator('[data-view="controls"]').click()
        expect(page.locator("#key-device-select")).to_have_value("A")
        assert not calls
        yield page, calls, held
        browser.close()
        assert not errors


def test_preset_labels_follow_remote_without_switching_preset_editor(remote):
    page, calls, held = remote
    first = page.locator('[data-key-command="PRESET_1"]')
    label = first.locator("small")
    expect(label).to_have_text("Rock & <b>Roll</b>")
    expect(first.locator("b")).to_have_count(0)
    expect(page.locator('[data-key-command="PRESET_2"] small')).to_have_text("Preset 2")
    radio = page.locator("#key-device-select")
    preset_reads = []
    page.on("request", lambda r: preset_reads.append(r.url) if "/api/presets/" in r.url else None)
    page.route("**/api/presets/B", lambda route: held.append(route))
    with page.expect_request("**/api/presets/B"):
        radio.select_option("B")
    expect(label).to_have_text("Preset 1")
    expect(first).to_be_enabled()
    held.pop().fulfill(json=[{"button": 1, "station_id": 78}])
    expect(label).to_have_text("Jazz")
    expect(first).to_have_attribute("title", "Jazz")
    expect(page.locator("#preset-device-select")).to_have_value("A")
    radio.select_option("A")
    expect(label).to_have_text("Rock & <b>Roll</b>")
    expect(first).to_be_enabled()
    assert calls == [("GET", "/api/devices/B/remote-state"), ("GET", "/api/devices/A/remote-state")]
    # A slow local lookup must not relabel A after the user returns to it.
    with page.expect_request("**/api/presets/B"):
        radio.select_option("B")
    expect(first).to_be_enabled()
    radio.select_option("A")
    held.pop().fulfill(json=[{"button": 1, "station_id": 78}])
    expect(first).to_be_enabled()
    expect(label).to_have_text("Rock & <b>Roll</b>")
    assert [url.split("/api/presets/")[1] for url in preset_reads] == ["B", "B"]


def test_refresh_replaces_stale_names_without_overwriting_editor_or_requesting_a_probe(remote):
    page, _, _ = remote
    labels = page.locator("#key-command-grid .remote-preset small")
    expect(labels.nth(2)).to_have_text("Preset 3")
    reads = []
    page.on("request", lambda r: reads.append(r.url.split("/api/")[1])
            if "/api/presets/" in r.url or "/api/stations" in r.url else None)
    page.route("**/api/stations", lambda r: r.fulfill(json=[{"id": 78, "name": "Settings"}]))
    page.route("**/api/presets/A", lambda r: r.fulfill(json=[
        {"button": 1, "station_id": 78}, {"button": 2, "station_id": 42},
        {"button": 3, "station_id": 78, "location": "local:new"},
    ]))
    page.locator("#reload-controls").click()
    expect(labels.nth(0)).to_have_text("Settings")
    expect(labels.nth(1)).to_have_text("Preset 2")
    expect(labels.nth(2)).to_have_text("Settings")
    page.evaluate("state.systemSettings.web_language='de'; applyUiPreferences()")
    expect(labels.nth(0)).to_have_text("Settings")
    assert sorted(reads) == ["presets/A", "stations"]
    assert page.evaluate("state.presets[0].station_id") == 42
    page.route("**/api/presets/B", lambda r: r.fulfill(json=[{"button": 1, "station_id": 78}]))
    page.locator("#key-device-select").select_option("B")
    expect(labels.nth(0)).to_have_text("Settings")
    page.route("**/api/stations", lambda r: r.fulfill(json=[{"id": 88, "name": "New Jazz"}]))
    page.route("**/api/presets/B", lambda r: r.fulfill(json=[{"button": 1, "station_id": 88}]))
    page.evaluate("loadAll()")
    expect(labels.nth(0)).to_have_text("New Jazz")
    expect(page.locator("#preset-device-select")).to_have_value("A")
    expect(page.locator("#key-device-select")).to_have_value("B")
    assert reads.count("presets/B") == 2
    assert not any("probe" in path or "presets/B/status" in path for path in reads)


@pytest.mark.parametrize("empty_between", [False, True])
def test_missing_room_must_not_implicitly_arm_another_remote(remote, empty_between):
    page, calls, _ = remote
    page.locator("#reload-controls").click()
    expect(page.locator("#key-volume-slider")).to_be_enabled()
    page.evaluate("""empty => {
        const remaining = state.devices.filter(r => r.device_id !== "A");
        if (empty) { state.devices = []; renderDevices(); }
        state.devices = remaining;
        renderDevices();
    }""", empty_between)
    expect(page.locator("#key-device-select")).to_have_value("B")
    expect(page.locator("#key-volume-label")).to_have_text("—")
    expect(page.locator('[data-key-command="VOLUME_UP"]')).to_be_disabled(timeout=1000)
    expect(page.locator('[data-key-command="POWER"]')).to_be_disabled()
    expect(page.locator("#controls-multiroom")).to_be_disabled()
    expect(page.locator("#key-command-status")).to_contain_text("Please refresh")
    page.evaluate('sendKeyCommand("VOLUME_UP")')
    assert calls == [("GET", "/api/devices/A/remote-state")]
    page.locator("#reload-controls").click()
    expect(page.locator("#key-volume-slider")).to_be_enabled()
    expect(page.locator('[data-key-command="POWER"]')).to_be_enabled()
    assert calls[-1] == ("GET", "/api/devices/B/remote-state")


def test_inventory_refresh_cannot_unlock_room_buttons_during_standby(remote):
    page, calls, held = remote
    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_request("**/devices/A/key"):
        page.locator('[data-key-command="POWER"]').click()
    assert held[0].request.post_data_json["confirmation"] == "YES"
    page.evaluate("renderDevices()")
    other = page.locator('#key-command-form [data-radio-value="B"]')
    locked = other.is_disabled()
    held.pop().fulfill(json={
        "device_id": "A", "verified": True, "key": "POWER", "dry_run": False, "ok": True, "status": "VERIFIED",
    })
    expect(page.locator("#key-now-playing")).to_have_text("Standby")
    expect(other).to_be_enabled()
    assert calls == [("POST", "/api/devices/A/key"), ("GET", "/api/devices/A/remote-state")]
    assert locked


def test_returning_to_an_unconfirmed_remote_keeps_refresh_advice(remote):
    page, calls, held = remote
    louder = page.locator('[data-key-command="VOLUME_UP"]')
    with page.expect_request("**/devices/A/key"):
        louder.click()
    picker = page.locator("#mobile-pages")
    picker.select_option("presets")
    held.pop().fulfill(json={
        "device_id": "A", "verified": True, "key": "VOLUME_UP", "dry_run": False, "ok": True, "status": "VERIFIED",
    })
    picker.select_option("controls")
    expect(page.locator("#reload-controls")).to_be_enabled()
    expect(louder).to_be_disabled()
    expect(page.locator("#key-command-status")).to_contain_text("Refresh state before further commands")
    assert calls == [("POST", "/api/devices/A/key")]
    page.locator("#reload-controls").click()
    expect(louder).to_be_enabled()
    assert calls == [("POST", "/api/devices/A/key"), ("GET", "/api/devices/A/remote-state")]


def test_invalid_start_volume_does_not_report_a_missing_command_or_trigger_readback(remote):
    page, calls, _ = remote
    page.locator("#key-safe-volume-enabled").check()
    page.locator("#key-safe-volume").fill("101")
    page.locator('[data-key-command="PRESET_1"]').click()
    expect(page.locator("#key-command-status")).to_contain_text("0 to 100", timeout=1500)
    expect(page.locator("#key-safe-volume")).to_be_focused()
    assert not calls


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_replacement_before_remote_module_load_requires_explicit_readback(engine):
    """A slow script must not turn a replacement device into an armed remote."""
    with _LiveServer() as server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "standard", "web_language": "en", "show_startup_warning": "false",
            "first_run_warning_required": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page()
        pending, calls, errors = [], [], []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def intercept(route):
            if not route.request.url.startswith(server.url + "/"):
                return route.abort()
            path = route.request.url.removeprefix(server.url)
            if path == "/static/js/control-state.mjs":
                pending.append(route)
                return
            if path == "/api/devices":
                return route.fulfill(json=[
                    {"device_id": "A", "name": "Office", "ip_address": "192.0.2.42"},
                    {"device_id": "B", "name": "Kitchen", "ip_address": "192.0.2.43"},
                ])
            if path.startswith(("/api/devices/A/", "/api/devices/B/")):
                calls.append((route.request.method, path))
                return route.fulfill(json={"device_id": "B", "verified": True, "volume": 0})
            return route.continue_()

        page.route("**/*", intercept)
        with page.expect_request("**/js/control-state.mjs"):
            page.goto(server.url, wait_until="domcontentloaded")
        expect(page.locator("#key-device-select")).to_have_value("A")
        page.evaluate("state.devices = state.devices.slice(1); renderDevices();")
        expect(page.locator("#key-device-select")).to_have_value("B")
        assert len(pending) == 1
        pending.pop().continue_()
        page.locator('[data-view="controls"]').click()
        expect(page.locator("#key-command-status")).to_contain_text("Please refresh")
        expect(page.locator('[data-key-command="POWER"]')).to_be_disabled()
        page.evaluate('sendKeyCommand("VOLUME_UP")')
        assert not calls
        page.locator("#reload-controls").click()
        expect(page.locator("#key-volume-label")).to_have_text("0%")
        expect(page.locator('[data-key-command="POWER"]')).to_be_enabled()
        assert calls == [("GET", "/api/devices/B/remote-state")]
        assert not errors
        browser.close()
