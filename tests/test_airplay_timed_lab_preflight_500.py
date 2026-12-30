"""Verify exact scoped readback and the absence of radio or durable DB writes."""

import asyncio
from dataclasses import replace
import json
import sys
from unittest.mock import Mock

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import ConfigBackup, DeviceActionJournal, RuntimeState, Setting, Station
from basswiesn.app.routers.shared import enforce_ip_write_guard
from basswiesn.app.services.airplay_bridge import timed_lab_preflight
from basswiesn.app.services.airplay_bridge.pilot_runner import PilotDevice
from basswiesn.app.services.airplay_bridge.timed_lab_preflight import verify_live_timed_targets
from basswiesn.app.services.device_transactions import device_fingerprint
from basswiesn.app.services.zone_changes import ZonePorts
from test_airplay_timed_provider_plan_500 import pilot
from test_maintenance_reboot_safety import ID, info, now, volume
from test_station_playback_safety import rig
from tools import run_timed_airplay_app as cli

pytestmark = pytest.mark.integration
_SLEEP = asyncio.sleep


@pytest.fixture
def trial(rig, tmp_path):
    rig.device.ip_address = "10.77.0.41"
    rig.db.commit()
    initial = pilot(tmp_path)
    target = PilotDevice(ID, rig.device.ip_address, device_fingerprint(rig.device), initial.devices[0].receiver_socket)
    config = replace(initial, devices=(target,), master=ID)
    ports = ZonePorts(client=rig.factory, guard=enforce_ip_write_guard)

    def run(*, preserve=False, timeout_seconds=10):
        return asyncio.run(verify_live_timed_targets(
            config,
            app_db.SessionLocal,
            preserve_targets=frozenset({ID}) if preserve else frozenset(),
            ports=ports,
            timeout_seconds=timeout_seconds,
        ))

    return run, config


@pytest.mark.parametrize("preserve", [False, True])
def test_exact_readback_never_issues_writes_or_recovery(trial, rig, preserve):
    run, config = trial
    rig.raw["/volume"] = volume(4 if preserve else 15)
    found = run(preserve=preserve)[ID]
    assert found.identity_verified and found.standby and found.standalone and found.unmuted and found.source_ready
    assert (found.current_volume, found.safe_volume) == ((4, 4) if preserve else (15, 1))
    assert rig.reads == ["/info", "/now_playing", "/volume", "/getZone", "/presets", "/sources", "/info"]
    assert not rig.posts and not config.status_path.exists()
    with app_db.SessionLocal() as db:
        assert db.query(Station).count() == 1
        assert not any(db.query(model).count() for model in (RuntimeState, ConfigBackup, DeviceActionJournal))


@pytest.fixture
def probe_db(trial, rig, monkeypatch):
    _, config = trial
    ports = ZonePorts(client=rig.factory, guard=enforce_ip_write_guard)

    async def probe(*args, **kwargs):
        return await verify_live_timed_targets(*args, **kwargs, ports=ports)

    database = Mock()
    monkeypatch.setattr(cli, "database", database)
    monkeypatch.setattr(cli, "sessionmaker", Mock(return_value=app_db.SessionLocal))
    monkeypatch.setattr(cli, "load_private_lab_config", Mock(return_value={}))
    monkeypatch.setattr(cli, "parse_owned_lab", Mock(return_value=(config, None, None)))
    monkeypatch.setattr(timed_lab_preflight, "verify_live_timed_targets", probe)
    return database


@pytest.mark.parametrize(("level", "flags", "accepted"), [
    (0, [], True), (15, [], True), (100, ["--preserve-existing-levels"], True),
    (42, ["--initial-volumes"], True),
    (15, ["--quiet-test"], True), (4, ["--preserve-volume", "4"], True),
    (3, ["--preserve-volume", "4"], False), (15, ["--preserve-volume", "4"], False),
])
def test_probe_reports_current_volume_without_pinning_or_writing(
    trial, rig, probe_db, capsys, level, flags, accepted,
):
    _, config = trial
    rig.raw["/volume"] = volume(level)
    args = cli.parser().parse_args(["probe", "--scope", "scope.json", "--lease-address", "10.77.0.50", *flags])
    if accepted:
        assert asyncio.run(cli.run(args)) == 0
        expected = {ID: level} if "--initial-volumes" in flags else {
            "status": "RADIO_READBACK_VERIFIED", "target_count": 1, "master_volume": level, "radio_writes": 0,
        }
        assert json.loads(capsys.readouterr().out) == expected
    else:
        with pytest.raises(ValueError, match="AIRPLAY_TIMED_PREFLIGHT_PRESERVE"):
            asyncio.run(cli.run(args))
        assert not capsys.readouterr().out
    probe_db.assert_called_once_with(config, readonly=True)
    probe_db.return_value.dispose.assert_called_once()
    assert not rig.posts and not config.status_path.exists()


