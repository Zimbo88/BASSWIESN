"""Volume safety across both remotes. Only the local UI server is reachable."""
from dataclasses import dataclass, field

import httpx
import pytest
from playwright.sync_api import BrowserContext, Page, Route, expect, sync_playwright

from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration, pytest.mark.release]


@dataclass
class Remotes:
    origin: str
    context: BrowserContext
    volume: int = 60
    posts: list[dict] = field(default_factory=list)

    def intercept(self, route: Route) -> None:
        request = route.request
        if not request.url.startswith(self.origin + "/"):
            return route.abort()
        path = request.url.removeprefix(self.origin)
        if path == "/api/devices":
            return route.fulfill(json=[
                {"device_id": f"ROOM-{name}", "name": name, "reachable": True, "ip_address": f"192.0.2.{i}"}
                for i, name in enumerate(("A", "B"), 42)
            ])
        if path == "/api/stations":
            return route.fulfill(json=[{"id": 42, "name": "Test Station"}])
        if path in {"/api/devices/health", "/api/presets/ROOM-A", "/api/presets/ROOM-B"}:
            return route.fulfill(json=[])
        if not path.startswith("/api/devices/ROOM-"):
            return route.continue_()
        if path == "/api/devices/ROOM-B/remote-state":
            return route.fulfill(json={"device_id": "ROOM-B", "verified": True, "volume": 24, "source": "AUX"})
        assert path.startswith("/api/devices/ROOM-A/"), path
        if path.endswith("/live-reconnect"):
            return route.fulfill(json={"enabled": False})
        if path.endswith("/metadata/display"):
            return route.fulfill(json={"mode": "CUSTOM", "fields": ["station"],
                                       "field_order": ["station", "clock", "title", "artist", "other"]})
        if path.endswith("/remote-state"):
            return route.fulfill(json={"device_id": "ROOM-A", "verified": True, "volume": self.volume,
                                       "source": "LOCAL_INTERNET_RADIO", "play_status": "PLAY_STATE"})
        assert request.method == "POST"
        body = request.post_data_json
        self.posts.append(body)
        receipt = {"device_id": "ROOM-A", "ok": True, "status": "VERIFIED", "dry_run": False}
        if path.endswith("/settings/volume"):
            # Like the writer, accept unguarded absolute writes. They are exactly
            # the regression we want this simulated radio to make observable.
            previous = body.get("expected_previous", {}).get("volume")
            if previous is not None and previous != self.volume:
                return route.fulfill(status=409, json={"detail": {
                    "device_id": "ROOM-A", "ok": False, "code": "WRITE_PRECONDITION_FAILED",
                    "failed_setting": "volume", "status": "BLOCKED", "applied": 0,
                    "changed": [], "reconciliation_required": False,
                }})
            self.volume = body["value"]
            return route.fulfill(json={**receipt, "verified": self.volume})
        if type(body.get("safe_volume")) is int:
            before = self.volume
            self.volume = body["safe_volume"]
            receipt.update(confirmed_volume=self.volume, readback={"volume": self.volume}, smart_volume={
                "before": before, "before_muted": False, "requested": self.volume,
                "activation": 10, "activation_muted": True, "final": self.volume, "final_muted": False,
                "woke": True, "low": 10, "high": 70, "matches_wake_threshold": True,
            })
        if path.endswith("/stations/42/play"):
            return route.fulfill(json={**receipt, "verified": True, "station_id": 42})
        assert path.endswith("/key"), path
        if body["key"] in ("VOLUME_DOWN", "VOLUME_UP"):
            self.volume += -1 if body["key"] == "VOLUME_DOWN" else 1
        return route.fulfill(json={**receipt, "verified": True, "key": body["key"]})

    def compact(self) -> Page:
        page = self.context.new_page()
        page.goto(self.origin + "/remote/ROOM-A", wait_until="networkidle")
        expect(page.locator("#remote-volume")).to_be_enabled()
        return page

    def main(self) -> Page:
        page = self.context.new_page()
        page.goto(self.origin, wait_until="networkidle")
        page.locator('[data-view="controls"]').click()
        expect(page.locator("#key-device-select")).to_have_value("ROOM-A")
        return page


