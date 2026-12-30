"""Cloud document boundaries: use only the in-process app and isolated fixtures."""

import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.main import create_cloud_app
from basswiesn.app.models import Device, Preset

pytestmark = pytest.mark.integration
DEVICE_URL = "/streaming/account/HOME/device/"
MEDIA_TYPE = "application/vnd.bose.streaming-v1.2+xml"


def _add_device(identity: str, *, account: str = "HOME", ip: str = "192.0.2.1") -> None:
    with app_db.SessionLocal() as db:
        db.add(Device(device_id=identity, name=f"R&D {identity}", ip_address=ip,
                      info_xml=f"<info><margeAccountUUID>{account}</margeAccountUUID></info>"))
        db.add(Preset(device_id=identity, button=2, location=f"saved-{identity}"))
        db.commit()


@pytest.mark.parametrize("other_room", [False, True])
def test_device_get_matches_only_the_requested_fragment_of_the_account(other_room: bool) -> None:
    _add_device("B")
    if other_room:
        _add_device("A", ip="192.0.2.2")
    _add_device("C", account="OTHER", ip="192.0.2.3")
    with TestClient(create_cloud_app()) as client:
        response = client.get(DEVICE_URL + "B")
        account = client.get("/streaming/account/HOME/full")
    assert response.status_code == 200 and response.headers["content-type"] == MEDIA_TYPE
    device = ET.fromstring(response.content)
    assert device.tag == "device" and device.get("deviceid") == "B"
    assert device.findtext("name") == "R&D B"
    assert device.findtext("presets/preset/location") == "saved-B"
    devices = ET.fromstring(account.content).findall("devices/device")
    assert [row.get("deviceid") for row in devices] == (["A", "B"] if other_room else ["B"])
    # Preserve the exact successful legacy response (fragment, no XML prolog).
    assert response.content.startswith(b"<device ") and response.content in account.content
    assert ET.tostring(device) == ET.tostring(devices[-1])


@pytest.mark.parametrize("account,ip", [(None, None), ("OTHER", "192.0.2.2"), ("HOME", "127.0.0.1")])
def test_unknown_or_excluded_device_returns_only_the_requested_placeholder(
    account: str | None, ip: str | None,
) -> None:
    if account and ip:
        _add_device("UNAVAILABLE", account=account, ip=ip)
        _add_device("A")
    with TestClient(create_cloud_app()) as client:
        response = client.get(DEVICE_URL + "UNAVAILABLE")
    assert response.status_code == 200 and response.headers["content-type"] == MEDIA_TYPE
    device = ET.fromstring(response.content)
    assert device.tag == "device" and device.attrib == {"deviceid": "UNAVAILABLE"}
    assert [(child.tag, child.text) for child in device] == [
        ("createdOn", "2026-06-20T00:00:00.000+00:00"), ("updatedOn", "2026-06-20T00:00:00.000+00:00"),
    ]


@pytest.mark.parametrize("with_preset", [False, True])
def test_marge_full_embeds_the_standalone_payloads_in_one_document(with_preset: bool) -> None:
    if with_preset:
        with app_db.SessionLocal() as db:
            db.add(Preset(device_id="B", button=1, location="play?a=1&b=2", content_item_xml=(
                '<ContentItem xmlns:x="urn:extras"><itemName>R&amp;D</itemName><x:extra>test</x:extra></ContentItem>')))
            db.commit()
    url = "/v1/systems/devices/B"
    with TestClient(create_cloud_app()) as client:
        full = client.get(url)
        sources = client.get(url + "/sources")
        presets = client.get(url + "/presets")
    assert full.status_code == 200 and full.headers["content-type"] == "application/xml"
    assert sources.content.startswith(b"<?xml") and presets.content.startswith(b"<?xml")
    root = ET.fromstring(full.content)
    assert root.tag == "boseAccount" and [child.tag for child in root] == ["sources", "presets", "recents"]
    assert full.content.count(b"<?xml") == 1
    assert ET.tostring(root[0]).strip() == ET.tostring(ET.fromstring(sources.content))
    assert ET.tostring(root[1]).strip() == ET.tostring(ET.fromstring(presets.content))
    assert not list(root[2])
