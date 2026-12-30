"""Delayed responses and recovery in both remotes, with intercepted radios only."""
import pytest
from playwright.sync_api import expect

from test_multiroom_browser_safety import zone_page as zone_page
from test_remote_volume_browser import Remotes, remotes as remotes

pytestmark = [pytest.mark.browser, pytest.mark.integration]


def test_group_completion_supersedes_first_remote_read_for_newly_selected_room(zone_page):
    page, _, writes, _, language = zone_page
    clear, read = [], []
    page.route("**/multiroom/clear", lambda route: clear.append(route))
    page.route("**/devices/B/remote-state", lambda route: read.append(route), times=1)
    page.once("dialog", lambda dialog: dialog.accept())
    with page.expect_request("**/multiroom/clear"):
        page.locator("#multiroom-clear").click()
    page.locator('[data-view="controls"]').click()
    with page.expect_request("**/devices/B/remote-state"):
        page.locator("#key-device-select").select_option("B")
    # Only the result identifies B as an affected member. The earlier state
    # request does not yet have a displayed device ID to invalidate.
    clear.pop().fulfill(json={
        "dry_run": False, "verified": True, "cleared": True,
        "verification": {"A": {"ok": True}, "B": {"ok": True}},
    })
    expect(page.locator("#multiroom-output .ok")).to_have_count(1)
    read.pop().fulfill(json={"device_id": "B", "verified": True, "volume": 96})
    refresh = page.locator("#reload-controls")
    expect(refresh).to_be_enabled()
    assert page.locator("#key-volume-label").text_content() == "—"
    expect(page.locator('[data-key-command="POWER"]')).to_be_disabled()
    expect(page.locator("#key-command-status")).to_contain_text(
        "Bitte aktualisieren" if language == "de" else "Please refresh"
    )
    refresh.click()
    expect(page.locator("#key-volume-label")).to_have_text("4%")
    expect(page.locator('[data-key-command="POWER"]')).to_be_enabled()
    assert not writes


def test_compact_can_recover_from_malformed_inventory_at_startup(remotes: Remotes):
    page = remotes.context.new_page()
    page.route("**/api/devices", lambda route: route.fulfill(json=[None]), times=1)
    reads = []
    page.on("request", lambda r: reads.append(r.url) if "/api/devices/ROOM-" in r.url else None)
    page.goto(remotes.origin + "/remote/ROOM-A", wait_until="networkidle")
    expect(page.locator("#remote-message")).to_contain_text("fehlgeschlagen")
    expect(page.locator('[data-key="POWER"]')).to_be_disabled()
    assert not reads
    page.locator("#remote-refresh").click(timeout=2500)
    expect(page.locator("#remote-volume")).to_be_enabled(timeout=2500)
    expect(page.locator("#remote-volume-label")).to_have_text("60%")
    expect(page.locator('[data-key="POWER"]')).to_be_enabled()
    assert not remotes.posts


def test_compact_refresh_after_settings_outage_loads_saved_start_level_before_playback(remotes: Remotes):
    page = remotes.context.new_page()
    page.add_init_script("""localStorage.setItem('basswiesn_remote_safe_start_ROOM-A',
        JSON.stringify({mode: 'exact', enabled: true, value: 0}))""")
    page.route("**/api/system/settings", lambda route: route.fulfill(status=503, json={}), times=1)
    page.goto(remotes.origin + "/remote/ROOM-A", wait_until="networkidle")
    expect(page.locator('[data-key="POWER"]')).to_be_disabled()
    page.locator("#remote-refresh").click()
    expect(page.locator("#remote-volume")).to_be_enabled()
    assert page.locator("#remote-safe-start-enabled").is_checked()
    expect(page.locator("#remote-safe-start-volume")).to_have_value("0")
    assert not remotes.posts
    with page.expect_response("**/remote-state"):
        page.locator('[data-preset="1"]').click()
    assert remotes.posts == [{"key": "PRESET_1", "safe_volume": 0}]
    expect(page.locator("#remote-volume-label")).to_have_text("0%")


def test_compact_group_requires_consistent_preview_and_matching_master(remotes: Remotes):
    page = remotes.compact()
    preview = {
        "dry_run": True, "blocked": False, "master": "ROOM-A", "members": ["ROOM-B"],
        "preserve_volumes": True, "set_start_volumes": False, "protected_devices": ["ROOM-B"],
    }
    result = {
        "dry_run": False, "preserve_volumes": True, "set_start_volumes": False,
        "automatic_volume_action": "NONE",
        "verification": [
            {"device_id": room, "ok": True, "zone_ok": True, "volume": 87,
             "zone": {"master_device_id": "ROOM-B"}}
            for room in ("ROOM-A", "ROOM-B")
        ],
    }
    writes = []

    def grouped(route):
        writes.append(route.request.post_data_json)
        route.fulfill(json=result)

    page.route("**/multiroom/preview", lambda route: route.fulfill(json=preview))
    page.route("**/multiroom/remote-start", grouped)
    page.locator("#remote-multiroom-open").click()
    page.locator('#remote-members input[value="ROOM-B"]').check()
    page.on("dialog", lambda dialog: dialog.accept())
    start = page.locator("#remote-multiroom-start")
    start.click()
    expect(page.locator("#remote-refresh")).to_be_enabled()
    assert not writes
    preview["protected_devices"] = []
    start.click()
    expect(page.locator("#remote-refresh")).to_be_enabled()
    assert len(writes) == 1
    assert page.locator("#remote-volume-label").text_content() == "—"
    expect(start).to_be_disabled()
    expect(page.locator("#remote-volume")).to_be_disabled()
    expect(page.locator("#remote-message")).to_contain_text("nicht von allen")
    page.locator("#remote-refresh").click()
    expect(page.locator("#remote-volume")).to_be_enabled()
    expect(page.locator("#remote-volume-label")).to_have_text("60%")
    assert len(writes) == 1
    assert not remotes.posts


