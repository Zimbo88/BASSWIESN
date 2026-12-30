"""Use the real editor with two virtual radios and controlled write receipts."""

import pytest
from playwright.sync_api import Route, expect

from browser_dashboard import open_dashboard
from test_ui_consistency_browser import session

pytestmark = [pytest.mark.browser, pytest.mark.integration]

MUSIC = {"id": 7, "name": "Music", "stream_url": "https://example.invalid/music.mp3"}
NEWS = {"id": 8, "name": "News", "stream_url": "https://example.invalid/news.mp3"}
NEW = {"id": 9, "name": "Local", "stream_url": "https://example.invalid/local.mp3"}
VERIFIED = {"overall_status": "verified", "target_verified": True,
            "untouched_slots_verified": True, "unexpected_changes": []}


@pytest.fixture(params=["chromium", "webkit"])
def editor(request):
    with session("en", request.param) as (page, url):
        stations = [MUSIC, NEWS]
        slots = {"A": [], "B": []}
        unexpected = []

        def intercept(route: Route) -> None:
            path = route.request.url.removeprefix(url)
            if path == "/api/setup/wizard/service-status":
                route.fulfill(json={})
            elif route.request.method != "GET" or "probe=true" in path:
                unexpected.append(path)
                route.abort()
            elif path == "/api/devices":
                route.fulfill(json=[
                    {"device_id": "A", "name": "Office", "ip_address": "192.0.2.41"},
                    {"device_id": "B", "name": "Kitchen", "ip_address": "192.0.2.42"},
                ])
            elif path == "/api/stations":
                route.fulfill(json=stations)
            elif path.startswith("/api/presets/"):
                device = path.split("/")[3]
                route.fulfill(json={"device_id": device, "slots": []} if path.endswith("/status") else slots[device])
            else:
                route.fallback()

        page.route(url + "/api/**", intercept)
        open_dashboard(page, url, mode="standard")
        page.locator("#mobile-pages").select_option("presets")
        expect(page.locator("#preset-slot-grid [data-slot]")).to_have_count(6)
        yield page, url, stations, slots
        assert not unexpected


def test_quick_add_respects_intervening_choices_and_rejects_conflicting_receipts(editor):
    page, url, stations, _ = editor
    page.locator("details:has(#quick-station-add) > summary").click()
    name = page.locator("#quick-station-name")
    stream = page.locator("#quick-station-url")
    message = page.locator("#quick-station-message")
    selected = page.locator("#preset-station-select")
    save = page.locator("#quick-station-add")
    pending = []
    path = url + "/api/stations"
    page.route(path, lambda r: pending.append(r) if r.request.method == "POST" else r.fallback())
    receipt = {"id": 9, "station": NEW, "stream_url": NEW["stream_url"]}
    for selection in ("room", "slot", "station"):
        name.fill(NEW["name"])
        stream.fill(NEW["stream_url"])
        with page.expect_request(path):
            save.evaluate("button => { button.click(); button.click(); }")
        expect(save).to_be_disabled()
        if selection == "room":
            for room in ("B", "A"):
                page.locator(f'#preset-form [data-radio-value="{room}"]').click()
        elif selection == "slot":
            for slot in (6, 1):
                page.locator(f'[data-slot="{slot}"]').click()
        else:
            selected.select_option("8")
            selected.select_option("7")
        created = NEW not in stations
        if created:
            stations.append(NEW)
        pending.pop().fulfill(json={**receipt, "created": created})
        expect(save).to_be_enabled()
        expect(message).to_contain_text("Local")
        expect(selected).to_have_value("7")
        assert "selected" not in message.inner_text() and not pending

    # An existing stream keeps its catalogue name, but the nested and outer
    # addresses must agree. A conflicting receipt cannot discard the draft.
    for conflict in (True, False):
        name.fill("Other name")
        stream.fill(NEW["stream_url"])
        with page.expect_request(path):
            stream.press("Enter")
        expect(save).to_be_disabled()
        station = {**NEW, "stream_url": MUSIC["stream_url"]} if conflict else NEW
        pending.pop().fulfill(json={**receipt, "created": False, "station": station})
        expect(save).to_be_enabled()
        if conflict:
            expect(message).to_contain_text("not confirmed")
            expect(name).to_have_value("Other name")
            expect(selected).to_have_value("7")
        else:
            expect(message).to_contain_text("already in list: Local")
            expect(selected).to_have_value("9")
    assert not pending


