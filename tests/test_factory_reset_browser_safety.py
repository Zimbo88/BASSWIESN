"""LAB reset selection and receipt semantics with a browser-local fake API."""

from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Page, Route, expect

from test_ui_consistency_browser import session

pytestmark = [pytest.mark.browser, pytest.mark.integration]

RADIO = {"device_id": "LAB-A", "ip_address": "192.0.2.41", "name": "Office",
         "model": "SoundTouch 20 Series III", "firmware": "27.0.6.46330.5043500"}
CONFIRMATION = "FACTORY RESET RADIO"
EXECUTE = '[data-factory-reset-action="execute"]'
RESET = "**/api/lab/devices/LAB-A/factory-reset"
SENT = {
    "device": RADIO, "dry_run": False, "eligible": True,
    "job_id": "mock-receipt", "status": "FACTORY RESET SENT",
    "next_status": "WAITING FOR MANUAL READBACK", "reachability": "NOT OBSERVED",
    "verified": False, "reconciliation_required": True, "automatic_retry": False,
    "automatic_follow_up_probe": False, "automatic_rollback": False,
}
ResetPage = tuple[Page, list[dict[str, str]], list[tuple[str, dict[str, Any]]]]


@pytest.fixture(params=["chromium", "webkit"])
def reset_page(request: pytest.FixtureRequest) -> Iterator[ResetPage]:
    with session("en", request.param) as (page, url):
        devices = [RADIO]
        calls = []
        unexpected = []

        def intercept(route: Route) -> None:
            path = route.request.url.removeprefix(url)
            if path == "/api/system/settings" and route.request.method == "GET":
                route.fulfill(json={"ui_mode": "lab", "web_language": "en",
                                    "first_run_warning_required": "false", "show_startup_warning": "false"})
            elif path in {"/api/devices", "/api/devices?live=true"} and route.request.method == "GET":
                route.fulfill(json=devices)
            elif path == "/api/setup/wizard/service-status":
                route.fulfill(json={})
            elif path == "/api/lab/devices/LAB-A/factory-reset" and route.request.method == "POST":
                payload = route.request.post_data_json
                calls.append((path, payload))
                preview = {"device": RADIO, "dry_run": True, "eligible": True}
                route.fulfill(json=preview if payload["dry_run"] else SENT)
            elif route.request.method != "GET" or path.startswith(("/api/lab/devices/", "/api/devices/LAB-")):
                unexpected.append(path)
                route.abort()
            else:
                route.fallback()

        page.route(url + "/api/**", intercept)
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        page.locator("#mobile-pages").select_option("lab")
        expect(page.locator("#factory-reset-identity")).to_contain_text("LAB-A")
        page.locator('[data-factory-reset-action="preview"]').click()
        expect(page.locator("#factory-reset-status")).to_contain_text("PROFILE VERIFIED")
        page.locator('#lab-factory-reset-form [name="acknowledged"]').check()
        page.locator('#lab-factory-reset-form [name="confirmation"]').fill(CONFIRMATION)
        yield page, devices, calls
        assert not unexpected


def reload_inventory(page: Page) -> None:
    reload_devices = page.locator("#reload-devices")
    with page.expect_request("**/api/devices?live=true"):
        reload_devices.dispatch_event("click")
    expect(reload_devices).to_be_enabled()


def test_reset_approval_never_moves_to_another_radio(reset_page: ResetPage) -> None:
    page, devices, calls = reset_page
    for replacement in ([], [{**RADIO, "device_id": "LAB-B"}]):
        devices[:] = replacement
        reload_inventory(page)

    expect(page.locator('#factory-reset-device-select option[value="LAB-B"]')).to_have_count(1)
    expect(page.locator("#factory-reset-device-select")).to_have_value("")
    expect(page.locator(EXECUTE)).to_be_disabled()
    form = page.locator("#lab-factory-reset-form")
    assert (form.locator('[name="acknowledged"]').is_checked(),
            form.locator('[name="confirmation"]').input_value()) == (False, "")
    expect(page.locator("#factory-reset-status")).not_to_contain_text("PROFILE VERIFIED")
    expect(page.locator("#factory-reset-output")).not_to_contain_text("LAB-A")
    assert [payload["dry_run"] for _, payload in calls] == [True]


def test_sent_reset_receipt_survives_async_inventory_refresh(reset_page: ResetPage) -> None:
    page, _, calls = reset_page
    execute = page.locator(EXECUTE)
    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_response(RESET):
        execute.click()
    # Check the final state, not the transient text rendered just after POST.
    expect(execute).to_be_enabled()
    assert [payload["dry_run"] for _, payload in calls] == [True, False]
    assert calls[-1][1] == {"dry_run": False, "acknowledged": True, "confirmation": CONFIRMATION}
    status = page.locator("#factory-reset-status").inner_text()
    assert "FACTORY RESET SENT" in status, status
    assert "DEVICE NO LONGER REACHABLE" not in status, status
    expect(page.locator('#lab-factory-reset-form [name="acknowledged"]')).not_to_be_checked()
    expect(page.locator('#lab-factory-reset-form [name="confirmation"]')).to_have_value("")


