"""Use real forms with withheld auxiliary reads. No radio or external service."""

import pytest
from playwright.sync_api import Page, Route, expect

from test_ui_consistency_browser import session

pytestmark = [pytest.mark.integration, pytest.mark.browser]

RADIO = {"device_id": "A", "name": "Office", "ip_address": "192.0.2.42"}
SETTINGS = {"ui_mode": "lab", "web_language": "en", "show_startup_warning": "false"}
FORM = "#wireless-profile-form"


def simulate(page: Page, url: str, inventory: list[dict]) -> tuple[list[dict], list[str]]:
    previews: list[dict] = []
    unexpected: list[str] = []

    def intercept(route: Route) -> None:
        path = route.request.url.removeprefix(url)
        if path == "/api/system/settings":
            route.fulfill(json=SETTINGS)
        elif path == "/api/devices":
            route.fulfill(json=inventory)
        elif path == "/api/setup/wizard/service-status":
            route.fulfill(json={})
        elif path == "/api/devices/A/wireless-profiles" and route.request.method == "POST":
            previews.append(route.request.post_data_json)
            route.fulfill(json={"dry_run": True, "xml": "preview only"})
        elif route.request.method != "GET" or "/scan" in path or "live=true" in path:
            unexpected.append(path)
            route.abort()
        else:
            route.fallback()

    page.route(url + "/api/**", intercept)
    return previews, unexpected


@pytest.mark.parametrize(("engine", "endpoint"), [
    ("chromium", "/api/stats/playback"),
    ("webkit", "/api/telemetry"),
])
def test_core_permits_an_explicit_preview_before_auxiliary_reads_settle(engine: str, endpoint: str) -> None:
    with session("en", engine) as (page, url):
        previews, unexpected = simulate(page, url, [RADIO])
        held: list[Route] = []
        page.route(url + endpoint, lambda route: held.append(route))
        with page.expect_request(url + endpoint):
            page.goto(url, wait_until="domcontentloaded")
        form = page.locator(FORM)
        try:
            expect(form).to_have_attribute("data-manual-controller-ready", "true")
            expect(page.locator("body")).to_have_attribute("data-core-ready", "true")
            assert page.locator("body").get_attribute("data-initial-view-ready") != "true"
            assert not previews and not unexpected
            page.locator("#mobile-pages").select_option("device-settings")
            expect(form).to_be_visible()
            form.locator('[name="ssid"]').fill("Simulated network")
            form.locator('button[type="submit"]').click()
            expect(page.locator("#wireless-profile-output")).to_contain_text("Preview")
            assert len(previews) == 1 and previews[0]["dry_run"] is True
        finally:
            held.pop().fulfill(json={} if endpoint.endswith("playback") else [])
        expect(page.locator("body")).to_have_attribute("data-initial-view-ready", "true")
        expect(form.locator('[name="dry_run"]')).to_have_count(1)
        expect(page.locator("#wireless-profile-output")).to_contain_text("Preview")
        assert len(previews) == 1 and not unexpected


def test_refresh_disarms_newly_protected_radio_before_badges_return() -> None:
    with session("en", "chromium") as (page, url):
        inventory = [RADIO]
        previews, unexpected = simulate(page, url, inventory)
        page.goto(url, wait_until="domcontentloaded")
        expect(page.locator("body")).to_have_attribute("data-initial-view-ready", "true")
        form = page.locator(FORM)
        page.locator("#mobile-pages").select_option("device-settings")
        form.locator('[name="password"]').fill("MOCK")
        form.locator('[name="understood"]').check()
        form.locator('[name="dry_run"]').uncheck()
        held: list[Route] = []
        badges = url + "/api/devices/status-badges"
        page.route(badges, lambda route: held.append(route), times=1)
        inventory[:] = [dict(RADIO, protected=True)]
        with page.expect_request(badges):
            page.evaluate("() => {window.previous = refreshDeviceState({live:false}).catch(() => null)}")
        try:
            expect(form.locator('[name="device_id"]')).to_have_value("")
            expect(form.locator('button[type="submit"]')).to_be_disabled()
            expect(page.locator("#wireless-profile-read")).to_be_disabled()
            expect(form.locator('[name="password"]')).to_have_value("")
            expect(form.locator('[name="understood"]')).not_to_be_checked()
            expect(form.locator('[name="dry_run"]')).to_be_checked()
            form.dispatch_event("submit")
            inventory[:] = [dict(RADIO, device_id="B")]
            page.evaluate("refreshDeviceState({live:false})")
        finally:
            held.pop().fulfill(json=[{"device_id": "A", "ssh": "available"}])
        assert page.evaluate("window.previous") is None
        expect(form.locator('[name="device_id"]')).to_have_value("B")
        expect(form.locator('button[type="submit"]')).to_be_enabled()
        assert not previews and not unexpected