def test_station_move_warning_requires_definite_no_write_and_leaves_draft_editable(editor):
    page, url, _, slots = editor
    status = page.locator("#preset-form-status")
    save = page.locator('#preset-form button[type="submit"]')
    station = page.locator("#preset-station-select")
    page.locator('[data-slot="6"]').click()
    station.select_option("8")
    attempts = []

    def reject(route: Route) -> None:
        attempts.append(route.request.post_data_json["station_id"])
        slots["A"].append({"button": 6, "station_id": 7, "revision": 3, "mutation_state": "ROLLBACK"})
        route.fulfill(status=409, json={"detail": {
            "error": "preset_selection_conflict", "conflict_scope": "radio",
            "button": 6, "conflicting_button": 3, "radio_write_count": 0,
            "verified": False, "local_saved": False, "automatic_retry": False,
            "reconciliation_required": False,
        }})

    page.route(url + "/api/presets/A/6", reject)
    save.click()
    expect(status).to_contain_text("already on preset 3")
    expect(status).to_contain_text("Nothing changed")
    expect(page.locator('[data-delete-preset="6"]')).to_have_attribute("data-preset-revision", "3")
    expect(station).to_have_value("8")
    expect(save).to_be_enabled()
    station.select_option("7")
    expect(status).to_be_empty()
    assert attempts == [8]


def test_six_slots_require_matching_receipt_and_fresh_local_mapping(editor):
    page, url, _, slots = editor
    status = page.locator("#preset-form-status")
    save = page.locator('#preset-form button[type="submit"]')
    station = page.locator("#preset-station-select")
    writes = []
    pending = []

    def store(route: Route) -> None:
        body = route.request.post_data_json
        writes.append((route.request.url, body))
        pending.append(route)

    page.route(url + "/api/presets/A/*", lambda r: store(r) if r.request.method == "POST" else r.fallback())
    for button in range(1, 7):
        page.locator(f'[data-slot="{button}"]').click()
        station.select_option("8")
        path = url + f"/api/presets/A/{button}"
        with page.expect_request(path):
            save.evaluate("el => { el.click(); el.click(); }")
        expect(save).to_be_disabled()
        assert writes[-1] == (path, {"station_id": 8, "dry_run": False, "memory_checked": True})
        row = {"button": button, "station_id": 8, "revision": 1, "location": NEWS["stream_url"]}
        receipt = {"device_id": "A", "button": button, "verified": True, "dry_run": False,
                   "integrity": VERIFIED, "radio_slot": {"button": button, "location": NEWS["stream_url"]}}
        if button == 2:
            receipt["integrity"] = {"overall_status": "partial_failure", "target_verified": False}
        if button == 3:
            receipt["radio_slot"]["station_id"] = 7
        if button == 4:
            row["station_id"] = 7
        slots["A"].append(row)
        if button == 5:
            # The operator has selected a different slot while this write was in flight.
            page.locator('[data-slot="6"]').click()
        pending.pop().fulfill(json=receipt)
        expect(save).to_be_enabled()
        if button == 5:
            expect(status).to_be_empty()
            expect(page.locator('[data-slot="5"] strong')).to_have_text("News")
        elif button in (2, 3, 4):
            expect(status).to_contain_text("not confirmed")
        else:
            expect(status).to_contain_text(f"Preset {button} saved and verified")
            expect(page.locator(f'[data-slot="{button}"] strong')).to_have_text("News")
        assert len(writes) == button and not pending

    # A later quick selection cannot leave the previous station's success
    # next to an entirely different draft for the same slot.
    page.locator("details:has(#quick-station-add) > summary").click()
    page.locator("#quick-station-name").fill(MUSIC["name"])
    page.locator("#quick-station-url").fill(MUSIC["stream_url"])
    page.route(url + "/api/stations", lambda r: r.fulfill(json={
        "id": 7, "station": MUSIC, "stream_url": MUSIC["stream_url"], "created": False,
    }), times=1)
    page.locator("#quick-station-add").click()
    expect(station).to_have_value("7")
    expect(status).to_be_empty()
    assert len(writes) == 6


