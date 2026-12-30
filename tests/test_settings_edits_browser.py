"""An unrelated UI preference edit must not undo newer settings from another screen."""
import httpx
import pytest
from playwright.sync_api import expect

from test_ui_consistency_browser import session

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("engine", ["webkit", "chromium"])
def test_language_save_preserves_the_other_tabs_changes(engine: str) -> None:
    with session("de", engine) as (page, url), httpx.Client(base_url=url, trust_env=False) as api:
        path = "/api/system/settings"
        page.goto(url, wait_until="networkidle")
        page.locator('.topnav [data-view="system-settings"]').click()
        page.locator("#web-language-select").select_option("fr")
        elsewhere = {"safe_startup_volume": 0, "guided_hints": "false", "ip_write_guard": "true",
                     "default_timezone": "Europe/London", "protected_device_ids": "TESTAA001122"}
        current = api.post(path, json=elsewhere).raise_for_status().json()
        with page.expect_response(lambda r: r.url == url + path and r.request.method == "POST") as saved:
            page.locator("#system-settings-form button[type=submit]").click()
        assert saved.value.ok
        expect(page.locator("html")).to_have_attribute("lang", "fr")
        verified = api.get(path).raise_for_status().json()
        assert verified["web_language"] == "fr"
        assert {k: verified[k] for k in elsewhere} == {k: current[k] for k in elsewhere}
        assert saved.value.request.post_data_json == {"web_language": "fr"}
        expect(page.locator("#safe-startup-volume")).to_have_value("0")
        expect(page.locator("#guided-hints")).not_to_be_checked()
        expect(page.locator("#ip-write-guard")).to_be_checked()
        expect(page.locator("#system-timezone-select")).to_have_value("Europe/London")


@pytest.mark.parametrize("engine", ["webkit", "chromium"])
def test_edited_values_need_positive_confirmation(engine: str) -> None:
    with session("en", engine) as (page, url):
        path = url + "/api/system/settings"
        page.goto(url, wait_until="networkidle")
        page.locator('.topnav [data-view="system-settings"]').click()
        old = page.request.get(path).json()
        attempts = []

        def lost_edit(route):
            attempts.append(route.request.post_data_json)
            route.fulfill(json=old)

        page.route(path, lost_edit)
        page.locator("#safe-startup-volume").fill("0")
        save = page.locator("#system-settings-form button[type=submit]")
        save.click()
        expect(save).to_be_enabled()
        expect(page.locator("#system-settings-output")).not_to_contain_text("Settings saved.")
        expect(page.locator("#safe-startup-volume")).to_have_value("0")
        assert attempts == [{"safe_startup_volume": "0"}]
