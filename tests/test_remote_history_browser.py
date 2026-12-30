"""A browser's restored form value is not a new choice of radio."""

import pytest
from playwright.sync_api import expect

from browser_dashboard import open_dashboard, wait_for_dashboard
from test_ui_consistency_browser import session


pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("engine,width", [("chromium", 393), ("webkit", 430)])
@pytest.mark.parametrize("removed", [False, True])
def test_back_from_compact_remote_never_arms_a_different_room(engine, width, removed):
    with session("en", engine, width) as (page, url):
        rooms = [
            {"device_id": "A", "name": "Office", "ip_address": "192.0.2.41", "reachable": True},
            {"device_id": "B", "name": "Kitchen", "ip_address": "192.0.2.42", "reachable": True},
        ]
        commands, reads = [], []

        def radio(route):
            room, action = route.request.url.split("/api/devices/")[1].split("/", 1)
            if action == "remote-state":
                reads.append(room)
                return route.fulfill(json={"device_id": room, "verified": True, "source": "AUX",
                                           "volume": 24 if room == "B" else 8})
            if action == "key":
                commands.append((room, route.request.post_data_json["key"]))
                return route.fulfill(json={"device_id": room, "verified": True, "key": "VOLUME_UP",
                                           "ok": True, "status": "VERIFIED", "dry_run": False})
            return route.fulfill(json={})

        page.route(url + "/api/devices", lambda route: route.fulfill(json=rooms))
        page.route(url + "/api/devices/*/**", radio)
        open_dashboard(page, url, mode="standard")
        page.locator("#mobile-pages").select_option("controls")
        picker = page.locator("#key-command-form")
        picker.locator('[data-radio-value="B"]').tap()
        expect(page.locator("#key-volume-label")).to_have_text("24%")
        link = page.locator("#controls-remote-link")
        link.tap()
        expect(page.locator("#remote-volume")).to_be_enabled()
        if removed:
            rooms.pop()
        reads.clear()
        page.go_back(wait_until="commit")
        wait_for_dashboard(page, mode="standard")
        page.locator("#mobile-pages").select_option("controls")
        selected = picker.locator('[data-radio-value]:not([data-radio-value=""])[aria-pressed=true]')
        target = picker.locator("#key-device-select")
        louder = page.locator('[data-key-command="VOLUME_UP"]')
        expect(louder).to_be_disabled()
        assert not commands and not reads
        if removed:
            expect(target).to_have_value("")
            expect(selected).to_have_count(0)
            expect(link).to_be_hidden()
            picker.locator('[data-radio-value="A"]').tap()
            room = "A"
        else:
            expect(target).to_have_value("B")
            expect(selected).to_have_attribute("data-radio-value", "B")
            expect(link).to_have_attribute("href", "/remote/B")
            page.locator("#reload-controls").tap()
            room = "B"
        expect(louder).to_be_enabled()
        assert reads == [room]
        if not removed:
            # Some browser restorations silently change the select *after*
            # rendering. Force that ordering even on engines without this race.
            target.evaluate("el => el.value = 'A'")
            louder.tap()
            expect(louder).to_be_disabled()
            expect(target).to_have_value("B")
            assert not commands and reads == ["B"]
            page.locator("#reload-controls").tap()
            expect(louder).to_be_enabled()
        louder.tap()
        expect(louder).to_be_enabled()
        assert commands == [(room, "VOLUME_UP")]
