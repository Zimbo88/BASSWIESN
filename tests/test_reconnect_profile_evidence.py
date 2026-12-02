"""A past listening test is neither current device verification nor an opt-in."""
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device
from basswiesn.app.services.live_radio_reconnect import preference
from test_maintenance_reboot_safety import BUILD, info

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("xml, firmware, matches", [
    (info("EXAMPLE"), BUILD, True),
    (info("EXAMPLE").replace("SCM", "SM2").replace("0x0924", "0x093C"), BUILD, False),
    (info("DIFFERENT"), BUILD, False),
    (info("EXAMPLE"), "27.0.7", False),
    ("<broken", BUILD, False),
])
def test_profile_evidence_does_not_certify_the_queried_unit(xml, firmware, matches):
    with app_db.SessionLocal() as db:
        db.add(Device(device_id="EXAMPLE", ip_address="192.0.2.42", name="Fixture",
                      model="SoundTouch 30", firmware=firmware, info_xml=xml))
        db.commit()
        result = preference(db, "EXAMPLE")
        assert result["enabled"] is False and result["state"] == "IDLE"
        assert result["hardware_validation"] == "OPEN"
        record = result["profile_evidence"]
        if matches:
            assert record["devices_tested"] == 1 and record["natural_finish_seconds"] == 21604
            assert record["profile"] == "soundtouch-30-scm-27.0.6.46330.5043500"
        else:
            assert record is None
