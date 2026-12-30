"""Exercise the LAB shortcuts against the actual, mocked radio transactions."""

from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.core.errors import rejection_status
from basswiesn.app.core.rejections import StateConflict
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device, DeviceActionJournal, MultiroomScenario, RuntimeState, Setting
from basswiesn.app.routers import multiroom
from basswiesn.app.services import live_radio_reconnect, station_playback, zone_creation, zone_start
from basswiesn.app.services.device_policy import device_lock
from basswiesn.app.services.device_transactions import device_transaction
from basswiesn.app.services.playback_safety_gate import load_playback_safety_gate
from basswiesn.app.services.setup_rebuild.audio_safety import load_audio_safety
from basswiesn.app.services.station_reserve import catalog_revision
from test_station_playback_safety import ID, run
from test_station_playback_safety import rig as station_rig  # noqa: F401
from test_settings_write_safety import BUILD, info
from test_zone_creation_safety import ADDRESSES, MASTER, MEMBER
from test_zone_creation_safety import rig as zone_rig  # noqa: F401

pytestmark = pytest.mark.integration
SLOTS = "/api/lab/room-favorites/slots/" + ID
GROUPS = "/api/lab/room-favorites/groups"
STATUS = GROUPS + "/status"
ACTIVE = f'<zone master="{MASTER}"><member ipaddress="192.0.2.62">{MEMBER}</member></zone>'


def lab(enabled=True):
    with app_db.SessionLocal() as db:
        mode = db.query(Setting).filter_by(key="ui_mode").one_or_none() or Setting(key="ui_mode")
        mode.value = "lab" if enabled else "standard"
        db.add(mode)
        db.commit()


@pytest.fixture
def web():
    with TestClient(create_web_app(background_tasks=False)) as client:
        yield client


def assign(web, rig):
    lab()
    bank = web.get(SLOTS).json()
    assert [s["number"] for s in bank["slots"]] == list(range(7, 13))
    edit = {
        "number": 7,
        "revision": bank["slots"][0]["revision"],
        "station": {"station_id": rig.station.id, "catalog_revision": catalog_revision(rig.station)},
    }
    for number in (1, 13, "7", True, 7.0):
        assert web.post(SLOTS, json={**edit, "number": number}).status_code == 422
    response = web.post(SLOTS, json=edit)
    assert response.status_code == 200, response.text
    assigned = response.json()["slots"][0]
    assert assigned["available"]
    assert assigned["revision"] != edit["revision"]
    stale = web.post(SLOTS, json=edit)
    assert stale.status_code == 409
    assert stale.json() == {"detail": {"code": "FAVORITE_CHANGED"}}
    assert rig.constructed == 0
    return {"number": 7, "revision": assigned["revision"]}


def play(rig, ref, **kwargs):
    # This fixture calls the router directly, outside the web exception handler.
    try:
        return run(rig, trigger="webui", trigger_type="station", dry_run=False, room_slot=ref, **kwargs)
    except StateConflict as exc:
        return {"rejected": True, "status_code": rejection_status(exc), "detail": exc.detail}


def test_virtual_play_is_an_explicit_verified_station_select(web, station_rig):
    lab(False)
    assert web.get(SLOTS).status_code == 409
    ref = assign(web, station_rig)
    assert play(station_rig, ref, target_volume=60)["rejected"]
    assert play(station_rig, dict(ref, number=8))["rejected"]
    assert not station_rig.constructed
    result = play(station_rig, ref)
    assert result.get("verified") is True, result
    assert [path for path, _ in station_rig.posts] == ["/select"]


@pytest.mark.parametrize("reason", ["edited_station", "cleared", "protected", "lab_off"])
def test_stale_shortcuts_rejected_before_transport(web, station_rig, reason):
    rig = station_rig
    ref = assign(web, rig)
    if reason == "edited_station":
        rig.station.stream_url = "https://example.invalid/other"
        rig.db.commit()
        assert not web.get(SLOTS).json()["slots"][0]["available"]
    elif reason == "cleared":
        cleared = web.post(SLOTS, json={**ref, "station": None}).json()["slots"][0]
        assert not cleared["available"]
        assert assign(web, rig) != ref
    elif reason == "protected":
        rig.device.ip_address = "192.168.50.25"
        rig.db.commit()
        assert web.get(SLOTS).status_code >= 400
    else:
        lab(False)
    assert play(rig, ref)["rejected"]
    assert not rig.constructed


