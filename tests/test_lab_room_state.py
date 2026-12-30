"""Retention is local only, scoped, idempotent and safe under concurrent edits."""
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, RuntimeState, Setting
from basswiesn.app.services import lab_diary, lab_link_trace, lab_room_state

pytestmark = pytest.mark.integration
NOW = datetime(2030, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize("operation", ["diary", "trace", "trace_update"])
@pytest.mark.parametrize("change", ["identity", "remove", "leave_lab"])
def test_archive_write_rechecks_lab_and_room_in_same_statement(operation, change):
    """Interleave a committed change after validation, just before the SQL write."""
    from basswiesn.app.services.device_identity_service import change_identity, delete_local_device_data

    reading = {"observed_at": int(NOW.timestamp()), "observed_ms": 50, "status": "PLAY_STATE"}
    with app_db.SessionLocal() as db:
        db.add_all([Device(device_id="ROOM", ip_address="192.0.2.111"), Setting(key="ui_mode", value="lab")])
        db.commit()
        if operation == "trace_update":
            assert lab_link_trace.append(db, "ROOM", reading)
            db.commit()
        prior = lab_link_trace.revision(db, "ROOM")
        changes = []

        @event.listens_for(db.connection(), "before_cursor_execute")
        def intervene(_conn, _cursor, sql, _args, _context, _many):
            if changes or not sql.startswith(("INSERT INTO runtime_state", "UPDATE runtime_state")):
                return
            with app_db.SessionLocal() as other:
                room = other.query(Device).filter_by(device_id="ROOM").one()
                if change == "identity":
                    change_identity(other, room, "NEW")
                elif change == "remove":
                    delete_local_device_data(other, room)
                else:
                    other.query(Setting).filter_by(key="ui_mode").update({"value": "standard"})
                other.commit()
            changes.append(change)

        if operation == "diary":
            with pytest.raises(ValueError, match="DIARY_CHANGED"):
                lab_diary.recording(db, "ROOM", "enable", NOW)
        else:
            assert not lab_link_trace.append(db, "ROOM", reading, expected_revision=prior)
        db.commit()
        assert changes == [change]
        assert lab_diary._read(db, "ROOM")[0] is None
        assert lab_link_trace.revision(db, "ROOM") == (None if change == "remove" else prior)
        assert lab_diary._read(db, "NEW")[0] is None and lab_link_trace.revision(db, "NEW") is None


def test_archive_expiry_even_when_recording_disabled():
    now = int(NOW.timestamp())
    current = lab_diary._Track(at=now, last=now, title="Current", station="Test",
                               source="RADIO", artist="", album="")
    past = now - lab_diary.WINDOW - 1
    old = current.model_copy(update={"at":past, "last":past, "title":"Expired"})
    archive = lab_diary._Archive(tracks=[current, old])
    with app_db.SessionLocal() as db:
        db.add(Setting(key="ui_mode", value="lab"))
        db.add_all(Device(device_id=str(index)) for index in range(19))
        db.flush()
        db.add(RuntimeState(key=lab_diary._key("room"), value=archive.model_dump_json()))
        db.add(RuntimeState(key=lab_diary._key("corrupt"), value="{"))
        db.add(RuntimeState(key="unrelated", value="keep"))
        for index in range(19):
            assert lab_link_trace.append(db, str(index), {
                "observed_at": now - lab_link_trace.WINDOW - int(index > 0),
                "observed_ms": 24, "status": "PLAY_STATE",
            })
        db.commit()
    assert lab_room_state.expire_samples(NOW) == 19
    assert lab_room_state.expire_samples(NOW) == 0
    with app_db.SessionLocal() as db:
        _, saved = lab_diary._read(db, "room")
        assert saved.tracks == [current] and saved.since is None and saved.passive_since is None
        assert db.query(RuntimeState.value).filter_by(key="unrelated").scalar() == "keep"
        assert db.query(RuntimeState.value).filter_by(key=lab_diary._key("corrupt")).scalar() == "{"
    assert lab_room_state.expire_samples(NOW + timedelta(seconds=1)) == 1


def test_expiry_never_undoes_a_new_sample(monkeypatch):
    stamp = int(NOW.timestamp())
    point = {"observed_at":stamp-lab_link_trace.WINDOW-1, "observed_ms":100, "status":"PLAY_STATE"}
    with app_db.SessionLocal() as db:
        db.add_all([Device(device_id="room"), Setting(key="ui_mode", value="lab")])
        db.flush()
        assert lab_link_trace.append(db, "room", point)
        db.commit()

    expire = lab_link_trace.expire

    def concurrent(raw, now):
        with app_db.SessionLocal() as db:
            assert lab_link_trace.append(db, "room", {**point, "observed_at":stamp})
            db.commit()
        return expire(raw, now)

    monkeypatch.setattr(lab_link_trace, "expire", concurrent)
    assert lab_room_state.expire_samples(NOW) == 0
    with app_db.SessionLocal() as db:
        assert lab_link_trace.report(db, "room", stamp, 1)["points"][0]["at"] == stamp


def _seed(db, identity, address):
    from basswiesn.app.models import Device, MetadataState
    from basswiesn.app.services import lab_buttons, lab_routines

    room = Device(device_id=identity, ip_address=address)
    db.add_all([room, MetadataState(device_id=identity, track="Old track", stale=False)])
    pad = lab_buttons.Pad(stamp="0"*32, assignments={
        "1": lab_buttons.Binding(choice="0"*64, enabled=True)
    })
    archive = lab_diary._Archive(consent_id="0"*32, since=10, passive_since=10)
    timer = lab_routines.Rule(device_id=identity, binding="bound", plan=lab_routines.Plan(kind="sleep", minutes=5))
    for key, value in [(lab_buttons._key(room), pad), (lab_diary._key(identity), archive),
                       (lab_routines.PREFIX + timer.uid, timer)]:
        db.add(RuntimeState(key=key, value=value.model_dump_json()))
    db.commit()
    return room


@pytest.mark.parametrize("route", ["merge", "migrate", "reconcile", "discovery"])
def test_identity_change_never_transfers_or_reactivates_lab_permissions(route):
    import asyncio

    from basswiesn.app.db.repositories import DeviceRepository
    from basswiesn.app.models import MetadataState
    from basswiesn.app.routers.devices import migrate_device_id, reconcile_device_identity
    from basswiesn.app.services import lab_buttons, lab_routines
    from basswiesn.app.services.device_service import DeviceService

    with app_db.SessionLocal() as db:
        old = _seed(db, "PREVIOUS", "192.0.2.1")
        other = _seed(db, "OTHER", "192.0.2.2")
        pad_key = lab_buttons._key(old)
        new = other.device_id if route == "merge" else "NEXT"
        xml = f'<info deviceID="{new}"/>'
        if route == "migrate":
            asyncio.run(migrate_device_id(old.device_id, {"confirmation":"YES", "new_device_id":new}, db))
        elif route == "discovery":
            DeviceService(DeviceRepository(db)).record_discovery([
                {"device_id":new, "raw":xml, "ip_address":old.ip_address},
            ], persist=True)
        else:
            reconcile_device_identity(db, old, xml)
            db.commit()
        db.expire_all()
        assert db.query(MetadataState).filter_by(device_id="PREVIOUS").one().stale
        assert lab_diary._read(db, "PREVIOUS")[1].since is None
        assert lab_diary._read(db, "PREVIOUS")[1].passive_since is None
        assert lab_diary._read(db, "OTHER")[1].passive_since == 10
        assert lab_diary._read(db, "NEXT")[0] is None
        raw = db.query(RuntimeState).filter_by(key=pad_key).one().value
        assert not lab_buttons.Pad.model_validate_json(raw).assignments["1"].enabled
        assert [rule.device_id for rule in lab_routines.load_rules(db) if rule.enabled] == ["OTHER"]


def test_local_maintenance_deletion_revokes_archive_and_cached_title():
    import asyncio

    from basswiesn.app.models import MetadataState
    from basswiesn.app.routers.devices import clear_test_devices

    with app_db.SessionLocal() as db:
        _seed(db, "TEST-A", "192.0.2.3")
        _seed(db, "NORMAL", "198.51.100.8")
        result = asyncio.run(clear_test_devices({"confirmation":"YES"}, db))
        assert result["removed_device_ids"] == ["TEST-A"]
        assert db.query(RuntimeState).count() == 3
        assert lab_diary._read(db, "TEST-A")[0] is None
        assert lab_diary._read(db, "NORMAL")[1].since == 10
        assert db.query(MetadataState).one().device_id == "NORMAL"


def test_id_change_and_permissions_share_a_transaction():
    from basswiesn.app.models import MetadataState
    from basswiesn.app.services import lab_routines
    from basswiesn.app.services.device_identity_service import change_identity

    with app_db.SessionLocal() as db:
        room = _seed(db, "ORIGINAL", "192.0.2.10")
        change_identity(db, room, "ORIGINAL")
        assert lab_diary._read(db, "ORIGINAL")[1].since == 10
        assert lab_routines.load_rules(db)[0].enabled
        change_identity(db, room, "CORRECTED")
        db.flush()
        assert lab_diary._read(db, "ORIGINAL")[1].since is None
        assert not lab_routines.load_rules(db)[0].enabled
        db.rollback()
        assert room.device_id == "ORIGINAL"
        assert lab_diary._read(db, "ORIGINAL")[1].since == 10
        assert lab_routines.load_rules(db)[0].enabled
        assert not db.query(MetadataState).one().stale
