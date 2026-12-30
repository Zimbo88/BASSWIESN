"""A reused room name and address must not inherit another radio's approvals."""

import json
from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Page, Route, expect

from test_ui_consistency_browser import session

pytestmark = [pytest.mark.browser, pytest.mark.integration]

OLD = {"device_id": "A", "name": "Office", "ip_address": "192.0.2.41", "eligible": True}
NEW = {**OLD, "device_id": "B"}
PEER = {**OLD, "device_id": "C", "name": "Kitchen", "ip_address": "192.0.2.42"}
HOST = "192.0.2.10"
Rooms = tuple[Page, list[dict[str, Any]]]


@pytest.fixture(params=[("chromium", "de"), ("webkit", "en")], ids=["chromium-de", "webkit-en"])
def rooms(request: pytest.FixtureRequest) -> Iterator[Rooms]:
    engine, language = request.param
    with session(language, engine) as (page, url):
        inventory = [OLD, PEER]
        unexpected = []

        def intercept(route: Route) -> None:
            path = route.request.url.removeprefix(url)
            if route.request.method != "GET":
                if path == "/api/setup/wizard/service-status":
                    route.fulfill(json={})
                else:
                    unexpected.append(path)
                    route.abort()
            elif path in {"/api/devices", "/api/devices?live=true", "/api/setup/rebuild/devices"}:
                route.fulfill(json=inventory)
            elif path == "/api/setup/rebuild/server-targets":
                route.fulfill(json={"candidates": [{"host": HOST, "interface": "sim"}]})
            elif path == "/api/stations":
                route.fulfill(json=[{"id": 7, "name": "Jazz", "stream_url": "https://example.invalid/a.mp3"}])
            elif path.startswith(("/api/devices/A/", "/api/devices/B/", "/api/devices/C/")):
                unexpected.append(path)
                route.abort()
            else:
                route.fallback()

        page.route(url + "/api/**", intercept)
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        yield page, inventory
        assert not unexpected


def refresh(page: Page) -> None:
    # Keep the draft in view. Navigating away could itself clear the selection,
    # masking a missing invalidation in the inventory update.
    button = page.locator("#reload-devices")
    with page.expect_request("**/api/devices?live=true"):
        button.dispatch_event("click")
    expect(button).to_be_enabled()


def test_preset_copy_and_apply_require_reselection_after_room_loss(rooms: Rooms) -> None:
    page, inventory = rooms
    page.locator("#mobile-pages").select_option("presets")
    source = page.locator("#clone-source-device")
    target = page.locator("#clone-target-device")
    apply = page.locator("#profile-apply-device")
    for field in ("clone-target-device", "profile-apply-device"):
        page.locator(f'#{field} + .radio-button-picker [data-radio-value="C"]').click()
    inventory.reverse()
    refresh(page)
    expect(source).to_have_value("A")
    expect(target).to_have_value("C")
    expect(apply).to_have_value("C")

    inventory[:] = [{**NEW, "name": "Hall", "ip_address": "192.0.2.43"}, OLD, {**PEER, "protected": True}]
    refresh(page)
    expect(source).to_have_value("A")
    for selector in (target, apply):
        expect(selector).to_have_value("")
        assert not selector.evaluate("el => el.checkValidity()")
    inventory[:] = [PEER, NEW]
    refresh(page)
    for selector in (source, target, apply):
        expect(selector).to_have_value("")
    page.locator('#clone-target-device + .radio-button-picker [data-radio-value="B"]').click()
    refresh(page)
    expect(target).to_have_value("B")
    expect(source).to_have_value("")
    expect(apply).to_have_value("")