def rooms(web):
    lab()
    group = {"name": "Evening", "master_device_id": MASTER, "member_device_ids": [MEMBER]}
    assert web.post(GROUPS, json={**group, "station_id": 22}).status_code == 422
    assert web.post(GROUPS, json={**group, "member_device_ids": [MASTER]}).status_code == 409
    response = web.post(GROUPS, json=group)
    assert response.status_code == 200, response.text
    saved = response.json()
    duplicate = web.post(GROUPS, json=group)
    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": {"code": "GROUP_NAME_USED"}}
    assert web.get(GROUPS).json() == [saved]
    return {
        "room_group": {"id": saved["id"], "revision": saved["revision"]},
        "master_device_id": MASTER,
        "member_device_ids": [MEMBER],
        "preserve_volumes": True,
        "set_start_volumes": False,
        "station_id": None,
        "start_volumes": {},
        "latency_mode": "SYNC_TO_ZONE",
        "memory_checked": True,
        "dry_run": False,
    }


def check_status(web, body):
    status = web.post(STATUS, json=body["room_group"])
    assert status.status_code == 200, status.text
    assert status.headers["Cache-Control"] == "no-store"
    result = status.json()
    assert {k: result[k] for k in ("id", "revision")} == body["room_group"]
    return result["topology"]


def reviewed(web, body):
    topology = check_status(web, body)
    assert topology["state"] == "SEPARATE" and len(topology["observed_revision"]) == 64
    return {**body, "room_group": {**body["room_group"], "observed_revision": topology["observed_revision"]}}


def test_group_preview_then_confirm_preserves_distinct_levels(web, zone_rig):
    body = rooms(web)
    zone_rig.volumes.update({MASTER: 11, MEMBER: 25})
    assert not zone_rig.constructors
    assert web.post("/api/multiroom/set", json=body).status_code == 409
    assert not zone_rig.constructors
    initial = body
    body = reviewed(web, body)
    assert zone_rig.calls == [(key, path) for key in (MASTER, MEMBER) for path in ("/info", "/getZone")]
    assert web.post("/api/multiroom/preview", json=body).json()["dry_run"]
    assert not zone_rig.posts
    response = web.post("/api/multiroom/set", json=body)
    assert response.status_code == 200, response.text
    assert all(v["ok"] for v in response.json()["verification"])
    assert zone_rig.backups_at_write and all(zone_rig.backups_at_write)
    assert "/volume" not in [path for _, path, _ in zone_rig.posts]
    assert zone_rig.volumes == {MASTER: 11, MEMBER: 25}
    # A browser that lost the confirmation response must not recreate
    # an already verified zone, even when it retries the very same body.
    commands = zone_rig.posts.copy()
    assert check_status(web, initial)["state"] == "MATCHED"
    assert web.post("/api/multiroom/set", json=body).status_code == 409
    assert zone_rig.posts == commands


def test_saved_group_cannot_silently_change_a_plan(web, zone_rig):
    body = reviewed(web, rooms(web))
    zone_rig.constructors.clear()
    for change in (
        {"station_id": 1},
        {"preset_button": 3},
        {"set_start_volumes": True},
        {"member_device_ids": []},
        {"preserve_volumes": False},
        {"start_volumes": {MEMBER: 50}},
    ):
        assert web.post("/api/multiroom/set", json={**body, **change}).status_code == 409
    with app_db.SessionLocal() as db:
        db.query(MultiroomScenario).one().trigger_button = 1
        db.commit()
    assert not web.get(GROUPS).json()
    for path in ("preview", "set"):
        assert web.post("/api/multiroom/" + path, json=body).status_code == 409
    assert not zone_rig.constructors


