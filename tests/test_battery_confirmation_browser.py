"""Use the real LAB form, never a radio or battery transport."""

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from test_mobile_release import _LiveServer


pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("engine", ["webkit", "chromium"])
def test_battery_writes_need_one_explicit_target_bound_memory_check(engine):
    with _LiveServer() as server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": "en", "show_startup_warning": "false",
            "first_run_warning_required": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page()
        calls, errors, dialogs = [], [], []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def confirm(dialog):
            dialogs.append(dialog.message)
            dialog.accept()

        def intercept(route):
            if not route.request.url.startswith(server.url + "/"):
                return route.abort()
            path = route.request.url.removeprefix(server.url)
            if path == "/api/devices":
                return route.fulfill(json=[
                    {"device_id": "A", "name": "Office", "ip_address": "192.0.2.42"},
                    {"device_id": "B", "name": "Kitchen", "ip_address": "192.0.2.43"},
                ])
            if path.startswith("/api/battery/"):
                calls.append((path, route.request.post_data_json))
                return route.fulfill(json={"device_id": "A", "action": path.split("/")[-1]})
            return route.continue_()

        page.on("dialog", confirm)
        page.route("**/*", intercept)
        page.goto(server.url, wait_until="networkidle")
        page.locator(".advanced-nav > summary").click()
        page.locator('.advanced-nav .nav-button[data-view="lab"]').click()
        form = page.locator("#battery-patch-form")
        memory = form.locator('[name="memory_checked"]')
        confirmation = form.locator('[name="confirmation"]')
        output = page.locator("#battery-patch-output")
        expect(memory).to_be_visible(timeout=2000)
        expect(memory).to_have_accessible_name("I have reviewed the backup and memory check for this radio")
        expect(memory).not_to_be_checked()

        form.locator('[data-battery-action="dry-run"]').click()
        expect(output).to_contain_text("dry-run")
        assert calls.pop() == ("/api/battery/patch/A/dry-run", {})
        confirmation.fill("A")
        memory.check()
        form.locator('[data-radio-value="B"]').click()
        expect(memory).not_to_be_checked()
        expect(confirmation).to_have_value("")
        memory.check()
        page.evaluate('state.devices[1].ip_address = "192.0.2.44"; renderDevices()')
        expect(memory).not_to_be_checked()
        memory.check()
        page.evaluate('state.devices = state.devices.slice(0, 1); renderDevices()')
        expect(memory).not_to_be_checked()
        for action in ("apply", "rollback"):
            confirmation.fill("simulated acknowledgement")
            button = form.locator(f'[data-battery-action="{action}"]')
            button.click()
            expect(output).to_contain_text("memory")
            expect(memory).to_be_focused()
            assert not dialogs and not calls
            memory.check()
            button.click()
            expect(output).to_contain_text(f'"action": "{action}"')
            expect(memory).not_to_be_checked()
            assert calls.pop() == (f"/api/battery/patch/A/{action}", {
                "confirmation": "simulated acknowledgement", "memory_checked": True,
            })
            assert len(dialogs) == 1
            dialogs.clear()
        assert not errors
        browser.close()
