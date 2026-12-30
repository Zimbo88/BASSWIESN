"""An unusable room must not starve the rest of a keepalive cycle."""
import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, PlaybackHealthState, PlayHistory
from basswiesn.app.services import playback_keepalive as worker
from basswiesn.app.services.device_state import load_runtime_state, save_runtime_state
from basswiesn.app.services.playback_keepalive import run_playback_keepalive_once
from test_keepalive_longrun import Radio, SOURCE, START

pytestmark = pytest.mark.integration


def rooms() -> tuple[Radio, Radio, Radio]:
    fleet = Radio("ROOM-A", "192.0.2.90"), Radio("ROOM-B", "192.0.2.91"), Radio("ROOM-C", "192.0.2.92")
    for room in fleet:
        room.register()
    return fleet


@pytest.mark.parametrize("failure", ["bad_state", "constructor", "remove", "replacement", "address"])
def test_failed_room_does_not_redirect_or_abort_other_polls(failure: str) -> None:
    first, affected, last = rooms()
    opened: list[str] = []
    bad_state = {"playback_keepalive": ["incompatible"], "unrelated": True}
    with app_db.SessionLocal() as db:
        if failure == "bad_state":
            save_runtime_state(db, affected.identity, bad_state)

        def client(address: str, **kwargs: object) -> Radio:
            opened.append(address)
            if address == first.address and failure in {"remove", "replacement", "address"}:
                # A different request edits inventory during the previous poll.
                with app_db.SessionLocal() as other:
                    row = other.query(Device).filter_by(device_id=affected.identity).one()
                    if failure == "remove":
                        other.delete(row)
                    elif failure == "replacement":
                        row.device_id = "REPLACEMENT"
                    else:
                        row.ip_address = "192.0.2.95"
                    other.commit()
            if address == affected.address and failure == "constructor":
                raise ValueError("private fixture text")
            return {first.address: first, last.address: last}[address].client(address, **kwargs)

        results = asyncio.run(run_playback_keepalive_once(db, now=START, client_factory=client))
        assert [r["device_id"] for r in results] == [first.identity, affected.identity, last.identity]
        assert [r["ok"] for r in results] == [True, False, True]
        assert "private fixture text" not in str(results)
        assert not any(room.writes for room in (first, affected, last))
        if failure in {"remove", "replacement", "address"}:
            assert results[1]["skipped"] and results[1]["reason"] == "inventory changed"
        else:
            assert results[1]["error"] == "PLAYBACK_POLL_UNCONFIRMED"
            unchanged = db.query(Device).filter_by(device_id=affected.identity).one()
            assert unchanged.reachable and not unchanged.failure_count
        if failure == "bad_state":
            assert load_runtime_state(db, affected.identity)[1] == bad_state
        assert opened == [first.address] + ([affected.address] if failure == "constructor" else []) + [last.address]


def test_fleet_shutdown_stops_before_next_transport() -> None:
    first, _, _ = rooms()
    opened: list[str] = []

    def cancelled(address: str, **kwargs: object) -> Radio:
        opened.append(address)
        raise asyncio.CancelledError

    with app_db.SessionLocal() as db, pytest.raises(asyncio.CancelledError):
        asyncio.run(run_playback_keepalive_once(db, now=START, client_factory=cancelled))
    assert opened == [first.address]