@pytest.mark.parametrize(("room", "reason"), [
    (f'<nowPlaying source="AIRPLAY" deviceID="{ID}"><ContentItem source="AIRPLAY"/>'
     '<track/><artist/><album/></nowPlaying>', "NATIVE_AIRPLAY"),
    (f'<nowPlaying source="AIRPLAY" deviceID="{ID}"><track/></nowPlaying>', "NATIVE_AIRPLAY"),
    (now("AIRPLAY", "STOP_STATE"), "NATIVE_AIRPLAY"),
    (now("AIRPLAY", "PLAY_STATE"), "NATIVE_AIRPLAY"),
    (now("AUX", "PLAY_STATE"), "REQUIRES_STANDBY"),
    ({"/volume": volume(33, "true")}, "REQUIRES_UNMUTED"),
    ({"/getZone": f'<zone master="{ID}"><member>OTHER</member></zone>'}, "REQUIRES_STANDALONE"),
    ('<nowPlaying source="AIRPLAY" deviceID="AABBCCDDEEFF"/>', None),
    ('<nowPlaying source="AIRPLAY"/>', None),
    ('<nowPlaying source="AIRPLAY"><ContentItem source="AUX"/></nowPlaying>', None),
    ('<nowPlaying source="AIRPLAY"><playStatus/></nowPlaying>', None),
    ('<nowPlaying source="AIRPLAY"><ContentItem source="AIRPLAY"/><ContentItem source="AIRPLAY"/></nowPlaying>', None),
    ('<nowPlaying source="AUX"><ContentItem source="AUX"/></nowPlaying>', None),
])
def test_initial_volume_probe_reports_only_verified_rejection_reasons(
    trial, rig, probe_db, monkeypatch, capsys, room, reason,
):
    _, config = trial
    rig.raw["/volume"] = volume(33)
    rig.raw.update(room if isinstance(room, dict) else {"/now_playing": room})
    monkeypatch.setattr(sys, "argv", ["cli", "probe", "--scope", "scope.json", "--lease-address",
                                     "10.77.0.50", "--initial-volumes"])
    assert cli.main() == 1
    packet = capsys.readouterr()
    result = json.loads(packet.out)
    if reason:
        assert result == {"status": "PREFLIGHT_REJECTED", "radio_writes": 0,
                          "error_code": "AIRPLAY_TIMED_PREFLIGHT_" + reason}
        assert packet.out == json.dumps(result, sort_keys=True) + "\n" and not packet.err
    else:
        assert result["status"] == "REJECTED" and "radio_writes" not in result
    probe_db.assert_called_once_with(config, readonly=True)
    probe_db.return_value.dispose.assert_called_once()
    assert not rig.posts and not config.status_path.exists()


@pytest.mark.parametrize("changed", ["protected", "identity", "playing", "muted", "zone", "source", "volume"])
def test_bad_prerequisites_return_no_partial_findings_or_writes(trial, rig, changed):
    run, _ = trial
    if changed == "protected":
        rig.db.add(Setting(key="protected_device_ids", value=ID))
        rig.db.commit()
    if changed == "identity":
        rig.raw["/info"] = info("AABBCCDDEEFF")
    if changed == "playing":
        rig.raw["/now_playing"] = now("AUX", "PLAY_STATE")
    if changed == "muted":
        rig.raw["/volume"] = volume(1, "true")
    if changed == "zone":
        rig.raw["/getZone"] = "<zone master='OTHER'/>"
    if changed == "source":
        rig.raw["/sources"] = "<sources/>"
    with pytest.raises(Exception):
        run(preserve=changed == "volume")
    assert not rig.posts
    if changed == "protected":
        assert rig.constructed == 0
    if changed == "identity":
        assert rig.reads == ["/info"]


def test_deadline_stops_without_a_partial_receipt(trial, rig):
    run, _ = trial
    original = rig.get_xml
    cancelled = []

    async def stalled(path):
        if path == "/volume":
            try:
                await _SLEEP(20)
            finally:
                cancelled.append(path)
        return await original(path)

    rig.get_xml = stalled
    with pytest.raises(TimeoutError):
        run(timeout_seconds=1)
    assert cancelled == ["/volume"] and not rig.posts
