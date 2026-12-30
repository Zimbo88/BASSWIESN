"""LAB comparison uses only the catalogue already loaded by the station view."""
import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("engine,language,width", [
    ("chromium", "de", 390), ("webkit", "en", 430), ("chromium", "fr", 1366),
])
def test_local_alternatives_are_read_only_and_cleared_on_mode_change(engine, language, width):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    base = {"provider": "LOCAL_INTERNET_RADIO", "is_direct_audio": True, "name": "Bayern 1"}
    catalogue = [
        dict(base, id=99001, stream_url="https://radio.example/live.mp3"),
        dict(base, id=99002, name="Bayern 3", stream_url="https://radio.example/other.aac"),
        dict(base, id=99003, stream_url="https://radio.example/private.aac?token=hidden"),
        dict(base, id=99004, stream_url="https://radio.example/live-64k.aac"),
    ]
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": language,
            "show_startup_warning": "false", "first_run_warning_required": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 932})
        errors, calls, external = [], [], []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def intercept(route):
            request = route.request
            if not request.url.startswith(server.url + "/"):
                external.append(request.resource_type)
                return route.abort()
            path = request.url[len(server.url):]
            calls.append((request.method, path))
            if path == "/api/stations":
                return route.fulfill(json=catalogue)
            if path.endswith("/artwork/image"):
                return route.fulfill(status=204)
            return route.continue_()

        page.route("**/*", intercept)
        page.goto(server.url, wait_until="networkidle")
        page.locator('[data-view="stations"]').click()
        panel = page.locator("#station-alternatives")
        summary = panel.locator("summary")
        expect(summary).to_have_text(
            "Gleichnamige Streams vergleichen" if language == "de" else "Compare streams by station name"
        )
        # The existing table lazy-loads logos in WebKit. Finish those requests
        # first so any further request, including another logo, fails the test.
        logos = page.locator("#stations-table img")
        expect(logos).to_have_count(len(catalogue))
        logos.last.scroll_into_view_if_needed()
        page.wait_for_function("Array.from(document.querySelectorAll('#stations-table img')).every(i => i.complete)")
        summary.scroll_into_view_if_needed()
        page.wait_for_load_state("networkidle")
        calls.clear()
        summary.click()
        choices = panel.locator("select")
        matches = panel.locator("li")
        expect(choices.locator("option")).to_have_count(4)
        choices.select_option("1")
        expect(matches).to_have_text(["4. Bayern 1 · AAC · 64 kbit/s"])
        assert choices.evaluate("el => el.getBoundingClientRect().right <= innerWidth")
        assert not any(key in panel.inner_html() for key in ["radio.example", "token", "9900", "https:"])
        choices.select_option("2")
        expect(matches).to_have_count(0)
        expect(panel.locator("[role=status]")).to_contain_text(
            "Kein weiterer Treffer" if language == "de" else "No other match"
        )
        choices.select_option("4")
        expect(matches).to_have_text(["1. Bayern 1 · MP3"])
        expect(page.locator('#station-form [name=stream_url]')).to_have_value("")
        assert calls == []
        mode = page.locator("#ui-mode-switch")
        mode.select_option("standard")
        expect(panel).to_be_hidden()
        expect(matches).to_have_count(0)
        expect(choices.locator("option")).to_have_count(0)
        mode.select_option("lab")
        expect(summary).to_be_visible()
        summary.click()
        expect(choices).to_have_value("")
        expect(matches).to_have_count(0)
        assert not errors and not external
        browser.close()
