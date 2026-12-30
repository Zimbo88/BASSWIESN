"""Timed LAB finalization with real SQLite, no receiver or radio sockets."""
import asyncio
import json

import pytest
from sqlalchemy.orm import Session

from basswiesn.app import db as app_db
from basswiesn.app.models import Station
from basswiesn.app.services.airplay_bridge import timed_lab_app
from test_airplay_timed_lab_app_500 import trial  # noqa: F401
from test_airplay_timed_startup_latency import dual_plan  # noqa: F401
from test_station_playback_safety import rig  # noqa: F401

pytestmark = pytest.mark.integration


def test_waiting_status_binds_actual_window_and_deployment(trial):
    make, sidecar, config = trial
    app = make()
    waiting = []

    def observe(op):
        if op == "status":
            waiting.append(json.loads(config.status_path.read_text()))
            app.request_stop()

    sidecar.tap = observe
    receipt = asyncio.run(app.run())
    status, = waiting
    assert status["status"] == "WAITING_FOR_APPLE"
    assert status["deployment_digest"] == receipt["deployment_digest"] == app.plan.deployment_digest
    assert status["producer_window_seconds"] == config.wait_seconds == 1
    assert status["lifetime_seconds"] == config.lifetime_seconds == 1.5
    assert status["waiting_since_monotonic_ns"] == 30_000_000_000


@pytest.mark.parametrize("failure", ["raised", "cancelled", "unobserved", "timeout", "missing"])
def test_target_without_confirmed_completion_is_not_success(trial, rig, monkeypatch, failure):
    make, _, config = trial
    app = make()

    async def worker(slot, provider):
        if failure == "raised":
            raise RuntimeError("private diagnostic detail")
        if failure == "cancelled":
            raise asyncio.CancelledError
        if failure == "timeout":
            app.request_stop()
            slot.trial_stage = "WAITING_FOR_PRODUCER"
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                return  # Even a worker swallowing cancellation exceeded the deadline.

    if failure == "missing":
        prepare = app._prepare_providers
        monkeypatch.setattr(app, "_prepare_providers", lambda: ({}, prepare()[1]))
    if failure == "timeout":
        monkeypatch.setattr(timed_lab_app, "_CLEANUP_TIMEOUT", .01)
    monkeypatch.setattr(app, "_target", worker)
    receipt = asyncio.run(asyncio.wait_for(app.run(), 3))
    assert receipt["status"] == "FAILED"
    assert receipt.get("cleanup_timeout", False) is (failure == "timeout")
    assert receipt["deployment_digest"] == app.plan.deployment_digest
    assert receipt == json.loads(config.receipt_path.read_text())
    assert "private diagnostic detail" not in config.receipt_path.read_text()
    target, = receipt["targets"]
    assert target["restore"] == "NO_RADIO_WRITE_ATTEMPTED" and not rig.posts
    assert target["station_cleanup"] == "DELETED_EXACT_OWNED_ROW"
    assert target["error_type"] or receipt.get("error_type")


@pytest.mark.parametrize("failure", ["changed", "ignored_delete"])
def test_station_retained_does_not_invalidate_confirmed_radio_restore(trial, rig, monkeypatch, failure):
    make, sidecar, _ = trial
    app = make()
    sidecar.tap = lambda op: app.request_stop() if op == "release" else None
    close = timed_lab_app.ProviderServer.close

    async def finish(listener):
        await close(listener)
        if failure == "changed":
            with app_db.SessionLocal() as db:
                db.query(Station).filter_by(internal=True).one().name = "Edited elsewhere"
                db.commit()
        else:
            monkeypatch.setattr(Session, "delete", lambda *_: None)

    monkeypatch.setattr(timed_lab_app.ProviderServer, "close", finish)
    receipt = asyncio.run(app.run())
    target, = receipt["targets"]
    assert receipt["status"] == "FAILED"
    assert target["station_cleanup"].startswith("RETAINED")
    assert target["restore"] == "CAPTURED_STATE_RESTORED"
    with app_db.SessionLocal() as db:
        assert db.query(Station).filter_by(internal=True).count() == 1


def test_preflight_abort_keeps_no_write_verdict(trial, rig, monkeypatch):
    def reject(*_):
        raise ValueError("preflight refused")

    make, sidecar, _ = trial
    monkeypatch.setattr(timed_lab_app, "preflight", reject)
    receipt = asyncio.run(make().run())
    assert receipt["status"] == "FAILED" and receipt["targets"] == []
    assert receipt["restore"] == "NO_RADIO_WRITE_ATTEMPTED"
    assert receipt["station_cleanup"] == "NOT_CREATED"
    assert not sidecar.events and not rig.constructed and not rig.posts


@pytest.fixture
def pair_app(dual_plan):
    config, plan = dual_plan
    return timed_lab_app.TimedLabApp(
        config, app_db.SessionLocal, plan=plan, owner_digest="6" * 64, exchange=None, manage_signals=False,
    )


@pytest.mark.parametrize(("failure_at", "stop"), [(1, False), (2, False), (2, True)])
def test_interrupted_station_readback_rolls_back_the_whole_pair(pair_app, monkeypatch, failure_at, stop):
    refreshed = []
    refresh = Session.refresh

    def fail_readback(db, instance, *args, **kwargs):
        if isinstance(instance, Station) and instance.internal:
            refreshed.append(instance.id)
            if len(refreshed) == failure_at:
                if not stop:
                    raise RuntimeError("private station readback detail")
                pair_app.request_stop()
        return refresh(db, instance, *args, **kwargs)

    monkeypatch.setattr(Session, "refresh", fail_readback)
    receipt = asyncio.run(pair_app.run())
    assert len(refreshed) == failure_at and all(refreshed)
    assert pair_app.server is None and receipt["status"] == "FAILED"
    with app_db.SessionLocal() as db:
        assert db.query(Station).filter_by(internal=True).count() == 0
    assert receipt["targets"] == [] and receipt["station_cleanup"] == "NOT_CREATED"
    assert receipt["restore"] == "NO_RADIO_WRITE_ATTEMPTED"
    assert "private station readback detail" not in pair_app.config.receipt_path.read_text()


@pytest.mark.parametrize("stop", [False, True])
def test_interrupted_start_after_commit_removes_both_owned_rows(pair_app, monkeypatch, stop):
    visible = {}
    prepare = pair_app._prepare_providers

    def observe_commit():
        providers = prepare()
        with app_db.SessionLocal() as db:
            for station in db.query(Station).filter_by(internal=True):
                visible[station.id] = station.provider_station_id
        if stop:
            pair_app.request_stop()
        return providers

    async def fail_start(listener):
        raise OSError("listener unavailable")

    monkeypatch.setattr(pair_app, "_prepare_providers", observe_commit)
    monkeypatch.setattr(timed_lab_app.ProviderServer, "start", fail_start)
    receipt = asyncio.run(pair_app.run())
    assert len(visible) == 2
    assert visible == {slot.station_id: slot.station_key for slot in pair_app.slots.values()}
    assert (pair_app.server is None) is stop
    assert receipt["status"] == "FAILED" and receipt["restore"] == "NO_RADIO_WRITE_ATTEMPTED"
    assert receipt["station_cleanup"] == "DELETED_EXACT_OWNED_ROW"
    with app_db.SessionLocal() as db:
        assert db.query(Station).filter_by(internal=True).count() == 0
