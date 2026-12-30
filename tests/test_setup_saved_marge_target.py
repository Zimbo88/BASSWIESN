"""Stored /info comparison is a preview-only hint, not a radio probe."""
import json

from fastapi import HTTPException
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device
from basswiesn.app.routers.setup_rebuild import available_devices, preview
from basswiesn.app.services.setup_rebuild.saved_marge_target import saved_marge_target

DEVICE = "A1B2C3D4E5F6"
TARGET = "192.0.2.10"
URL = "http://192.0.2.10:1516"


def _info(url: str, identity: str = DEVICE) -> str:
    return f'<info deviceID="{identity}"><margeURL>{url}</margeURL></info>'


def _check(xml: str, *, identity: str = DEVICE, verified: bool = True, port: int = 1516) -> str:
    return saved_marge_target(
        xml, device_id=identity, identity_verified=verified, target_host=TARGET, cloud_port=port,
        protected_ips={"192.0.2.55"},
    )


def test_literal_address_and_configured_cloud_port() -> None:
    assert _check(_info(URL + "/", DEVICE.lower())) == "SAME"
    assert _check(_info(URL), port=1517) == "DIFFERENT"
    assert _check(_info("http://192.0.2.100:1516")) == "DIFFERENT"
    assert _check(_info("https://content.api.bose.io")) == "DIFFERENT"
    assert _check(_info("https://192.0.2.10"), port=443) == "SAME"
    assert _check(_info(URL), port=0) == "UNKNOWN"
    assert _check(_info(URL), port=65536) == "UNKNOWN"


def test_reject_ambiguous_or_sensitive_addresses() -> None:
    for value in [
        "", "192.0.2.10:1516", "file:///etc/test", "http://user:pass@192.0.2.10:1516",
        URL + "/stream", URL + "?token=hidden", URL + "#part", URL + " ", URL + "/?",
        "http://192.0.2.10:", "http://192.0.2.10:0", "http://192.0.2.10:-1",
        "http://192.0.2.10:65536", "http://192.0.2.10:opaque", "http://192.0.2.10:01516",
        "http://19&#10;2.0.2.10:1516", "http://192.0.2.55:1516", "http://192.0.2.999:1516",
        "http://127.0.0.1:1516", "http://[::1]:1516", "http://192.0.2.10%2f:1516",
    ]:
        assert _check(_info(value)) == "UNKNOWN"


def test_only_single_direct_marge_url_and_matching_identity() -> None:
    assert _check(_info(URL), verified=False) == "UNKNOWN"
    for identity in ["", "UNVERIFIED-A", "000000000000", "FFFFFFFFFFFF", "A1B2C3D4E5F6 "]:
        assert _check(_info(URL, identity), identity=identity) == "UNKNOWN"
    xml = _info(URL)
    for invalid in [
        "", "<info", xml.replace("info", "other"), _info(URL, "A1B2C3D4E5F7"),
        xml.replace("deviceID", "id"), xml.replace("margeURL", "margeServerUrl"),
        xml.replace(URL, URL + "<child/>"), xml.replace(URL, URL + " " * 65536),
        xml.replace("</info>", f"<margeURL>{URL}</margeURL></info>"),
        f'<!DOCTYPE info [<!ENTITY x "{URL}">]>' + _info("&x;"),
    ]:
        assert _check(invalid) == "UNKNOWN"


def _device(identity: str, ip: str, url: str) -> Device:
    return Device(
        device_id=identity, name="Test", model="SoundTouch 20", ip_address=ip,
        firmware="27.0.6.46330.5043500 epdbuild.test", identity_verified=True, reachable=True,
        info_xml=_info(url, identity).replace(
            "</info>", "<moduleType>sm2</moduleType><variant>spotty</variant></info>"
        ),
    )


def test_preview_only_adds_code_to_each_existing_candidate() -> None:
    ids = [DEVICE, "A1B2C3D4E5F7", "A1B2C3D4E5F8"]
    with app_db.SessionLocal() as db:
        db.add_all([
            _device(ids[0], "192.0.2.61", URL),
            _device(ids[1], "192.0.2.62", "http://192.0.2.99:1516"),
            _device(ids[2], "192.0.2.63", URL + "?token=secret"),
        ])
        db.commit()
        original = {item["device_id"]: item for item in available_devices(db)}
        payload = {"device_ids": ids, "server_host": TARGET, "cloud_port": 1516, "playback_test": False}
        result = preview(payload, db)
        assert result["ready_for_start"] is True
        assert result["devices"] == [
            original[identity] | {"saved_marge_target": code}
            for identity, code in zip(ids, ["SAME", "DIFFERENT", "UNKNOWN"], strict=True)
        ]
        assert "192.0.2.99" not in json.dumps(result)
        assert "token=secret" not in json.dumps(result)
        assert not db.dirty
        assert all("saved_marge_target" not in item for item in available_devices(db))


def test_protected_candidate_rejected_before_comparison() -> None:
    with app_db.SessionLocal() as db:
        db.add(_device("CCDDEEFF0011", "192.0.2.64", URL))
        db.commit()
        with pytest.raises(HTTPException) as exc:
            preview({"device_ids": ["CCDDEEFF0011"], "server_host": TARGET}, db)
        assert exc.value.status_code == 400
