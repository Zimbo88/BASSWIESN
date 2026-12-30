"""Synthetic radio responses, local LAB browser, never a real zone."""

import pytest
from playwright.sync_api import expect

from test_multiroom_browser_safety import zone_page  # noqa: F401

pytestmark = [pytest.mark.browser, pytest.mark.integration]


def test_room_shortcuts_need_explicit_actions(zone_page):
    page, _, writes, _, _ = zone_page
    page.set_default_timeout(3000)
    saved = []
    slots = [{"number": n, "revision": "b" * 64, "station": None, "available": False} for n in range(7, 13)]
    plays = []
    checked = []

    def status(route):
        checked.append(route.request.post_data_json)
        assert route.request.method == "POST"
        assert checked[-1] == {"id": 1, "revision": "a" * 64}
        return route.fulfill(
            json={
                **checked[-1],
                "topology": {
                    "state": "SEPARATE",
                    "observed_revision": "e" * 64,
                    "rooms": [{"device_id": key, "role": "STANDALONE"} for key in ("A", "B")],
                },
            }
        )

    def groups(route):
        if route.request.method == "POST":
            saved.append(dict(route.request.post_data_json, id=1, revision="a" * 64))
            return route.fulfill(json=saved[-1])
        return route.fulfill(json=saved)

    def virtual(route):
        if route.request.method == "POST":
            edit = route.request.post_data_json
            assert edit["number"] == 7 and edit["revision"] == "b" * 64
            slots[0].update(station=edit["station"], available=True, revision="d" * 64)
        return route.fulfill(json={"device_id": "A", "slots": slots})

    def play(route):
        plays.append(route.request.post_data_json)
        return route.fulfill(json={"device_id": "A", "station_id": 42, "verified": False})

    page.route("**/api/lab/room-favorites/groups", groups)
    page.route("**/api/lab/room-favorites/groups/status", status)
    page.locator("#room-groups summary").click()
    page.locator("#room-group-name").fill("Evening")
    page.locator("#room-save-group").click()
    review = page.locator("#room-review-1")
    check = page.locator("#room-compare-1")
    expect(check).to_be_visible()
    expect(review).to_be_hidden()
    assert not checked
    assert saved == [
        {
            "name": "Evening",
            "member_device_ids": ["B"],
            "master_device_id": "A",
            "id": 1,
            "revision": "a" * 64,
        }
    ]
    page.locator('#multiroom-members input[value="B"]').uncheck()
    page.locator('#multiroom-members input[value="C"]').check()
    check.click()
    expect(review).to_be_visible()
    expect(page.locator("#room-status-1 li")).to_have_count(2)
    expect(page.locator("#multiroom-confirm")).to_be_hidden()
    assert len(checked) == 1 and not writes
    with page.expect_request("**/multiroom/preview") as request:
        review.click()
    body = request.value.post_data_json
    assert body["room_group"] == {"id": 1, "revision": "a" * 64, "observed_revision": "e" * 64}
    assert body["preserve_volumes"] and not body["start_volumes"]
    assert body["member_device_ids"] == ["B"] and not body["station_id"]
    expect(page.locator("#multiroom-confirm")).to_be_visible()
    changed = """id => window.dispatchEvent(new CustomEvent("basswiesn:radio-change",
        {detail:{deviceId:id,topics:["group"]}}))"""
    page.evaluate(changed, "C")
    expect(page.locator("#multiroom-confirm")).to_be_visible()
    page.evaluate(changed, "B")
    expect(page.locator("#multiroom-confirm")).to_be_hidden()
    check.click()
    expect(review).to_be_visible()
    page.evaluate(changed, "B")
    expect(review).to_be_hidden()
    assert len(checked) == 2 and not writes
    check.click()
    review.click()
    expect(page.locator("#multiroom-confirm")).to_be_visible()
    assert not writes
    page.once("dialog", lambda d: d.accept())
    page.locator("#multiroom-confirm").click()
    expect(page.locator("#multiroom-output .ok")).to_be_visible()
    assert len(writes) == 1
    assert writes[0][1]["room_group"] == body["room_group"]
    assert not writes[0][1]["dry_run"]

    page.route("**/api/lab/room-favorites/slots/A", virtual)
    page.route(
        "**/api/stations",
        lambda r: r.fulfill(json=[{"id": 42, "name": "Test station", "catalog_revision": "c" * 64}]),
    )
    page.route("**/api/presets/A", lambda r: r.fulfill(json=[]))
    page.route("**/api/devices/A/stations/42/play", play)
    # Background status requests can outlive setup. Wait for the loaded
    # inventory, not an arbitrary half second without network traffic.
    page.reload(wait_until="domcontentloaded")
    expect(page.locator("body")).to_have_attribute("data-initial-view-ready", "true")
    page.locator('[data-view="presets"]').click()
    page.locator("#preset-device-select").select_option("A", force=True)
    page.locator("#preset-station-select").select_option("42", force=True)
    page.locator("#room-slots summary").click()
    expect(page.locator("#room-save-12")).to_be_visible()
    page.once("dialog", lambda d: d.accept())
    page.locator("#room-save-7").click()
    expect(page.locator("#room-play-7")).to_be_visible()
    assert not plays
    page.once("dialog", lambda d: d.dismiss())
    page.locator("#room-play-7").click()
    assert not plays
    page.once("dialog", lambda d: d.accept())
    with page.expect_request("**/api/devices/A/stations/42/play"):
        page.locator("#room-play-7").click()
    assert len(plays) == 1
    assert plays[0]["room_slot"] == {"number": 7, "revision": "d" * 64}
    assert not plays[0]["dry_run"]


def test_closed_or_foreign_rooms_need_a_new_explicit_read(zone_page):
    page, _, writes, _, _ = zone_page
    page.set_default_timeout(3000)
    ref = {"id": 1, "revision": "a" * 64}
    row = {**ref, "master_device_id": "A", "member_device_ids": ["B"], "name": "Morning"}
    checks = []

    def status(route):
        checks.append(True)
        first = len(checks) == 1
        return route.fulfill(
            json={
                **ref,
                "topology": {
                    "state": "SEPARATE" if first else "CONFLICT",
                    "observed_revision": "f" * 64 if first else None,
                    "rooms": [
                        {"device_id": "A", "role": "STANDALONE"},
                        {"device_id": "B", "role": "STANDALONE" if first else "FOREIGN"},
                    ],
                },
            }
        )

    page.route("**/api/lab/room-favorites/groups", lambda r: r.fulfill(json=[row]))
    page.route("**/api/lab/room-favorites/groups/status", status)
    page.locator("#room-groups summary").click()
    page.locator("#room-compare-1").click()
    page.locator("#room-review-1").click()
    expect(page.locator("#multiroom-confirm")).to_be_visible()
    page.reload(wait_until="domcontentloaded")
    expect(page.locator("body")).to_have_attribute("data-initial-view-ready", "true")
    page.locator('[data-view="multiroom"]').click()
    page.locator("#room-groups summary").click()
    check = page.locator("#room-compare-1")
    expect(check).to_be_visible()
    expect(page.locator("#multiroom-confirm")).to_be_hidden()
    expect(page.locator("#room-review-1")).to_be_hidden()
    assert len(checks) == 1 and not writes
    check.click()
    expect(page.locator("#room-status-1 li")).to_have_count(2)
    expect(page.locator("#multiroom-confirm")).to_be_hidden()
    expect(page.locator("#room-review-1")).to_be_hidden()
    assert len(checks) == 2 and not writes