def test_delete_rejects_stale_revision_or_a_still_occupied_slot(editor):
    page, url, _, slots = editor
    original = {"button": 6, "station_id": 7, "revision": 4}
    slots["B"].append(original)
    page.locator('#preset-form [data-radio-value="B"]').click()
    page.on("dialog", lambda dialog: dialog.accept())
    delete = page.locator('[data-delete-preset="6"]')
    output = page.locator("#preset-result")
    path = url + "/api/presets/B/6?expected_revision=4"
    pending = []
    page.route(path, lambda r: pending.append(r))
    for scenario in ("stale", "occupied", "lost-read", "confirmed"):
        with page.expect_request(path):
            delete.evaluate("el => { el.click(); el.click(); }")
        expect(delete).to_be_disabled()
        if scenario == "lost-read":
            page.route(url + "/api/presets/B", lambda r: r.abort(), times=1)
            page.route(url + "/api/presets/B/status", lambda r: r.abort(), times=1)
        if scenario in ("stale", "confirmed"):
            slots["B"].clear()
        mutation = {"id": "delete-six", "revision": 5, "state": "LOCAL_COMMIT", "diverged": False}
        if scenario != "lost-read":
            page.route(url + "/api/presets/B/status", lambda r: r.fulfill(json={
                "device_id": "B", "slots": [{"button": 6, "local_location": "", "mutation": mutation}],
            }), times=1)
        pending.pop().fulfill(json={"device_id": "B", "button": 6, "verified": True, "deleted": True,
                                    "mutation_id": mutation["id"], "revision": 4 if scenario == "stale" else 5})
        page.wait_for_function("pendingPresetActions.size === 0")
        if scenario == "confirmed":
            expect(delete).to_have_count(0)
            expect(output).to_contain_text("Readback bestätigt")
        else:
            expect(output).to_contain_text("nicht bestätigt")
            if scenario in ("stale", "lost-read"):
                slots["B"] = [original]
                page.locator('#preset-form [data-radio-value="B"]').click()
            expect(delete).to_be_enabled()
        assert not pending


def test_clone_rejects_mismatched_target_and_ignores_return_to_same_pair(editor):
    page, url, _, slots = editor
    form = page.locator("#preset-clone-form")
    submit = form.locator('button[type="submit"]')
    output = page.locator("#preset-clone-output")
    source = form.locator("#clone-source-device + .radio-button-picker")
    source.locator('[data-radio-value="B"]').click()
    path = url + "/api/presets/clone"
    pending = []
    page.route(path, lambda r: pending.append(r))
    payload = {"source_device_id": "B", "target_device_id": "A"}
    row = {"button": 1, "station_id": 8, "revision": 1}
    for scenario in ("mismatch", "late", "missing", "conflict", "confirmed", "lost"):
        with page.expect_request(path):
            submit.evaluate("el => { el.click(); el.click(); }")
        expect(submit).to_be_disabled()
        write = pending.pop()
        assert write.request.post_data_json == payload
        receipt = {**payload, "dry_run": False, "verified": True, "radio_slots": [row],
                   "buttons": [1], "integrity": VERIFIED}
        if scenario == "late":
            for room in ("A", "B"):
                source.locator(f'[data-radio-value="{room}"]').click()
        if scenario == "mismatch":
            receipt["target_device_id"] = "B"
        if scenario == "missing":
            receipt["buttons"] = [1, 6]
        if scenario in ("conflict", "confirmed"):
            slots["A"] = [{**row, "station_id": 7}] if scenario == "conflict" else [row]
        if scenario == "lost":
            write.fulfill(status=503, json={"detail": "unknown outcome"})
        else:
            write.fulfill(json=receipt)
        expect(submit).to_be_enabled()
        assert not pending
        if scenario == "late":
            expect(output).to_be_empty()
        elif scenario == "confirmed":
            expect(output).to_contain_text("verified")
            expect(page.locator('[data-slot="1"] strong')).to_have_text("News")
        else:
            expect(output).to_contain_text("not confirmed")


