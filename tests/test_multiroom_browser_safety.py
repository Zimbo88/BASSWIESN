"""Exercise the actual zone form without any device connections."""
from contextlib import ExitStack

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.fixture(params=["de", "en"])
def zone_page(request):
    language = request.param
    with _LiveServer() as server, sync_playwright() as pw, ExitStack() as cleanup:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": language, "show_startup_warning": "false",
            "first_run_warning_required": "false",
        }).raise_for_status()
        browser = pw.chromium.launch(headless=True)
        cleanup.callback(browser.close)
        page = browser.new_page(viewport={"width": 390 if language == "de" else 1440, "height": 900})
        errors, writes, held = [], [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        radios = [{"name": f"Room {i}", "device_id": i, "ip_address": f"192.0.2.{n}",
                   "reachable": True, "protected": i == "D"} for n, i in enumerate("ABCD", 1)]
        state = {"delay": False, "preview": {}, "readback": ["A", "B"], "fail": False}

        def intercept(route):
            if not route.request.url.startswith(server.url + "/"):
                return route.abort()
            path = route.request.url.removeprefix(server.url)
            if path == "/api/devices":
                return route.fulfill(json=radios)
            if path in {"/api/stations", "/api/multiroom/recent-stations"}:
                return route.fulfill(json=[{"id": 42, "name": "Previous source"}])
            if path == "/api/devices/B/remote-state":
                return route.fulfill(json={"device_id": "B", "verified": True, "volume": 4, "source": "STANDBY"})
            if path.startswith("/api/devices/"):
                return route.fulfill(status=404, json={})
            if path.startswith("/api/multiroom/status/"):
                device_id = path.rsplit("/", 1)[-1]
                if state["fail"]:
                    return route.fulfill(status=503, json={"detail": "ZONE_UNAVAILABLE"})
                status = {"device_id": device_id, "zone": {"active": True, "master_device_id": "A",
                          "members": [{"device_id": "A"}, {"device_id": "B"}]}, "sources": []}
                if "output_latency" in state:
                    status["output_latency"] = state["output_latency"]
                if state["delay"]:
                    held.append((route, status))
                    return
                return route.fulfill(json=status)
            if not path.startswith("/api/multiroom/") or route.request.method != "POST":
                return route.continue_()
            body = route.request.post_data_json
            if path.endswith("/preview"):
                response = {
                    "dry_run": True, "blocked": False, "master": body["master_device_id"],
                    "members": body["member_device_ids"], "protected_devices": [],
                    "preserve_volumes": body["preserve_volumes"], "set_start_volumes": body["set_start_volumes"],
                    "start_volumes": body["start_volumes"], "latency_mode": body["latency_mode"],
                    "current_volumes": [{"volume": n, **d} for n, d in enumerate(radios)
                                        if d["device_id"] in [body["master_device_id"], *body["member_device_ids"]]],
                    **state["preview"],
                }
                if state["delay"]:
                    held.append((route, response))
                    return
                return route.fulfill(json=response)
            writes.append((path, body))
            if state["fail"]:
                return route.fulfill(status=502, json={"detail": "READBACK_MISMATCH"})
            if path.endswith("/set"):
                return route.fulfill(json={
                    "dry_run": False, "master": "Room A", "members": ["Room B"], "preserve_volumes": True,
                    "set_start_volumes": False, "start_volumes": {}, "automatic_volume_action": "NONE",
                    "latency_mode": "SYNC_TO_ZONE", "volume": None,
                    "playback": {"device_id": "A", "station_id": 42, "status": "PENDING_READBACK",
                                 "verified": False, "dry_run": False, "ok": False} if body["station_id"] else None,
                    "verification": [{"device_id": key, "ok": True, "zone_ok": True, "volume": 5,
                                      "zone": {"master_device_id": "A"}} for key in state["readback"]],
                })
            if path.endswith("/latency"):
                return route.fulfill(json={"mode": body["mode"], "results": [], "explanation": "zone"})
            if path.endswith("/clear"):
                if state.get("standalone"):
                    return route.fulfill(json={"verified": True, "cleared": False, "already_clear": True,
                                               "dry_run": False, "verification": {"A": {"ok": True, "active": False}}})
                return route.fulfill(json={"verified": True, "cleared": True, "dry_run": False,
                                           "verification": {"A": {"ok": True}, "B": {"ok": True}}})
            if path.endswith("/remove-device"):
                return route.fulfill(json={"removed": False, "already_standalone": True, "device_id": "B"})
            raise AssertionError(path)

        page.route("**/*", intercept)
        page.goto(server.url, wait_until="networkidle")
        page.locator('[data-view="multiroom"]').click()
        expect(page.locator("#multiroom-master")).to_have_value("A")
        expect(page.locator('#multiroom-members input[value="D"]')).to_be_disabled()
        page.locator('#multiroom-members input[value="B"]').check()
        yield page, state, writes, held, language
        assert not errors


def test_classic_scene_requires_exact_preview_and_consumes_stale_approval(zone_page):
    page, state, writes, held, language = zone_page
    scene = {"id": 5, "name": "Office", "master_device_id": "A", "member_device_ids": ["B"],
             "preserve_volumes": False, "volume": 8, "station_id": 42}
    preview = {**scene, "scenario": "Office", "revision": "a" * 64, "dry_run": True,
               "blocked": False, "protected_devices": [], "current_volumes": [], "station": "Previous source"}
    page.evaluate("row => { state.multiroomScenarios = [row]; renderMultiroomScenarios(); }", scene)
    page.locator("details:has(#multiroom-scenarios) > summary").click()
    check = page.locator('[data-scenario-preview="5"]')
    start = page.locator('[data-scenario-activate="5"]')
    output = page.locator("#multiroom-scenario-output")

    def intercept(route):
        if route.request.url.endswith("/preview"):
            if state["delay"]:
                held.append(route)
                return
            return route.fulfill(json=preview)
        writes.append(route.request.post_data_json)
        if len(writes) == 1:
            return route.fulfill(status=409, json={"detail": {"code": "SCENARIO_CHANGED"}})
        return route.fulfill(json={
            "id": 5, "revision": preview["revision"], "activated": True,
            "result": {
                "dry_run": False, "preserve_volumes": False, "set_start_volumes": False,
                "start_volumes": {}, "volume": 8, "automatic_volume_action": "SET_REQUESTED_VOLUME",
                "latency_mode": "SYNC_TO_ZONE",
                "verification": [{"device_id": key, "ok": True, "zone_ok": True, "volume": 8,
                                  "zone": {"master_device_id": "A"}} for key in ["A", "B"]],
                "playback": {"device_id": "A", "station_id": 42, "status": "PENDING_READBACK",
                             "verified": False, "dry_run": False, "ok": False},
            },
        })

    page.route("**/api/multiroom/scenarios/5/**", intercept)
    expect(start).to_be_disabled()
    preview["member_device_ids"] = ["C"]
    check.click()
    expect(output).to_contain_text("Liste" if language == "de" else "list")
    expect(start).to_be_disabled()
    preview["member_device_ids"] = ["B"]
    check.click()
    expect(start).to_be_enabled()
    expect(output).to_contain_text("Room B (B)")
    page.once("dialog", lambda dialog: dialog.dismiss())
    start.click()
    expect(start).to_be_disabled()
    assert not writes
    check.click()
    dialogs = []

    def accept(dialog):
        dialogs.append(dialog.message)
        dialog.accept()

    page.once("dialog", accept)
    start.click()
    expect(output).to_contain_text("Kein Start" if language == "de" else "Nothing started")
    expect(start).to_be_disabled()
    assert all(item in dialogs[0] for item in ("Room A (A)", "Room B (B)", "Previous source", "8%"))
    assert writes == [{"confirm": True, "revision": "a" * 64}]
    preview["revision"] = "b" * 64
    check.click()
    page.once("dialog", accept)
    start.click()
    expect(output).to_contain_text("Gruppe bestätigt" if language == "de" else "Group confirmed")
    expect(output).to_contain_text("Senderstart nicht bestätigt" if language == "de" else "Station start not confirmed")
    expect(start).to_be_disabled()
    assert writes[1:] == [{"confirm": True, "revision": "b" * 64}]
    state["delay"] = True
    with page.expect_request("**/scenarios/5/preview"):
        check.click()
    page.evaluate("""() => window.dispatchEvent(new CustomEvent("basswiesn:radio-change",
        {detail:{deviceId:"A",topics:["zone"]}}))""")
    with page.expect_response("**/scenarios/5/preview"):
        held.pop().fulfill(json=preview)
    expect(output).to_contain_text("erneut prüfen" if language == "de" else "Preview the scene again")
    expect(start).to_be_disabled()
    assert len(writes) == 2


def test_zone_edits_cancel_pending_and_inflight_preview(zone_page):
    page, state, writes, held, _ = zone_page
    submit = page.locator('#multiroom-form button[type="submit"]')
    confirm = page.locator("#multiroom-confirm")
    submit.click()
    expect(confirm).to_be_visible()
    page.once("dialog", lambda dialog: dialog.dismiss())
    confirm.click()
    assert not writes
    page.locator('#multiroom-members input[value="C"]').check()
    assert confirm.is_hidden()
    expect(page.locator("#multiroom-preview")).to_be_hidden()
    state["delay"] = True
    with page.expect_request("**/multiroom/preview"):
        submit.click()
    page.locator("#multiroom-master").select_option("C")
    route, response = held.pop()
    route.fulfill(json=response)
    expect(submit).to_be_enabled()
    expect(confirm).to_be_hidden()
    # Even a correct response to an old request must not activate a stale button.
    page.on("dialog", lambda dialog: dialog.accept())
    confirm.dispatch_event("click")
    assert not writes
    state.update(delay=False, preview={"members": ["A"]})
    submit.click()
    expect(submit).to_be_enabled()
    expect(confirm).to_be_hidden()
    assert not writes


def test_preview_cannot_return_after_leaving_and_reopening_multiroom(zone_page):
    page, state, writes, held, _ = zone_page
    state["delay"] = True
    submit = page.locator('#multiroom-form button[type="submit"]')
    with page.expect_request("**/multiroom/preview"):
        submit.click()
    page.locator('[data-view="dashboard"]').click()
    page.locator('[data-view="multiroom"]').click()
    route, response = held.pop()
    route.fulfill(json=response)
    expect(submit).to_be_enabled()
    confirm = page.locator("#multiroom-confirm")
    assert confirm.is_hidden()
    page.on("dialog", lambda dialog: dialog.accept())
    confirm.dispatch_event("click")
    assert not writes


def test_status_read_requires_the_same_device_binding(zone_page):
    page, state, writes, held, language = zone_page
    state["delay"] = True
    output = page.locator("#zone-status-output")
    with page.expect_request("**/multiroom/status/A"):
        page.locator('#zone-status-form button[type="submit"]').click()
    page.evaluate("state.devices.find(item => item.device_id === 'A').ip_address = '192.0.2.77'")
    route, response = held.pop()
    route.fulfill(json=response)
    expect(output).not_to_contain_text("Status wird gelesen" if language == "de" else "Reading status")
    assert output.locator(".ok").count() == 0
    assert not writes


def test_clear_rechecks_the_bound_master_after_confirmation(zone_page):
    page, _, writes, _, language = zone_page
    page.evaluate("""() => {
        window.confirm = () => {
            state.devices.find(item => item.device_id === 'A').ip_address = '192.0.2.77';
            return true;
        };
    }""")
    page.locator("#multiroom-clear").click()
    expect(page.locator("#multiroom-output")).to_contain_text(
        "Auswahl geändert" if language == "de" else "Selection changed")
    assert not writes


def test_zone_requires_complete_readback_and_fresh_confirmation(zone_page):
    page, state, writes, _, language = zone_page
    submit = page.locator('#multiroom-form button[type="submit"]')
    confirm = page.locator("#multiroom-confirm")
    output = page.locator("#multiroom-output")
    page.on("dialog", lambda dialog: dialog.accept())
    for readback in (["A"], ["A", "A"], ["A", "C"]):
        state["readback"] = readback
        submit.click()
        confirm.click()
        expect(output).to_contain_text("nicht bestätigt" if language == "de" else "not confirmed", timeout=1500)
        expect(confirm).to_be_hidden()
    state["readback"] = ["B", "A"]
    submit.click()
    confirm.click()
    expect(output.locator(".ok")).to_contain_text("Multiroom bestätigt" if language == "de" else "Multiroom confirmed")
    assert len(writes) == 4
    assert all(body["preserve_volumes"] and not body["dry_run"] for _, body in writes)
    page.locator("#multiroom-station").select_option("42")
    submit.click()
    confirm.click()
    expect(output.locator(".pending")).to_contain_text(
        "Senderstart nicht bestätigt" if language == "de" else "Station start not confirmed", timeout=1500)
    assert len(writes) == 5


def test_volume_plan_never_silently_switches_to_common_volume(zone_page):
    page, state, writes, _, _ = zone_page
    form = page.locator("#multiroom-form")
    group = form.locator('[name="volume"]')
    individual = form.locator('[name="set_start_volumes"]')
    submit = form.locator('[type="submit"]')
    expect(group).to_be_disabled()
    individual.check()
    room = form.locator('[data-start-volume="B"]')
    room.fill("0")
    submit.click()
    expect(page.locator("#multiroom-preview")).to_contain_text("B: 0")
    room.fill("2")
    expect(page.locator("#multiroom-confirm")).to_be_hidden()
    state["preview"] = {"start_volumes": {"A": 1, "B": 4}}
    submit.click()
    expect(submit).to_be_enabled()
    expect(page.locator("#multiroom-confirm")).to_be_hidden()
    individual.uncheck()
    expect(form.locator('[name="preserve_volumes"]')).to_be_checked()
    expect(group).to_be_disabled()
    assert not writes


def test_remote_shortcut_resets_old_group_choices_and_visible_master(zone_page):
    page, _, writes, _, _ = zone_page
    page.locator("#multiroom-station").select_option("42", timeout=2500)
    page.locator('#multiroom-form [name="set_start_volumes"]').check()
    page.locator('#multiroom-form [type="submit"]').click()
    expect(page.locator("#multiroom-confirm")).to_be_visible()
    page.locator('[data-view="controls"]').click()
    page.locator("#key-device-select").select_option("B")
    expect(page.locator("#key-volume-label")).to_have_text("4%")
    page.locator("#controls-multiroom").click()
    expect(page.locator("#multiroom-master")).to_have_value("B")
    expect(page.locator("#multiroom-form .radio-choice.is-selected")).to_have_attribute("data-radio-value", "B", timeout=1500)
    expect(page.locator("#multiroom-members :checked")).to_have_count(0)
    expect(page.locator("#multiroom-station")).to_have_value("")
    expect(page.locator('#multiroom-form [name="preserve_volumes"]')).to_be_checked()
    expect(page.locator("#multiroom-confirm")).to_be_hidden()
    assert not writes


def test_status_switch_and_failure_clear_previous_room(zone_page):
    page, state, writes, held, language = zone_page
    read = page.locator('#zone-status-form button[type="submit"]')
    output = page.locator("#zone-status-output")
    state["output_latency"] = {"known": False, "state": "NOT_FOUND", "milliseconds": None, "deferred": True}
    read.click()
    expect(output).to_contain_text("Weitere Radios: 1" if language == "de" else "Other radios: 1", timeout=1500)
    expect(output).to_contain_text("HTTP 404")
    expect(output).to_contain_text("Abfrage pausiert" if language == "de" else "Query paused")
    expect(output).not_to_contain_text("0 ms")
    state["output_latency"] = {"known": True, "state": "READ_BACK", "milliseconds": 0}
    read.click()
    expect(output).to_contain_text("0 ms")
    state["delay"] = True
    with page.expect_request("**/multiroom/status/A"):
        read.click()
    page.locator('#zone-status-form [data-radio-value="B"]').click(timeout=3000)
    route, response = held.pop()
    route.fulfill(json=response)
    expect(output.locator(".ok")).to_have_count(0)
    state.update(delay=False, fail=True)
    read.click()
    expect(output).to_contain_text("nicht bestätigt" if language == "de" else "not confirmed")
    assert not writes


def test_group_changes_and_status_messages_distinguish_partial_and_noop(zone_page):
    page, state, writes, _, language = zone_page
    page.on("dialog", lambda dialog: dialog.accept())
    page.locator('#multiroom-latency-form button[type="submit"]').click()
    expect(page.locator("#multiroom-latency-output .bad")).to_be_visible(timeout=1500)
    output = page.locator("#multiroom-output")
    state["fail"] = True
    page.locator("#multiroom-clear").click()
    expect(output).to_contain_text("nicht bestätigt" if language == "de" else "not confirmed")
    state["fail"] = False
    page.locator("#multiroom-clear").click()
    expect(output.locator(".ok")).to_contain_text("Gruppe aufgelöst" if language == "de" else "Group dissolved")
    state["standalone"] = True
    page.locator("#multiroom-clear").click()
    expect(output).to_contain_text("bereits allein" if language == "de" else "already standalone")
    expect(output.locator(".ok")).to_have_count(0)
    page.locator(".single-room-remove summary").click()
    page.locator('[data-multiroom-remove-device="B"]').click()
    page.locator("#multiroom-remove").click()
    expect(output).to_contain_text("bereits allein" if language == "de" else "already standalone")
    expect(output).not_to_contain_text("Readback")
    assert [path.split("/")[-1] for path, _ in writes] == ["latency", "clear", "clear", "clear", "remove-device"]


def test_scene_draft_survives_refresh_and_master_change_without_hidden_defaults(zone_page):
    page, _, writes, _, language = zone_page
    page.locator("details:has(#multiroom-scenarios) > summary").click()
    form = page.locator("#multiroom-scenario-form")
    form.locator('[name="name"]').fill("Kitchen")
    room_b = form.locator('#scenario-members input[value="B"]')
    room_c = form.locator('#scenario-members input[value="C"]')
    room_b.check()
    room_c.check()
    page.evaluate("renderScenarioMembers()")
    expect(room_c).to_be_checked(timeout=1500)
    form.locator('#scenario-master + .radio-button-picker [data-radio-value="B"]').click()
    expect(room_b).to_be_disabled()
    expect(room_b).not_to_be_checked()
    expect(room_c).to_be_checked()
    volume = form.locator('[name="volume"]')
    expect(volume).to_be_disabled()
    form.locator('[name="preserve_volumes"]').uncheck()
    volume.fill("")
    form.locator('button[type="submit"]').click()
    assert not volume.evaluate("input => input.checkValidity()")
    form.locator('[name="preserve_volumes"]').check()

    def save(route):
        if route.request.method == "POST":
            writes.append(route.request.post_data_json)
            return route.fulfill(json={"id": 11, "name": "Kitchen"})
        return route.fulfill(json=[{**writes[0], "id": 11}])

    page.route("**/api/multiroom/scenarios", save)
    form.locator('button[type="submit"]').click()
    expect(page.locator("#multiroom-scenario-output")).to_contain_text(
        "gespeichert" if language == "de" else "saved")
    assert len(writes) == 1
    assert writes[0]["master_device_id"] == "B" and writes[0]["member_device_ids"] == ["C"]
    assert writes[0]["preserve_volumes"] and writes[0]["volume"] is None
    assert not writes[0]["trigger_device_id"]
    dialogs = []
    page.once("dialog", lambda dialog: (dialogs.append(dialog.message), dialog.dismiss()))
    form.locator('button[type="submit"]').click()
    assert len(writes) == 1 and "Kitchen" in dialogs[0]
    page.route("**/api/multiroom/scenarios/11", lambda route: route.fulfill(
        json={"id": 11, "name": "Kitchen", "deleted": True}))
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator('[data-scenario-delete="11"]').click()
    # The refreshed list still includes this scene, despite the delete reply.
    expect(page.locator("#multiroom-scenario-output")).to_contain_text(
        "nicht bestätigt" if language == "de" else "not confirmed")


def test_scene_draft_never_inherits_a_replacement_master_on_refresh(zone_page):
    page, _, writes, _, language = zone_page
    page.locator("details:has(#multiroom-scenarios) > summary").click()
    form = page.locator("#multiroom-scenario-form")
    master = form.locator("#scenario-master")
    member = form.locator('#scenario-members input[value="C"]')
    submit = form.locator('button[type="submit"]')
    form.locator('[name="name"]').fill("Kitchen")
    expect(master).to_have_value("A")
    member.check()
    radios = page.evaluate("state.devices")
    if language == "de":
        radios = [radio for radio in radios if radio["device_id"] != "A"]
    else:
        next(radio for radio in radios if radio["device_id"] == "A")["protected"] = True
    page.route("**/api/devices", lambda route: route.fulfill(json=radios))

    def scenes(route):
        if route.request.method == "POST":
            writes.append(route.request.post_data_json)
            return route.fulfill(json={"id": 11, "name": "Kitchen"})
        return route.fulfill(json=[{**entry, "id": 11} for entry in writes])

    page.route("**/api/multiroom/scenarios", scenes)
    refresh = page.locator("#reload-multiroom")
    for _ in range(2):
        with page.expect_response("**/api/devices"):
            refresh.click()
        expect(refresh).to_be_enabled()
        expect(master).to_have_value("", timeout=1500)
        expect(member).to_be_checked()
        submit.click()
        assert not writes
    form.locator('#scenario-master + .radio-button-picker [data-radio-value="B"]').click()
    refresh.click()
    expect(refresh).to_be_enabled()
    expect(master).to_have_value("B")
    submit.click()
    expect(page.locator("#multiroom-scenario-output")).to_contain_text(
        "gespeichert" if language == "de" else "saved")
    assert len(writes) == 1
    assert writes[0]["master_device_id"] == "B" and writes[0]["member_device_ids"] == ["C"]


def test_empty_or_failed_scene_save_never_claims_success(zone_page):
    page, _, writes, _, language = zone_page
    page.locator("details:has(#multiroom-scenarios) > summary").click()
    form = page.locator("#multiroom-scenario-form")
    output = page.locator("#multiroom-scenario-output")

    def reject(route):
        writes.append(route.request.post_data_json)
        route.fulfill(status=409, json={"detail": "SCENARIO_CHANGED"})

    page.route("**/api/multiroom/scenarios", reject)
    form.locator('[name="name"]').fill("New scene")
    submit = form.locator('button[type="submit"]')
    submit.click()
    expect(output).to_contain_text("weiteren Raum" if language == "de" else "another room", timeout=1500)
    assert not writes
    form.locator('#scenario-members input[value="B"]').check()
    submit.click()
    expect(output).to_contain_text("nicht bestätigt" if language == "de" else "not confirmed")
    expect(submit).to_be_enabled()
    expect(form.locator('[name="name"]')).to_have_value("New scene")
    assert len(writes) == 1


def test_real_scene_routes_recover_from_partial_start_and_lost_replies(zone_page, monkeypatch):
    """Keep the real editor, revision, ownership and journals; replace only the radios."""
    from basswiesn.app import db as app_db
    from basswiesn.app.models import ConfigBackup, Device, DeviceActionJournal, MultiroomScenario
    from basswiesn.app.routers import multiroom
    from test_settings_write_safety import BUILD, info
    from test_zone_creation_safety import Rig

    page, _, _, _, language = zone_page
    rig = Rig({"A": "192.0.2.1", "B": "192.0.2.2"})
    rig.volumes.update(A=0, B=17)
    rig.raw.update({"/now_playing": '<nowPlaying source="STANDBY"/>', "/sources": "<sources/>",
                    "/outputLatency": "<OutputLatency/>", "/supportedURLs": "<supportedURLs/>"})
    monkeypatch.setattr(multiroom, "SoundTouchClient", rig.factory)
    with app_db.SessionLocal() as db:
        for key, address in rig.addresses.items():
            db.add(Device(device_id=key, name=f"Room {key}", ip_address=address, model="SoundTouch 30",
                          firmware=BUILD, info_xml=info(device_id=key)))
        db.commit()
    page.route("**/api/multiroom/**", lambda route: route.continue_())
    page.on("dialog", lambda dialog: dialog.accept())
    page.locator("details:has(#multiroom-scenarios) > summary").click()
    form = page.locator("#multiroom-scenario-form")
    form.locator('[name="name"]').fill("Kitchen")
    form.locator('#scenario-members input[value="B"]').check()
    form.locator('button[type="submit"]').click()
    output = page.locator("#multiroom-scenario-output")
    expect(output).to_contain_text("gespeichert" if language == "de" else "saved")
    assert not rig.constructors
    preview = page.locator("[data-scenario-preview]")
    activate = page.locator("[data-scenario-activate]")
    preview.click()
    expect(activate).to_be_enabled()
    expect(output).to_contain_text("Room A: 0%")
    expect(output).to_contain_text("Room B: 17%")
    assert not rig.posts

    # Latency is set, but the coordinator ignores the group request.
    rig.ignore = "/setZone"
    activate.click()
    expect(output).to_contain_text("nicht bestätigt" if language == "de" else "not confirmed", timeout=10000)
    expect(activate).to_be_disabled()
    assert [path for _, path, _ in rig.posts].count("/setZone") == 1
    status = page.locator("#zone-status-output")
    read = page.locator('#zone-status-form button[type="submit"]')
    read.click()
    expect(status).to_contain_text("allein" if language == "de" else "standalone")

    # The next explicit approval succeeds despite losing both POST replies.
    rig.ignore, rig.lost = "", "/setZone"
    preview.click()
    activate.click()
    expect(output).to_contain_text("Gruppe bestätigt" if language == "de" else "Group confirmed", timeout=10000)
    read.click()
    expect(status).to_contain_text("Weitere Radios: 1" if language == "de" else "Other radios: 1")
    page.locator("#multiroom-clear").click()
    expect(page.locator("#multiroom-output")).to_contain_text("Gruppe aufgelöst" if language == "de" else "Group dissolved")
    read.click()
    expect(status).to_contain_text("allein" if language == "de" else "standalone")
    calls = len(rig.calls)
    page.locator("[data-scenario-delete]").click()
    expect(output).to_contain_text("Szene gelöscht" if language == "de" else "Scene deleted")
    assert len(rig.calls) == calls
    assert [path for _, path, _ in rig.posts].count("/setZone") == 3
    assert not any(path == "/volume" for _, path, _ in rig.posts)
    with app_db.SessionLocal() as db:
        assert db.query(MultiroomScenario).count() == 0 and db.query(Device).count() == 2
        assert db.query(ConfigBackup).count() == 3
        assert db.query(DeviceActionJournal).filter_by(phase="ZONE_CREATION_DIVERGED").count() == 1
