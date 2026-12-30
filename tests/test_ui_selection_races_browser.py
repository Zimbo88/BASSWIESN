"""A refreshed list or older settings response must not choose for the listener."""
import pytest
from playwright.sync_api import Route, expect

from test_station_entry_browser import STREAM, _open_builder, offline_stream as offline_stream
from test_ui_consistency_browser import session

pytestmark = [pytest.mark.browser, pytest.mark.integration]


def test_quick_add_selects_new_station_when_cached_slot_is_missing_from_catalogue(offline_stream):
    with session("en", "chromium") as (page, url):
        path = url + "/api/stations"
        for name in ("Alpha", "Beta"):
            assert page.request.post(path, data={"name": name, "stream_url": STREAM + "?" + name}).ok
        writes = _open_builder(page, url)
        page.evaluate("""() => showPresetReadback([
            {button:2, station_id:999, source:'LOCAL_INTERNET_RADIO'}
        ], null)""")
        page.locator("#preset-slot-grid [data-slot='2']").click()
        choice = page.locator("#preset-station-select")
        expect(choice).to_have_value("")
        page.locator("#quick-station-name").fill("Gamma")
        with page.expect_response(lambda r: r.request.method == "POST" and r.url == path) as reply:
            page.locator("#quick-station-add").click()
        assert reply.value.ok
        expect(page.locator("#quick-station-message")).to_contain_text("Gamma")
        expect(choice).to_have_value(str(reply.value.json()["id"]))
        expect(page.locator("#preset-form input[name=button]:checked")).to_have_value("2")
        assert not writes


@pytest.mark.parametrize("first", ["form", "switch"])
def test_settings_form_and_mode_switch_wait_for_each_others_readback(first):
    with session("en", "chromium") as (page, url):
        path = url + "/api/system/settings"
        page.goto(url, wait_until="networkidle")
        page.locator("#mobile-pages").select_option("system-settings")
        form = page.locator("#system-settings-form")
        save = form.locator("button[type=submit]")
        volume = form.locator("#safe-startup-volume")
        switch = page.locator("#ui-mode-switch")
        pending = []

        def capture_during_commit(route: Route):
            # Commit the edit but observe both controls before the browser
            # receives its response, without depending on network timing.
            response = route.fetch()
            pending.append((switch.is_disabled(), form.evaluate("el => el.inert")))
            route.fulfill(response=response)

        page.route(path, capture_during_commit, times=1)

        def act(control):
            if control == "form":
                volume.fill("0")
                save.click()
            else:
                switch.select_option("lab")

        with page.expect_response(lambda r: r.request.method == "POST" and r.url == path) as reply:
            act(first)
        assert reply.value.ok
        assert pending == [(True, True)]
        expect(switch).to_be_enabled()
        expect(form).to_have_js_property("inert", False)
        with page.expect_response(lambda r: r.request.method == "POST" and r.url == path) as second:
            act("switch" if first == "form" else "form")
        assert second.value.ok
        expect(switch).to_be_enabled()
        expect(form).to_have_js_property("inert", False)
        expect(switch).to_have_value("lab")
        expect(form.locator("#ui-mode-setting")).to_have_value("lab")
        expect(volume).to_have_value("0")
        stored = page.request.get(path).json()
        assert (stored["ui_mode"], stored["safe_startup_volume"]) == ("lab", 0)
