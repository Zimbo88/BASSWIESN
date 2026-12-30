"""Exercise the real settings form against isolated SQLite, not a mocked save."""
import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_switching_language_keeps_hidden_lab_settings(engine: str) -> None:
    with _LiveServer() as server, sync_playwright() as pw, httpx.Client(base_url=server.url, trust_env=False) as api:
        settings = "/api/system/settings"
        saved = {
            "web_language": "de", "ui_mode": "standard",
            "support_latest_firmware_only": "false", "latest_supported_firmware_family": "test-family",
            "show_startup_warning": "false", "first_run_warning_required": "false",
            "safe_startup_volume": 0, "ip_write_guard": "true",
        }
        api.post(settings, json=saved).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(server.url + "/") else route.abort())
        page.goto(server.url, wait_until="networkidle")
        page.wait_for_function("document.documentElement.lang === 'de'")
        page.locator('.topnav [data-view="system-settings"]').click()
        expect(page.locator('[name=support_latest_firmware_only]')).to_be_hidden()
        page.locator("#web-language-select").select_option("en")
        page.locator('#system-settings-form button[type=submit]').click()
        page.wait_for_function("document.documentElement.lang === 'en'")
        result = api.get(settings).raise_for_status().json()
        assert {k: result[k] for k in saved} == {**saved, "web_language": "en"}
        volume = page.locator("#safe-startup-volume")
        volume.fill("")
        assert not volume.evaluate("field => field.checkValidity()")

        # A deliberate LAB edit remains possible. An unrelated save from a
        # second tab must not be undone by this page's stale read-only value.
        api.post(settings, json={"ui_mode": "lab"}).raise_for_status()
        page.reload(wait_until="networkidle")
        page.locator('.topnav [data-view="system-settings"]').click()
        policy = page.locator('[name=support_latest_firmware_only]')
        family = page.locator('[name=latest_supported_firmware_family]')
        expect(policy).to_be_visible()
        expect(policy).to_have_value("false")
        expect(family).to_have_value("test-family")
        api.post(settings, json={"latest_supported_firmware_family": "new-family"}).raise_for_status()
        policy.select_option("true")
        with page.expect_response(lambda r: r.url == server.url + settings and r.request.method == "POST") as response:
            page.locator('#system-settings-form button[type=submit]').click()
        assert response.value.ok
        expect(family).to_have_value("new-family")
        current = api.get(settings).raise_for_status().json()
        assert current["support_latest_firmware_only"] == "true"
        assert current["latest_supported_firmware_family"] == "new-family"
        browser.close()
