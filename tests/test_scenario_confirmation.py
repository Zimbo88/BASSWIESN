"""Classic and LAB pages share mutable scene rows, not start approvals."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

import httpx
import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, DeviceActionJournal, MultiroomScenario, Station
from basswiesn.app.routers import multiroom
from basswiesn.app.services import lab_scenes, station_activation, zone_creation

if TYPE_CHECKING:
    from tests.test_lab_scenes import BASE, EDIT, ROOMS
    from tests.test_zone_creation_safety import MASTER, MEMBER, Rig
else:
    from test_lab_scenes import BASE, EDIT, ROOMS, rig as rig, web as web
    from test_zone_creation_safety import MASTER, MEMBER, Rig

pytestmark = pytest.mark.integration
CLASSIC = "/api/multiroom/scenarios"


def _blocked(response: httpx.Response) -> None:
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "SCENARIO_CHANGED"
    assert detail["command_sent"] is False
    assert detail["reconciliation_required"] is False


def _approval(web: TestClient, route: str) -> dict[str, Any]:
    preview = web.post(route + "/preview", json={})
    assert preview.status_code == 200 and not preview.json()["blocked"], preview.text
    return {"revision": preview.json()["revision"], "confirm": True}


def test_stale_classic_approval_never_retargets_edited_lab_scene(web: TestClient, rig: Rig) -> None:
    saved = web.post(BASE, json=ROOMS).json()
    route = f"{CLASSIC}/{saved['id']}"
    old = _approval(web, route)
    rig.constructors.clear()
    invalid: list[object] = [
        None, {}, [], {"confirm": True}, {"revision": old["revision"]},
        {**old, "confirm": 1}, {**old, "revision": []}, {**old, "volume": 50},
    ]
    for body in invalid:
        _blocked(web.post(route + "/activate", json=body))
    changed = {**saved, "master_device_id": MEMBER, "member_device_ids": [MASTER]}
    assert web.post(EDIT, json=changed).status_code == 200
    _blocked(web.post(route + "/activate", json=old))
    assert not rig.constructors and not rig.posts

    new = _approval(web, route)
    assert new != old
    receipt = web.post(route + "/activate", json=new)
    assert receipt.status_code == 200, receipt.text
    result = receipt.json()
    assert result["revision"] == new["revision"] and result["id"] == saved["id"]
    assert result["activated"] and result["result"]["preserve_volumes"]
    assert {row["device_id"] for row in result["result"]["verification"] if row["ok"]} == {MASTER, MEMBER}
    assert [key for key, path, _ in rig.posts if path == "/setZone"] == [MEMBER]
    assert all(path != "/volume" for _, path, _ in rig.posts)


@pytest.mark.parametrize("when", ["preview", "ownership", "first_write"])
def test_lab_edit_during_classic_preflight_blocks_first_write(
    web: TestClient, rig: Rig, monkeypatch: pytest.MonkeyPatch, when: str,
) -> None:
    saved = web.post(BASE, json=ROOMS).json()
    route = f"{CLASSIC}/{saved['id']}"
    changed = False

    def edit() -> None:
        nonlocal changed
        with app_db.SessionLocal() as db:
            data = lab_scenes.SceneEdit.model_validate({**saved, "name": "Changed"})
            lab_scenes.edit(db, data)
        changed = True

    if when == "preview":
        original_volume = multiroom._read_volume

        async def read_volume(device: Device) -> int | None:
            result = await original_volume(device)
            if not changed:
                edit()
            return result

        monkeypatch.setattr(multiroom, "_read_volume", read_volume)
        _blocked(web.post(route + "/preview", json={}))
        assert rig.constructors == [MASTER]
    else:
        body = _approval(web, route)
        rig.constructors.clear()
        if when == "ownership":
            prepare = zone_creation.Creation.prepare

            async def waiting(owner: zone_creation.Creation) -> None:
                edit()
                await prepare(owner)

            monkeypatch.setattr(zone_creation.Creation, "prepare", waiting)
        else:
            read = zone_creation.Creation.read

            async def changed_before_write(owner: zone_creation.Creation, identity: str, path: str) -> str:
                result = await read(owner, identity, path)
                if path == "/info" and not changed:
                    with app_db.SessionLocal() as db:
                        if db.query(DeviceActionJournal).filter_by(phase="ZONE_CREATION_WRITE_INTENT").first():
                            edit()
                return result

            monkeypatch.setattr(zone_creation.Creation, "read", changed_before_write)
        _blocked(web.post(route + "/activate", json=body))
        if when == "ownership":
            assert not rig.constructors
    assert changed and not rig.posts


@pytest.mark.parametrize("target", ["volume", "preserve", "station", "deleted", "device"])
def test_classic_approval_binds_catalogue_volume_and_identity(
    web: TestClient, rig: Rig, target: str,
) -> None:
    with app_db.SessionLocal() as db:
        station = Station(name="Office radio", stream_url="https://fixture.invalid/live")
        db.add(station)
        db.commit()
        station_id = station.id
    saved = web.post(CLASSIC, json={**ROOMS, "station_id": station_id, "volume": 15}).json()
    route = f"{CLASSIC}/{saved['id']}"
    body = _approval(web, route)
    with app_db.SessionLocal() as db:
        row = db.query(MultiroomScenario).filter_by(id=saved["id"]).one()
        if target == "volume":
            row.volume = 17
        elif target == "preserve":
            row.preserve_volumes = True
        elif target == "station":
            db.query(Station).filter_by(id=station_id).one().stream_url_resolved = "https://fixture.invalid/new"
        elif target == "device":
            db.query(Device).filter_by(device_id=MASTER).one().ip_address = "192.0.2.238"
        else:
            db.delete(row)
        db.commit()
    _blocked(web.post(route + "/activate", json=body))
    assert not rig.constructors and not rig.posts


def test_station_replaced_after_zone_write_requires_reconciliation(
    web: TestClient, rig: Rig, monkeypatch: pytest.MonkeyPatch,
) -> None:
    with app_db.SessionLocal() as db:
        station = Station(name="Office radio", stream_url="https://fixture.invalid/live")
        db.add(station)
        db.commit()
        station_id = station.id
    saved = web.post(CLASSIC, json={**ROOMS, "station_id": station_id}).json()
    route = f"{CLASSIC}/{saved['id']}"
    body = _approval(web, route)
    original = zone_creation.Creation.post

    async def replace_after_creation(owner: zone_creation.Creation, identity: str, path: str, xml: str) -> str:
        result = await original(owner, identity, path, xml)
        if path == "/setZone":
            with app_db.SessionLocal() as db:
                db.query(Station).filter_by(id=station_id).one().stream_url = "https://fixture.invalid/new"
                db.commit()
        return result

    async def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("A changed station must not be sent")

    monkeypatch.setattr(zone_creation.Creation, "post", replace_after_creation)
    monkeypatch.setattr(station_activation, "start_station", forbidden)
    response = web.post(route + "/activate", json=body)
    assert response.status_code == 502, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "SCENARIO_CHANGED" and detail["status"] == "DIVERGED"
    assert detail["reconciliation_required"] and not detail["automatic_retry"]
    assert [path for _, path, _ in rig.posts].count("/setZone") == 1


@pytest.mark.parametrize("after", ["/rebroadcastlatencymode", "/setZone", "/volume"])
def test_scene_edit_stops_remaining_group_and_volume_steps(
    web: TestClient, rig: Rig, monkeypatch: pytest.MonkeyPatch, after: str,
) -> None:
    saved = web.post(CLASSIC, json={**ROOMS, "volume": 8}).json()
    route = f"{CLASSIC}/{saved['id']}"
    approval = _approval(web, route)
    original = zone_creation.Creation.post

    async def edit_after_step(owner: zone_creation.Creation, identity: str, path: str, xml: str) -> str:
        result = await original(owner, identity, path, xml)
        if identity == MASTER and path == after:
            with app_db.SessionLocal() as db:
                row = db.query(MultiroomScenario).filter_by(id=saved["id"]).one()
                row.preserve_volumes = True
                db.commit()
        return result

    monkeypatch.setattr(zone_creation.Creation, "post", edit_after_step)
    response = web.post(route + "/activate", json=approval)
    assert response.status_code == 502, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "SCENARIO_CHANGED" and detail["reconciliation_required"]
    assert not detail["automatic_retry"] and rig.posts[-1][:2] == (MASTER, after)
    assert rig.volumes[MEMBER] == 24
    _blocked(web.post(route + "/activate", json=approval))


def test_invalid_scene_replacement_keeps_reviewed_selection(web: TestClient, rig: Rig) -> None:
    saved = web.post(CLASSIC, json={**ROOMS, "volume": "0", "trigger_button": "1"}).json()
    route = f"{CLASSIC}/{saved['id']}"
    old = _approval(web, route)
    for fields, code in (
        ({"volume": True}, 400), ({"volume": 2.5}, 400), ({"volume": 101}, 400),
        ({"volume": "bad"}, 400), ({"trigger_button": 7}, 400), ({"station_id": 1.5}, 400),
        ({"station_id": 234567}, 404), ({"safe_volume": 1}, 409),
        ({"set_start_volumes": True, "start_volumes": {MASTER: 4, MEMBER: 6}}, 400),
    ):
        response = web.post(CLASSIC, json={**ROOMS, **fields})
        assert response.status_code == code, (fields, response.text)
        assert _approval(web, route) == old
    assert not rig.constructors and not rig.posts
