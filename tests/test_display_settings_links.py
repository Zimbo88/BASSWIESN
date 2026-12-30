"""A remote link may select a stored room but never authorize a probe or write."""

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.fixture
def display_browser(request):
    with _LiveServer() as server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": "en", "show_startup_warning": "false",
            "first_run_warning_required": "false",
        }).raise_for_status()
        browser = getattr(pw, request.param).launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        probes, writes, errors = [], [], []
        page.on("pageerror", lambda error: errors.append(str(error)))
        devices = [
            {"device_id": "FIRST", "name": "First", "model": "SoundTouch 20"},
            {"device_id": "ROOM+2", "name": "Second", "model": "SoundTouch 30"},
            {"device_id": "HIDDEN", "protected": True, "name": "Protected"},
            {"device_id": "ST10", "model": "SoundTouch 10", "name": "No display"},
        ]

        def route(r):
            url = r.request.url
            if not url.startswith(server.url + "/"):
                return r.abort()
            if r.request.method != "GET" and "/api/devices/" in url:
                writes.append(url)
                return r.abort()
            if url.endswith("/api/devices"):
                return r.fulfill(json=devices)
            if url.endswith("/api/devices/ui-capabilities"):
                return r.fulfill(json=[{"device_id": "ROOM+2", "features": {"clockDisplay": True}}])
            if "/settings?probe=true" in url:
                probes.append(url)
                return r.fulfill(json={"device_id": "ROOM+2", "current": {
                    "clockDisplay": True, "clockConfig": {"brightnessLevel": "0"},
                }})
            return r.continue_()

        page.route("**/*", route)
        yield page, server.url, probes
        assert errors == writes == []
        browser.close()


@pytest.mark.parametrize("display_browser", ["chromium", "webkit"], indirect=True)
def test_standby_settings_link_selects_without_probing_and_requires_reload(display_browser):
    page, url, probes = display_browser
    page.goto(url + "/#device-settings=ROOM%2B2")
    expect(page.locator("#view-device-settings")).to_be_visible()
    select = page.locator("#settings-device-select")
    expect(select).to_have_value("ROOM+2")
    expect(page.locator("#settings-display-link")).to_have_attribute("href", "/remote/ROOM%2B2#remote-display-panel")
    clock = page.locator('#device-settings-form [name="clockDisplay"]')
    brightness = page.locator('#device-settings-form [name="brightnessLevel"]')
    expect(clock).to_be_disabled()
    expect(brightness).to_be_disabled()
    expect(page.locator("#device-settings-apply")).to_be_disabled()
    assert probes == []
    page.locator("#reload-device-settings").click()
    expect(clock).to_have_value("true")
    expect(brightness).to_have_value("0")
    assert probes == [url + "/api/devices/ROOM%2B2/settings?probe=true"]

    # A refresh must not silently retarget the room from the link.
    page.evaluate("""() => {
      state.devices = state.devices.filter(d => d.device_id !== 'ROOM+2');
      renderDevices(); renderDevices();
    }""")
    expect(select).to_have_value("")
    expect(page.locator("#settings-display-link")).not_to_have_attribute("href", "/remote/FIRST#remote-display-panel")
    expect(page.locator("#settings-display-link")).to_be_hidden()
    expect(page.locator("#device-settings-apply")).to_be_disabled()
    assert len(probes) == 1


@pytest.mark.parametrize("display_browser", ["chromium"], indirect=True)
@pytest.mark.parametrize("target", ["MISSING", "HIDDEN", "ST10", "%XX"])
def test_unusable_display_target_does_not_fall_back_to_first_room(display_browser, target):
    page, url, probes = display_browser
    page.goto(url + "/#device-settings=" + target)
    expect(page.locator("#view-device-settings")).to_be_visible()
    expect(page.locator("#settings-device-select")).to_have_value("")
    expect(page.locator("#reload-device-settings")).to_be_disabled()
    expect(page.locator("#settings-display-link")).to_be_hidden()
    expect(page.locator("#device-settings-dirty")).to_contain_text(
        "no display" if target == "ST10" else "unavailable or protected",
    )
    page.evaluate("""() => {
      document.getElementById('key-device-select').value = 'ST10';
      syncRadioEntryLinks();
    }""")
    assert page.locator("#controls-display-link").get_attribute("href") is None
    assert page.locator("#controls-remote-link").get_attribute("href") == "/remote/ST10"
    assert probes == []


@pytest.mark.parametrize("display_browser", ["chromium"], indirect=True)
def test_health_clock_explains_block_without_a_second_clock_or_wrong_room(display_browser):
    page, url, probes = display_browser
    page.goto(url + "/")
    page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
    status = page.locator("#clock-metadata-status")
    for evidence, note in [
        ({"state": "patched"}, "display patch"),
        ({"state": "unavailable"}, "no display"),
        ({"source": "invalid"}, "not confirmed"),
    ]:
        page.evaluate("""evidence => {
          document.getElementById('health-device-select').value = 'ROOM+2';
          state.researchHealth = {deviceId:'ROOM+2', clock:{
            managed_by_display_layout:true, display_evidence:evidence
          }};
          renderResearchHealth();
          document.getElementById('clock-metadata-form').dispatchEvent(new Event('submit',{cancelable:true}));
        }""", evidence)
        expect(status).to_contain_text(note)
        expect(page.locator("#clock-metadata-enabled")).to_be_disabled()
        if evidence.get("state") == "unavailable":
            expect(status.locator("a")).to_have_count(0)
        else:
            expect(status.locator("a")).to_have_attribute("href", "/remote/ROOM%2B2#remote-display-panel")
    assert probes == []
