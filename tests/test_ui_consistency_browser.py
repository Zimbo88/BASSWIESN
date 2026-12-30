"""Read the same service, navigation and preset states a person sees, offline."""
from contextlib import contextmanager

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration, pytest.mark.release]


@contextmanager
def session(lang, engine, width=390):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "standard", "web_language": lang,
            "first_run_warning_required": "false", "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=True, has_touch=True)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route("**/*", lambda route: route.continue_()
                   if route.request.url.startswith(server.url + "/") else route.abort())
        try:
            yield page, server.url
            assert not errors
        finally:
            browser.close()


@pytest.mark.parametrize("lang,engine", [("en", "webkit"), ("de", "chromium")])
def test_service_status_separates_offline_from_lost_or_invalid_observations(lang, engine):
    with session(lang, engine) as (page, url):
        status = {"cloud": {"online": False}, "debug": {"online": False}}
        reports = []
        page.route(url + "/api/system/service-health", lambda r: r.fulfill(json=status) if status else r.abort())

        def record(route):
            reports.append(route.request.post_data_json["service"])
            route.fulfill(json={})

        page.route(url + "/api/setup/wizard/service-status", record)
        page.goto(url, wait_until="networkidle")
        cloud = page.locator("#cloud-summary")
        debug = page.locator("#debug-summary")
        expect(cloud).to_have_text("Offline")
        assert sorted(reports) == ["cloud", "debug"]
        status["cloud"]["online"] = status["debug"]["online"] = True
        page.evaluate("window.healthProbe = refreshServiceStatus()")
        expect(cloud).to_have_text("Online")
        expect(debug).to_have_text("Online")
        page.wait_for_load_state("networkidle")
        assert len(reports) == 4
        for observation in ({"cloud": {"online": "false"}}, {}):
            status.clear()
            status.update(observation)
            page.evaluate("window.healthProbe = refreshServiceStatus().catch(() => {})")
            for title in (cloud, debug):
                expect(title).to_have_text("Unbekannt" if lang == "de" else "Unknown")
            assert len(reports) == 4
        expect(page.locator("#system-health")).not_to_contain_text('"valid":')


def test_slow_catalog_does_not_leave_the_saved_language_or_mode_waiting():
    with session("it", "chromium") as (page, url):
        requests = []
        page.route(url + "/api/stations", lambda r: requests.append(r))
        with page.expect_request(url + "/api/stations"):
            page.goto(url, wait_until="domcontentloaded")
        try:
            expect(page.locator("html")).to_have_attribute("lang", "it", timeout=1500)
            expect(page.locator("#ui-mode-switch")).to_have_value("standard")
            expect(page.locator("#mobile-pages option[value=features]")).to_have_text("Funzioni")
        finally:
            if requests:
                requests.pop().fulfill(json=[])


def test_feature_links_obey_current_mode_and_recovery_only_navigates_once():
    with session("en", "chromium") as (page, url):
        page.goto(url, wait_until="networkidle")
        picker = page.locator("#mobile-pages")
        picker.select_option("features")
        active = page.locator("#feature-status-groups")
        expect(active.locator(".feature-card").first).to_be_visible()
        assert not active.locator("[data-feature-view]").evaluate_all("""buttons => buttons.some(button =>
          !Array.from(document.querySelector('#mobile-pages').options).some(o=>o.value===button.dataset.featureView))""")
        # DLNA can open the shared library in Standard. The local queue and
        # other experimental media tools must not inherit that permission.
        expect(active.locator("[data-feature-view='media']")).to_have_count(1)
        expect(active.locator(".feature-card").filter(has_text="DLNA").locator("[data-feature-view='media']")).to_be_visible()
        expect(active).to_contain_text("LAB mode")
        page.locator("#ui-mode-switch").select_option("lab")
        expect(active.locator("[data-feature-view='media']").first).to_be_visible()
        active.locator("[data-feature-view='media']").first.click()
        expect(page.locator("#view-media")).to_be_visible()
        picker.select_option("backup")
        page.evaluate("""() => {
            window.setupNavigations=0;
            document.querySelector('.nav-button[data-view=setup]').addEventListener('click',()=>window.setupNavigations++);
        }""")
        page.locator('[data-view-jump="setup"]').last.click()
        expect(page.locator("#view-setup")).to_be_visible()
        assert page.evaluate("setupNavigations") == 1


def test_language_does_not_change_station_or_device_and_slot_must_match():
    with session("de", "chromium") as (page, url):
        page.goto(url, wait_until="networkidle")
        page.locator("#mobile-pages").select_option("presets")
        page.evaluate("""() => {
            state.devices=[{device_id:"A", name:"Settings", ip_address:"192.0.2.41"}];
            state.stations=[{id:7, name:"Settings", stream_url:"https://example.invalid"}];
            renderDevices();
            renderStations();
            showPresetReadback([{button:1,station_id:7,source:"LOCAL_INTERNET_RADIO"}],null);
            translateCoreUi();
        }""")
        expect(page.locator("#stations-table td").first).to_have_text("Settings")
        expect(page.locator(".device-card header strong").first).to_have_text("Settings")
        expect(page.locator("[data-slot='1'] strong")).to_have_text("Settings")
        expect(page.locator("[data-slot='2']")).to_contain_text("Kein Vergleich")
        page.route(url + "/api/presets/A/1", lambda r: r.fulfill(json={
            "device_id": "A", "button": 2, "verified": True, "dry_run": False, "radio_slot": {"button": 2},
        }))
        page.locator('#preset-form button[type="submit"]').click()
        expect(page.locator("#preset-result")).to_contain_text("nicht bestätigt")


def test_changed_evening_limit_during_station_confirmation_requires_new_consent():
    with session("en", "chromium") as (page, url):
        requests = []

        def capture(route):
            requests.append(route.request.post_data_json)
            route.fulfill(json={"verified": False})

        page.route(url + "/api/devices/A/stations/7/play", capture)
        page.goto(url, wait_until="networkidle")
        page.locator("#ui-mode-switch").select_option("lab")
        expect(page.locator("#mobile-pages option[value=lab]")).to_have_count(1)
        page.evaluate("""async () => {
            const select=document.querySelector('#station-play-device');
            select.replaceChildren(new Option("Kitchen", "A"));
            window.confirm=()=>{localStorage.setItem("basswiesn:evening-limit:A","1"); return true;};
            await playStation(7,false);
        }""")
        assert requests == []
        expect(page.locator("#app-toast")).to_contain_text("volume limit changed")
        page.evaluate("playStation(7,false)")
        assert len(requests) == 1 and requests[0]["safe_volume"] == {"ceiling":1}


def test_mode_switch_requires_ack_and_reverts_to_previous_mode():
    with session("en", "webkit") as (page, url):
        page.goto(url, wait_until="networkidle")
        switch = page.locator("#ui-mode-switch")
        page.route(url + "/api/system/settings", lambda r: r.fulfill(json={"ui_mode":"easy"}))
        switch.select_option("lab")
        expect(switch).to_have_value("standard", timeout=2500)
        expect(switch).to_be_enabled()
        expect(page.locator("html")).to_have_attribute("lang", "en")
        assert not page.locator("#mobile-pages option[value='lab']").count()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_upload_requires_catalog_readback_without_playback_or_duplicate(engine):
    with session("en", engine) as (page, url):
        page.goto(url, wait_until="networkidle")
        page.locator("#mobile-pages").select_option("stations")
        form = page.locator("#station-upload-form")
        output = page.locator("#station-upload-status")
        calls, catalog = [], []
        page.route(url + "/api/stations", lambda r: r.fulfill(json=catalog))

        def capture(route):
            calls.append(route.request.url)
            route.fulfill(status=415 if i == 0 else 200, json={} if i < 2 else station)

        page.route(url + "/api/stations/upload?*", capture)
        station = {"id": 8, "name": "Mix", "stream_url": "https://example.invalid/mix.mp3"}
        for i, expected in enumerate(("not supported", "not confirmed", "Refresh the station list;", "confirmed in the station list")):
            form.locator("[name=name]").fill("Mix")
            form.locator("[type=file]").set_input_files({"name":"mix.mp3", "mimeType":"audio/mpeg", "buffer":b"fixture"})
            if i == 3:
                catalog.append(station)
            with page.expect_response(lambda r: "/api/stations/upload?" in r.url):
                assert form.evaluate("f => {f.requestSubmit(); f.requestSubmit(); return f.querySelector('button').disabled}")
            expect(output).to_contain_text(expected)
            expect(form.locator("button")).to_be_enabled()
            assert len(calls) == i + 1
        expect(page.locator("#stations-table")).to_contain_text("Mix")
        expect(form.locator("[name=name]")).to_have_value("")