@pytest.mark.parametrize(
    "coordinator,member,state,role",
    [
        (ACTIVE, f'<zone master="{MASTER}"/>', "MATCHED", "MEMBER"),
        (ACTIVE, "<zone/>", "INCONSISTENT", "DISAGREES"),
        ("<zone/>", f'<zone master="{MASTER}"/>', "INCONSISTENT", "DISAGREES"),
        (ACTIVE, '<zone master="OUTSIDE"/>', "CONFLICT", "FOREIGN"),
        ("<zone/>", f'<zone master="{MEMBER}"><member>{MASTER}</member></zone>', "CONFLICT", "FOREIGN"),
        (ACTIVE, ACTIVE.replace("192.0.2.62", "192.0.2.81"), "CONFLICT", "FOREIGN"),
        ("<zone/>", '<zone deviceID="OUTSIDE"/>', "UNKNOWN", "INVALID"),
        ("<zone/>", '<zone senderIPAddress="192.0.2.156"/>', "CONFLICT", "FOREIGN"),
        ("<zone/>", '<zone state="failed"/>', "UNKNOWN", "INVALID"),
        ("<zone/>", "<zone><other/></zone>", "UNKNOWN", "INVALID"),
        ("<zone/>", "<bad", "UNKNOWN", "INVALID"),
    ],
)
def test_readback_classifies_and_blocks_unreviewable_topologies(
    web, zone_rig, coordinator, member, state, role
):
    group = rooms(web)
    previous = reviewed(web, group)
    zone_rig.zones.update({MASTER: coordinator, MEMBER: member})
    result = check_status(web, group)
    assert result["state"] == state and result["observed_revision"] is None
    assert result["rooms"][1] == {"device_id": MEMBER, "role": role}
    assert "OUTSIDE" not in str(result) and "192.0.2." not in str(result)
    assert web.post("/api/multiroom/set", json=previous).status_code == 409
    assert not zone_rig.posts


@pytest.mark.parametrize("reason", ["timeout", "wrong_model", "new_identity"])
def test_no_assumption_of_standalone_when_readback_is_missing(web, zone_rig, reason):
    body = rooms(web)
    if reason == "timeout":
        zone_rig.fail_initial = "/getZone"
    elif reason == "wrong_model":
        zone_rig.build = "27.0.7.unknown"
    else:
        zone_rig.changed = True
        zone_rig.wrong_identity = MEMBER
    result = check_status(web, body)
    assert result["state"] == "UNKNOWN" and result["observed_revision"] is None
    assert result["rooms"][1]["role"] == ("UNAVAILABLE" if reason == "timeout" else "IDENTITY_MISMATCH")
    if reason != "timeout":
        assert (MEMBER, "/getZone") not in zone_rig.calls
    assert not zone_rig.posts


def test_all_guards_run_before_status_opens_a_transport(web, zone_rig):
    ref = rooms(web)["room_group"]
    assert web.post(STATUS, json={**ref, "member_device_ids": ["OTHER"]}).status_code == 422
    assert web.post(STATUS, json={**ref, "revision": "0" * 64}).status_code == 409
    lab(False)
    assert web.post(STATUS, json=ref).status_code == 409
    lab()
    with app_db.SessionLocal() as db:
        db.query(Device).filter_by(device_id=MEMBER).one().ip_address = "::ffff:" + ADDRESSES[MASTER]
        db.commit()
    assert web.post(STATUS, json=ref).status_code == 409
    with app_db.SessionLocal() as db:
        db.query(Device).filter_by(device_id=MEMBER).one().ip_address = "192.168.50.25"
        db.commit()
    assert web.post(STATUS, json=ref).status_code >= 400
    assert not zone_rig.constructors


def test_unexpected_peer_after_group_creation_never_counts_as_verified(web, zone_rig, monkeypatch):
    body = reviewed(web, rooms(web))

    def factory(*args, **kwargs):
        client = zone_rig.factory(*args, **kwargs)
        read = client.get_xml

        async def unverified_member(path):
            if (
                path == "/getZone"
                and args[0] == ADDRESSES[MEMBER]
                and any(action == "/setZone" for _, action, _ in zone_rig.posts)
            ):
                return f'<zone master="{MASTER}" senderIPAddress="192.0.2.111"/>'
            return await read(path)

        client.get_xml = unverified_member
        return client

    monkeypatch.setattr(multiroom, "SoundTouchClient", factory)
    result = web.post("/api/multiroom/set", json=body)
    assert result.status_code == 502 and result.json()["detail"]["reconciliation_required"]
    assert result.json()["detail"]["verification"][1]["ok"] is False
    assert sum(path == "/setZone" for _, path, _ in zone_rig.posts) == 1


def test_saved_group_final_read_rechecks_sender_after_verified_write(web, zone_rig, monkeypatch):
    body = reviewed(web, rooms(web))
    post = zone_creation.Creation.post

    async def drift(owner, identity, path, xml):
        response = await post(owner, identity, path, xml)
        if path == "/setZone":
            zone_rig.zones[MEMBER] = f'<zone master="{MASTER}" senderIPAddress="192.0.2.111"/>'
        return response

    monkeypatch.setattr(zone_creation.Creation, "post", drift)
    reply = web.post("/api/multiroom/set", json=body)
    assert reply.status_code == 502, reply.text
    detail = reply.json()["detail"]
    assert detail["reconciliation_required"] and detail["verification"][1]["ok"] is False
    assert sum(path == "/setZone" for _, path, _ in zone_rig.posts) == 1