def test_preset_save_feedback_never_follows_the_next_room(rooms: Rooms) -> None:
    page, _ = rooms
    page.locator("#mobile-pages").select_option("presets")
    pending = []
    page.route("**/api/presets/A/1", lambda route: pending.append(route))
    save = page.locator('#preset-form button[type="submit"]')
    status = page.locator("#preset-form-status")
    details = page.locator("#preset-result")
    for late in (False, True):
        page.locator('#preset-form [data-radio-value="A"]').click()
        with page.expect_request("**/api/presets/A/1"):
            save.click()
        if late:
            page.locator('#preset-form [data-radio-value="C"]').click()
        else:
            # Tapping the already selected room does not move the save.
            page.locator('#preset-form [data-radio-value="A"]').click()
        pending.pop().fulfill(json={
            "device_id": "A", "button": 1, "dry_run": False, "verified": True, "radio_slot": {"button": 1},
        })
        expect(save).to_be_enabled()
        if not late:
            expect(status).to_contain_text("Preset 1")
            page.locator('#preset-form [data-radio-value="C"]').click()
        expect(page.locator("#preset-device-select")).to_have_value("C")
        for field in (status, details):
            expect(field).to_be_empty()


def test_preset_clone_refreshes_the_selected_destination(rooms: Rooms) -> None:
    page, _ = rooms
    page.locator("#mobile-pages").select_option("presets")
    copied = []
    rows = []

    def clone(route: Route) -> None:
        payload = route.request.post_data_json
        copied.append(payload)
        rows.append({"button": len(copied), "station_id": 7, "device_id": "A", "revision": 4})
        route.fulfill(json={**payload, "dry_run": False, "verified": True, "radio_slots": rows})

    page.route("**/api/presets/clone", clone)
    page.route("**/api/presets/A", lambda route: route.fulfill(json=rows))
    page.route("**/api/presets/A/status", lambda route: route.fulfill(json={"device_id": "A", "slots": []}))
    form = page.locator("#preset-clone-form")
    submit = form.locator('button[type="submit"]')
    # Both pickers initially select the first room. Explain why this is not a copy.
    initial = page.locator("#preset-clone-output").text_content()
    submit.click()
    expect(page.locator("#preset-clone-output")).not_to_have_text(initial)
    assert not copied
    form.locator('#clone-source-device + .radio-button-picker [data-radio-value="C"]').click()
    submit.click()
    expect(submit).to_be_enabled()
    assert copied == [{"source_device_id": "C", "target_device_id": "A"}]
    expect(page.locator('[data-slot="1"] strong')).to_have_text("Jazz")
    expect(page.locator('[data-key-command="PRESET_1"] small')).to_have_text("Jazz")
    # The independent remote can still be on A after the editor moves to C.
    page.locator('#preset-form [data-radio-value="C"]').click()
    expect(page.locator('[data-slot="1"] strong')).not_to_have_text("Jazz")
    expect(page.locator('[data-key-command="PRESET_2"] small')).to_have_text("Preset 2")
    submit.click()
    expect(submit).to_be_enabled()
    expect(page.locator('[data-key-command="PRESET_2"] small')).to_have_text("Jazz")
    expect(page.locator("#preset-device-select")).to_have_value("C")


def test_station_volume_and_sensitive_device_selectors_after_empty_inventory(rooms: Rooms) -> None:
    page, inventory = rooms
    page.locator("#mobile-pages").select_option("stations")
    station_target = page.locator("#station-play-device")
    volume = page.locator("#station-play-safe-volume")
    expect(station_target).to_have_value("A")
    page.locator("#station-play-select").select_option("7")
    volume.fill("4")
    # A mere reorder is not a change of identity.
    inventory.reverse()
    refresh(page)
    expect(station_target).to_have_value("A")
    expect(volume).to_have_value("4")

    inventory.clear()
    refresh(page)
    expect(station_target).to_have_value("")
    expect(volume).to_have_value("")
    inventory.append(NEW)
    refresh(page)
    expect(volume).to_have_value("")
    for selector in ("#settings-device-select", "#preset-device-select"):
        expect(page.locator(selector + ' option[value="B"]')).to_have_count(1)
        expect(page.locator(selector)).to_have_value("")

    calls = []

    def play(route: Route) -> None:
        calls.append(route.request.post_data_json)
        route.fulfill(json={"device_id": "B", "station_id": 7, "verified": False})

    page.route("**/api/devices/*/stations/7/play", play)
    station_target.select_option("B")
    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_request("**/api/devices/B/stations/7/play"):
        page.locator('#station-play-form button[type="submit"]').click()
    expect(page.locator("#station-play-output")).to_contain_text("Jazz")
    assert len(calls) == 1
    assert calls[0]["dry_run"] is False
    assert "safe_volume" not in calls[0]


