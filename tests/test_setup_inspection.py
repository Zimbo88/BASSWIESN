"""An old route snapshot cannot verify a new tenant of a DHCP address."""
import asyncio

from fastapi import HTTPException
from basswiesn.app.core.rejections import StateConflict
import pytest

from basswiesn.app import db as database
from basswiesn.app.models import ConfigBackup, Device, Setting
from basswiesn.app.services import setup_inspection as inspection
from basswiesn.app.services.setup_planning import _setup_backup_status

pytestmark = pytest.mark.integration
OLD = '<info deviceID="ROOM"><margeURL>http://old.invalid</margeURL><statsServerUrl>old</statsServerUrl></info>'
LIVE = '<info deviceID="room"><margeURL>http://new.invalid</margeURL></info>'


@pytest.fixture
def reads(monkeypatch):
    calls = []
    replies = {"/info": LIVE, "/sources": "<sources/>", "/presets": "<presets/>",
               "/supportedURLs": "<supportedURLs/>", "/getZone": "<zone/>", "/now_playing": "<nowPlaying/>"}

    class Radio:
        def __init__(self, _address, **_kwargs):
            calls.append("new")

        async def get_xml(self, path):
            calls.append(path)
            reply = replies[path]
            if isinstance(reply, Exception):
                raise reply
            return reply

    async def cli(_address, commands, **_kwargs):
        calls.extend(commands)
        return 'bmxRegistryUrl { text: "catalogue" }'

    monkeypatch.setattr(inspection, "SoundTouchClient", Radio)
    monkeypatch.setattr(inspection, "_send_cli17000", cli)
    device = Device(device_id="ROOM", name="Room", ip_address="192.0.2.43", info_xml=OLD)
    return device, calls, replies


def test_cache_is_explained_but_never_counted_as_a_live_setting(reads):
    device, calls, _ = reads
    result = asyncio.run(inspection._read_current_cloud_route(device))
    assert result["sources"]["cached_info"]["values"]["statsServerUrl"] == "old"
    assert result["values"] == {"margeServerUrl": "http://new.invalid", "bmxRegistryUrl": "catalogue"}
    assert calls == ["new", "/info", "getpdo CurrentSystemConfiguration"]


def test_failed_info_does_not_authorize_another_transport(reads):
    device, calls, replies = reads
    replies["/info"] = TimeoutError("private diagnostic detail")
    result = asyncio.run(inspection._read_current_cloud_route(device))
    assert not result["values"] and not result["sources"]["http_info"]["ok"]
    assert calls == ["new", "/info"]
    assert "private diagnostic" not in str(result)


@pytest.mark.parametrize("reply", ['<info deviceID="OTHER"/>', "<info/>", "<wrong/>", "broken"])
def test_missing_or_changed_identity_stops_before_cli_and_backup(reads, reply):
    device, calls, replies = reads
    replies["/info"] = reply
    with database.SessionLocal() as db:
        with pytest.raises(StateConflict) as error:
            asyncio.run(inspection._read_current_cloud_route(device))
        assert error.value.code == "STATE_CONFLICT"
        with pytest.raises(StateConflict) as error:
            asyncio.run(inspection._safe_http_setup_backups(device, db))
        assert error.value.code == "STATE_CONFLICT"
        assert calls == ["new", "/info", "new", "/info"]
        assert device.info_xml == OLD and not db.new
        assert not db.query(ConfigBackup).count()


@pytest.mark.parametrize("protected", ["protected_device_ids", "protected_device_ips"])
def test_protected_setup_never_constructs_transport(reads, protected):
    device, calls, _ = reads
    with database.SessionLocal() as db:
        db.merge(Setting(key=protected, value=device.device_id if protected.endswith("_ids") else device.ip_address))
        db.commit()
        for request in (inspection._read_current_cloud_route(device), inspection._safe_http_setup_backups(device, db)):
            with pytest.raises(HTTPException) as error:
                asyncio.run(request)
            assert error.value.status_code == 403
        assert not calls


def test_conflicting_last_reply_discards_entire_snapshot(reads):
    device, calls, replies = reads
    replies["/getZone"] = '<zone deviceID="OTHER"/>'
    with database.SessionLocal() as db:
        with pytest.raises(StateConflict) as error:
            asyncio.run(inspection._safe_http_setup_backups(device, db))
        assert error.value.detail["code"] == "SETUP_IDENTITY_MISMATCH"
        assert calls[-1] == "/getZone" and "/presets" in calls
        db.commit()
        assert device.info_xml == OLD and not db.query(ConfigBackup).count()


def test_partial_backup_reports_missing_data_without_downloading_old_logs(reads):
    device, _, replies = reads
    replies["/now_playing"] = TimeoutError("do not echo")
    with database.SessionLocal() as db:
        result = asyncio.run(inspection._safe_http_setup_backups(device, db))
        assert result["failed"] == [{"path": "/now_playing", "error": "TimeoutError"}]
        assert device.info_xml == LIVE
        db.commit()
        status = _setup_backup_status(device, db)
        assert status["ready"]
        assert set(status["saved_paths"]) == {"http8090:" + key for key in replies if key != "/now_playing"}


def test_error_xml_never_becomes_a_preset_snapshot(reads):
    device, _, replies = reads
    replies["/presets"] = "<error>service unavailable</error>"
    with database.SessionLocal() as db:
        result = asyncio.run(inspection._safe_http_setup_backups(device, db))
        assert {"path": "/presets", "error": "UNEXPECTED_RESPONSE"} in result["failed"]
        db.commit()
        assert not db.query(ConfigBackup).filter_by(path="http8090:/presets").count()
        assert db.query(ConfigBackup).filter_by(path="http8090:/info").count() == 1


def test_cli_exposes_route_values_only(reads, monkeypatch):
    device, _, _ = reads

    async def command(*args, **kwargs):
        return 'bmxRegistryUrl { text: "catalogue" }\notherSetting { text: "private-value" }'

    monkeypatch.setattr(inspection, "_send_cli17000", command)
    result = asyncio.run(inspection._read_current_cloud_route(device))
    assert result["values"]["bmxRegistryUrl"] == "catalogue"
    assert "private-value" not in repr(result)


def test_radio_log_suffixes_are_not_setup_backups(reads):
    device, _, _ = reads
    with database.SessionLocal() as db:
        for endpoint in ("info", "sources", "presets"):
            db.add(ConfigBackup(device_id=device.device_id, path=f"radio-log/debug/http/{endpoint}", content="event"))
        db.commit()
        status = _setup_backup_status(device, db)
        assert not status["ready"] and not any(status["found"].values())
        assert len(status["saved_paths"]) == 3