def test_real_preset_receipts_survive_save_copy_and_lost_delete_reply(monkeypatch):
    """Keep the server's transaction IDs and readbacks real; simulate only the two radios."""
    from xml.etree import ElementTree

    from basswiesn.app import db
    from basswiesn.app.models import Device, Station
    from basswiesn.app.routers import stations_presets
    from test_maintenance_reboot_safety import BUILD, ID, info

    source, target = ID, "BB22CC33DD44"
    memory = {source: {}, target: {}}
    writes = []

    class Radio:
        def __init__(self, _address, *, device_id, **_kwargs):
            self.device = device_id
            self.slots = memory[device_id]

        async def get_xml(self, path):
            if path == "/info":
                return info(self.device)
            assert path == "/presets"
            return "<presets>" + "".join(self.slots.values()) + "</presets>"

        async def post_xml(self, path, body):
            button = ElementTree.fromstring(body).attrib["id"]
            writes.append((self.device, path, button))
            if path == "/removePreset":
                del self.slots[button]
                raise TimeoutError("Radio applied deletion but did not reply")
            assert path == "/storePreset"
            self.slots[button] = body
            return "<ok/>"

    monkeypatch.setattr(stations_presets, "SoundTouchClient", Radio)
    monkeypatch.setattr(stations_presets, "_station_location_or_409", lambda *_: MUSIC["stream_url"])
    with db.SessionLocal() as store:
        for index, device in enumerate(memory, 41):
            store.add(Device(device_id=device, name=f"Room {index}", ip_address=f"192.0.2.{index}",
                             model="SoundTouch 30", firmware=BUILD, info_xml=info(device)))
        store.add(Station(**MUSIC))
        store.commit()

    with session("de", "chromium") as (page, url):
        open_dashboard(page, url, mode="standard")
        page.locator("#mobile-pages").select_option("presets")
        picker = page.locator("#preset-form")
        picker.locator(f'[data-radio-value="{source}"]').click()
        page.locator('[data-slot="3"]').click()
        picker.locator('button[type="submit"]').click()
        expect(page.locator("#preset-form-status")).to_contain_text("Preset 3 gespeichert", timeout=10_000)
        picker.locator(f'[data-radio-value="{target}"]').click()
        page.locator(f'#clone-source-device + .radio-button-picker [data-radio-value="{source}"]').click()
        page.locator(f'#clone-target-device + .radio-button-picker [data-radio-value="{target}"]').click()
        page.locator('#preset-clone-form button[type="submit"]').click()
        expect(page.locator("#preset-clone-output")).to_contain_text("am Zielradio geprüft: 3", timeout=10_000)
        expect(page.locator('[data-slot="3"] strong')).to_have_text("Music")
        page.once("dialog", lambda dialog: dialog.accept())
        page.locator('[data-delete-preset="3"]').click()
        expect(page.locator("#preset-result")).to_contain_text("Readback bestätigt", timeout=10_000)
        expect(page.locator('[data-delete-preset="3"]')).to_have_count(0)
        assert writes == [(source, "/storePreset", "3"), (target, "/storePreset", "3"),
                          (target, "/removePreset", "3")]
        assert "3" in memory[source] and not memory[target]