@pytest.fixture(params=["chromium", "webkit"])
def remotes(request):
    with _LiveServer() as server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", trust_env=False, json={
            "ui_mode": "standard", "web_language": "de", "safe_startup_volume": 30,
            "show_startup_warning": "false", "first_run_warning_required": "false",
        }).raise_for_status()
        browser = getattr(pw, request.param).launch(headless=True)
        context = browser.new_context(viewport={"width": 430, "height": 932}, is_mobile=True, has_touch=True)
        errors = []
        context.on("weberror", lambda error: errors.append(str(error.error)))
        pair = Remotes(server.url, context)
        context.route("**/*", pair.intercept)
        try:
            yield pair
        finally:
            browser.close()
        assert not errors


def test_compact_steps_cannot_reverse_direction_after_external_volume_change(remotes: Remotes):
    compact = remotes.compact()
    label = compact.locator("#remote-volume-label")
    for step, actual, direction in [(-1, 1, "VOLUME_DOWN"), (1, 90, "VOLUME_UP")]:
        expect(label).to_have_text("60%")
        remotes.volume = actual  # physical buttons, invisible to both browser tabs
        with compact.expect_response("**/remote-state"):
            compact.locator(f'[data-key="{direction}"]').click()
        assert len(remotes.posts) == 1
        post = remotes.posts.pop()
        assert post == {"key": direction}
        assert remotes.volume == actual + step
        expect(label).to_have_text(f"{remotes.volume}%")
        remotes.volume = 60
        compact.locator("#remote-refresh").click()


def test_compact_slider_uses_the_verified_master_volume_after_grouping(remotes: Remotes):
    page = remotes.compact()
    page.route("**/multiroom/preview", lambda route: route.fulfill(json={
        "dry_run": True, "blocked": False, "master": "ROOM-A", "members": ["ROOM-B"],
        "preserve_volumes": True, "set_start_volumes": False, "protected_devices": [],
    }))

    def grouped(route: Route) -> None:
        # Firmware can change the master even when the app writes no volume.
        remotes.volume = 17
        route.fulfill(json={
            "dry_run": False, "preserve_volumes": True, "automatic_volume_action": "NONE",
            "verification": [
                {"device_id": "ROOM-B", "ok": True, "zone_ok": True, "volume": 24},
                {"device_id": "ROOM-A", "ok": True, "zone_ok": True, "volume": remotes.volume},
            ],
        })

    page.route("**/multiroom/remote-start", grouped)
    page.locator("#remote-multiroom-open").click()
    page.locator('#remote-members input[value="ROOM-B"]').check()
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("#remote-multiroom-start").click()
    expect(page.locator("#remote-volume-label")).to_have_text("17%")
    assert not remotes.posts
    with page.expect_response("**/remote-state"):
        page.locator("#remote-volume").press("ArrowLeft")
    assert remotes.posts == [{"value": 16, "dry_run": False, "expected_previous": {"volume": 17}}]
    expect(page.locator("#remote-volume-label")).to_have_text("16%")


def test_compact_refresh_follows_only_the_original_room_after_inventory_loss(remotes: Remotes):
    page = remotes.main()
    page.locator("#controls-remote-link").click()
    expect(page.locator("#remote-volume")).to_be_enabled()
    rooms = [{"device_id": "ROOM-B", "name": "A", "ip_address": "192.0.2.42", "reachable": True}]
    page.route("**/api/devices", lambda route: route.fulfill(json=rooms))
    reads = []
    page.on("request", lambda req: reads.append(req.url) if "/api/devices/ROOM-" in req.url else None)
    page.locator("#remote-multiroom-open").click()
    refresh = page.locator("#remote-refresh")
    expect(refresh).to_be_enabled()
    expect(page.locator("#remote-volume")).to_be_disabled()
    rooms.append({"device_id": "ROOM-A", "name": "Office", "ip_address": "192.0.2.45", "protected": True})
    refresh.click()
    expect(refresh).to_be_enabled()
    expect(page.locator("#remote-volume")).to_be_disabled()
    assert not reads
    rooms[-1]["protected"] = False
    refresh.click()
    expect(page.locator("#remote-volume")).to_be_enabled()
    expect(page.locator("#remote-title")).to_have_text("Office")
    assert [path for path in reads if path.endswith("/remote-state")] == [remotes.origin + "/api/devices/ROOM-A/remote-state"]
    assert not any("ROOM-B" in path for path in reads)
    assert not remotes.posts

    # A subsequent refresh must not keep the last command buttons armed
    # when the local inventory is unavailable or the device becomes protected.
    reads.clear()
    rooms[-1]["protected"] = True
    refresh.click()
    expect(refresh).to_be_enabled()
    expect(page.locator('[data-key="VOLUME_UP"]')).to_be_disabled()
    rooms[:] = [None]
    refresh.click()
    expect(refresh).to_be_enabled()
    expect(page.locator("#remote-message")).to_contain_text("fehlgeschlagen")
    assert not reads


