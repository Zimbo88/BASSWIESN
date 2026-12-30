from pathlib import Path
from key_action_fixtures import complete_key_client, establish_key_identity
from uuid import uuid4
import pytest

from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import PlayHistory, RuntimeState, ScheduledAction, Setting, Station
from basswiesn.app.services import alarm_engine, radio_commands, station_activation
from basswiesn.app.services.alarm_engine import run_alarm_engine_once
from basswiesn.app.models import Device, DeviceActionJournal
from basswiesn.app.routers.multiroom import split_csv, zone_payload


def _zone_identity_client(client_type):
    """Existing topology simulations now also provide exact identity readback."""
    from test_settings_write_safety import info
    class IdentityClient(client_type):
        async def get_xml(self, path):
            if path == "/info":
                with app_db.SessionLocal() as db:
                    device = db.query(Device).filter_by(ip_address=self.ip_address).one()
                    return info(device_id=device.device_id)
            if path == "/rebroadcastlatencymode":
                return '<rebroadcastlatencymode mode="SYNC_TO_ZONE" />'
            return await super().get_xml(path)
    return IdentityClient


def _prepare_zone_inventory():
    from test_settings_write_safety import BUILD, info
    with app_db.SessionLocal() as db:
        for device in db.query(Device).all():
            device.model, device.firmware = "SoundTouch 30", BUILD
            device.info_xml = info(device_id=device.device_id)
        db.commit()


def test_zone_payload_excludes_master_from_members():
    master = Device(device_id="MASTER01", ip_address="192.0.2.10")
    members = [
        Device(device_id="MASTER01", ip_address="192.0.2.10"),
        Device(device_id="MEMBER01", ip_address="192.0.2.11"),
    ]

    xml = zone_payload(master, members)

    assert xml == '<zone master="MASTER01"><member ipaddress="192.0.2.11">MEMBER01</member></zone>'


def test_split_csv_trims_empty_items():
    assert split_csv(" A, ,B ,, C ") == ["A", "B", "C"]


def test_multiroom_human_ui_targets_one_group_and_explains_firmware_volume_changes():
    with TestClient(create_web_app()) as client:
        html = client.get("/").text
    script = Path("basswiesn/app/static/app.js").read_text(encoding="utf-8")

    assert "Bestehende Lautstärken beibehalten" in html
    assert html.count('name="preserve_volumes" type="checkbox" checked') == 2
    assert "Ausgewählte Gruppe auflösen" in html
    assert 'import("./js/multiroom-controller.mjs")' in script
    controller = Path("basswiesn/app/static/js/multiroom-controller.mjs").read_text(encoding="utf-8")
    assert 'postJson("/api/multiroom/clear",' in controller
    assert 'from "./multiroom-view.mjs"' in controller
    view = Path("basswiesn/app/static/js/multiroom-view.mjs").read_text(encoding="utf-8")
    assert "Bose-Firmware änderte trotz ausbleibendem SetVolume" in view
    assert "BASSWIESN hat nicht heimlich zurückkorrigiert" in view
    assert 'import("./js/main-remote.mjs")' in script and "mainRemote = mountMainRemote(" in script
    remote = Path("basswiesn/app/static/js/main-remote.mjs").read_text(encoding="utf-8")
    assert 'if (key === "POWER") payload.confirmation = "YES";' in remote


def _set_test_timezone(db, value: str = "UTC") -> None:
    row = db.query(Setting).filter(Setting.key == "default_timezone").one_or_none()
    if row is None:
        row = Setting(key="default_timezone")
        db.add(row)
    row.value = value


def test_multiroom_routes_are_dry_run_guarded_and_preview_scenarios():
    suffix = uuid4().hex[:8]
    master = f"MRMASTER{suffix}"
    member = f"MRMEMBER{suffix}"
    station_name = f"Multiroom Station {suffix}"

    with TestClient(create_web_app()) as client:
        for device_id, name, ip in [
            (master, "Master", "192.0.2.21"),
            (member, "Member", "192.0.2.22"),
        ]:
            response = client.post("/api/devices", json={"device_id": device_id, "name": name, "ip_address": ip, "model": "SoundTouch Test"})
            assert response.status_code == 200

        station = client.post("/api/stations", json={"name": station_name, "stream_url": "http://example.test/live.mp3"}).json()

        preview = client.post("/api/multiroom/preview", json={"master_device_id": master, "member_device_ids": [member]}).json()
        assert preview["master"] == master
        assert preview["members"] == [member]
        assert preview["preserve_volumes"] is True
        assert f'<zone master="{master}">' in preview["xml"]
        assert f'<member ipaddress="192.0.2.22">{member}</member>' in preview["xml"]

        dry_run = client.post("/api/multiroom/set", json={"master_device_id": master, "member_device_ids": [member], "dry_run": True}).json()
        assert dry_run["dry_run"] is True
        assert dry_run["preserve_volumes"] is True
        assert dry_run["memory_check"]["required_before_write"] is True

        blocked_write = client.post("/api/multiroom/set", json={"master_device_id": master, "member_device_ids": [member], "dry_run": False})
        assert blocked_write.status_code == 409
        assert blocked_write.json()["detail"]["error"] == "memory check required before radio write"

        cleared = client.post("/api/multiroom/clear", json={"master_device_id": master, "dry_run": True}).json()
        assert cleared["xml"] == f'<zone master="{master}" />'

        scenario = client.post(
            "/api/multiroom/scenarios",
            json={
                "name": f"Scenario {suffix}",
                "master_device_id": master,
                "member_device_ids": [member],
                "station_id": station["id"],
                "volume": 24,
                "trigger_device_id": master,
                "trigger_button": 1,
            },
        ).json()
        scenario_preview = client.post(f"/api/multiroom/scenarios/{scenario['id']}/preview", json={}).json()
        assert scenario_preview["dry_run"] is True
        assert scenario["preset_type"] == "BASSWIESN_MULTIROOM_PRESET"
        assert scenario["stored_on_radio"] is False
        assert scenario["hardware_button_activation"] == "NOT_IMPLEMENTED"
        assert scenario_preview["preset_type"] == "BASSWIESN_MULTIROOM_PRESET"
        assert scenario_preview["activation_contract"] == "MANUAL_WEBUI"
        assert scenario_preview["trigger"]["active"] is False
        assert scenario_preview["station"] == station_name
        assert scenario_preview["stream_url"] == "http://example.test/live.mp3"
        assert scenario_preview["volume"] == 24
        assert scenario_preview["trigger"]["device_id"] == master
        assert scenario_preview["trigger"]["button"] == 1
        assert scenario_preview["trigger"]["active"] is False

        deleted = client.delete(f"/api/multiroom/scenarios/{scenario['id']}")
        assert deleted.status_code == 200
        assert deleted.json()["preset_type"] == "BASSWIESN_MULTIROOM_PRESET"
        assert deleted.json()["deleted"] is True
        assert all(item["id"] != scenario["id"] for item in client.get("/api/multiroom/scenarios").json())