@pytest.mark.parametrize("stage", ["normal", "offline", "invalid", "diagnosed", "discovery"])
def test_shutdown_signal_drains_current_read_but_starts_no_further_work(
    monkeypatch: pytest.MonkeyPatch, stage: str,
) -> None:
    first, _, _ = rooms()
    stop = asyncio.Event()
    after_stop: list[str] = []

    class Draining(Radio):
        async def get_xml(self, endpoint: str) -> str:
            if stop.is_set():
                after_stop.append(endpoint)
            if stage in {"offline", "discovery"}:
                if stage == "offline":
                    stop.set()
                raise TimeoutError
            if endpoint == ("/info" if stage == "diagnosed" else "/volume"):
                stop.set()
            return await super().get_xml(endpoint)

    room = Draining(first.identity, first.address,
                    source="INVALID_SOURCE" if stage in {"invalid", "diagnosed"} else SOURCE)

    def open_client(device: Device, **kwargs: object) -> Draining:
        if stop.is_set():
            after_stop.append(device.device_id)
        return room

    async def lookup(db: Session, identity: str) -> dict:
        if stop.is_set():
            after_stop.append("discovery")
        stop.set()
        return {"verified": True, "status": "same", "device_id": identity,
                "old_ip": first.address, "new_ip": first.address}

    async def recovery(**kwargs: object) -> dict:
        if stop.is_set():
            after_stop.append("recovery")
        return {}

    monkeypatch.setattr(worker, "radio_client_for", open_client)
    monkeypatch.setattr(worker, "rediscover_device_by_id", lookup)
    monkeypatch.setattr(worker, "_run_safe_automatic_recovery", recovery)
    asyncio.run(asyncio.wait_for(worker.playback_keepalive_loop(stop, research_runtime=object()), 3))
    assert stop.is_set() and not room.writes
    assert after_stop == []
    with app_db.SessionLocal() as db:
        other = db.query(Device).filter(Device.device_id != first.identity).all()
        assert all(row.reachable and not row.failure_count for row in other)
        if stage == "normal":
            assert db.query(PlayHistory).one().device_id == first.identity


@pytest.mark.parametrize("source", ["STANDBY", SOURCE, "INVALID_SOURCE"])
def test_readiness_policy_does_not_discard_same_connection_heartbeat(
    monkeypatch: pytest.MonkeyPatch, source: str,
) -> None:
    # An in-memory SQLite engine shares the physical connection between
    # the foreground operation and the independent protection reader.
    engine = create_engine("sqlite:///:memory:")
    try:
        Device.metadata.create_all(engine)
        factory = sessionmaker(bind=engine, autoflush=False)
        monkeypatch.setattr(app_db, "SessionLocal", factory)
        monkeypatch.setattr("basswiesn.app.services.playback_keepalive.utc_now", lambda: START)
        room = Radio("ROOM-MEMORY", "192.0.2.80", source=source)
        room.register()
        with factory() as db:
            db.query(Device).one().failure_count = 1
            db.commit()
            result, = asyncio.run(run_playback_keepalive_once(db, now=START, client_factory=room.client))
            assert result["ok"] and not room.writes
        with factory() as db:
            device = db.query(Device).one()
            assert device.failure_count == 0
            assert device.last_seen == START.replace(tzinfo=None)
            assert db.query(PlaybackHealthState).one().device_id == room.identity
            saved = load_runtime_state(db, room.identity)[1]["playback_keepalive"]
            assert saved["playing"] is (source == SOURCE)
            assert saved["last_source"] == source
    finally:
        engine.dispose()


@pytest.mark.parametrize("reply", ["ok", "timeout", "wrong_id", "incident"])
@pytest.mark.parametrize("change", ["new_address", "new_identity", "new_state"])
def test_late_poll_never_projects_over_a_newer_target(reply: str, change: str) -> None:
    room = Radio("ROOM-PENDING", "192.0.2.61")
    room.register()
    desired = {"playback_pending": {"station_name": "New choice"}}
    if reply == "incident":
        room.source = "INVALID_SOURCE"
    seen: list[str] = []

    class Delayed:
        def __init__(self, address: str, **kwargs: object) -> None:
            room.client(address, **kwargs)

        async def get_xml(self, endpoint: str) -> str:
            seen.append(endpoint)
            if endpoint == ("/serviceAvailability" if reply == "incident" else "/now_playing"):
                with app_db.SessionLocal() as foreground:
                    newer = foreground.query(Device).filter_by(device_id=room.identity).one()
                    if change == "new_identity":
                        newer.device_id = "ROOM-NEW"
                    if change == "new_address":
                        newer.ip_address = "192.0.2.67"
                    save_runtime_state(foreground, newer.device_id, desired)
                if reply == "timeout":
                    raise TimeoutError("late")
                if reply == "wrong_id":
                    return '<nowPlaying deviceID="FOREIGN" source="STANDBY"/>'
            return await room.get_xml(endpoint)

    with app_db.SessionLocal() as db:
        result, = asyncio.run(run_playback_keepalive_once(db, now=START, client_factory=Delayed))
        assert not result["ok"]
        assert result["device_id"] == room.identity and seen.count("/now_playing") == 1
        assert ("/serviceAvailability" in seen) == (reply == "incident")
    with app_db.SessionLocal() as db:
        current = db.query(Device).one()
        if change == "new_state" and reply == "wrong_id":
            # A change in playback alone cannot disprove a binding conflict.
            assert current.discovery_method == "live_identity_conflict" and not current.reachable
            assert load_runtime_state(db, current.device_id)[1]["playback_pending"] == desired["playback_pending"]
            return
        assert result.get("superseded"), result
        assert current.reachable and not current.failure_count
        assert db.query(PlayHistory).count() == db.query(PlaybackHealthState).count() == 0
        assert load_runtime_state(db, current.device_id)[1] == desired
        if change == "new_identity":
            assert load_runtime_state(db, room.identity) == (None, {})