@pytest.mark.parametrize("after_first", [False, True])
def test_selected_rooms_change_coordinator_after_intent(web, zone_rig, monkeypatch, after_first):
    body = reviewed(web, rooms(web))
    changed = False

    def factory(*args, **kwargs):
        client = zone_rig.factory(*args, **kwargs)
        read = client.get_xml

        async def change_after_intent(path):
            nonlocal changed
            if (
                path == "/info"
                and not changed
                and bool(zone_rig.posts) == after_first
                and has_intent("ZONE_CREATION_WRITE_INTENT")
            ):
                # Both radios are known and selected. Scope checks alone
                # cannot catch a change of coordinator between the two.
                zone_rig.zones = dict.fromkeys(
                    ADDRESSES, f'<zone master="{MEMBER}"><member>{MASTER}</member></zone>'
                )
                changed = True
            return await read(path)

        client.get_xml = change_after_intent
        return client

    monkeypatch.setattr(multiroom, "SoundTouchClient", factory)
    result = web.post("/api/multiroom/set", json=body)
    assert changed
    assert result.status_code == (502 if after_first else 409), result.text
    assert [path for _, path, _ in zone_rig.posts] == (["/rebroadcastlatencymode"] if after_first else [])
    detail = result.json()["detail"]
    assert detail["error"] == "FAVORITE_TOPOLOGY_CHANGED"
    assert detail["reconciliation_required"] is after_first
    assert detail["automatic_retry"] is False


def test_coherent_partial_group_can_be_rejoined_only_after_new_review(web, zone_rig, monkeypatch):
    other = "CREATE-OTHER"
    monkeypatch.setitem(ADDRESSES, other, "192.0.2.63")
    with app_db.SessionLocal() as db:
        db.add(
            Device(
                device_id=other,
                ip_address=ADDRESSES[other],
                name=other,
                model="SoundTouch 30",
                firmware=BUILD,
                info_xml=info(device_id=other),
            )
        )
        db.commit()
    zone_rig.zones[other], zone_rig.volumes[other], zone_rig.latency[other] = "<zone/>", 31, "SYNC_TO_ROOM"
    body = rooms(web)
    body["member_device_ids"].append(other)
    data = {"name": "Evening + 1", "master_device_id": MASTER, "member_device_ids": [MEMBER, other]}
    response = web.post(GROUPS, json=data).json()
    body["room_group"] = {key: response[key] for key in ("id", "revision")}
    previous = reviewed(web, body)
    zone_rig.zones.update({MASTER: ACTIVE, MEMBER: f'<zone master="{MASTER}"/>'})
    result = check_status(web, body)
    assert result["state"] == "PARTIAL"
    assert [r["role"] for r in result["rooms"]] == ["COORDINATOR", "MEMBER", "STANDALONE"]
    assert result["observed_revision"] != previous["room_group"]["observed_revision"]
    assert web.post("/api/multiroom/set", json=previous).status_code == 409
    assert not zone_rig.posts
    body["room_group"]["observed_revision"] = result["observed_revision"]
    assert web.post("/api/multiroom/preview", json=body).status_code == 200 and not zone_rig.posts
    response = web.post("/api/multiroom/set", json=body)
    assert response.status_code == 200, response.text
    assert len(response.json()["verification"]) == 3
    assert not any(path == "/volume" for _, path, _ in zone_rig.posts)
    assert zone_rig.volumes[other] == 31


def has_intent(phase):
    with app_db.SessionLocal() as db:
        return db.query(DeviceActionJournal).filter_by(phase=phase).first() is not None


def test_slot_changed_while_acquiring_ownership_never_opens_transport(web, station_rig, monkeypatch):
    ref = assign(web, station_rig)

    @asynccontextmanager
    async def delayed(targets):
        async with device_transaction(targets):
            assert web.post(SLOTS, json={**ref, "station": None}).status_code == 200
            yield

    monkeypatch.setattr(station_playback, "device_transaction", delayed)
    result = play(station_rig, ref)
    assert result["detail"]["code"] == "FAVORITE_CHANGED"
    assert not station_rig.constructed


