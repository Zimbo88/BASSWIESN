"""Six-hour virtual stream; listener actions can also arrive outside the remote."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import ConfigBackup, Device
from basswiesn.app.services import live_radio_reconnect as reconnect
from basswiesn.app.services.device_state import load_runtime_state
from basswiesn.app.services.playback_keepalive import run_playback_keepalive_for_device
from test_live_radio_reconnect_260 import scenario as scenario

pytestmark = [pytest.mark.integration, pytest.mark.release]
RADIO = "RECONNECT-A"


@pytest.fixture
def ended(scenario):
    return _finish_session(scenario)


def _finish_session(scenario):
    with app_db.SessionLocal() as db:
        reconnect.save_preference(db, RADIO, True)
    scenario.contract()
    scenario.report("START", position=0)
    scenario.clock[0] += 21_600
    assert scenario.report("TIMED", position=21_600) is None
    scenario.clock[0] += 4
    generation = scenario.report("STOP", "FINISH", position=21_604)
    assert generation and not scenario.calls
    return generation


def _deliver_twice(scenario, generation):
    asyncio.run(scenario.coordinator.run(RADIO, generation))
    before = list(scenario.calls)
    asyncio.run(scenario.coordinator.run(RADIO, generation))
    assert scenario.calls == before
    with app_db.SessionLocal() as db:
        return reconnect.preference(db, RADIO)


@pytest.mark.parametrize("when", ["queued", "probe"])
@pytest.mark.parametrize("action", ["new_start", "disable", "disable_enable", "pause"])
def test_native_start_pause_or_opt_out_supersedes_a_queued_finish(scenario, ended, when, action):
    changes = []

    def interrupt():
        scenario.clock[0] += 1
        if action == "new_start":
            scenario.report("START", "USER_SELECT_PLAYABLE", position=0)
        elif action == "pause":
            scenario.report("PAUSE", position=21_604)
        else:
            with app_db.SessionLocal() as db:
                reconnect.save_preference(db, RADIO, False)
                if action == "disable_enable":
                    reconnect.save_preference(db, RADIO, True)
        changes.append(action)

    if when == "queued":
        interrupt()
    else:
        scenario.values["change_during_probe"] = interrupt
    view = _deliver_twice(scenario, ended)
    assert changes == [action]
    assert not any(method == "POST" for method, _ in scenario.calls)
    assert view["state"] == "CANCELLED" and view["last_attempt"] is None
    assert view["enabled"] is (action != "disable")


@pytest.mark.parametrize("when", ["identity", "before_probe", "during_probe"])
def test_withdrawing_consent_stops_further_io_and_does_not_create_an_orphan_backup(
    monkeypatch, scenario, ended, when,
):
    seen = []

    def disable():
        with app_db.SessionLocal() as db:
            reconnect.save_preference(db, RADIO, False)
        seen.extend(scenario.calls)

    if when != "during_probe":
        radio = scenario.coordinator.client_factory
        read = radio.get_xml

        async def disable_at_last_read(self, path):
            xml = await read(self, path)
            if (when == "before_probe" and path == "/sources") or (when == "identity" and len(scenario.calls) == 2):
                disable()
            return xml

        monkeypatch.setattr(radio, "get_xml", disable_at_last_read)
    else:
        scenario.values["change_during_probe"] = disable
    view = _deliver_twice(scenario, ended)
    assert not view["enabled"] and view["state"] == "CANCELLED"
    with app_db.SessionLocal() as db:
        assert not db.query(ConfigBackup).count()
    assert seen and scenario.calls == seen


def _player(monkeypatch, scenario, xml):
    radio = scenario.coordinator.client_factory
    read = radio.get_xml

    async def get_xml(self, path):
        response = await read(self, path)
        return xml if path == "/now_playing" and not scenario.values["written"] else response

    monkeypatch.setattr(radio, "get_xml", get_xml)


@pytest.mark.parametrize("status", ["PAUSE_STATE", "PLAY_STATE", "BUFFERING_STATE"])
def test_an_invalid_source_cannot_override_a_conflicting_player_status(monkeypatch, scenario, ended, status):
    _player(monkeypatch, scenario, f'<nowPlaying source="INVALID_SOURCE"><playStatus>{status}</playStatus></nowPlaying>')
    view = _deliver_twice(scenario, ended)
    assert not any(method == "POST" for method, _ in scenario.calls)
    assert view["last_attempt"] is None and view["current_decision"] == "USER_STATE_OR_SOURCE_CHANGED"


def _poll(scenario, source, status):
    class HeartbeatRadio:
        async def get_xml(self, path):
            return {
                "/now_playing": f'<nowPlaying source="{source}"><playStatus>{status}</playStatus></nowPlaying>',
                "/volume": "<volume><actualvolume>17</actualvolume><muteenabled>false</muteenabled></volume>",
            }[path]

    scenario.clock[0] += 1
    with app_db.SessionLocal() as db:
        device = db.query(Device).filter_by(device_id=RADIO).one()
        result = asyncio.run(run_playback_keepalive_for_device(
            device, db, now=datetime.fromtimestamp(scenario.clock[0], UTC),
            client_factory=lambda *a, **k: HeartbeatRadio(),
        ))
        assert result["ok"] and result["invalid_source_action"] == "NONE", result
        return load_runtime_state(db, RADIO)[1]["playback_keepalive"]


@pytest.mark.parametrize("source,status", [("LOCAL_INTERNET_RADIO", "PAUSE_STATE"), ("STANDBY", "STOP_STATE")])
def test_observed_manual_interrupt_survives_a_later_invalid_source(scenario, ended, source, status):
    # The physical control is visible only to keepalive, not as a native
    # report. By the time the queued worker runs the source has cleared.
    assert _poll(scenario, source, status)["manual_stop"]
    assert _poll(scenario, "INVALID_SOURCE", "STOP_STATE")["manual_stop"]
    view = _deliver_twice(scenario, ended)
    assert not scenario.calls
    assert view["last_attempt"] is None and view["current_decision"] == "USER_STATE_OR_SOURCE_CHANGED"


def test_standby_before_a_new_contract_does_not_veto_later_playback(monkeypatch, scenario):
    assert _poll(scenario, "STANDBY", "STOP_STATE")["manual_stop"]
    scenario.clock[0] += 10
    generation = _finish_session(scenario)
    # No heartbeat was collected while away; the stale flag is still set.
    assert _poll(scenario, "INVALID_SOURCE", "STOP_STATE")["manual_stop"]
    _player(monkeypatch, scenario,
            '<nowPlaying source="INVALID_SOURCE"><ContentItem source="INVALID_SOURCE"/></nowPlaying>')
    view = _deliver_twice(scenario, generation)
    assert [call for call in scenario.calls if call[0] == "POST"] == [("POST", "/select")]
    assert view["last_result"] == "PLAYBACK_VERIFIED"