@pytest.mark.parametrize("conflict", [True, False])
@pytest.mark.parametrize("edit", ["none", "manual", "move"])
def test_failure_fallback_rechecks_target_after_commit_fault(conflict: bool, edit: str) -> None:
    class Failed(Radio):
        async def get_xml(self, endpoint: str) -> str:
            if conflict:
                return '<nowPlaying deviceID="FOREIGN" source="STANDBY"/>'
            raise TimeoutError

    room = Failed("FAULT", "192.0.2.86")
    room.register()
    rollbacks = []

    def after_release(session: Session, transaction: object) -> None:
        rollbacks.append(edit)
        if edit != "none":
            with app_db.SessionLocal() as foreground:
                if edit == "move":
                    foreground.query(Device).one().ip_address = "192.0.2.87"
                save_runtime_state(foreground, room.identity, {"current_preset": 5})

    def reject_first_commit(session: Session) -> None:
        event.listen(session, "after_soft_rollback", after_release, once=True)
        raise OSError("synthetic receipt failure")

    with app_db.SessionLocal() as db:
        event.listen(db, "before_commit", reject_first_commit, once=True)
        result, = asyncio.run(run_playback_keepalive_once(db, now=START, client_factory=room.client))
        assert rollbacks == [edit] and not result["ok"] and not room.writes
    with app_db.SessionLocal() as db:
        current = db.query(Device).one()
        assert (current.discovery_method == "live_identity_conflict") == (conflict and edit != "move")
        runtime = load_runtime_state(db, room.identity)[1]
        if edit == "none":
            assert runtime["playback_keepalive"]["consecutive_failures"] == 1
        else:
            assert runtime == {"current_preset": 5}
            assert result["superseded"]