def test_superseded_boot_cannot_finish_the_newer_overview() -> None:
    with session("en", "chromium") as (page, url):
        previews, unexpected = simulate(page, url, [RADIO])
        first: list[Route] = []
        second: list[Route] = []
        page.route(url + "/api/keys", lambda route: first.append(route), times=1)
        page.route(url + "/api/telemetry", lambda route: second.append(route), times=1)
        with page.expect_request(url + "/api/keys"):
            page.goto(url, wait_until="domcontentloaded")
        with page.expect_request(url + "/api/telemetry"):
            page.evaluate("() => {window.latest = loadAll()}")
        first.pop().fulfill(json=[])
        try:
            expect(page.locator(FORM)).to_have_attribute("data-manual-controller-ready", "true")
            assert page.locator("body").get_attribute("data-initial-view-ready") != "true"
        finally:
            second.pop().fulfill(json=[])
        page.evaluate("window.latest")
        expect(page.locator("body")).to_have_attribute("data-initial-view-ready", "true")
        expect(page.locator(FORM + ' [name="dry_run"]')).to_have_count(1)
        assert not previews and not unexpected


def test_slow_version_check_does_not_block_control_grid_or_erase_settings_edits() -> None:
    with session("en", "chromium") as (page, url):
        previews, unexpected = simulate(page, url, [RADIO])
        held: list[Route] = []
        page.route(url + "/api/version", lambda route: held.append(route))
        with page.expect_request(url + "/api/version"):
            page.goto(url, wait_until="domcontentloaded")
        try:
            page.locator("#mobile-pages").select_option("controls")
            expect(page.locator("#key-device-select")).to_have_value("A")
            expect(page.locator('#key-command-grid button[data-key-command="PLAY_PAUSE"]')).to_be_enabled()
            page.locator("#system-lan-host").evaluate("field => { field.value = '192.0.2.7'; }")
            assert page.locator("body").get_attribute("data-initial-view-ready") != "true"
        finally:
            held.pop().fulfill(json={})
        expect(page.locator("body")).to_have_attribute("data-initial-view-ready", "true")
        expect(page.locator("#system-lan-host")).to_have_value("192.0.2.7")
        assert not previews and not unexpected


def test_malformed_inventory_does_not_enable_a_controller_or_queue_a_submission() -> None:
    with session("en", "webkit") as (page, url):
        inventory = [{}]
        previews, unexpected = simulate(page, url, inventory)
        page.goto(url, wait_until="domcontentloaded")
        body = page.locator("body")
        expect(body).to_have_attribute("data-initial-view-ready", "true")
        expect(body).to_have_attribute("data-core-ready", "false")
        form = page.locator(FORM)
        expect(form.locator('button[type="submit"]')).to_be_disabled()
        assert form.evaluate("f => !f.dispatchEvent(new Event('submit', {cancelable: true}))")
        inventory[:] = [RADIO]
        page.evaluate("refreshDeviceState({live:false})")
        expect(body).to_have_attribute("data-core-ready", "true")
        expect(form.locator('[name="device_id"]')).to_have_value("A")
        expect(form.locator('button[type="submit"]')).to_be_enabled()
        assert not previews and not unexpected


def test_late_wireless_preview_stays_with_its_original_device_binding() -> None:
    with session("en", "chromium") as (page, url):
        inventory = [RADIO]
        previews, unexpected = simulate(page, url, inventory)
        pending: list[Route] = []
        endpoint = url + "/api/devices/A/wireless-profiles"
        page.route(endpoint, lambda route: pending.append(route))
        page.goto(url, wait_until="domcontentloaded")
        expect(page.locator("body")).to_have_attribute("data-initial-view-ready", "true")
        assert not pending
        page.locator("#mobile-pages").select_option("device-settings")
        form = page.locator(FORM)
        form.locator('[name="ssid"]').fill("Simulated network")
        with page.expect_request(endpoint):
            form.locator('button[type="submit"]').click()
        try:
            inventory[:] = [dict(RADIO, ip_address="192.0.2.19")]
            page.evaluate("refreshDeviceState({live:false})")
            expect(form.locator('[name="device_id"]')).to_have_value("A")
            assert pending[0].request.post_data_json["dry_run"] is True
        finally:
            pending[0].fulfill(json={"dry_run": True, "xml": "OBSOLETE_BINDING"})
        expect(form.locator('button[type="submit"]')).to_be_enabled()
        expect(page.locator("#wireless-profile-output")).not_to_contain_text("OBSOLETE_BINDING")
        assert len(pending) == 1 and not previews and not unexpected


def test_first_run_warning_precedes_manual_actions_even_during_boot() -> None:
    with session("en", "chromium") as (page, url):
        previews, unexpected = simulate(page, url, [RADIO])
        first = dict(SETTINGS, show_startup_warning="true", first_run_warning_required="true")
        page.route(url + "/api/system/settings", lambda route: route.fulfill(json=first))
        held: list[Route] = []
        page.route(url + "/api/telemetry", lambda route: held.append(route))
        with page.expect_request(url + "/api/telemetry"):
            page.goto(url, wait_until="domcontentloaded")
        modal = page.locator("#first-run-warning")
        button = page.locator(FORM + ' button[type="submit"]')
        try:
            expect(modal).to_be_visible()
            expect(button).to_be_disabled()
            page.locator("#first-run-warning-read").check()
            page.locator("#first-run-warning-ack").click()
            expect(modal).to_be_hidden()
            expect(button).to_be_enabled()
        finally:
            held.pop().fulfill(json=[])
        expect(page.locator("body")).to_have_attribute("data-initial-view-ready", "true")
        expect(modal).to_be_hidden()
        assert not previews and not unexpected
