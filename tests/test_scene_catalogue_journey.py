"""An alternative scene editor writes to the same catalogue, never the radios."""
import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device

pytestmark = pytest.mark.integration
MAIN = "/api/multiroom/scenarios"
LEGACY = MAIN + "-safe"
CHOICE = {"name": "Evening", "master_device_id": "DEMOA", "member_device_ids": ["DEMOB"]}


@pytest.fixture
def web():
    with TestClient(create_web_app(background_tasks=False)) as client:
        with app_db.SessionLocal() as db:
            for index, key in enumerate(("DEMOA", "DEMOB", "CCDDEEFF0011")):
                db.add(Device(device_id=key, name=f"Room {index}", ip_address=f"192.168.50.{111 + index}",
                              reachable=index != 1))
            db.commit()
        yield client


@pytest.mark.parametrize("route", [MAIN, LEGACY])
@pytest.mark.parametrize(("changes", "status"), [
    ({"member_device_ids": ["MISSING"]}, 404),
    ({"master_device_id": "MISSING"}, 404),
    ({"member_device_ids": ["DEMOA", "DEMOB"]}, 400),
    ({"member_device_ids": ["CCDDEEFF0011"]}, 403),
    ({"master_device_id": "CCDDEEFF0011"}, 403),
    ({"name": "   "}, 400),
    ({"station_id": 404}, 404),
])
def test_both_editors_refuse_invalid_scenes_without_creating_a_record(web, route, changes, status):
    response = web.post(route, json={**CHOICE, **changes})
    assert response.status_code == status
    assert web.get(MAIN).json() == []
    assert web.get(LEGACY).json()["items"] == []


def test_legacy_create_never_overwrites_a_same_named_scene(web):
    initial = web.post(LEGACY, json={**CHOICE, "member_device_ids": ["DEMOB", "DEMOB"]}).raise_for_status().json()
    assert initial["members"] == ["DEMOB"] and initial["leader"] == "DEMOA"
    assert initial["device_policy_respected"] and initial["warnings"][0]["device_id"] == "DEMOB"
    stored, = web.get(MAIN).json()
    assert stored["preserve_volumes"] and not stored["stored_on_radio"]
    assert web.post(LEGACY, json={**CHOICE, "name": " Evening ", "volume": 87}).status_code == 409
    assert web.get(MAIN).json() == [stored]


def test_legacy_result_cannot_claim_policy_when_a_member_disappears(web):
    web.post(LEGACY, json=CHOICE).raise_for_status()
    with app_db.SessionLocal() as db:
        db.query(Device).filter_by(device_id="DEMOB").delete()
        db.commit()
    row, = web.get(LEGACY).json()["items"]
    assert row["device_policy_respected"] is False
    assert row["members"] == ["DEMOB"]
    assert any(item["device_id"] == "DEMOB" for item in row["warnings"])