def test_invalid_zone_playback_is_rejected_before_backup_or_transport(monkeypatch):
    calls = []

    def forbidden(*args, **kwargs):
        calls.append(args)
        raise AssertionError("No radio may be contacted for malformed zone playback")

    monkeypatch.setattr("basswiesn.app.routers.multiroom.SoundTouchClient", forbidden)
    with TestClient(create_web_app()) as client:
        for identity, address in (("MASTER", "192.0.2.41"), ("MEMBER", "192.0.2.42")):
            response = client.post("/api/devices", json={"device_id": identity, "name": identity,
                                   "ip_address": address, "model": "SoundTouch Test"})
            assert response.status_code == 200
        _prepare_zone_inventory()
        payload = {"master_device_id": "MASTER", "member_device_ids": ["MEMBER"],
                   "read_volumes": True, "dry_run": False, "memory_checked": True}
        for invalid, status in (
            ({"dry_run": 0}, 400), ({"memory_checked": "false"}, 400), ({"read_volumes": "false"}, 400),
            ({"station_id": "missing"}, 400), ({"station_id": 2**63}, 400), ({"station_id": True}, 400),
            ({"station_id": 3456789}, 404), ({"preset_button": 7}, 400), ({"preset_button": 0}, 400),
            ({"preset_button": 2.5}, 400), ({"volume": "bad"}, 400), ({"volume": False}, 400),
            ({"set_start_volumes": True, "start_volumes": {"MASTER": 2, "MEMBER": 1.5}}, 400),
        ):
            for operation in ("preview", "set"):
                result = client.post(f"/api/multiroom/{operation}", json={**payload, **invalid})
                assert not calls
                assert result.status_code == status, (operation, invalid, result.text)


@pytest.mark.parametrize("source", ["station", "preset"])
@pytest.mark.parametrize("failed", [False, True])
def test_multiroom_set_with_station_uses_internal_play_session(monkeypatch, source, failed):
    calls = []

    class Client:
        def __init__(self, ip_address: str, **_context):
            self.ip_address = ip_address

        async def get_xml(self, path: str) -> str:
            calls.append(("get", self.ip_address, path))
            if path == "/getZone":
                if self.ip_address == "192.0.2.41":
                    return '<zone master="MRSETMASTER"><member ipaddress="192.0.2.42">MRSETMEMBER</member></zone>'
                return '<zone master="MRSETMASTER"><member ipaddress="192.0.2.42">MRSETMEMBER</member></zone>'
            if path == "/volume":
                return "<volume><actualvolume>5</actualvolume></volume>"
            raise AssertionError(path)

        async def post_xml(self, path: str, body: str, headers=None) -> str:
            calls.append(("post", self.ip_address, path, body))
            return "<status>OK</status>"

    async def fake_start(db, device_id, station_id, payload, *, participants, client, scenario_current):
        assert scenario_current is None
        device = participants[0]
        selected = client(device, purpose="play_station", trigger="api",
                          policy=station_activation.policy_for_device(device, db))
        assert isinstance(selected, factory)
        calls.append(("play", device_id, station_id, payload, [item.device_id for item in participants]))
        if failed:
            raise station_activation.StartFailure("FAILED", "station not confirmed")
        return {"ok": True, "device_id": device_id, "station_id": station_id}

    async def fake_key(device_id, payload, db, *, participants, client):
        assert client is factory
        calls.append(("preset", device_id, payload, [item.device_id for item in participants]))
        if failed:
            raise radio_commands.ControlFailure("UNVERIFIED", "preset not confirmed")
        return {"ok": True}

    factory = _zone_identity_client(Client)
    monkeypatch.setattr("basswiesn.app.routers.multiroom.SoundTouchClient", factory)
    monkeypatch.setattr(station_activation, "start_station", fake_start)
    monkeypatch.setattr(radio_commands, "key_command", fake_key)
    with TestClient(create_web_app()) as client:
        client.post("/api/devices", json={"device_id": "MRSETMASTER", "name": "Master", "ip_address": "192.0.2.41", "model": "SoundTouch Test"})
        client.post("/api/devices", json={"device_id": "MRSETMEMBER", "name": "Member", "ip_address": "192.0.2.42", "model": "SoundTouch Test"})
        _prepare_zone_inventory()
        with app_db.SessionLocal() as db:
            db.add(Station(id=123, name="Test", stream_url="https://example.test/stream.mp3"))
            db.commit()
        response = client.post(
            "/api/multiroom/set",
            json={
                "master_device_id": "MRSETMASTER",
                "member_device_ids": ["MRSETMEMBER"],
                **({"station_id": "123"} if source == "station" else {"preset_button": "3"}),
                "volume": 5,
                "dry_run": False,
                "memory_checked": True,
            },
        )

    participants = ["MRSETMASTER", "MRSETMEMBER"]
    expected = (("play", "MRSETMASTER", 123, {"dry_run": False}, participants) if source == "station"
                else ("preset", "MRSETMASTER", {"key": "PRESET_3", "safe_volume": 5}, participants))
    assert [call for call in calls if call[0] in ("play", "preset")] == [expected]
    assert sum(call[0] == "post" and call[2] == "/setZone" for call in calls) == 1
    if failed:
        # A failed source change after setZone must not look like a rejected,
        # safe-to-repeat request or a verified group.
        assert response.status_code == 502
        detail = response.json()["detail"]
        assert detail["status"] == "DIVERGED" and detail["reconciliation_required"]
        assert detail["backup_ref"] and not detail["automatic_retry"]
    else:
        assert response.status_code == 200
        assert response.json()["playback"]["ok"] is True