def test_reset_approval_expires_on_ip_change_even_with_same_id(reset_page: ResetPage) -> None:
    page, devices, calls = reset_page
    devices[:] = [{**RADIO, "ip_address": "192.0.2.45"}]
    reload_inventory(page)
    form = page.locator("#lab-factory-reset-form")
    expect(form.locator("#factory-reset-identity")).to_contain_text("192.0.2.45")
    expect(form.locator('[name="acknowledged"]')).not_to_be_checked()
    expect(form.locator('[name="confirmation"]')).to_have_value("")
    expect(page.locator("#factory-reset-output")).not_to_contain_text("192.0.2.41")
    assert [payload["dry_run"] for _, payload in calls] == [True]


def test_pending_reset_cannot_be_replayed_or_complete_on_another_target(reset_page: ResetPage) -> None:
    page, devices, _ = reset_page
    devices.append({**RADIO, "device_id": "LAB-B", "ip_address": "192.0.2.42"})
    reload_inventory(page)
    pending: list[Route] = []
    page.route(RESET, lambda route: pending.append(route))
    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_request(RESET):
        page.locator(EXECUTE).click()
    form = page.locator("#lab-factory-reset-form")
    expect(form).to_have_attribute("aria-busy", "true")
    expect(form.locator(EXECUTE)).to_be_disabled()
    expect(form.locator('[data-factory-reset-action="preview"]')).to_be_disabled()
    form.evaluate("form => form.requestSubmit()")
    form.locator('[data-radio-value="LAB-B"]').click()
    expect(form.locator("#factory-reset-identity")).to_contain_text("LAB-B")
    expect(form.locator('[name="acknowledged"]')).not_to_be_checked()
    expect(form.locator('[name="confirmation"]')).to_have_value("")
    assert len(pending) == 1
    pending[0].fulfill(json=SENT)
    expect(form).to_have_attribute("aria-busy", "false")
    assert len(pending) == 1
    expect(page.locator("#factory-reset-status")).not_to_contain_text("FACTORY RESET SENT")
    expect(page.locator("#factory-reset-output")).not_to_contain_text("LAB-A")


def test_failed_inventory_read_keeps_receipt_but_disarms_missing_target(reset_page: ResetPage) -> None:
    page, _, calls = reset_page
    page.route("**/api/devices", lambda route: route.fulfill(status=503, json={"detail": "offline"}))
    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_response("**/api/devices"):
        page.locator(EXECUTE).click()
    expect(page.locator("#lab-factory-reset-form")).to_have_attribute("aria-busy", "false")
    expect(page.locator(EXECUTE)).to_be_disabled()
    status = page.locator("#factory-reset-status")
    expect(status).to_contain_text("FACTORY RESET SENT")
    expect(status).to_contain_text("LAB-A")
    expect(status).to_contain_text("Radio list not confirmed")
    expect(page.locator("#factory-reset-output")).to_contain_text("mock-receipt")
    assert [payload["dry_run"] for _, payload in calls] == [True, False]


@pytest.mark.parametrize("response", ["wrong_device", "unknown", "not_sent"])
def test_reset_failure_never_retries_or_reuses_approval(reset_page: ResetPage, response: str) -> None:
    page, _, _ = reset_page
    attempts: list[str] = []

    def reply(route: Route) -> None:
        attempts.append(route.request.url)
        if response == "wrong_device":
            route.fulfill(json={**SENT, "device": {**RADIO, "device_id": "LAB-B"}})
        else:
            unknown = response == "unknown"
            route.fulfill(status=502, json={"detail": {
                "error": "FACTORY_RESET_OUTCOME_UNKNOWN" if unknown else "FACTORY_RESET_NOT_SENT",
                "reconciliation_required": unknown, "automatic_retry": False,
            }})

    page.route(RESET, reply)
    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_response(RESET):
        page.locator(EXECUTE).click()
    status = page.locator("#factory-reset-status")
    expect(status).to_contain_text("FACTORY RESET NOT SENT" if response == "not_sent" else "Do not retry")
    expect(status).not_to_contain_text("FACTORY RESET SENT")
    form = page.locator("#lab-factory-reset-form")
    expect(form.locator('[name="acknowledged"]')).not_to_be_checked()
    expect(form.locator('[name="confirmation"]')).to_have_value("")
    assert len(attempts) == 1