@pytest.mark.parametrize("compact", [False, True])
def test_mute_conflict_or_missing_readback_requires_refresh_without_replay(remotes: Remotes, compact: bool):
    page = remotes.compact() if compact else remotes.main()
    mute = page.locator('[data-key="MUTE"]' if compact else '[data-key-command="MUTE"]')
    refresh = page.locator("#remote-refresh" if compact else "#reload-controls")
    status = page.locator("#remote-message" if compact else "#key-command-status")

    def command(route: Route) -> None:
        body = route.request.post_data_json
        assert body["key"] == "MUTE"
        remotes.posts.append(body)
        route.fulfill(json={
            "device_id": "ROOM-A", "key": "MUTE", "ok": True, "status": "VERIFIED",
            "verified": True, "dry_run": False, "smart_volume": {
                "before": 60, "before_muted": False, "requested": None, "activation": None,
                "final": 60, "final_muted": True,
            },
        })

    page.route("**/devices/ROOM-A/key", command)
    if not compact:
        refresh.click()
    for count, muted in enumerate((False, None), 1):
        expect(mute).to_be_enabled()
        page.route("**/devices/ROOM-A/remote-state", lambda route: route.fulfill(json={
            "device_id": "ROOM-A", "verified": True, "volume": 60, "muted": muted,
        }), times=1)
        mute.click()
        expect(status).to_contain_text("Stummschaltung nicht bestätigt")
        expect(status).not_to_contain_text("Bestätigt 60 %")
        expect(mute).to_be_disabled()
        refresh.click()
        expect(mute).to_be_enabled()
        assert len(remotes.posts) == count


@pytest.mark.parametrize("compact", [False, True])
def test_slider_protects_the_last_readback_not_the_dragged_value(remotes: Remotes, compact: bool):
    page = remotes.compact() if compact else remotes.main()
    slider = page.locator("#remote-volume" if compact else "#key-volume-slider")
    if not compact:
        page.locator("#reload-controls").click()
    expect(slider).to_have_value("60")
    remotes.volume = 1
    with page.expect_response("**/remote-state"):
        slider.press("ArrowLeft")
    assert remotes.volume == 1
    assert len(remotes.posts) == 1
    assert remotes.posts[0]["expected_previous"]["volume"] == 60
    expect(slider).to_have_value("1")
    status = page.locator("#remote-message" if compact else "#key-command-status")
    expect(status).to_contain_text("Lautstärke wurde")
    assert len(remotes.posts) == 1
    with page.expect_response("**/remote-state"):
        page.locator("#remote-refresh" if compact else "#reload-controls").click()
    expect(slider).to_be_enabled()
    with page.expect_response("**/remote-state"):
        slider.press("ArrowLeft")
    expect(slider).to_have_value("0")
    assert remotes.volume == 0
    assert len(remotes.posts) == 2
    assert remotes.posts[-1]["expected_previous"]["volume"] == 1
    assert remotes.posts[-1]["dry_run"] is False


