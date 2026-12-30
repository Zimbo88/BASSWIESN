"""First-run warning: a failed preference write must not strand the user."""
import httpx
import pytest
from playwright.sync_api import expect

from test_ui_consistency_browser import session

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("engine", ["webkit", "chromium"])
@pytest.mark.parametrize("failure", ["unavailable", "unconfirmed"])
def test_failed_permanent_ack_allows_one_time_continue(engine, failure):
    with session("en", engine) as (page, url):
        path = url + "/api/system/settings"
        httpx.post(path, json={"first_run_warning_required": "true", "show_startup_warning": "true"}).raise_for_status()
        writes = []

        def lost(route):
            writes.append(route.request.method)
            if failure == "unavailable":
                route.fulfill(status=503, json={"detail": "test"})
            else:
                route.fulfill(json={"first_run_warning_required": "true"})

        page.route(url + "/api/system/warnings/ack", lost)
        page.goto(url, wait_until="networkidle")
        box = page.locator("#first-run-warning")
        expect(box).to_be_visible()
        page.locator("#first-run-warning-read").check()
        never = page.locator("#first-run-warning-never")
        never.check()
        ack = page.locator("#first-run-warning-ack")
        ack.click()
        expect(ack).to_be_enabled()
        expect(box).to_be_visible()
        expect(box.get_by_role("alert")).to_contain_text("not confirmed")
        never.uncheck()
        ack.click()
        expect(box).to_be_hidden()
        page.reload(wait_until="networkidle")
        expect(box).to_be_visible()
        assert writes == ["POST"]


@pytest.mark.parametrize("engine", ["webkit", "chromium"])
def test_warning_keyboard_and_confirmed_ack(engine):
    with session("de", engine) as (page, url):
        httpx.post(url + "/api/system/settings",
                   json={"first_run_warning_required": "true", "show_startup_warning": "true"}).raise_for_status()
        page.set_viewport_size({"width": 568, "height": 320})
        page.goto(url, wait_until="networkidle")
        box = page.locator("#first-run-warning")
        expect(box).to_be_visible()
        page.keyboard.press("Escape")
        expect(box).to_be_visible()
        expect(page.locator("#first-run-warning-title")).to_be_focused()
        page.keyboard.press("Tab")
        expect(page.locator("#first-run-warning-read")).to_be_focused()
        page.keyboard.press("Space")
        page.keyboard.press("Tab")
        page.keyboard.press("Space")
        page.keyboard.press("Tab")
        page.keyboard.press("Enter")
        expect(box).to_be_hidden()
        page.reload(wait_until="networkidle")
        expect(box).to_be_hidden()
