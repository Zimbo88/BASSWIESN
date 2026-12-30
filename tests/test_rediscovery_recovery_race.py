"""A delayed SSDP result must not restore a superseded connectivity snapshot."""
import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.models import Device, DeviceInteraction, PlaybackHealthState
from basswiesn.app.services.device_state import (
    clear_verified_endpoint_backoff, load_runtime_state, pending_recovery, recover_verified_endpoint,
    save_runtime_state,
)
from basswiesn.app.services.playback_keepalive import run_playback_keepalive_for_device

pytestmark = pytest.mark.integration
ROOM = "REDISCOVERY-RACE"


@pytest.mark.parametrize("outcome", ["not_found", "error", "verified", "new_failure"])
def test_rediscovery_merges_current_endpoint_and_runtime_after_wait(outcome):
    now = datetime.now(UTC)
    failed = now - timedelta(minutes=5)
    reads = []
    searches = []

    class ReadOnly:
        def __init__(self, _address, **_context):
            assert outcome == "verified", "an SSDP miss is not permission for another device read"

        async def get_xml(self, endpoint):
            reads.append(endpoint)
            return {"/now_playing": '<nowPlaying source="STANDBY"/>',
                    "/volume": "<volume><actualvolume>4</actualvolume></volume>"}[endpoint]

    async def delayed(db, identity):
        searches.append(identity)
        with app_db.SessionLocal() as foreground:
            target = foreground.query(Device).filter_by(device_id=identity).one()
            if outcome == "new_failure":
                target.failure_count = 6
                target.last_failed_at = now
            else:
                before = pending_recovery(foreground, target)
                assert recover_verified_endpoint(foreground, target, before)
            _, state = load_runtime_state(foreground, identity)
            state["current_preset"] = 4
            if outcome == "new_failure":
                state["playback_keepalive"].update(
                    consecutive_failures=6, backoff_seconds=3600,
                    next_retry_at=(now + timedelta(hours=1)).isoformat(),
                )
            save_runtime_state(foreground, identity, state)
        if outcome == "error":
            raise TimeoutError("simulated search timeout")
        if outcome == "verified":
            # Production discovery merges its receipt in the polling session.
            target = db.query(Device).filter_by(device_id=identity).one()
            target.reachable, target.failure_count, target.last_failed_at = True, 0, None
            clear_verified_endpoint_backoff(db, target, rediscovered_from_ip=target.ip_address)
            db.commit()
        return {"status": outcome, "verified": outcome == "verified"}

    with app_db.SessionLocal() as db:
        device = Device(device_id=ROOM, ip_address="192.0.2.200", last_failed_at=failed,
                        reachable=False, failure_count=5)
        db.add(device)
        save_runtime_state(db, ROOM, {"playback_keepalive": {
            "consecutive_failures": 5, "backoff_seconds": 1800, "paused": True, "circuit_state": "open",
            "next_retry_at": (failed + timedelta(minutes=30)).isoformat(),
        }})
        result = asyncio.run(run_playback_keepalive_for_device(
            device, db, now=now, client_factory=ReadOnly, rediscovery_handler=delayed,
        ))
    assert searches == [ROOM]
    with app_db.SessionLocal() as db:
        device = db.query(Device).filter_by(device_id=ROOM).one()
        _, state = load_runtime_state(db, ROOM)
        assert state["current_preset"] == 4
        keepalive = state["playback_keepalive"]
        if outcome == "new_failure":
            assert not reads and result["skipped"] and result["circuit_state"] == "open"
            assert not device.reachable and device.failure_count == keepalive["consecutive_failures"] == 6
            assert keepalive["backoff_seconds"] == 3600
            assert keepalive["next_retry_at"] == (now + timedelta(hours=1)).isoformat()
            return
        assert device.reachable and device.failure_count == keepalive["consecutive_failures"] == 0
        assert keepalive["circuit_state"] == "closed" and not keepalive["paused"]
        assert not keepalive["next_retry_at"] and not keepalive["backoff_seconds"]
        assert keepalive["rediscovery_failure_count"] == 0
        if outcome == "verified":
            assert result["ok"] and reads == ["/now_playing", "/volume"]
        else:
            assert result["skipped"] and result["circuit_state"] == "closed"
            assert not reads


@pytest.mark.parametrize("outcome", ["recovered", "moved", "seen_only", "reset_only", "healthy_seen"])
def test_failed_read_does_not_penalize_a_newer_endpoint(outcome):
    address = "192.0.2.200"
    now = datetime.now(UTC)
    prior = now - timedelta(hours=1)
    recovering = outcome != "healthy_seen"
    reads = []
    searches = []

    def timeout(request):
        reads.append((request.url.host, request.url.path))
        raise httpx.ReadTimeout("simulated failure")

    async def delayed(_db, identity):
        searches.append(identity)
        with app_db.SessionLocal() as foreground:
            target = foreground.query(Device).filter_by(device_id=identity).one()
            if outcome == "recovered":
                assert recover_verified_endpoint(foreground, target, pending_recovery(foreground, target))
            elif outcome == "moved":
                target.ip_address = "192.0.2.201"
            elif outcome == "reset_only":
                target.reachable, target.failure_count, target.last_failed_at = True, 0, None
                clear_verified_endpoint_backoff(foreground, target)
            else:
                target.last_seen = datetime.now(UTC)
            foreground.commit()
        return {"status": "not_found", "verified": False}

    async def exercise(device, db):
        async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as http:
            def factory(ip, **kwargs):
                return SoundTouchClient(ip, http_client=http, **kwargs)

            return await run_playback_keepalive_for_device(
                device, db, client_factory=factory, rediscovery_handler=delayed, now=now,
            )

    with app_db.SessionLocal() as db:
        device = Device(device_id=ROOM, ip_address=address, last_seen=prior - timedelta(minutes=5),
                        reachable=not recovering, failure_count=5 if recovering else 0,
                        last_failed_at=prior if recovering else None)
        db.add(device)
        retry = {"consecutive_failures": 5, "backoff_seconds": 1800, "paused": True,
                 "next_retry_at": (prior + timedelta(minutes=30)).isoformat(), "circuit_state": "open"}
        save_runtime_state(db, ROOM, {"playback_keepalive": retry if recovering else {}})
        result = asyncio.run(exercise(device, db))
    assert reads == [(address, "/now_playing")] and searches == [ROOM]
    assert not result["ok"] and result["reads"] == ["/now_playing"]
    with app_db.SessionLocal() as db:
        sample = db.query(DeviceInteraction).one()
        assert sample.ip_address == address and sample.error_class == "ReadTimeout"
        device = db.query(Device).filter_by(device_id=ROOM).one()
        keepalive = load_runtime_state(db, ROOM)[1]["playback_keepalive"]
        if outcome in {"recovered", "moved"}:
            assert result["superseded"] and not db.query(PlaybackHealthState).count()
            if outcome == "recovered":
                assert device.reachable and not device.failure_count and not device.last_failed_at
                assert not keepalive["rediscovery_failure_count"] and keepalive["circuit_state"] == "closed"
            else:
                assert device.ip_address == "192.0.2.201" and device.failure_count == 5
                assert keepalive == retry
        else:
            assert result["failure_count"] == device.failure_count == (6 if outcome == "seen_only" else 1)
            assert db.query(PlaybackHealthState).one().state == "FAILED"