@pytest.mark.parametrize("phase", ["backoff", "failed_read"])
@pytest.mark.parametrize("change", [
    "other_identity", "other_address", "mismatched_receipt", "string_flag",
    "after_match", "after_miss", "correct_move",
])
def test_discovery_receipt_cannot_authorize_another_endpoint(phase: str, change: str) -> None:
    room = Radio("ROOM-SEARCH", "192.0.2.64")
    room.register()
    new_ip = "192.0.2.65"
    next_state = {"last_change": "foreground"}
    opened: list[tuple[str, str]] = []

    class Reader:
        def __init__(self, address: str, **context: object) -> None:
            self.address = address
            opened.append((address, str(context["device_id"])))

        async def get_xml(self, endpoint: str) -> str:
            if len(opened) == 1 and phase == "failed_read":
                raise TimeoutError("trigger rediscovery")
            return await room.get_xml(endpoint)

    async def delayed(db: Session, identity: str) -> dict[str, object]:
        assert identity == room.identity
        if change in {"after_match", "after_miss"}:
            def reassign(_db: Session) -> None:
                with app_db.SessionLocal() as foreground:
                    target = foreground.query(Device).filter_by(device_id=identity).one()
                    target.ip_address = new_ip
                    save_runtime_state(foreground, identity, next_state)

            event.listen(db, "after_commit", reassign, once=True)
            return {"status": "verified" if change == "after_match" else "not_found",
                    "device_id": identity, "verified": change == "after_match"}
        with app_db.SessionLocal() as foreground:
            target = foreground.query(Device).filter_by(device_id=identity).one()
            if change == "other_identity":
                target.device_id = "ROOM-CHANGED"
            target.ip_address = new_ip
            target.failure_count = 0
            target.reachable = True
            target.last_failed_at = None
            save_runtime_state(foreground, target.device_id, next_state)
        return {
            "status": "ip_changed",
            "device_id": "ROOM-CHANGED" if change == "mismatched_receipt" else identity,
            "verified": "false" if change == "string_flag" else True,
            "new_ip": "192.0.2.66" if change == "other_address" else new_ip,
        }

    with app_db.SessionLocal() as db:
        if phase == "backoff":
            target = db.query(Device).one()
            target.failure_count = 5
            target.reachable = False
            target.last_failed_at = START - timedelta(minutes=5)
            save_runtime_state(db, room.identity, {"playback_keepalive": {
                "consecutive_failures": 5, "backoff_seconds": 1800, "paused": True,
                "next_retry_at": (START + timedelta(minutes=25)).isoformat(),
            }})
        result, = asyncio.run(run_playback_keepalive_once(
            db, client_factory=Reader, now=START, rediscovery_handler=delayed,
        ))
    expected = [(room.address, room.identity)] if phase == "failed_read" else []
    if change == "correct_move":
        expected.append((new_ip, room.identity))
        assert result["ok"] and result["playing"]
    else:
        assert not result["ok"] and result.get("superseded")
        with app_db.SessionLocal() as db:
            current = db.query(Device).one()
            assert load_runtime_state(db, current.device_id)[1] == next_state
            if change in {"after_match", "after_miss"}:
                assert current.failure_count == (5 if phase == "backoff" else 0)
    assert opened == expected


@pytest.mark.parametrize("when", ["during_search", "after_read", "after_commit", "after_receipt"])
@pytest.mark.parametrize("matched", [False, True])
@pytest.mark.parametrize("exists", [False, True])
def test_newer_selection_at_discovery_commit_wins(monkeypatch, when, matched, exists):
    room = Radio("ROOM-SELECTION", "192.0.2.90")
    room.register()
    reads = []
    selected = {"current_preset": 6, "selected_content_item": {"source": "AUX"}}

    class Reader:
        def __init__(self, address, **context):
            reads.append(address)

        async def get_xml(self, endpoint):
            if len(reads) == 1:
                raise TimeoutError("trigger rediscovery")
            return await room.get_xml(endpoint)

    def select(_db):
        with app_db.SessionLocal() as foreground:
            foreground.add(PlayHistory(device_id=room.identity, source="AUX", started_at=START))
            save_runtime_state(foreground, room.identity, selected)

    async def delayed(db, identity):
        if when == "after_read":
            def at_boundary(session, target):
                result = load_runtime_state(session, target)
                monkeypatch.setattr(worker, "load_runtime_state", load_runtime_state)
                select(session)
                return result
            monkeypatch.setattr(worker, "load_runtime_state", at_boundary)
        elif when == "after_commit":
            event.listen(db, "after_commit", select, once=True)
        elif when == "during_search":
            select(db)
        else:
            def at_receipt(event_name, **fields):
                if event_name == "device_rediscovery_attempt":
                    select(db)
            monkeypatch.setattr(worker, "write_masterlog", at_receipt)
        return {"device_id": identity, "status": "verified" if matched else "not_found", "verified": matched}

    with app_db.SessionLocal() as db:
        db.query(Device).one().failure_count = 2
        db.commit()
        if exists:
            save_runtime_state(db, room.identity, {"current_preset": 2})
        result, = asyncio.run(run_playback_keepalive_once(
            db, client_factory=Reader, now=START, rediscovery_handler=delayed,
        ))
    with app_db.SessionLocal() as db:
        assert load_runtime_state(db, room.identity)[1] == selected
        assert db.query(Device).one().failure_count == 2
        assert db.query(PlayHistory).one().ended_at is None
    assert result.get("superseded") and reads == [room.address]


