"""Delayed native reports must not reopen an old selection or poison a new one."""
import asyncio

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.services import live_radio_reconnect as reconnect
from test_live_radio_reconnect_260 import scenario as scenario

pytestmark = pytest.mark.integration
RADIO = "RECONNECT-A"


def _session():
    with app_db.SessionLocal() as db:
        return reconnect.state(db, RADIO)[1]


def _run_twice(scenario, ticket):
    asyncio.run(scenario.coordinator.run(RADIO, ticket))
    before = list(scenario.calls)
    asyncio.run(scenario.coordinator.run(RADIO, ticket))
    assert scenario.calls == before
    return [call for call in before if call[0] == "POST"]


@pytest.mark.parametrize("delayed", ["finish", "timed", "batch"])
def test_reselect_same_station_ignores_stale_counters_but_honors_real_six_hour_finish(scenario, delayed):
    with app_db.SessionLocal() as db:
        reconnect.save_preference(db, RADIO, True)
    scenario.contract()
    scenario.report("START", position=0)
    scenario.clock[0] += 54
    scenario.report("TIMED", position=54)
    scenario.clock[0] += 10
    # The next contract has the same station ID. The old player's final
    # TIMED and STOP were held up by a network interruption.
    scenario.contract()
    if delayed == "batch":
        scenario.clock[0] += 65  # Playback itself did not start with the request.
    scenario.report("START", position=0)
    scenario.clock[0] += 1
    if delayed == "timed":
        scenario.report("TIMED", position=60)
    if delayed == "batch":
        for seconds in range(6, 61, 6):
            scenario.report("TIMED", position=seconds)
    scenario.clock[0] += 5
    scenario.report("TIMED", position=6)
    scenario.clock[0] += 2
    assert scenario.report("STOP", "FINISH", position=64) is None
    current = _session()
    assert current["phase"] == "ARMED" and current["position"] == 6
    assert not scenario.calls

    # Sparse counters, media clock gaining two seconds every three hours.
    scenario.clock[0] += 10_798 - 8
    scenario.report("TIMED", position=10_800)
    scenario.clock[0] += 10_798
    scenario.report("TIMED", position=21_600)
    scenario.clock[0] += 4
    ticket = scenario.report("STOP", "FINISH", position=21_604)
    assert ticket and _run_twice(scenario, ticket) == [("POST", "/select")]
    assert _session()["last_result"] == "PLAYBACK_VERIFIED"


@pytest.mark.parametrize("when", ["queued", "probe", "claimed"])
def test_advancing_counter_after_finish_revokes_only_the_pending_attempt(scenario, monkeypatch, when):
    ticket = scenario.arm()
    radio = scenario.coordinator.client_factory
    read = radio.get_xml
    resumed, writes = [], []

    def resume():
        scenario.clock[0] += 2
        assert scenario.report("TIMED", position=66) is None
        resumed.append(True)

    async def get_xml(self, path):
        response = await read(self, path)
        if not resumed and path == "/info" and _session()["phase"] == "ATTEMPTED":
            resume()
        return response

    async def post_xml(self, path, body):
        writes.append(path)
        raise TimeoutError

    monkeypatch.setattr(radio, "post_xml", post_xml)
    if when == "queued":
        resume()
    elif when == "probe":
        scenario.values["change_during_probe"] = resume
    else:
        monkeypatch.setattr(radio, "get_xml", get_xml)
    _run_twice(scenario, ticket)
    assert resumed == [True] and not writes
    assert _session()["phase"] == "CANCELLED"


def test_failed_probe_needs_a_new_play_and_delayed_progress_can_still_recover(scenario):
    ticket = scenario.arm()
    scenario.values["probe_valid"] = False
    assert not _run_twice(scenario, ticket)
    assert _session()["last_result"] == "STREAM_NOT_VERIFIED"
    calls = list(scenario.calls)
    scenario.values["probe_valid"] = True
    scenario.clock[0] += 2
    asyncio.run(scenario.coordinator.run(RADIO, ticket))
    assert scenario.calls == calls

    scenario.contract()
    scenario.report("START", position=0)
    scenario.clock[0] += 21_600
    # Reconnect to reporting after a long gap. The next two reports
    # arrived together, and a duplicate TIMED trails the terminal.
    scenario.report("TIMED", position=21_582)
    scenario.report("TIMED", position=21_600)
    scenario.clock[0] += 4
    ticket = scenario.report("STOP", "FINISH", position=21_604)
    assert ticket and scenario.report("TIMED", position=21_604) is None
    assert _run_twice(scenario, ticket) == [("POST", "/select")]
    assert _session()["last_result"] == "PLAYBACK_VERIFIED"


def test_buffering_does_not_spend_media_time_and_missing_reports_are_not_progress(scenario):
    with app_db.SessionLocal() as db:
        reconnect.save_preference(db, RADIO, True)
    scenario.contract()
    scenario.report("START", position=0)
    scenario.clock[0] += 10
    scenario.report("TIMED", position=10)
    scenario.clock[0] += 2
    scenario.report("STOP", "SYSTEM_PAUSE", position=12)
    scenario.clock[0] += 70
    scenario.report("START", "BUFFER_UNDERFLOW", position=13)
    scenario.clock[0] += 6
    scenario.report("TIMED", position=19)
    # 88 seconds since START, but the radio only played 19 of them.
    assert scenario.report("STOP", "FINISH", position=64) is None
    scenario.clock[0] += 45
    # Now the position is plausible, but progress is no longer recent.
    assert scenario.report("STOP", "FINISH", position=64) is None
    assert not scenario.calls and _session()["phase"] == "ARMED"
    scenario.clock[0] += 2
    scenario.report("TIMED", position=66)
    scenario.clock[0] += 4
    ticket = scenario.report("STOP", "FINISH", position=70)
    assert ticket and _run_twice(scenario, ticket) == [("POST", "/select")]
