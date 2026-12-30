"""Measure total timed control work with a serial cost clock.

Run with pytest -s. These are sensitivity scenarios, NOT elapsed time on a Pi
or acoustic measurements. The private callback, network and PCM are absent.
Charge XML per request and diagnostic sync per written group separately;
the real XML timer includes logging, so never add these to device timings.
Buffering starts at the simulated gate and overlaps subsequent control work.
Real timeouts, SQL reads, parsing and scheduling have no synthetic cost here.
Parallel reads are charged individually; see the socket test for wall time.
"""
import asyncio
from collections import Counter
from dataclasses import dataclass
import json

import httpx
import pytest
from sqlalchemy import event

from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.core import masterlog
from basswiesn.app.services import station_playback
from basswiesn.app.services.airplay_bridge.timed_lab_source import TimedRadioVolumePolicy
from test_airplay_timed_lab_source_500 import _scope
from test_maintenance_reboot_safety import ID, volume
from test_station_playback_safety import rig  # noqa: F401 (fixture)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("exit_mode", ["normal", "read_failure", "cancel", "guard_rejected"])
def test_timed_snapshot_read_pairs_stay_within_owner_lifetime(exit_mode):
    async def scenario():
        scope = asyncio.current_task()
        active = set()
        started = []
        gates = [asyncio.Event(), asyncio.Event()]
        checks = 0

        def guard():
            nonlocal checks
            assert asyncio.current_task() is scope and not active
            checks += 1
            if checks == 2 and exit_mode == "guard_rejected":
                raise ValueError("target changed")

        class Reader:
            async def get_xml(self, path):
                group = len(started) // 2
                started.append(path)
                active.add(path)
                try:
                    if len(active) == 2:
                        gates[group].set()
                    await gates[group].wait()
                    if exit_mode == "read_failure":
                        if path == "/now_playing":
                            raise httpx.ReadTimeout("radio unavailable")
                        await asyncio.Event().wait()
                    if exit_mode == "cancel":
                        scope.cancel()
                        await asyncio.Event().wait()
                    return "response:" + path
                finally:
                    active.remove(path)

        read = station_playback.read_timed_fields(Reader(), guard)
        async with asyncio.timeout(2):
            if exit_mode == "normal":
                assert await read == {path: "response:" + path for path in station_playback.PATHS}
                assert checks == 3
            else:
                error = {"read_failure": httpx.ReadTimeout, "cancel": asyncio.CancelledError,
                         "guard_rejected": ValueError}[exit_mode]
                with pytest.raises(error):
                    await read
        assert not active
        assert started == list(station_playback.PATHS)[:4 if exit_mode == "normal" else 2]

    asyncio.run(scenario())


@dataclass(frozen=True)
class Scenario:
    name: str
    rtt: int = 35
    log_sync: int = 5
    commit: int = 10
    level: int = 5
    normalize: bool = True
    stale: bool = False
    buffer: int = 1508
    volume_tail: int = 0