def test_group_deleted_while_acquiring_ownership_never_opens_transport(web, zone_rig, monkeypatch):
    body = reviewed(web, rooms(web))
    zone_rig.constructors.clear()

    @asynccontextmanager
    async def delayed(targets):
        async with device_transaction(targets):
            with app_db.SessionLocal() as other:
                other.delete(other.query(MultiroomScenario).one())
                other.commit()
            yield

    monkeypatch.setattr(zone_start, "device_transaction", delayed)
    result = web.post("/api/multiroom/set", json=body)
    assert result.status_code == 409
    assert result.json()["detail"]["error"] == "FAVORITE_CHANGED"
    assert not zone_rig.constructors


def test_edit_after_dispatch_does_not_interrupt_owned_mute_and_readback(web, station_rig):
    rig = station_rig
    ref = assign(web, rig)
    gates = []

    def observe_gate():
        with app_db.SessionLocal() as observer:
            gates.append(load_playback_safety_gate(observer, ID)["state"])
        if len(gates) == 1:
            assert web.post(SLOTS, json={**ref, "station": None}).status_code == 200

    rig.after_write = observe_gate
    result = play(rig, ref, safe_volume=2)
    assert result.get("verified") is True, result
    assert [path for path, _ in rig.posts] == ["/volume", "/key", "/key", "/select", "/key", "/key"]
    assert gates[:4] == ["ARMED"] * 4
    assert not load_playback_safety_gate(rig.db, ID)


@pytest.mark.parametrize("safe_volume", [None, 2, 5])
def test_slot_cleared_in_another_tab_during_last_read_blocks_first_command(web, station_rig, safe_volume):
    rig = station_rig
    ref = assign(web, rig)
    recovery = '{"generation":"prior-station","phase":"PENDING"}'
    key = live_radio_reconnect.PREFIX + ID
    rig.db.add(RuntimeState(key=key, value=recovery))
    rig.db.commit()
    if safe_volume == 5:
        # Already at the approved level, so the first command would be MUTE.
        rig.raw["/volume"] = rig.raw["/volume"].replace(">15<", ">5<")
    changed = False

    def clear_after_intent(path):
        nonlocal changed
        if not changed and path == "/sources" and has_intent("STATION_WRITE_INTENT"):
            assert device_lock(ID).owned_by_current_task()
            assert web.post(SLOTS, json={**ref, "station": None}).status_code == 200
            changed = True

    rig.after_read = clear_after_intent
    result = play(rig, ref, safe_volume=safe_volume)
    assert changed and not rig.posts
    assert result["status_code"] == 409
    assert result["detail"]["code"] == "FAVORITE_CHANGED"
    assert result["detail"]["status"] == "BLOCKED"
    assert not result["detail"]["reconciliation_required"]
    assert not load_playback_safety_gate(rig.db, ID)
    assert not load_audio_safety(rig.db, ID).locked
    with app_db.SessionLocal() as observer:
        assert observer.query(RuntimeState).filter_by(key=key).one().value == recovery


@pytest.mark.parametrize("change", ["changed", "deleted", "lab_off"])
def test_group_changed_by_another_tab_after_latency_intent_sends_no_write(web, zone_rig, monkeypatch, change):
    body = reviewed(web, rooms(web))
    changed = False

    def factory(*args, **kwargs):
        client = zone_rig.factory(*args, **kwargs)
        read = client.get_xml

        async def change_after_intent(path):
            nonlocal changed
            result = await read(path)
            if not changed and path == "/info" and has_intent("ZONE_CREATION_WRITE_INTENT"):
                assert all(device_lock(key).owned_by_current_task() for key in (MASTER, MEMBER))
                with app_db.SessionLocal() as other:
                    row = other.query(MultiroomScenario).one()
                    if change == "deleted":
                        other.delete(row)
                    elif change == "changed":
                        row.name = "Morning"
                    else:
                        other.query(Setting).filter_by(key="ui_mode").one().value = "standard"
                    other.commit()
                changed = True
            return result

        client.get_xml = change_after_intent
        return client

    monkeypatch.setattr(multiroom, "SoundTouchClient", factory)
    result = web.post("/api/multiroom/set", json=body)
    assert changed and not zone_rig.posts
    assert result.status_code == 409
    detail = result.json()["detail"]
    assert detail["error"] == "FAVORITE_CHANGED"
    assert detail["status"] == "BLOCKED" and not detail["reconciliation_required"]
    assert has_intent("ZONE_CREATION_BLOCKED")
