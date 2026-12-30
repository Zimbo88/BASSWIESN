"""Thirty simulated network days. Real HTTP routes, persistence and zone services."""

from types import SimpleNamespace
from xml.etree import ElementTree as ET

import httpx
import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import ConfigBackup, Device, DeviceActionJournal
from basswiesn.app.routers import multiroom
from basswiesn.app.services import zone_changes, zone_creation
from basswiesn.app.services.device_policy import device_lock
from test_settings_write_safety import BUILD, info

pytestmark = pytest.mark.integration
MASTER, LEFT, RIGHT = "SIM-MASTER", "SIM-LEFT", "SIM-RIGHT"
VOLUMES = {MASTER: 12, LEFT: 23, RIGHT: 34}
ALONE = "<zone />"


class Radios:
    def __init__(self, missing):
        self.missing = missing
        self.ips = {MASTER: "192.0.2.61", LEFT: "192.0.2.62", RIGHT: "192.0.2.63"}
        self.zones = dict.fromkeys(VOLUMES, ALONE)
        self.latency = dict.fromkeys(VOLUMES, "SYNC_TO_ROOM")
        self.posts = []
        self.reads = []
        self.offline = False
        self.reused = False

    def factory(self, ip, **kwargs):
        rig = self
        room = next(name for name, addr in self.ips.items() if addr == ip)

        class Client:
            async def get_xml(self, path):
                rig.reads.append((ip, path))
                if room == rig.missing and rig.offline:
                    raise httpx.ReadTimeout("Wi-Fi lost")
                if path == "/info":
                    return info(device_id="ANOTHER-RADIO" if room == rig.missing and rig.reused else room)
                if path == "/getZone":
                    return rig.zones[room]
                if path == "/volume":
                    return f"<volume><actualvolume>{VOLUMES[room]}</actualvolume></volume>"
                assert path == "/rebroadcastlatencymode"
                return f'<rebroadcastlatencymode mode="{rig.latency[room]}" />'

            async def post_xml(self, path, xml):
                rig.posts.append((room, path))
                assert all(device_lock(key).owned_by_current_task() for key in VOLUMES)
                if path == "/rebroadcastlatencymode":
                    rig.latency[room] = ET.fromstring(xml).attrib["mode"]
                else:
                    assert path == "/setZone" and room == MASTER
                    members = {node.text for node in ET.fromstring(xml).findall("member")}
                    if members:
                        assert members == {LEFT, RIGHT}
                        # The coordinator has accepted the command. One speaker
                        # loses Wi-Fi before it receives the membership change.
                        rig.zones = dict.fromkeys(VOLUMES, xml)
                        rig.zones[rig.missing] = ALONE
                        rig.offline = True
                        rig.reads.clear()
                    else:
                        rig.zones = dict.fromkeys(VOLUMES, ALONE)
                        # Do not let preflight reads satisfy read-back assertions.
                        rig.reads.clear()
                        raise httpx.ReadTimeout("clear applied; reply lost")
                return "<status>OK</status>"

        return Client()


@pytest.mark.parametrize("missing", [LEFT, RIGHT])
def test_zone_survives_repeated_partial_join_address_reuse_and_recovery(monkeypatch, missing):
    radios = Radios(missing)
    with app_db.SessionLocal() as db:
        for name, ip in radios.ips.items():
            db.add(Device(device_id=name, ip_address=ip, name=name, model="SoundTouch 30",
                          firmware=BUILD, info_xml=info(device_id=name)))
        db.commit()

    async def skip_delay(seconds):
        pass

    monkeypatch.setattr(multiroom, "SoundTouchClient", radios.factory)
    # Keep asyncio in TestClient and unrelated tasks untouched.
    for service in (zone_creation, zone_changes):
        monkeypatch.setattr(service, "asyncio", SimpleNamespace(sleep=skip_delay))
    payload = {"master_device_id": MASTER, "memory_checked": True, "dry_run": False}
    with TestClient(create_web_app(background_tasks=False)) as client:
        # The days describe the simulated DHCP lease schedule, not wall-clock uptime.
        for day in range(1, 31, 3):
            radios.posts.clear()
            old_ip = radios.ips[missing]
            response = client.post("/api/multiroom/set", json={
                **payload, "member_device_ids": [LEFT, RIGHT], "preserve_volumes": True,
            })
            assert response.status_code == 502, (day, response.text)
            detail = response.json()["detail"]
            assert detail["status"] == "DIVERGED"
            assert detail["reconciliation_required"] and not detail["automatic_retry"]
            assert radios.posts.count((MASTER, "/setZone")) == 1
            assert (old_ip, "/info") in radios.reads
            assert radios.zones[missing] == ALONE != radios.zones[MASTER]
            assert sum(zone != ALONE for zone in radios.zones.values()) == 2
            assert all(not device_lock(key).locked() for key in VOLUMES)

            # Next day the old IP responds, but belongs to someone else.
            writes = list(radios.posts)
            radios.offline, radios.reused = False, True
            radios.reads.clear()
            response = client.post("/api/multiroom/clear", json=payload)
            assert response.status_code == 409, (day + 1, response.text)
            assert (old_ip, "/info") in radios.reads
            assert (old_ip, "/getZone") not in radios.reads
            assert radios.posts == writes

            # Simulate fresh inventory; the coordinator still reports the old IP.
            new_ip = f"192.0.2.{100 + day}"
            radios.ips[missing], radios.reused = new_ip, False
            with app_db.SessionLocal() as db:
                db.query(Device).filter_by(device_id=missing).one().ip_address = new_ip
                db.commit()
            response = client.post("/api/multiroom/clear", json=payload)
            assert response.status_code == 409, response.text
            assert response.json()["detail"]["error"] == "ZONE_UNKNOWN_PARTICIPANT"
            assert radios.posts == writes

            # Day three: the reconnected member and the group agree again.
            # Only a new explicit action may clear them, even after a timeout.
            radios.zones = dict.fromkeys(VOLUMES, radios.zones[MASTER].replace(old_ip, new_ip))
            radios.reads.clear()
            response = client.post("/api/multiroom/clear", json=payload)
            assert response.status_code == 200, (day + 2, response.text)
            result = response.json()
            assert result["cleared"] and result["transport_error"] == "ReadTimeout"
            assert {key for key, state in result["verification"].items() if state["ok"]} == set(VOLUMES)
            for ip in radios.ips.values():
                assert (ip, "/info") in radios.reads and (ip, "/getZone") in radios.reads
            assert radios.posts == [*writes, (MASTER, "/setZone")]
            assert not any(path == "/volume" for _, path in radios.posts)
            assert all(not device_lock(key).locked() for key in VOLUMES)

    with app_db.SessionLocal() as db:
        journal = db.query(DeviceActionJournal)
        assert journal.filter_by(phase="ZONE_CREATION_DIVERGED", verified=False).count() == 10
        assert journal.filter_by(phase="VERIFIED", verified=True).count() == 10
        assert db.query(ConfigBackup).count() == 20
