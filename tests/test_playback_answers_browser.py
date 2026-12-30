"""Both remote views and the station form under delayed, local-only replies."""

import re

import pytest
from playwright.sync_api import expect

from test_ui_consistency_browser import session


pytestmark = [pytest.mark.browser, pytest.mark.integration]


def catalogue(page, url):
    radios = [
        {"device_id": "A", "name": "Room A", "ip_address": "192.0.2.41", "reachable": True},
        {"device_id": "B", "name": "Room B", "ip_address": "192.0.2.42", "reachable": True},
    ]
    stations = [
        {"id": i, "name": name, "stream_url": f"https://example.invalid/{i}.mp3",
         "provider": "LOCAL_INTERNET_RADIO", "is_direct_audio": True, "catalog_revision": f"v{i}"}
        for i, name in [(7, "Radio One"), (8, "Radio Two"), (9, "Radio One")]
    ]
    page.route(url + "/api/devices", lambda route: route.fulfill(json=radios))
    page.route(url + "/api/stations", lambda route: route.fulfill(json=stations))
    page.route(url + "/api/stations/*/artwork/image", lambda route: route.fulfill(status=404))


def open_catalogue(page, url):
    # A quiet network can occur before the final station render or only long
    # after it. Use the same startup completion marker as the remote tests.
    page.goto(url, wait_until="domcontentloaded")
    page.wait_for_function('document.querySelector("#local-test-summary")?.children.length > 0')
    expect(page.locator('#station-play-select option[value="7"]')).to_have_count(1)
    page.set_default_timeout(6000)


@pytest.mark.parametrize("language,engine", [("en", "webkit"), ("de", "chromium")])
def test_invalid_source_takes_priority_over_stop_in_both_remotes(language, engine):
    with session(language, engine) as (page, url):
        catalogue(page, url)
        observation = {"device_id": "A", "verified": True, "volume": 17,
                       "play_status": "STOP_STATE", "source": "INVALID_SOURCE"}
        page.route(url + "/api/devices/A/remote-state", lambda route: route.fulfill(json=observation))
        page.route(url + "/api/presets/A", lambda route: route.fulfill(json=[]))
        page.route(url + "/api/devices/A/live-reconnect", lambda route: route.fulfill(json={"enabled": False}))
        page.route(url + "/api/devices/A/metadata/display", lambda route: route.fulfill(json={}))
        open_catalogue(page, url)
        page.locator("#mobile-pages").select_option("controls")
        page.locator("#key-device-select").select_option("A")
        page.locator("#reload-controls").click()
        expected = "Quelle nicht verfügbar" if language == "de" else "Source unavailable"
        expect(page.locator("#key-now-playing")).to_contain_text(expected)
        page.goto(url + "/remote/A", wait_until="domcontentloaded")
        expect(page.locator("#remote-play-status")).to_have_text(expected)
        observation.update(source="LOCAL_INTERNET_RADIO")
        page.locator("#remote-refresh").click()
        expect(page.locator("#remote-play-status")).to_have_text("Gestoppt" if language == "de" else "Stopped")


@pytest.mark.parametrize("language,engine", [("en", "webkit"), ("de", "chromium")])
def test_changed_station_drops_late_feedback_even_after_reselection(language, engine):
    with session(language, engine) as (page, url):
        catalogue(page, url)
        held = []
        page.route(url + "/api/devices/*/stations/*/play", lambda route: held.append(route))
        page.on("dialog", lambda dialog: dialog.accept())
        open_catalogue(page, url)
        page.locator("#mobile-pages").select_option("stations")
        room = page.locator("#station-play-device")
        room.select_option("A")
        station = page.locator("#station-play-select")
        station.select_option("7")
        form = page.locator("#station-play-form")
        form.locator('input[name="dry_run"]').uncheck()
        output = page.locator("#station-play-output")
        result = {"device_id": "A", "station_id": 7, "ok": True, "verified": True,
                  "dry_run": False, "status": "VERIFIED"}

        def start():
            with page.expect_request(url + "/api/devices/A/stations/7/play"):
                form.locator('button[type="submit"]').click()
            assert len(held) == 1

        start()
        station.select_option("8")
        before = output.text_content()
        held.pop().fulfill(json=result)
        page.wait_for_function("pendingStationActions.size === 0")
        assert output.text_content() == before
        station.select_option("7")
        start()
        station.select_option("8")
        station.select_option("7")
        before = output.text_content()
        held.pop().fulfill(status=502, json={})
        page.wait_for_function("pendingStationActions.size === 0")
        assert output.text_content() == before
        start()
        held.pop().fulfill(json=result)
        page.wait_for_function("pendingStationActions.size === 0")
        expect(output).to_contain_text("Room A")
        expect(output).to_contain_text("Radio One")
        expect(output).not_to_contain_text("station_id")
        expect(page.locator("#station-play-details")).to_be_hidden()
        station.select_option("8")
        expect(output).not_to_contain_text("Radio One")
        expect(page.locator("#station-play-data")).to_be_empty()
        station.select_option("7")
        start()
        held.pop().fulfill(json={**result, "device_id": "B", "station_id": 8})
        page.wait_for_function("pendingStationActions.size === 0")
        expect(output).to_contain_text("nicht bestätigt" if language == "de" else "not confirmed")
        expect(page.locator("#station-play-data")).to_be_empty()
        station.select_option("8")
        # A table button starts its own row, not the station selected above.
        with page.expect_request(url + "/api/devices/A/stations/7/play"):
            page.locator('[data-play-station="7"]').click()
        held.pop().fulfill(json=result)
        page.wait_for_function("pendingStationActions.size === 0")
        expect(output).to_contain_text("Room A")
        expect(output).to_contain_text("Radio One")
        expect(output).not_to_contain_text("Radio Two")
        room.select_option("B")
        expect(output).not_to_contain_text("Room A")
        assert not held


