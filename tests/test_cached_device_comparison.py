"""A stored capture is not a live check, and absence is not an identity match."""
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import ConfigBackup, Device
from test_maintenance_operator_journey import rooms  # noqa: F401

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(("xml", "evidence"), [
    ("", "UNKNOWN"),
    ('<info><name>Lobby</name></info>', "UNKNOWN"),
    ('<info deviceID=""/>', "UNKNOWN"),
    ('<info deviceID="desk"><name>Study &amp; Hall</name></info>', "MATCH"),
    ('<info deviceID="OTHER"><name>Wrong</name></info>', "MISMATCH"),
    ('<info deviceID="DESK" deviceId="OTHER"/>', "MISMATCH"),
    ('<error deviceID="DESK"><name>Wrong</name></error>', "UNKNOWN"),
    ('<info deviceID="DESK"', "UNKNOWN"),
    ('<!DOCTYPE info><info deviceID="DESK"/>', "UNKNOWN"),
])
def test_cached_device_requires_a_matching_info_envelope(rooms, xml, evidence):
    with app_db.SessionLocal() as db:
        db.query(Device).filter_by(device_id="DESK").one().info_xml = xml
        db.commit()
    item = rooms.get("/api/devices/DESK/live-summary").raise_for_status().json()
    assert item["device_id_matches_radio"] is (evidence == "MATCH")
    assert item["identity_status"] == evidence
    assert item["name"] == ("Study & Hall" if evidence == "MATCH" else "Room")
    summary = rooms.get("/api/devices/live-comparison?captured_only=false").raise_for_status().json()
    comparison = summary["comparison"]
    assert [row["device_id"] for row in comparison["device_id_mismatches"]] == (
        ["DESK"] if evidence == "MISMATCH" else []
    )
    assert set(comparison["unconfirmed_device_ids"]) == (
        {"DESK", "WEST"} if evidence == "UNKNOWN" else {"WEST"}
    )


@pytest.mark.parametrize("reply", ["other", "malformed", "expected"])
def test_endpoint_lists_belong_to_the_observed_radio(rooms, reply):
    with app_db.SessionLocal() as db:
        for identity in ("DESK", "WEST"):
            radio = db.query(Device).filter_by(device_id=identity).one()
            radio.info_xml = f'<info deviceID="{identity}"/>'
            found = identity if identity == "DESK" or reply != "other" else "OTHER"
            capture = f'<supportedURLs deviceID="{found}"><URL location="/info"/><URL location="/select"/></supportedURLs>'
            if reply == "malformed" and identity == "WEST":
                capture = capture.replace("supportedURLs", "error")
            db.add(ConfigBackup(device_id=identity, path=f"radio-log/{identity}/http/supportedURLs", content=capture))
        db.commit()
    result = rooms.get("/api/devices/live-comparison").raise_for_status().json()
    assert len(result["devices"]) == 2
    assert result["comparison"]["common_write_or_control"] == (["/select"] if reply == "expected" else [])
    assert result["comparison"]["common_read_or_probe"] == (["/info"] if reply == "expected" else [])