@pytest.mark.parametrize("compact", [False, True])
def test_standby_lost_reply_and_repeated_input_never_toggle_power_twice(remotes: Remotes, compact):
    page = remotes.compact() if compact else remotes.main()
    power = page.locator('[data-key="POWER"]' if compact else '[data-key-command="POWER"]')
    refresh = page.locator("#remote-refresh" if compact else "#reload-controls")
    slider = page.locator("#remote-volume" if compact else "#key-volume-slider")
    if not compact:
        refresh.click()
    expect(slider).to_be_enabled()
    pending, reads = [], []
    page.route("**/devices/ROOM-A/key", lambda route: pending.append(route))
    page.on("request", lambda r: reads.append(r.url) if r.url.endswith("/remote-state") else None)
    page.route("**/devices/ROOM-A/remote-state", lambda route: route.fulfill(json={
        "verified": True, "device_id": "ROOM-A", "source": "STANDBY", "volume": 0,
    }))
    page.on("dialog", lambda dialog: dialog.accept())
    with page.expect_request("**/devices/ROOM-A/key"):
        power.click()
    expect(power).to_be_disabled()
    expect(slider).to_be_disabled()
    # Even queued DOM events bypassing the disabled attribute cannot send
    # another command. The first reached the radio, but its reply was lost.
    power.dispatch_event("click")
    slider.dispatch_event("change")
    assert len(pending) == 1 and not reads
    assert pending[0].request.post_data_json["confirmation"] == "YES"
    pending.pop().abort("failed")
    expect(page.locator("#remote-play-status" if compact else "#key-now-playing")).to_have_text("Standby")
    expect(page.locator("#remote-message" if compact else "#key-command-status")).to_contain_text(
        "Nicht erneut senden"
    )
    expect(power).to_be_disabled()
    expect(slider).to_be_disabled()
    assert not pending and not remotes.posts and len(reads) == 1
    refresh.click()
    expect(power).to_be_enabled()
    expect(slider).to_have_value("0")
    assert not pending and not remotes.posts and len(reads) == 2


def test_compact_readback_failure_is_not_hidden_by_unavailable_display(remotes: Remotes):
    page = remotes.context.new_page()
    page.route("**/devices/ROOM-A/remote-state", lambda route: route.abort("failed"), times=1)
    page.route("**/devices/ROOM-A/metadata/display", lambda route: route.abort("failed"), times=1)
    page.goto(remotes.origin + "/remote/ROOM-A", wait_until="domcontentloaded")
    # The slider also starts disabled. Check it after the failed read has
    # actually reached the UI, not while the shell still says "Loading…".
    expect(page.locator("#remote-message")).to_contain_text("fehlgeschlagen")
    expect(page.locator("#remote-output")).to_contain_text('"kind": "read_failed"')
    expect(page.locator("#remote-volume")).to_be_disabled()
    page.locator("#remote-refresh").click()
    expect(page.locator("#remote-volume")).to_be_enabled()
    expect(page.locator("#remote-display-panel")).to_be_visible()
    page.locator("#remote-display-title").check()
    page.locator("#remote-refresh").click()
    expect(page.locator("#remote-volume")).to_be_enabled()
    expect(page.locator("#remote-display-title")).to_be_checked()
    assert not remotes.posts


def test_compact_explains_dlna_profile_before_play_without_retry(remotes: Remotes):
    page = remotes.compact()
    requests = []

    def reject(route):
        requests.append(route.request.method)
        route.fulfill(status=409, json={"detail": {
            "code": "DLNA_AUDIO_PROFILE_UNAVAILABLE", "device_id": "ROOM-A", "station_id": 42,
            "status": "BLOCKED", "reconciliation_required": False, "radio_contacted": False,
        }})

    page.route("**/devices/ROOM-A/stations/42/play", reject)
    page.locator("#remote-station").select_option("42")
    page.locator("#remote-play-station").click()
    notice = page.locator("#remote-message")
    expect(notice).to_contain_text("16-Bit-Version")
    expect(notice).to_contain_text("Kein Radio wurde kontaktiert")
    expect(page.locator("#remote-play-station")).to_be_enabled()
    expect(page.locator("#remote-volume")).to_have_value(str(remotes.volume))
    assert requests == ["POST"] and not remotes.posts


def test_compact_navigation_while_controls_module_is_still_loading(remotes: Remotes):
    page = remotes.context.new_page()
    pending = []
    with page.expect_request("**/js/control-state.mjs"):
        page.route("**/js/control-state.mjs", lambda route: pending.append(route))
        page.goto(remotes.origin + "/remote/ROOM-A", wait_until="domcontentloaded")
    expect(page.locator('[data-key="POWER"]')).to_be_disabled()
    # Keep the document alive across hide/show as in a back-forward cache
    # restoration, so navigation errors are not discarded with the page.
    page.evaluate("""() => {
        window.dispatchEvent(new Event('pagehide'));
        window.dispatchEvent(new Event('pageshow'));
    }""")
    pending.pop().continue_()
    refresh = page.locator("#remote-refresh")
    expect(refresh).to_be_enabled()
    expect(page.locator('[data-key="POWER"]')).to_be_disabled()
    refresh.click()
    expect(page.locator('[data-key="POWER"]')).to_be_enabled()
    assert not remotes.posts