def test_multiroom_preview_and_individual_levels_expire_on_inventory_loss(rooms: Rooms) -> None:
    page, inventory = rooms
    page.locator("#mobile-pages").select_option("multiroom")
    page.locator('#multiroom-members input[value="C"]').check()
    page.locator("#multiroom-start-volumes-enabled").check()
    page.locator('[data-start-volume="A"]').fill("23")
    page.locator('[data-start-volume="C"]').fill("11")
    preview = {
        "master": "A", "members": ["C"], "dry_run": True, "blocked": False, "protected_devices": [],
        "current_volumes": [{**OLD, "volume": 5}, {**PEER, "volume": 7}],
        "preserve_volumes": False, "set_start_volumes": True, "start_volumes": {"A": 23, "C": 11},
        "latency_mode": "SYNC_TO_ZONE",
    }
    page.route("**/api/multiroom/preview", lambda route: route.fulfill(json=preview))
    page.locator('#multiroom-form button[type="submit"]').click()
    confirm = page.locator("#multiroom-confirm")
    expect(confirm).to_be_visible()
    inventory.clear()
    refresh(page)
    expect(confirm).to_be_hidden()
    expect(page.locator("#multiroom-preview")).to_be_hidden()
    expect(page.locator("[data-start-volume]")).to_have_count(0)
    inventory.extend((NEW, PEER))
    refresh(page)
    expect(page.locator('#multiroom-members input[value="C"]')).not_to_be_checked()
    expect(confirm).to_be_hidden()
    page.locator("#multiroom-master").select_option("B")
    page.locator('#multiroom-members input[value="C"]').check()
    for radio in ("B", "C"):
        expect(page.locator(f'[data-start-volume="{radio}"]')).to_have_value("1")
    expect(confirm).to_be_hidden()


def test_setup_draft_does_not_follow_reused_address(rooms: Rooms) -> None:
    page, inventory = rooms
    page.locator("#mobile-pages").select_option("setup")
    page.locator('[data-setup-rebuild-device="A"]').check()
    page.locator("#setup-rebuild-host").select_option(HOST)
    page.locator("#setup-rebuild-presentation").select_option("normal")
    preview = {
        "device_ids": ["A"], "devices": [OLD], "target_server": {"host": HOST, "ports": {"cloud": 1516}},
        "options": {"presentation_mode": "normal", "playback_test": False}, "ready_for_start": True,
    }
    page.route("**/api/setup/rebuild/preview", lambda route: route.fulfill(json=preview))
    page.locator("#setup-rebuild-preview").click()
    check = page.locator("#setup-server-check")
    expect(check).to_contain_text("Office")
    refresh_list = page.locator("#setup-rebuild-refresh")
    inventory.clear()
    refresh_list.click()
    expect(refresh_list).to_be_enabled()
    expect(page.locator("[data-setup-rebuild-device]")).to_have_count(0)
    expect(check).to_be_hidden()
    inventory.append(NEW)
    refresh_list.click()
    expect(refresh_list).to_be_enabled()
    expect(page.locator('[data-setup-rebuild-device="B"]')).not_to_be_checked()
    expect(check).to_be_hidden()
    details = json.loads(page.locator("#setup-rebuild-output").inner_text())
    assert [row["device_id"] for row in details["devices"]] == ["B"]
    assert "ready_for_start" not in details
