"""Foreground reads can refresh one saved status without probing the inventory."""

import pytest
from playwright.sync_api import expect

from test_ui_consistency_browser import session

pytestmark = [pytest.mark.browser, pytest.mark.integration]


def room(device_id, online):
    ip = "192.0.2.41" if device_id == "A" else "192.0.2.42"
    return {
        "device_id": device_id, "radio_device_id": device_id, "name": f"Room {device_id}",
        "ip_address": ip,
        "reachable": online, "ready": online, "protected": False, "failure_count": 0 if online else 5,
        "policy": {"device_id": device_id, "radio_ip": ip, "reachable": online,
                   "circuit_state": "closed" if online else "open"},
    }


@pytest.mark.parametrize("engine,action", [
    ("chromium", "controls"), ("webkit", "stations"), ("chromium", "buffering"),
])
def test_foreground_recovery_only_refreshes_saved_status(engine, action):
    with session("en", engine) as (page, url):
        offline = [room("A", False), room("B", False)]
        held, calls = [], []
        page.route(url + "/api/devices", lambda r: r.fulfill(json=offline))
        page.route(url + "/api/devices/health", lambda r: r.fulfill(json=[d["policy"] for d in offline]))
        page.route(url + "/api/stations", lambda r: r.fulfill(json=[{"id": 7, "name": "Jazz"}]))
        page.route(url + "/api/devices/A/remote-state", lambda r: r.fulfill(json={
            "device_id": "A", "verified": True, "volume": 12, "source": "STANDBY",
        }))
        playing = action != "buffering"
        page.route(url + "/api/devices/A/stations/7/play", lambda r: r.fulfill(json={
            "device_id": "A", "station_id": 7, "dry_run": False, "ok": playing,
            "selection_verified": True, "verified": playing, "status": "VERIFIED" if playing else "PENDING_READBACK",
        }))
        page.goto(url, wait_until="networkidle")
        page.route(url + "/api/devices", lambda r: held.append(r))
        page.on("request", lambda r: calls.append(r.url.removeprefix(url)) if "/api/devices" in r.url else None)
        cards = page.locator("#devices-cards .device-card")
        expect(cards.first).to_contain_text("offline")
        page.evaluate("window.oldOption = document.querySelector('#settings-device-select option')")
        page.locator("#mobile-pages").select_option("controls" if action == "controls" else "stations")
        with page.expect_request(url + "/api/devices", timeout=3000):
            if action == "controls":
                page.locator("#reload-controls").click()
            else:
                page.once("dialog", lambda d: d.accept())
                page.locator('#station-play-form button[type="submit"]').click()
        if action == "controls":
            expect(page.locator("#key-volume-label")).to_have_text("12%")
            page.locator("#reload-controls").click()
            expect(page.locator("#reload-controls")).to_be_enabled()
        expect(cards.first).to_contain_text("offline")
        assert len(held) == 1
        held.pop().fulfill(json=[room("A", True), room("B", True)])
        expect(cards.first).not_to_contain_text("offline")
        expect(cards.first).to_contain_text("Device requests allowed")
        expect(cards.last).to_contain_text("offline")
        assert page.evaluate("window.oldOption.isConnected && !mainRemote.bindingChanged()")
        if action == "controls":
            page.locator("#reload-controls").click()
            expect(page.locator("#reload-controls")).to_be_enabled()
            assert calls == ["/api/devices/A/remote-state", "/api/devices",
                             "/api/devices/A/remote-state", "/api/devices/A/remote-state"]
        else:
            assert calls == ["/api/devices/A/stations/7/play", "/api/devices"]


def test_late_cached_response_cannot_override_new_inventory_or_move_a_device():
    with session("en", "chromium") as (page, url):
        held = []
        page.route(url + "/api/devices", lambda r: r.fulfill(json=[room("A", False)]))
        page.route(url + "/api/devices/A/remote-state", lambda r: r.fulfill(json={
            "device_id": "A", "verified": True, "volume": 12, "source": "STANDBY",
        }))
        page.goto(url, wait_until="networkidle")
        page.locator("#mobile-pages").select_option("controls")
        page.route(url + "/api/devices", lambda r: held.append(r), times=1)
        with page.expect_request(url + "/api/devices", timeout=3000):
            page.locator("#reload-controls").click()
        expect(page.locator("#reload-controls")).to_be_enabled()
        page.evaluate("refreshDeviceState({live:false})")
        held.pop().fulfill(json=[room("A", True)])
        page.wait_for_load_state("networkidle")
        card = page.locator("#devices-cards .device-card")
        expect(card).to_contain_text("offline")
        moved = {**room("A", True), "ip_address": "192.0.2.77"}
        moved["policy"]["radio_ip"] = moved["ip_address"]
        page.route(url + "/api/devices", lambda r: r.fulfill(json=[moved]))
        with page.expect_response(url + "/api/devices", timeout=3000):
            page.locator("#reload-controls").click()
        page.wait_for_load_state("networkidle")
        expect(card).to_contain_text("offline")
        expect(card).to_contain_text("192.0.2.41")
