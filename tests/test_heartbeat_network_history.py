"""Run a real read-only poll through an HTTP transport double and an isolated DB."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session

from basswiesn.app import db as app_db
from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.db.database import immediate_sqlite_engine
from basswiesn.app.models import Device, DeviceInteraction
from basswiesn.app.services.lab_observations import network, network_summary
from basswiesn.app.services.playback_keepalive import run_playback_keepalive_for_device as poll
from basswiesn.app.services.research_state_retention import apply_research_retention

pytestmark = pytest.mark.integration
PLAYER = '<nowPlaying deviceID="ROOM" source="STANDBY"><track>Do not store</track></nowPlaying>'
LEVEL = '<volume deviceID="ROOM"><actualvolume>9</actualvolume></volume>'


def _device(db: Session) -> Device:
    device = Device(device_id="ROOM", name="Office", model="SoundTouch 30", ip_address="192.0.2.83")
    db.add(device)
    db.commit()
    return device


def _read(db: Session, device: Device, handler: Callable[[httpx.Request], httpx.Response]) -> dict[str, Any]:
    async def run() -> dict[str, Any]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            def factory(address: str, **kwargs: Any) -> SoundTouchClient:
                return SoundTouchClient(address, http_client=http, **kwargs)

            return await poll(device, db, client_factory=factory)

    return asyncio.run(run())


def _reply(request: httpx.Request) -> httpx.Response:
    assert request.method == "GET"
    return httpx.Response(200, text={"/now_playing": PLAYER, "/volume": LEVEL}[request.url.path])


def test_heartbeat_feeds_existing_history_without_extra_radio_requests() -> None:
    seen: list[str] = []

    def radio(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return _reply(request)

    with app_db.SessionLocal() as db:
        device = _device(db)
        assert _read(db, device, radio)["ok"]
        assert seen == ["/now_playing", "/volume"]
        rows = db.query(DeviceInteraction).order_by(DeviceInteraction.id).all()
        assert [row.endpoint for row in rows] == seen
        assert rows[0].correlation_id == rows[1].correlation_id != ""
        assert rows[0].event_id != rows[1].event_id
        for row in rows:
            assert row.method == "GET" and row.status_code == 200 and row.result == "ok"
            assert row.duration_ms >= 0 and row.ended_at >= row.started_at
            assert "Do not store" not in repr(vars(row))
        summary = network_summary(db, device, datetime.now(UTC), 1)
        assert (summary["sample_count"], summary["failures"]) == (2, 0)
        assert summary["mean_ms"] == sum(row.duration_ms for row in rows) / 2


@pytest.mark.parametrize(("code", "kind"), [(0, "TRANSPORT"), (503, "HTTP")])
def test_partial_heartbeat_keeps_real_error_type_and_successful_first_read(code: int, kind: str) -> None:
    def radio(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/volume":
            if code:
                return httpx.Response(code, text="Do not store")
            raise httpx.ReadTimeout("Do not store")
        return _reply(request)

    with app_db.SessionLocal() as db:
        device = _device(db)
        assert not _read(db, device, radio)["ok"]
        history = network(db, device, datetime.now(UTC), 1)
        assert history["sample_count"] == 2 and history["errors"] == {kind: 1}
        row = db.query(DeviceInteraction).filter_by(endpoint="/volume").one()
        assert row.status_code == code and row.error_class == ("HTTPStatusError" if code else "ReadTimeout")
        assert "Do not store" not in repr(vars(row))


def test_different_identity_does_not_contribute_any_timing_to_this_radio() -> None:
    def radio(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/volume":
            return httpx.Response(200, text=LEVEL.replace("ROOM", "OTHER"))
        return _reply(request)

    with app_db.SessionLocal() as db:
        device = _device(db)
        assert not _read(db, device, radio)["ok"]
        assert not device.reachable
        assert db.query(DeviceInteraction).count() == 0


def test_unavailable_history_store_cannot_turn_valid_response_into_outage() -> None:
    attempts: list[str] = []

    def fail(_conn: Any, _cursor: Any, sql: str, *_args: Any) -> None:
        if sql.startswith("INSERT INTO device_interactions"):
            attempts.append(sql)
            raise RuntimeError("history store not available")

    with app_db.SessionLocal() as db:
        device = _device(db)
        engine = immediate_sqlite_engine(db.get_bind(), readonly=False)
        event.listen(engine, "before_cursor_execute", fail)
        try:
            assert _read(db, device, _reply)["ok"]
        finally:
            event.remove(engine, "before_cursor_execute", fail)
        assert len(attempts) == 1
        db.refresh(device)
        assert device.reachable and not device.failure_count
        assert db.query(DeviceInteraction).count() == 0


def test_rapid_successes_are_sampled_and_expire_under_existing_retention() -> None:
    with app_db.SessionLocal() as db:
        device = _device(db)
        for _ in range(3):
            assert _read(db, device, _reply)["ok"]
        rows = db.query(DeviceInteraction).all()
        assert len(rows) == 2
        for row in rows:
            row.ended_at -= timedelta(days=15)
            row.started_at -= timedelta(days=15)
        db.commit()
        assert _read(db, device, _reply)["ok"]
        assert db.query(DeviceInteraction).count() == 4
        apply_research_retention(db, now=datetime.now(UTC), interaction_days=14)
        assert db.query(DeviceInteraction).count() == 2


def test_failing_second_request_not_sampled_away_after_rapid_success() -> None:
    def failing(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/volume":
            raise httpx.ReadTimeout("timeout")
        return _reply(request)

    with app_db.SessionLocal() as db:
        device = _device(db)
        assert _read(db, device, _reply)["ok"]
        assert not _read(db, device, failing)["ok"]
        history = network(db, device, datetime.now(UTC), 1)
        assert (history["sample_count"], history["failures"]) == (4, 1)
        assert history["timeline"][-1]["status"] is None


def test_protected_device_is_not_contacted_or_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("basswiesn.app.services.playback_keepalive.is_protected_device", lambda _: True)
    with app_db.SessionLocal() as db:
        device = _device(db)
        result = _read(db, device, lambda request: pytest.fail("protected transport called"))
        assert result["skipped"] and result["protected"]
        assert db.query(DeviceInteraction).count() == 0


def test_flapping_fast_client_keeps_first_failure_and_recovery_with_bounded_history() -> None:
    from basswiesn.app.adapters.soundtouch_client import ReadTiming
    from basswiesn.app.services.device_policy import policy_for_device
    from basswiesn.app.services.heartbeat_history import save_heartbeat_timings

    with app_db.SessionLocal() as db:
        device = _device(db)
        policy = policy_for_device(device, db)
        start = datetime.now(UTC) - timedelta(minutes=2)
        for i in [*range(12), 72]:
            instant = start + timedelta(seconds=i)
            samples = [ReadTiming("/now_playing", instant, 7, 200, 5, ""),
                       ReadTiming("/volume", instant + timedelta(milliseconds=10), 8, 0 if i % 2 else 200,
                                  5, "ReadTimeout" if i % 2 else "")]
            save_heartbeat_timings(db, policy, device.ip_address, device.name, samples)
        rows = db.query(DeviceInteraction).order_by(DeviceInteraction.id).all()
        assert [row.result for row in rows] == ["ok", "ok", "ok", "error", "ok", "ok", "ok", "ok"]


def test_busy_sqlite_writer_drops_analytics_without_waiting_for_a_lock() -> None:
    from basswiesn.app.adapters.soundtouch_client import ReadTiming
    from basswiesn.app.services.device_policy import policy_for_device
    from basswiesn.app.services.heartbeat_history import save_heartbeat_timings

    timeouts: list[int] = []

    def observe(connection: Any, _record: Any) -> None:
        timeouts.append(connection.execute("PRAGMA busy_timeout").fetchone()[0])

    with app_db.SessionLocal() as db:
        device = _device(db)
        policy = policy_for_device(device, db)
        address, name = device.ip_address, device.name
        engine = immediate_sqlite_engine(db.get_bind(), readonly=False)
        with db.get_bind().connect() as writer:
            writer.exec_driver_sql("BEGIN IMMEDIATE")
            event.listen(engine, "connect", observe)
            samples = [ReadTiming("/now_playing", datetime.now(UTC), 7, 200, 5, "")]
            try:
                save_heartbeat_timings(db, policy, address, name, samples)
            finally:
                event.remove(engine, "connect", observe)
                writer.rollback()
        assert timeouts == [0]
        assert db.query(DeviceInteraction).count() == 0
        save_heartbeat_timings(db, policy, address, name, samples)
        assert db.query(DeviceInteraction).count() == 1