@pytest.mark.parametrize("policy", [{"preserve_volumes": True}, {}])
def test_multiroom_preserve_volumes_documents_firmware_jump_without_set_volume(monkeypatch, policy):
    zone_by_ip = {"192.0.2.43": '<zone />', "192.0.2.44": '<zone />'}
    volume_by_ip = {"192.0.2.43": 1, "192.0.2.44": 1}
    posts = []

    class Client:
        def __init__(self, ip_address: str, **_context):
            self.ip_address = ip_address

        async def get_xml(self, path: str) -> str:
            if path == "/getZone":
                return zone_by_ip[self.ip_address]
            if path == "/volume":
                return f"<volume><actualvolume>{volume_by_ip[self.ip_address]}</actualvolume></volume>"
            if path == "/rebroadcastlatencymode":
                return '<rebroadcastlatencymode mode="SYNC_TO_ZONE" />'
            raise AssertionError(path)

        async def post_xml(self, path: str, body: str, headers=None) -> str:
            posts.append((self.ip_address, path, body))
            if path == "/setZone":
                zone_by_ip["192.0.2.43"] = '<zone master="MRPRESMASTER"><member ipaddress="192.0.2.44">MRPRESMEMBER</member></zone>'
                zone_by_ip["192.0.2.44"] = '<zone master="MRPRESMASTER" senderIPAddress="192.0.2.43" senderIsMaster="true"><member ipaddress="192.0.2.44">MRPRESMEMBER</member></zone>'
                volume_by_ip["192.0.2.44"] = 10
                return "<status>OK</status>"
            if path == "/volume":
                volume_by_ip[self.ip_address] = int(body.replace("<volume>", "").replace("</volume>", ""))
                return "<status>OK</status>"
            if path == "/rebroadcastlatencymode":
                return "<status>OK</status>"
            raise AssertionError(path)

    monkeypatch.setattr("basswiesn.app.routers.multiroom.SoundTouchClient", _zone_identity_client(Client))
    with TestClient(create_web_app()) as client:
        client.post("/api/devices", json={"device_id": "MRPRESMASTER", "name": "Master", "ip_address": "192.0.2.43", "model": "SoundTouch Test"})
        client.post("/api/devices", json={"device_id": "MRPRESMEMBER", "name": "Member", "ip_address": "192.0.2.44", "model": "SoundTouch Test"})
        _prepare_zone_inventory()
        response = client.post(
            "/api/multiroom/set",
            json={
                "master_device_id": "MRPRESMASTER",
                "member_device_ids": ["MRPRESMEMBER"],
                **policy,
                "dry_run": False,
                "memory_checked": True,
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["preserve_volumes"] is True
    assert body["volume_warnings"] == [{"device_id": "MRPRESMEMBER", "before": 1, "after": 10}]
    assert body["volume_observations"] == [
        {"device_id": "MRPRESMASTER", "before": 1, "after": 1, "changed": False},
        {"device_id": "MRPRESMEMBER", "before": 1, "after": 10, "changed": True},
    ]
    assert body["volume_rollbacks"] == []
    assert body["automatic_volume_action"] == "NONE"
    assert all(item["ok"] for item in body["verification"])
    assert all(path != "/volume" for _ip, path, _body in posts)
    assert volume_by_ip["192.0.2.44"] == 10
    db = app_db.SessionLocal()
    ledger = (
        db.query(DeviceActionJournal)
        .filter(
            DeviceActionJournal.device_id == "MRPRESMASTER",
            DeviceActionJournal.action == "multiroom_set",
        )
        .order_by(DeviceActionJournal.id.desc())
        .first()
    )
    assert ledger is not None and ledger.verified is True
    assert ledger.backup_ref.startswith("config_backup:")
    assert '"preserve_volumes":true' in ledger.requested_state
    assert '"after":10' in ledger.readback
    assert ledger.rollback_ref == ""
    db.close()


def test_multiroom_individual_start_volumes_are_written_before_zone_and_verified(monkeypatch):
    zones = {
        "192.0.2.45": "<zone />",
        "192.0.2.46": "<zone />",
    }
    volumes = {"192.0.2.45": 20, "192.0.2.46": 30}
    calls = []

    class Client:
        def __init__(self, ip_address: str, **_context):
            self.ip_address = ip_address

        async def get_xml(self, path: str) -> str:
            if path == "/getZone":
                return zones[self.ip_address]
            if path == "/volume":
                return f"<volume><actualvolume>{volumes[self.ip_address]}</actualvolume></volume>"
            raise AssertionError(path)

        async def post_xml(self, path: str, body: str, headers=None) -> str:
            calls.append((self.ip_address, path, body))
            if path == "/volume":
                volumes[self.ip_address] = int(body.removeprefix("<volume>").removesuffix("</volume>"))
            elif path == "/setZone":
                zones["192.0.2.45"] = '<zone master="MRVOLMASTER"><member ipaddress="192.0.2.46">MRVOLMEMBER</member></zone>'
                zones["192.0.2.46"] = '<zone master="MRVOLMASTER"><member ipaddress="192.0.2.46">MRVOLMEMBER</member></zone>'
                # Real firmware can normalize a member after the requested
                # pre-zone value was already written and read back.
                volumes["192.0.2.46"] = 10
            elif path != "/rebroadcastlatencymode":
                raise AssertionError(path)
            return "<status>OK</status>"

    monkeypatch.setattr("basswiesn.app.routers.multiroom.SoundTouchClient", _zone_identity_client(Client))
    with TestClient(create_web_app()) as client:
        client.post("/api/devices", json={"device_id": "MRVOLMASTER", "name": "Master", "ip_address": "192.0.2.45", "model": "SoundTouch Test"})
        client.post("/api/devices", json={"device_id": "MRVOLMEMBER", "name": "Member", "ip_address": "192.0.2.46", "model": "SoundTouch Test"})
        _prepare_zone_inventory()
        preview = client.post("/api/multiroom/preview", json={"master_device_id": "MRVOLMASTER", "member_device_ids": ["MRVOLMEMBER"], "set_start_volumes": True, "start_volumes": {"MRVOLMASTER": 2, "MRVOLMEMBER": 4}})
        response = client.post("/api/multiroom/set", json={"master_device_id": "MRVOLMASTER", "member_device_ids": ["MRVOLMEMBER"], "set_start_volumes": True, "start_volumes": {"MRVOLMASTER": 2, "MRVOLMEMBER": 4}, "dry_run": False, "memory_checked": True})

    assert preview.status_code == 200
    assert preview.json()["start_volumes"] == {"MRVOLMASTER": 2, "MRVOLMEMBER": 4}
    assert response.status_code == 200
    assert response.json()["automatic_volume_action"] == "SET_INDIVIDUAL_START_VOLUMES_BEFORE_ZONE"
    assert response.json()["volume_warnings"] == [{
        "device_id": "MRVOLMEMBER",
        "before": 30,
        "after": 10,
        "requested_start_volume": 4,
        "origin": "firmware_after_zone",
    }]
    assert volumes == {"192.0.2.45": 2, "192.0.2.46": 10}
    first_zone = next(index for index, call in enumerate(calls) if call[1] == "/setZone")
    assert {(ip, body) for ip, path, body in calls[:first_zone] if path == "/volume"} == {
        ("192.0.2.45", "<volume>2</volume>"),
        ("192.0.2.46", "<volume>4</volume>"),
    }
    assert all(path != "/volume" for _ip, path, _body in calls[first_zone + 1:])
    assert all(item["ok"] for item in response.json()["verification"])


def test_multiroom_individual_volumes_reject_missing_selected_radio():
    with TestClient(create_web_app()) as client:
        client.post("/api/devices", json={"device_id": "MRBADMASTER", "name": "Master", "ip_address": "192.0.2.47", "model": "SoundTouch Test"})
        client.post("/api/devices", json={"device_id": "MRBADMEMBER", "name": "Member", "ip_address": "192.0.2.48", "model": "SoundTouch Test"})
        response = client.post("/api/multiroom/preview", json={"master_device_id": "MRBADMASTER", "member_device_ids": ["MRBADMEMBER"], "set_start_volumes": True, "start_volumes": {"MRBADMASTER": 2}})

    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "start_volumes must contain exactly the selected radios"


def test_schedule_roundtrip_keeps_multiroom_fields_as_lists():
    suffix = uuid4().hex[:8]
    master = f"SCHMASTER{suffix}"
    member = f"SCHMEMBER{suffix}"

    with TestClient(create_web_app()) as client:
        for device_id, ip in [(master, "192.0.2.31"), (member, "192.0.2.32")]:
            response = client.post("/api/devices", json={"device_id": device_id, "name": device_id, "ip_address": ip, "model": "SoundTouch Test"})
            assert response.status_code == 200

        created = client.post(
            "/api/schedules",
            json={
                "name": f"Schedule {suffix}",
                "start_time": "07:00",
                "end_time": "07:30",
                "days": "weekdays",
                "device_ids": [master],
                "multiroom_master_id": master,
                "multiroom_member_ids": [member],
                "volume": 18,
                "dry_run": True,
            },
        ).json()

        schedules = client.get("/api/schedules").json()
        row = next(item for item in schedules if item["id"] == created["id"])
        assert row["device_ids"] == [master]
        assert row["multiroom_master_id"] == master
        assert row["multiroom_member_ids"] == [member]


def test_schedule_roundtrip_keeps_flexible_weekdays_and_standby_default():
    suffix = uuid4().hex[:8]
    device_id = f"SCHDAYS{suffix}"
    with TestClient(create_web_app()) as client:
        client.post("/api/devices", json={"device_id": device_id, "name": "Weekday Radio", "ip_address": "192.0.2.33", "model": "SoundTouch Test"})
        created = client.post(
            "/api/schedules",
            json={"name": f"Weekday Timer {suffix}", "start_time": "09:00", "days": "tue,fri,sun", "device_ids": [device_id], "preset_button": 1, "volume": 25, "dry_run": True},
        ).json()
        schedules = client.get("/api/schedules").json()

    row = next(item for item in schedules if item["id"] == created["id"])
    assert row["days"] == "tue,fri,sun"
    assert row["volume"] == 25
    assert row["stop_action"] == "stop_standby"


def test_schedule_alarm_engine_trigger_now_and_persistent_marker():
    import asyncio
    from datetime import UTC, datetime

    suffix = uuid4().hex[:8]
    device_id = f"ALARM{suffix}"
    with TestClient(create_web_app()) as client:
        client.post("/api/devices", json={"device_id": device_id, "name": "Alarm Test", "ip_address": "127.0.0.1", "model": "SoundTouch Test"})
        station = client.post("/api/stations", json={"name": f"Alarm Station {suffix}", "stream_url": f"http://example.test/{suffix}.mp3"}).json()
        created = client.post(
            "/api/schedules",
            json={"name": f"Dry Alarm API {suffix}", "start_time": "07:31", "days": "daily", "device_ids": [device_id], "station_id": station["id"], "volume": 5, "dry_run": True},
        ).json()
        trigger = client.post(f"/api/schedules/{created['id']}/trigger", json={"dry_run": True})
        assert trigger.status_code == 200
        assert trigger.json()["dry_run"] is True

    db = app_db.SessionLocal()
    try:
        _set_test_timezone(db)
        row = ScheduledAction(name=f"Dry Alarm Engine {suffix}", enabled=1, start_time="07:30", days="daily", device_ids=device_id, station_id=station["id"], volume=5, dry_run=1)
        db.add(row)
        db.commit()
        db.refresh(row)
        results = asyncio.run(run_alarm_engine_once(db, datetime(2026, 6, 26, 7, 30, tzinfo=UTC)))
        assert any(item.get("schedule", {}).get("id") == row.id or item.get("schedule_id") == row.id for item in results)
        marker = db.query(RuntimeState).filter(RuntimeState.key == f"alarm:last_run:{row.id}").one_or_none()
        assert marker is not None
        assert "2026-06-26T07:30" in marker.value
        assert asyncio.run(run_alarm_engine_once(db, datetime(2026, 6, 26, 7, 30, 20, tzinfo=UTC))) == []
    finally:
        db.close()


@pytest.mark.parametrize("days,expected", [
    ("fri", {4}), ("mon, FRI", {0, 4}), ("Friday", {4}), ("weekend", {5, 6}),
    ("weekdays", set(range(5))), ("custom", set()), ("fri,unknown", set()), ("", set()),
])
def test_alarm_days_do_not_silently_expand_to_daily(days, expected):
    from datetime import UTC, datetime, timedelta

    monday = datetime(2026, 6, 22, tzinfo=UTC)
    assert {day for day in range(7) if alarm_engine._day_matches(days, monday + timedelta(days=day))} == expected


def test_alarm_over_midnight_belongs_to_the_day_of_the_start():
    import asyncio
    from datetime import UTC, datetime

    with app_db.SessionLocal() as db:
        _set_test_timezone(db)
        db.add(ScheduledAction(start_time="23:00", end_time="00:15", days="fri", device_ids="TEST", dry_run=1))
        db.commit()
        def tick(day, hour, minute):
            return asyncio.run(run_alarm_engine_once(db, datetime(2026, 6, day, hour, minute, tzinfo=UTC)))
        assert tick(26, 0, 15) == []  # early Friday is not the end of Friday night
        assert tick(26, 23, 0)[0]["dry_run"] is True
        assert tick(27, 0, 15)[0]["actions"] == [{"device_id": "TEST", "action": "stop_standby"}]
        assert tick(27, 23, 0) == []


@pytest.mark.parametrize("stop_action", ["stop", "standby", "stop_standby"])
def test_preview_is_not_a_live_alarm_at_manual_start_or_scheduled_end(stop_action, monkeypatch):
    import asyncio
    from datetime import UTC, datetime

    def forbidden(*args, **kwargs):
        pytest.fail("preview must not control a radio or close a live listening session")

    monkeypatch.setattr(alarm_engine, "key_command", forbidden)
    monkeypatch.setattr(alarm_engine, "power_command", forbidden)
    monkeypatch.setattr(alarm_engine, "_close_schedule_history", forbidden)
    with app_db.SessionLocal() as db:
        _set_test_timezone(db)
        row = ScheduledAction(name="Preview", start_time="07:00", end_time="07:01", days="once",
                              device_ids="TEST", preset_button=1, dry_run=1, stop_action=stop_action)
        db.add(row)
        db.commit()
        start = asyncio.run(run_alarm_engine_once(db, datetime(2026, 6, 26, 7, 0, tzinfo=UTC)))
        assert start[0]["dry_run"] is True
        end_time = datetime(2026, 6, 26, 7, 1, tzinfo=UTC)
        stop, = asyncio.run(run_alarm_engine_once(db, end_time))
        assert stop["dry_run"] is True and stop["verified"] is False
        assert stop["actions"] == [{"device_id": "TEST", "action": stop_action}]
        assert row.enabled == 0
        assert asyncio.run(run_alarm_engine_once(db, end_time)) == []
        manual = asyncio.run(alarm_engine.trigger_schedule(row, db, trigger="manual", force_dry_run=False))
        assert manual["dry_run"] is True


def test_missing_or_null_simulation_flag_does_not_authorize_live_alarm():
    with TestClient(create_web_app(background_tasks=False)) as client:
        for payload in ({}, {"dry_run": None}, {"dry_run": 0}):
            created = client.post("/api/schedules", json={"name":"Test", **payload}).json()
            stored = next(item for item in client.get("/api/schedules").json() if item["id"] == created["id"])
            assert stored["dry_run"] is True


def test_alarm_engine_starts_preset_button_and_stops_on_end_time(monkeypatch):
    import asyncio
    from datetime import UTC, datetime
    from basswiesn.app.services.playback_state import confirm_playback_session

    calls = []

    class Client:
        stopped = False

        def __init__(self, _ip_address: str):
            pass

        async def get_xml(self, path: str) -> str:
            if path == "/now_playing":
                if Client.stopped:
                    return '<nowPlaying source="LOCAL_INTERNET_RADIO"><playStatus>STOP_STATE</playStatus></nowPlaying>'
                return '<nowPlaying source="LOCAL_INTERNET_RADIO"><playStatus>PLAY_STATE</playStatus></nowPlaying>'
            if path == "/volume":
                return "<volume><actualvolume>5</actualvolume></volume>"
            if path == "/presets":
                return "<presets/>"
            raise AssertionError(path)

        async def post_xml(self, path: str, body: str, headers=None) -> str:
            calls.append((path, body))
            if path == "/key" and ">STOP<" in body:
                Client.stopped = True
            return "<status>OK</status>"

    monkeypatch.setattr(alarm_engine, "SoundTouchClient", complete_key_client(Client, volume_from_inner=True, selected_preset=True, simulate_mute=True))
    suffix = uuid4().hex[:8]
    device_id = f"ALARMPRESET{suffix}"
    db = app_db.SessionLocal()
    try:
        _set_test_timezone(db)
        db.add(Device(device_id=device_id, ip_address="192.0.2.77", name="Alarm Preset", model="SoundTouch Test"))
        guard = db.query(Setting).filter(Setting.key == "ip_write_allowed_ips").one_or_none()
        if guard is None:
            guard = Setting(key="ip_write_allowed_ips")
            db.add(guard)
        guard.value = "192.0.2.77"
        row = ScheduledAction(name=f"Preset Alarm {suffix}", enabled=1, start_time="06:10", end_time="06:11", days="daily", device_ids=device_id, preset_button=2, volume=5, stop_action="stop", dry_run=0)
        db.add(row)
        db.commit()
        db.refresh(row)
        row_id = row.id
        establish_key_identity(device_id)

        started = asyncio.run(run_alarm_engine_once(db, datetime(2026, 6, 26, 6, 10, tzinfo=UTC)))
        # A normal history refresh must not mistake PRESET for a new source.
        observed = confirm_playback_session(
            db, db.query(Device).filter_by(device_id=device_id).one(), observed_at=datetime.now(UTC),
            source="LOCAL_INTERNET_RADIO", preset_button=2,
        )
        assert observed.trigger_type == "timer" and observed.source_type == "PRESET"
        db.commit()
        stopped = asyncio.run(run_alarm_engine_once(db, datetime(2026, 6, 26, 6, 11, tzinfo=UTC)))
    finally:
        db.close()

    started_row = next(item for item in started if item.get("schedule", {}).get("id") == row_id or item.get("schedule_id") == row_id)
    stopped_row = next(item for item in stopped if item.get("schedule_id") == row_id)
    assert started_row["ok"] is True
    assert stopped_row["ok"] is True
    key_bodies = [body for path, body in calls if path == "/key"]
    assert any("PRESET_2" in body for body in key_bodies)
    assert any(">STOP<" in body for body in key_bodies)


def test_alarm_engine_stop_standby_closes_timer_history(monkeypatch):
    import asyncio
    from datetime import UTC, datetime

    calls = []

    class Client:
        stopped = False
        standby = False

        def __init__(self, _ip_address: str):
            pass

        async def get_xml(self, path: str) -> str:
            calls.append(("GET", path))
            if path == "/standby":
                Client.standby = True
                return "<status>OK</status>"
            if path == "/now_playing":
                if Client.standby:
                    return '<nowPlaying source="STANDBY"><playStatus>STOP_STATE</playStatus></nowPlaying>'
                if Client.stopped:
                    return '<nowPlaying source="LOCAL_INTERNET_RADIO"><playStatus>STOP_STATE</playStatus></nowPlaying>'
                return '<nowPlaying source="LOCAL_INTERNET_RADIO"><playStatus>PLAY_STATE</playStatus></nowPlaying>'
            if path == "/volume":
                return "<volume><actualvolume>5</actualvolume></volume>"
            return "<ok/>"

        async def post_xml(self, path: str, body: str, headers=None) -> str:
            calls.append((path, body))
            if path == "/key" and ">STOP<" in body:
                Client.stopped = True
            return "<status>OK</status>"

    monkeypatch.setattr(alarm_engine, "SoundTouchClient", complete_key_client(Client, volume_from_inner=True, selected_preset=True, simulate_mute=True))
    suffix = uuid4().hex[:8]
    device_id = f"ALARMSTOP{suffix}"
    db = app_db.SessionLocal()
    try:
        _set_test_timezone(db)
        db.add(Device(device_id=device_id, ip_address="192.0.2.79", name="Alarm Stop", model="SoundTouch Test"))
        row = ScheduledAction(name=f"Stop Alarm {suffix}", enabled=1, start_time="06:10", end_time="06:11", days="once", device_ids=device_id, preset_button=2, volume=5, stop_action="stop_standby", dry_run=0)
        db.add(row)
        db.commit()
        db.refresh(row)
        row_id = row.id
        establish_key_identity(device_id)

        started, = asyncio.run(run_alarm_engine_once(db, datetime(2026, 6, 26, 6, 10, tzinfo=UTC)))
        assert started["verified"]
        stopped = asyncio.run(run_alarm_engine_once(db, datetime(2026, 6, 26, 6, 11, tzinfo=UTC)))
        history = db.query(PlayHistory).filter(PlayHistory.device_id == device_id).one()
        db.refresh(row)
    finally:
        db.close()

    stopped_row = next(item for item in stopped if item.get("schedule_id") == row_id)
    assert stopped_row["ok"] is True
    assert any(path == "/key" and ">STOP<" in body for path, body in calls)
    assert ("GET", "/standby") in calls
    assert history.ended_at is not None
    assert row.enabled == 0


def test_schedule_manual_trigger_executes_not_dry_run(monkeypatch):
    calls = []

    class Client:
        def __init__(self, _ip_address: str):
            pass

        async def get_xml(self, path: str) -> str:
            if path == "/now_playing":
                return '<nowPlaying source="LOCAL_INTERNET_RADIO"><playStatus>PLAY_STATE</playStatus></nowPlaying>'
            if path == "/volume":
                return "<volume><actualvolume>12</actualvolume></volume>"
            if path == "/presets":
                return "<presets/>"
            return "<ok/>"

        async def post_xml(self, path: str, body: str, headers=None) -> str:
            calls.append((path, body))
            return "<status>OK</status>"

    monkeypatch.setattr(alarm_engine, "SoundTouchClient", complete_key_client(Client, volume_from_inner=True, selected_preset=True, simulate_mute=True))
    suffix = uuid4().hex[:8]
    device_id = f"NOWTRIGGER{suffix}"
    with TestClient(create_web_app()) as client:
        client.post("/api/devices", json={"device_id": device_id, "name": "Now Trigger", "ip_address": "192.0.2.80", "model": "SoundTouch Test"})
        db = app_db.SessionLocal()
        try:
            guard = db.query(Setting).filter(Setting.key == "ip_write_allowed_ips").one_or_none()
            if guard is None:
                guard = Setting(key="ip_write_allowed_ips")
                db.add(guard)
            guard.value = "192.0.2.80"
            db.commit()
        finally:
            db.close()
        created = client.post("/api/schedules", json={"name": f"Now Timer {suffix}", "start_time": "08:15", "days": "daily", "device_ids": [device_id], "preset_button": 1, "volume": 12, "dry_run": False}).json()
        establish_key_identity(device_id)
        triggered = client.post(f"/api/schedules/{created['id']}/trigger", json={"dry_run": False})
        stats = client.get("/api/stats/playback").json()

    assert triggered.status_code == 200
    assert triggered.json()["dry_run"] is False
    assert any(path == "/key" and "PRESET_1" in body for path, body in calls)
    assert stats["timer"]["plays"] >= 1
    assert any(item["preset_button"] == 1 for item in stats["top_presets"])


def test_alarm_engine_station_timer_uses_requested_volume_25(monkeypatch):
    import asyncio

    calls = []

    async def fake_start(session, device_id, station_id, payload, **kwargs):
        assert session is db and "resolve" not in kwargs
        calls.append((device_id, station_id, payload))
        return {"ok": True, "verified": True, "confirmed_volume": payload.get("target_volume")}

    monkeypatch.setattr(station_activation, "start_station", fake_start)
    suffix = uuid4().hex[:8]
    device_id = f"VOL25{suffix}"
    db = app_db.SessionLocal()
    try:
        db.add(Device(device_id=device_id, ip_address="192.0.2.85", name="Volume Timer", model="SoundTouch Test"))
        station = Station(name="Volume Station", stream_url="http://example.test/volume.mp3")
        db.add(station)
        db.commit()
        db.refresh(station)
        row = ScheduledAction(name=f"Volume Timer {suffix}", enabled=1, start_time="10:00", days="daily", device_ids=device_id, station_id=station.id, volume=25, dry_run=0)
        db.add(row)
        db.commit()
        result = asyncio.run(alarm_engine.trigger_schedule(row, db, trigger="manual"))
        history = db.query(PlayHistory).filter(PlayHistory.device_id == device_id).one()
    finally:
        db.close()

    assert result["ok"] is True
    assert calls[0][2]["target_volume"] == 25
    assert "safe_volume" not in calls[0][2]
    assert history.volume == 25


def test_multiroom_remove_member_keeps_device(monkeypatch):
    zone_by_ip = {
        "192.0.2.81": '<zone master="MRKEEPMASTER"><member ipaddress="192.0.2.82">MRKEEPMEMBER</member></zone>',
        "192.0.2.82": '<zone master="MRKEEPMASTER"><member ipaddress="192.0.2.82">MRKEEPMEMBER</member></zone>',
    }

    class Client:
        def __init__(self, ip_address: str, **_context):
            self.ip_address = ip_address

        async def get_xml(self, path: str) -> str:
            assert path == "/getZone"
            return zone_by_ip[self.ip_address]

        async def post_xml(self, path: str, body: str, headers=None) -> str:
            assert path == "/setZone"
            zone_by_ip["192.0.2.81"] = body
            zone_by_ip["192.0.2.82"] = '<zone />'
            return "<status>OK</status>"

    monkeypatch.setattr("basswiesn.app.routers.multiroom.SoundTouchClient", _zone_identity_client(Client))
    with TestClient(create_web_app()) as client:
        db = app_db.SessionLocal(); db.add(Setting(key="lab_mode", value="true")); db.commit(); db.close()
        client.post("/api/devices", json={"device_id": "MRKEEPMASTER", "name": "Master", "ip_address": "192.0.2.81", "model": "SoundTouch Test"})
        client.post("/api/devices", json={"device_id": "MRKEEPMEMBER", "name": "Member", "ip_address": "192.0.2.82", "model": "SoundTouch Test"})
        _prepare_zone_inventory()
        removed = client.post("/api/multiroom/remove-device", json={"device_id": "MRKEEPMEMBER", "confirmation": "REMOVE MEMBER"})
        devices = client.get("/api/devices")

    assert removed.status_code == 200
    assert removed.json()["device_still_configured"] is True
    assert any(item["device_id"] == "MRKEEPMEMBER" for item in devices.json())
    assert all(item["device_id"] != "MRKEEPMEMBER" for item in removed.json()["remaining"])


def test_multiroom_remove_member_finds_master_when_slave_reports_standalone(monkeypatch):
    zone_by_ip = {
        "192.0.2.83": '<zone master="MRFINDMASTER"><member ipaddress="192.0.2.84">MRFINDSLAVE</member></zone>',
        "192.0.2.84": '<zone />',
    }

    class Client:
        def __init__(self, ip_address: str, **_context):
            self.ip_address = ip_address

        async def get_xml(self, path: str) -> str:
            assert path == "/getZone"
            return zone_by_ip[self.ip_address]

        async def post_xml(self, path: str, body: str, headers=None) -> str:
            assert path == "/setZone"
            zone_by_ip["192.0.2.83"] = body
            return "<status>OK</status>"

    monkeypatch.setattr("basswiesn.app.routers.multiroom.SoundTouchClient", _zone_identity_client(Client))
    with TestClient(create_web_app()) as client:
        db = app_db.SessionLocal(); db.add(Setting(key="lab_mode", value="true")); db.commit(); db.close()
        client.post("/api/devices", json={"device_id": "MRFINDMASTER", "name": "Master", "ip_address": "192.0.2.83", "model": "SoundTouch Test"})
        client.post("/api/devices", json={"device_id": "MRFINDSLAVE", "name": "Slave", "ip_address": "192.0.2.84", "model": "SoundTouch Test"})
        _prepare_zone_inventory()
        removed = client.post("/api/multiroom/remove-device", json={"device_id": "MRFINDSLAVE", "confirmation": "REMOVE MEMBER"})
        devices = client.get("/api/devices")

    assert removed.status_code == 200
    assert removed.json()["removed"] is True
    assert removed.json()["device_still_configured"] is True
    assert any(item["device_id"] == "MRFINDSLAVE" for item in devices.json())
    assert zone_by_ip["192.0.2.83"] == '<zone master="MRFINDMASTER" />'


def test_multiroom_remove_member_waits_for_distributed_zone_readback(monkeypatch):
    old_master = '<zone master="MRDELAYMASTER"><member ipaddress="192.0.2.88">MRDELAYMEMBER</member></zone>'
    old_member = '<zone master="MRDELAYMASTER"><member ipaddress="192.0.2.88">MRDELAYMEMBER</member></zone>'
    state = {"written": False, "reads": {"192.0.2.87": 0, "192.0.2.88": 0}}

    class Client:
        def __init__(self, ip_address: str, **_context):
            self.ip_address = ip_address

        async def get_xml(self, path: str) -> str:
            assert path == "/getZone"
            if not state["written"]:
                return old_master if self.ip_address == "192.0.2.87" else old_member
            state["reads"][self.ip_address] += 1
            if state["reads"][self.ip_address] <= 2:
                return old_master if self.ip_address == "192.0.2.87" else old_member
            return '<zone master="MRDELAYMASTER" />' if self.ip_address == "192.0.2.87" else "<zone />"

        async def post_xml(self, path: str, body: str, headers=None) -> str:
            assert path == "/setZone"
            assert body == '<zone master="MRDELAYMASTER" />'
            state["written"] = True
            return "<status>OK</status>"

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr("basswiesn.app.routers.multiroom.SoundTouchClient", _zone_identity_client(Client))
    monkeypatch.setattr("basswiesn.app.routers.multiroom.asyncio.sleep", no_sleep)
    with TestClient(create_web_app()) as client:
        client.post("/api/devices", json={"device_id": "MRDELAYMASTER", "name": "Master", "ip_address": "192.0.2.87", "model": "SoundTouch Test"})
        client.post("/api/devices", json={"device_id": "MRDELAYMEMBER", "name": "Member", "ip_address": "192.0.2.88", "model": "SoundTouch Test"})
        _prepare_zone_inventory()
        removed = client.post("/api/multiroom/remove-device", json={"device_id": "MRDELAYMEMBER", "confirmation": "REMOVE MEMBER"})

    assert removed.status_code == 200
    assert removed.json()["removed"] is True
    assert len(removed.json()["readback_attempts"]) == 3
    assert removed.json()["readback_attempts"][-1]["master_excludes_target"] is True
    assert removed.json()["readback_attempts"][-1]["target_is_standalone"] is True


def test_multiroom_remove_offline_member_returns_clear_error_and_keeps_device(monkeypatch):
    class Client:
        def __init__(self, ip_address: str, **_context):
            self.ip_address = ip_address

        async def get_xml(self, path: str) -> str:
            assert path == "/getZone"
            raise OSError("radio offline")

        async def post_xml(self, path: str, body: str, headers=None) -> str:
            raise AssertionError("offline detach must not write")

    monkeypatch.setattr("basswiesn.app.routers.multiroom.SoundTouchClient", Client)
    with TestClient(create_web_app()) as client:
        db = app_db.SessionLocal(); db.add(Setting(key="lab_mode", value="true")); db.commit(); db.close()
        client.post("/api/devices", json={"device_id": "MROFFLINE", "name": "Offline", "ip_address": "192.0.2.86", "model": "SoundTouch Test"})
        removed = client.post("/api/multiroom/remove-device", json={"device_id": "MROFFLINE", "confirmation": "REMOVE MEMBER"})
        devices = client.get("/api/devices")

    assert removed.status_code == 503
    assert "nicht aus BASSWIESN entfernt" in removed.json()["detail"]["error"]
    assert any(item["device_id"] == "MROFFLINE" for item in devices.json())


def test_schedule_api_create_update_delete_and_enable_disable_with_preset_button():
    suffix = uuid4().hex[:8]
    device_id = f"SCHPRESET{suffix}"

    with TestClient(create_web_app()) as client:
        client.post("/api/devices", json={"device_id": device_id, "name": "Schedule Preset", "ip_address": "192.0.2.78", "model": "SoundTouch Test"})
        created = client.post(
            "/api/schedules",
            json={"name": f"Preset Timer {suffix}", "start_time": "08:00", "end_time": "08:30", "days": "daily", "device_ids": [device_id], "preset_button": 3, "volume": 12, "stop_action": "stop_standby", "dry_run": False},
        )
        assert created.status_code == 200
        schedule_id = created.json()["id"]

        disabled = client.post(f"/api/schedules/{schedule_id}/enable", json={"enabled": False})
        enabled = client.post(f"/api/schedules/{schedule_id}/enable", json={"enabled": True})
        updated = client.post(f"/api/schedules/{schedule_id}", json={"preset_button": 4, "device_ids": device_id})
        schedules = client.get("/api/schedules")
        deleted = client.delete(f"/api/schedules/{schedule_id}")

    assert disabled.status_code == 200
    assert disabled.json()["enabled"] is False
    assert enabled.json()["enabled"] is True
    assert updated.status_code == 200
    row = next(item for item in schedules.json() if item["id"] == schedule_id)
    assert row["preset_button"] == 4
    assert row["device_ids"] == [device_id]
    assert row["stop_action"] == "stop_standby"
    assert deleted.status_code == 200
import pytest as _pytest_marker
pytestmark = [_pytest_marker.mark.integration, _pytest_marker.mark.slow]
