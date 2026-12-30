"""Verify the shipped mobile navigation and LAB panel against simulated radios."""
import httpx
import pytest
from playwright.sync_api import Route, expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.integration, pytest.mark.browser]


@pytest.mark.parametrize("engine,language,width", [("chromium", "de", 390), ("webkit", "en", 430)])
def test_mobile_zone_observation_stops_when_leaving_multiroom(engine: str, language: str, width: int) -> None:
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": language, "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=True, has_touch=True)
        devices = [{"id": "AA11BB22CC33", "name": "Office"}, {"id": "BB22CC33DD44", "name": "Kitchen"}]
        master = devices[0]["id"]
        calls: list[tuple[str, str, object]] = []
        errors: list[str] = []
        saved, observe = "/api/lab/workbench/devices", "/api/lab/firmware/zone/observe"

        def intercept(route: Route) -> None:
            request = route.request
            if not request.url.startswith(server.url + "/"):
                return route.abort()
            path = request.url.removeprefix(server.url).split("?", 1)[0]
            if path == saved or path.startswith("/api/lab/firmware/"):
                calls.append((request.method, path, request.post_data_json if request.post_data else None))
                if path == saved:
                    return route.fulfill(json={"devices": devices, "radio_contacted": False})
                return route.fulfill(json={
                    "topology": "CONSISTENT", "master_device_id": master, "playback": "PLAYING",
                    "acoustic_sync_verified": False, "rooms": [
                        {"device_id": room["id"], "role": "MASTER" if room["id"] == master else "MEMBER",
                         "master_device_id": master, "play_status": "PLAY_STATE", "source": "AUX", "issues": []}
                        for room in devices
                    ],
                })
            return route.continue_()

        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route("**/*", intercept)
        page.clock.install()
        page.goto(server.url, wait_until="domcontentloaded")
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        page.wait_for_function('document.body.classList.contains("lab-mode")')
        picker = page.locator("#mobile-pages")
        picker.select_option("lab")
        picker.select_option("multiroom")
        panel = page.locator("#zone-observation.lab-only")
        start = panel.locator("#zone-observation-start")
        expect(panel).to_be_visible()
        expect(start).to_be_disabled()
        assert not calls
        panel.locator("#zone-observation-rooms").tap()
        for room in devices:
            panel.get_by_label(room["name"]).check()
        assert calls == [("GET", saved, None)]
        start.tap()
        expect(panel.locator("li")).to_contain_text("Gruppe bestätigt" if language == "de" else "Group confirmed")
        assert panel.evaluate("el => el.scrollWidth <= el.clientWidth")
        picker.select_option("dashboard")
        expect(panel).to_be_hidden()
        # Return before the next sample. A missed cancellation must not be
        # masked by a hidden panel or by the overall one-minute timeout.
        picker.select_option("multiroom")
        expect(panel).to_be_visible()
        page.clock.fast_forward(11000)
        expect(panel.get_by_role("checkbox")).to_have_count(0)
        expect(start).to_be_disabled()
        assert calls == [("GET", saved, None), ("POST", observe, {
            "confirm": True, "device_ids": [room["id"] for room in devices],
        })]
        assert not errors
        browser.close()