CASES = (
    Scenario("ideal", normalize=False, buffer=0, log_sync=0, commit=0),
    Scenario("staging", normalize=False, buffer=0, log_sync=0, commit=0, level=29),
    Scenario("normalized", buffer=0, log_sync=0, commit=0),
    Scenario("normalized-stale", stale=True, buffer=0, log_sync=0, commit=0),
    Scenario("faster-xml", rtt=10),
    Scenario("normal-xml"),
    Scenario("slower-xml", rtt=60),
    Scenario("one-slow-volume", volume_tail=1000),
    Scenario("stale-and-buffering", stale=True, buffer=2700),
    Scenario("larger-buffer", buffer=4503),
    Scenario("slow-log", log_sync=80),
    Scenario("slow-transactions", commit=80),
)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_control_costs_and_gate_boundary(rig, monkeypatch, case):
    rig.raw["/volume"] = volume(case.level)
    before = rig.raw.copy()
    providers = []
    routes = Counter()
    costs = Counter()
    at = {}
    count = Counter()
    stale = case.stale
    measuring = False

    def elapsed():
        return sum(costs.values())

    def commit(connection):
        if measuring:
            costs["commits"] += case.commit
            count["commits"] += 1

    def sql(connection, cursor, statement, params, context, many):
        if not measuring:
            return
        # Diagnostic only. Never print statement text or bind parameters.
        query = " ".join(statement.upper().split())
        if query.startswith("SELECT "):
            count["sql_reads"] += 1
            if " FROM SETTINGS" in query and " WHERE " not in query:
                count["unfiltered_settings_reads"] += 1

    def sync(lines):
        if measuring:
            records = [json.loads(line) for line in lines.splitlines()]
            assert not any(row["event"] == "write_ledger_failed" for row in records)
            calls = [row for row in records if row["event"] == "device_interaction"]
            if calls:
                count["logged"] += len(calls)
                count["log_syncs"] += 1
                costs["masterlog"] += case.log_sync

    async def simulated_sleep(seconds):
        if measuring:
            costs["polls"] += round(seconds * 1000)

    async def transport(request):
        nonlocal stale
        path = request.url.path
        assert request.url.host == rig.device.ip_address
        if measuring:
            costs["xml"] += case.rtt
            routes[f"{request.method} {path}"] += 1
        if request.method == "POST":
            xml = await rig.post_xml(path, request.content.decode())
            if path == "/select":
                assert "select" not in at
                at["select"] = elapsed()
                if case.normalize:
                    # Mimic a station change that resets BOTH level and mute.
                    rig.raw["/volume"] = volume(17, "false")
        else:
            xml = await rig.get_xml(path)
            if measuring and path == "/volume" and "select" in at and "first_level" not in at:
                costs["xml"] += case.volume_tail
                at["first_level"] = elapsed()
            if path == "/now_playing" and "select" in at and measuring:
                if stale:
                    stale = False
                    xml = before[path]
                elif "gate" not in at or elapsed() - at["gate"] < case.buffer:
                    xml = xml.replace("PLAY_STATE", "BUFFERING_STATE")
        return httpx.Response(200, text=xml)

    verify = station_playback.verify_playback_safety_gate

    def mark_gate(db, identity, **kwargs):
        nonlocal measuring
        assert identity == ID and "select" in at and "gate" not in at
        provider, = providers
        measuring = False  # Exclude our own two test-only diagnostic reads.
        assert not provider._provider_released(provider._load_gate(db, identity))
        measuring = True
        value = verify(db, identity, **kwargs)
        measuring = False
        assert provider._provider_released(provider._load_gate(db, identity))
        measuring = True
        assert rig.raw["/volume"] == volume(case.level if case.level <= 5 else 1, "true")
        at["gate"] = elapsed()
        count["gate_calls"] = routes.total()
        return value

    monkeypatch.setattr(masterlog, "_append_lines", sync)
    monkeypatch.setattr(station_playback, "verify_playback_safety_gate", mark_gate)
    monkeypatch.setattr(asyncio, "sleep", simulated_sleep)

    async def scenario():
        nonlocal measuring
        async with httpx.AsyncClient(transport=httpx.MockTransport(transport), trust_env=False) as http:
            def client(device):
                return SoundTouchClient(device.ip_address, http_client=http, device_id=device.device_id,
                                        request_purpose="airplay_pilot", trigger="explicit_airplay_test")

            monkeypatch.setattr(rig, "factory", client)
            scope = _scope(rig, policy=TimedRadioVolumePolicy.PRESERVE_CURRENT, on_provider=providers.append)
            measuring = True
            async with scope as owner:
                at["prepared"] = elapsed()
                observed = await owner.observe_output()
                assert observed.volume == (case.level, False) and observed.selection.play_status == "PLAY_STATE"
                at["checked"] = elapsed()
                measuring = False
            assert owner.restore_result == "CAPTURED_STATE_RESTORED"

    engine = rig.db.get_bind()
    event.listen(engine, "commit", commit)
    event.listen(engine, "before_cursor_execute", sql)
    try:
        asyncio.run(scenario())
    finally:
        event.remove(engine, "commit", commit)
        event.remove(engine, "before_cursor_execute", sql)
    assert rig.raw == before
    assert routes["POST /select"] == 1
    assert routes["POST /key"] == (6 if case.normalize else 4)
    assert routes["POST /volume"] == 2 * int(case.level > 5) + int(case.normalize)
    assert count["logged"] == routes.total() > count["log_syncs"] > 0
    assert count["sql_reads"] > 0 and count["commits"] > 0
    assert at["select"] < at["first_level"] < at["gate"] < at["prepared"] < at["checked"]
    assert costs["xml"] == routes.total() * case.rtt + case.volume_tail
    assert at["prepared"] >= at["gate"] + case.buffer
    assert at["checked"] - at["prepared"] == 5 * case.rtt + case.log_sync
    print(json.dumps({
        "simulated": case.name, "xml_calls": routes.total(), "cost_ms": costs, "counts": count,
        "select_response_ms": at["select"], "select_to_verified_gate_ms": at["gate"] - at["select"],
        "verified_gate_to_prepared_ms": at["prepared"] - at["gate"], "checked_ms": at["checked"],
        "radio_sound": "NOT_MEASURED",
    }, sort_keys=True))