def test_identical_preset_started_again_during_lookup_is_a_new_session() -> None:
    room = Radio("ROOM-RESTART", "192.0.2.91")
    room.register()
    selection = {"current_preset": 3, "playback_keepalive": {"consecutive_failures": 2}}

    class Timeout:
        def __init__(self, address: str, **context: object) -> None:
            assert address == room.address

        async def get_xml(self, endpoint: str) -> str:
            raise TimeoutError

    async def lookup(db: Session, identity: str) -> dict[str, object]:
        with app_db.SessionLocal() as foreground:
            foreground.add(PlayHistory(device_id=identity, source=room.source, started_at=START))
            save_runtime_state(foreground, identity, selection)
        return {"device_id": identity, "status": "not_found", "verified": False}

    with app_db.SessionLocal() as db:
        db.query(Device).one().failure_count = 2
        save_runtime_state(db, room.identity, selection)
        outcome, = asyncio.run(run_playback_keepalive_once(
            db, client_factory=Timeout, now=START, rediscovery_handler=lookup,
        ))
        assert outcome.get("superseded")
        assert db.query(Device).one().failure_count == 2
        assert db.query(PlayHistory).one().ended_at is None


def test_late_poll_closes_a_legacy_duplicate_at_the_last_evidenced_instant(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("basswiesn.app.services.playback_keepalive.utc_now", lambda: START)
    room = Radio("ROOM-OLD", "192.0.2.61")
    room.register()
    previous = START - timedelta(days=4)
    with app_db.SessionLocal() as db:
        db.query(Device).one().last_seen = previous
        db.add_all(PlayHistory(device_id=room.identity, source=room.source,
                               started_at=previous - timedelta(minutes=m)) for m in (50, 20))
        db.commit()
        result, = asyncio.run(run_playback_keepalive_once(db, now=START, client_factory=room.client))
        assert result["ok"]
        oldest, current = db.query(PlayHistory).order_by(PlayHistory.started_at).all()
        assert oldest.end_reason == "duplicate_open_session"
        assert oldest.ended_at == previous.replace(tzinfo=None)
        assert current.last_confirmed_playing_at == START.replace(tzinfo=None)


@pytest.mark.parametrize("stamp", [
    "2024-01-02 03:04:05", "2024-01-02 03:04:05.321", "2024-01-02T03:04:05.321Z",
    "2024-01-02T03:04:05.321+00:00", "2024-01-02T03:04:05.321650",
])
def test_existing_sqlite_timestamps_keep_their_full_precision(stamp: str) -> None:
    room = Radio("ROOM-OLD", "192.0.2.61")
    room.register()
    with app_db.SessionLocal() as db:
        save_runtime_state(db, room.identity, {"current_preset": 2})
        for sql in ("UPDATE devices SET last_failed_at = ?", "UPDATE runtime_state SET updated_at = ?"):
            db.connection().exec_driver_sql(sql, (stamp,))
        db.commit()
        result, = asyncio.run(run_playback_keepalive_once(db, now=START, client_factory=room.client))
        assert result["ok"] and not room.writes


def test_microsecond_apart_selections_are_distinct() -> None:
    class Edited(Radio):
        async def get_xml(self, endpoint: str) -> str:
            if endpoint == "/volume":
                with app_db.SessionLocal() as other:
                    other.connection().exec_driver_sql(
                        "UPDATE runtime_state SET updated_at = ?", ("2024-01-02 03:04:05.321651",),
                    )
                    other.commit()
            return await super().get_xml(endpoint)

    room = Edited("ROOM-OLD", "192.0.2.61")
    room.register()
    with app_db.SessionLocal() as db:
        save_runtime_state(db, room.identity, {"current_preset": 2})
        db.connection().exec_driver_sql(
            "UPDATE runtime_state SET updated_at = ?", ("2024-01-02 03:04:05.321650",),
        )
        db.commit()
        result, = asyncio.run(run_playback_keepalive_once(db, now=START, client_factory=room.client))
        assert result["superseded"] and not room.writes
        assert load_runtime_state(db, room.identity)[1] == {"current_preset": 2}