@pytest.mark.parametrize("engine", ["webkit", "chromium"])
def test_more_menu_preserves_lab_options_but_new_room_or_station_clears_them(engine):
    with session("en", engine, width=1440) as (page, url):
        catalogue(page, url)
        open_catalogue(page, url)
        page.locator("#ui-mode-switch").select_option("lab")
        page.locator('[data-view="stations"]').click()
        page.locator("#station-play-device").select_option("A")
        page.locator("#station-play-select").select_option("7")
        toggle = page.locator("#station-play-form summary").filter(has_text="Tune this start")
        toggle.click()
        timing = page.locator("#station-timing")
        metadata = page.locator("#station-metadata")
        timing.select_option("patient")
        metadata.select_option("IGNORE")
        menu = page.locator(".advanced-nav > summary")
        menu.click()
        expect(page.locator("body")).to_have_class(re.compile(r"\bnav-menu-open\b"))
        menu.click()
        expect(timing).to_have_value("patient")
        expect(metadata).to_have_value("IGNORE")
        # A rebuilt catalogue with unchanged IDs and revisions is the same selection.
        page.evaluate("state.stations = state.stations.slice(); renderStations(); renderDevices()")
        expect(timing).to_have_value("patient")
        expect(metadata).to_have_value("IGNORE")
        page.locator("#station-play-device").select_option("B")
        expect(timing).to_have_value("default")
        expect(metadata).to_have_value("default")
        reserve = page.locator("#station-reserve")
        reserve.select_option("9")
        together = page.locator("#station-offer-both")
        together.check()
        menu.click()
        menu.click()
        expect(reserve).to_have_value("9")
        expect(together).to_be_checked()
        page.locator("#station-play-select").select_option("8")
        expect(reserve).to_have_value("")
        expect(together).not_to_be_checked()


@pytest.mark.parametrize("language,engine", [("en", "webkit"), ("de", "chromium")])
def test_preview_is_explicit_lab_only_and_does_not_start_playback(language, engine):
    with session(language, engine) as (page, url):
        catalogue(page, url)
        calls = []

        def capture(route):
            calls.append(route.request.post_data_json)
            route.fulfill(json={"device_id": "A", "dry_run": True, "xml": "<ContentItem/>"})

        page.route(url + "/api/devices/*/stations/*/play", capture)
        open_catalogue(page, url)
        page.locator("#mobile-pages").select_option("stations")
        form = page.locator("#station-play-form")
        preview = form.locator('[name="dry_run"]')
        submit = form.locator('[type="submit"]')
        direct = "Am Radio abspielen" if language == "de" else "Play on radio"
        expect(preview).to_be_hidden()
        expect(submit).to_have_text(direct)
        page.locator("#ui-mode-switch").select_option("lab")
        preview.check()
        expect(submit).to_have_text("Vorschau anzeigen" if language == "de" else "Show preview")
        expect(page.locator('[data-play-station="7"]')).to_have_text("Vorschau" if language == "de" else "Preview")
        submit.click()
        expect(page.locator("#station-play-output")).to_contain_text("Radio One")
        expect(page.locator("#station-play-output")).not_to_contain_text("<ContentItem")
        expect(page.locator("#station-play-data")).not_to_be_visible()
        page.locator("#station-play-details summary").click()
        expect(page.locator("#station-play-data")).to_contain_text("<ContentItem")
        page.locator("#ui-mode-switch").select_option("standard")
        expect(preview).not_to_be_checked()
        expect(submit).to_have_text(direct)
        expect(page.locator("#station-play-data")).to_be_empty()
        assert len(calls) == 1 and calls[0]["dry_run"] is True