def test_safe_start_respects_zero_reload_tabs_room_and_disabled_state(remotes: Remotes):
    main = remotes.main()
    compact = remotes.compact()
    toggle = main.locator("#key-safe-volume-enabled")
    exact = main.locator("#key-safe-volume")
    mobile = compact.locator("#remote-safe-start-volume")
    compact.locator("#remote-safe-start-enabled").check()
    mobile.fill("1")
    mobile.blur()
    compact.reload(wait_until="networkidle")
    expect(mobile).to_have_value("1")
    expect(toggle).to_be_checked()
    expect(exact).to_have_value("1")
    assert not remotes.posts
    main.locator("#key-device-select").select_option("ROOM-B")
    expect(toggle).not_to_be_checked()
    expect(main.locator("#key-volume-label")).to_have_text("24%")
    main.locator("#key-device-select").select_option("ROOM-A")
    expect(main.locator("#key-volume-label")).to_have_text("60%")
    with main.expect_response("**/remote-state"):
        main.locator('[data-key-command="PRESET_1"]').click()
    assert remotes.posts.pop()["safe_volume"] == 1
    expect(main.locator("#key-volume-label")).to_have_text("1%")
    expect(main.locator("#key-command-status")).to_contain_text("Beim Start 10 % (stumm) · Bestätigt 1 %")
    exact.fill("0")
    exact.blur()
    expect(mobile).to_have_value("0")
    # Read again after the other tab's action invalidated this remote.
    compact.locator("#remote-refresh").click()
    with compact.expect_response("**/remote-state"):
        compact.locator('[data-preset="1"]').click()
    assert remotes.posts.pop()["safe_volume"] == 0
    expect(compact.locator("#remote-volume-label")).to_have_text("0%")
    expect(compact.locator("#remote-message")).to_contain_text("Beim Start 10 % (stumm) · Bestätigt 0 %")
    main.reload(wait_until="networkidle")
    main.locator('[data-view="controls"]').click()
    expect(exact).to_have_value("0")
    toggle.uncheck()
    expect(compact.locator("#remote-safe-start-enabled")).not_to_be_checked()
    with compact.expect_response("**/remote-state"):
        compact.locator("#remote-play-station").click()
    assert remotes.posts == [{"dry_run": False}]


def test_legacy_enabled_flag_never_invents_a_start_volume(remotes: Remotes):
    remotes.context.add_init_script(
        "if (location.protocol === 'http:') localStorage.setItem('basswiesn_remote_safe_start_ROOM-A', 'true')"
    )
    compact = remotes.compact()
    main = remotes.main()
    for page, toggle, field, preset, panel in [
        (compact, "#remote-safe-start-enabled", "#remote-safe-start-volume", '[data-preset="1"]',
         ".safe-start-panel:has(#remote-safe-start-enabled)"),
        (main, "#key-safe-volume-enabled", "#key-safe-volume", '[data-key-command="PRESET_1"]',
         ".remote-control-panel"),
    ]:
        expect(page.locator(toggle)).to_be_checked()
        expect(page.locator(field)).to_be_visible()
        expect(page.locator(field)).to_have_value("")
        expect(page.locator(field)).to_have_attribute("aria-invalid", "true")
        expect(page.locator(panel).locator("small[role=status]")).to_contain_text("Sichere Startlautstärke:")
        if page.locator(preset).is_enabled():
            page.locator(preset).click()
            expect(page.locator(field)).to_have_attribute("aria-invalid", "true")
        assert not remotes.posts
    # A missing start preference must never remove the ability to stop.
    with compact.expect_response("**/remote-state"):
        compact.locator('[data-key="STOP"]').click()
    assert remotes.posts == [{"key": "STOP"}]


def test_failed_storage_cannot_replace_quiet_choice_with_an_older_level(remotes: Remotes):
    page = remotes.compact()
    toggle = page.locator("#remote-safe-start-enabled")
    field = page.locator("#remote-safe-start-volume")
    toggle.check()
    field.fill("5")
    page.evaluate("""() => {
        const save = Storage.prototype.setItem;
        Storage.prototype.setItem = function(key, value) {
            if (key.startsWith('basswiesn_remote_safe_start_')) throw new Error('full');
            return save.call(this, key, value);
        };
    }""")
    field.fill("0")
    note = page.locator(".safe-start-panel:has(#remote-safe-start-enabled) small[role=status]")
    expect(note).to_contain_text("Browserspeicher")
    for _ in range(2):
        page.locator('[data-preset="1"]').click()
        expect(note).to_contain_text("Browserspeicher")
    assert not remotes.posts


def test_power_cannot_use_the_old_level_if_changed_during_confirmation(remotes: Remotes):
    main = remotes.main()
    main.locator("#key-safe-volume-enabled").check()
    main.locator("#key-safe-volume").fill("5")
    # A storage event in the confirming tab can be queued until the dialog closes.
    main.evaluate("""() => {
        window.confirm = () => {
            localStorage.setItem('basswiesn_remote_safe_start_ROOM-A',
                JSON.stringify({mode:'exact', enabled:true, value:0}));
            return true;
        };
    }""")
    main.locator('[data-key-command="POWER"]').click()
    expect(main.locator("#key-command-status")).to_contain_text("Startlautstärke geändert")
    expect(main.locator("#key-safe-volume")).to_have_value("0")
    assert not remotes.posts
