"""Exercise the explicit timed-LAB host boundary without Docker or any LAN IO."""

from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

MODULES = Path(__file__).resolve().parents[1] / 'modules/airplay-bridge'
sys.path.insert(0, str(MODULES))
try:
    timed = importlib.import_module('timed_namespace')
    timed_lab_host = importlib.import_module('timed_lab_host')
    dhcp = importlib.import_module('network_contract')
    hook = importlib.import_module('pilot_dhcp')
finally:
    sys.path.remove(str(MODULES))

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(("flags", "forwarded"), [
    ([], ["--preserve-existing-levels"]),
    (["--trial-nonrealtime"], ["--preserve-existing-levels", "--trial-nonrealtime"]),
    (["--trial-pair-buffer", "--trial-radio-volume"],
     ["--preserve-existing-levels", "--trial-pair-buffer", "--trial-radio-volume"]),
    (["--trial-radio-volume"], ["--preserve-existing-levels", "--trial-radio-volume"]),
    (["--preserve-existing-levels"], ["--preserve-existing-levels"]),
    (["--quiet-test"], ["--quiet-test"]),
    (["--preserve-volume", "4"], ["--preserve-volume", "4"]),
])
def test_host_forwards_the_confirmed_volume_policy_only(tmp_path, monkeypatch, flags, forwarded):
    from tools.run_timed_airplay_app import parser as app_parser

    scope = tmp_path / "trial" / "scope.json"
    scope.parent.mkdir()
    scope.touch()
    common = ["--owner-config", "owner.json", "--scope", str(scope), "--candidate", "/opt/test",
              "--planner-image", "sha256:" + "a" * 64]
    owner = SimpleNamespace(cfg=config(lifetime_seconds=400), control_dir=tmp_path)
    owner_parser = timed_lab_host.parser()
    confirmation = ["--confirm", "EXPLICIT_TIMED_RADIO_TRIAL"]
    args = owner_parser.parse_args([*common, *confirmation, *flags])

    class StopBeforeIO(Exception):
        pass

    def stop_before_io(_image):
        raise StopBeforeIO

    monkeypatch.setattr(timed_lab_host, "_production_data", stop_before_io)
    with pytest.raises(ValueError, match="explicit guarded trial"):
        timed_lab_host.arm(owner, owner_parser.parse_args([*common, *flags]), None)
    with pytest.raises(StopBeforeIO):
        timed_lab_host.arm(owner, args, None)

    def command(parsed):
        argv = timed_lab_host._app_command(owner, parsed, tmp_path, "b" * 64, "10.77.240.42")
        return argv[argv.index("tools.run_timed_airplay_app") + 1:]

    with pytest.raises(ValueError, match="explicit guarded trial"):
        command(owner_parser.parse_args([*common, *flags]))
    armed = command(args)
    assert armed[-len(forwarded) - 2:] == [*forwarded, *confirmation]
    assert app_parser().parse_args(armed).command == "arm"
    verify = command(owner_parser.parse_args([*common, "--verify-guarded", *flags]))
    assert app_parser().parse_args(verify).command == "verify-control"
    assert "--confirm" not in verify and "--trial-nonrealtime" not in verify and "--trial-radio-volume" not in verify
    assert "--trial-pair-buffer" not in verify


def test_initial_volume_pipe_is_read_only_scoped_and_never_part_of_argv(monkeypatch, tmp_path):
    from tools.prepare_timed_airplay_lab import _initial_volumes

    (tmp_path / "device-locks").mkdir()
    scope = tmp_path / "scope.json"
    args = SimpleNamespace(quiet_test=False, preserve_volume=None, planner_image="test-image",
                           scope=scope, candidate=tmp_path, trial_radio_volume=True,
                           confirm="EXPLICIT_TIMED_RADIO_TRIAL", verify_guarded=False)
    owner = SimpleNamespace(cfg={"host_ip": "192.0.2.1"})
    installed = SimpleNamespace(directory=tmp_path, app_env=lambda _: {},
                                checked_targets=lambda *_: {"a": "192.0.2.2", "b": "192.0.2.3"})
    monkeypatch.setattr(timed_lab_host, "_production_data", lambda _: installed)
    packet = b'{"a": 13, "b": 42}\n'

    def run(argv, **kwargs):
        assert "probe" in argv and "arm" not in argv and "--initial-volumes" in argv
        assert "--read-only" in argv and "ALL" in argv and kwargs["capture_output"]
        assert f"type=bind,src={tmp_path},dst=/app/data,readonly" in argv
        assert "13" not in argv and "42" not in argv and kwargs["env"] == {}
        return SimpleNamespace(stdout=packet)

    monkeypatch.setattr(timed_lab_host.subprocess, "run", run)
    read = timed_lab_host._read_initial_volumes
    assert read(owner, args, "192.0.2.4") == _initial_volumes(packet) == {"a": 13, "b": 42}
    for packet in (b'{"a": 13}\n', b'{"b": 42, "c": 13}\n'):
        with pytest.raises(ValueError):
            read(owner, args, "192.0.2.4")
    for packet in (b'{"a": false, "b": 42}\n', b'{"a": 101, "b": 42}\n',
                   b'{"a": 13, "a": 25, "b": 42}\n', b'null', b'[]', b'x' * 1025):
        with pytest.raises(ValueError):
            read(owner, args, "192.0.2.4")
        with pytest.raises(ValueError):
            _initial_volumes(packet)
    args.verify_guarded = True
    with pytest.raises(ValueError, match="explicit"):
        read(owner, args, "192.0.2.4")


@pytest.mark.parametrize("reason", ["NATIVE_AIRPLAY", "REQUIRES_STANDBY", "REQUIRES_UNMUTED", "REQUIRES_STANDALONE"])
@pytest.mark.parametrize("clean", [True, False])
def test_host_preflight_rejection_still_requires_verified_host_cleanup(
    monkeypatch, tmp_path, capsys, reason, clean,
):
    (tmp_path / "device-locks").mkdir()
    scope = tmp_path / "trial" / "scope.json"
    scope.parent.mkdir()
    scope.touch()
    args = timed_lab_host.parser().parse_args([
        "--owner-config", "owner.json", "--scope", str(scope), "--candidate", "/opt/test",
        "--planner-image", "sha256:" + "a" * 64, "--confirm", "EXPLICIT_TIMED_RADIO_TRIAL",
        "--trial-radio-volume",
    ])
    code = "AIRPLAY_TIMED_PREFLIGHT_" + reason
    packet = json.dumps({"status": "PREFLIGHT_REJECTED", "error_code": code, "radio_writes": 0}, sort_keys=True)
    closed = []
    owner = SimpleNamespace(cfg=config(lifetime_seconds=400), setup=lambda: {"address": "192.0.2.3"},
                            launch=lambda **_: pytest.fail("No receiver on rejection"),
                            cleanup=lambda: closed.append(1) or clean)
    data = SimpleNamespace(directory=tmp_path, app_env=lambda _: {},
                           checked_targets=lambda *_: {"a": "192.0.2.2"})
    monkeypatch.setattr(timed_lab_host, "_production_data", lambda _: data)

    def reject(argv, **kwargs):
        assert "probe" in argv and "--initial-volumes" in argv and "--read-only" in argv
        raise subprocess.CalledProcessError(1, argv, output=(packet + "\n").encode(), stderr=b"")

    monkeypatch.setattr(timed_lab_host.subprocess, "run", reject)

    def stage(instance, lease):
        timed_lab_host._read_initial_volumes(instance, args, lease["address"])

    assert timed_lab_host.arm(owner, args, stage) == 1
    assert closed == [1]
    assert json.loads(capsys.readouterr().out) == {
        "status": "TRIAL_FAILED", "stage": "STAGE_RUNTIME", "reason": "PREFLIGHT_REJECTED",
        "radio_writes": 0, "error_code": code, "audible_audio_verified": False,
        "cleanup": "VERIFIED" if clean else "MANUAL_REQUIRED",
    }


@pytest.mark.parametrize("change", ["exit", "stderr", "extra", "type", "false", "status", "code", "generic"])
def test_host_does_not_infer_radio_untouched_from_subprocess_failure(monkeypatch, tmp_path, change):
    (tmp_path / "device-locks").mkdir()
    args = SimpleNamespace(quiet_test=False, preserve_volume=None, planner_image="test-image",
                           scope=tmp_path / "scope.json", candidate=tmp_path, trial_radio_volume=True,
                           confirm="EXPLICIT_TIMED_RADIO_TRIAL", verify_guarded=False)
    owner = SimpleNamespace(cfg={"host_ip": "192.0.2.1"})
    data = SimpleNamespace(directory=tmp_path, app_env=lambda _: {}, checked_targets=lambda *_: {"a": "192.0.2.2"})
    monkeypatch.setattr(timed_lab_host, "_production_data", lambda _: data)
    row = {"status": "PREFLIGHT_REJECTED", "error_code": "AIRPLAY_TIMED_PREFLIGHT_NATIVE_AIRPLAY", "radio_writes": 0}
    row.update({
        "extra": {"other": "PRIVATE"}, "type": {"radio_writes": "0"}, "false": {"radio_writes": False},
        "status": {"status": "REJECTED"}, "code": {"error_code": "AIRPLAY_PRIVATE"},
    }.get(change, {}))
    packet = b"PRIVATE" if change == "generic" else (json.dumps(row, sort_keys=True) + "\n").encode()

    def reject(argv, **kwargs):
        raise subprocess.CalledProcessError(125 if change == "exit" else 1, argv, output=packet,
                                            stderr=b"PRIVATE" if change == "stderr" else b"")

    monkeypatch.setattr(timed_lab_host.subprocess, "run", reject)
    with pytest.raises(subprocess.CalledProcessError):
        timed_lab_host._read_initial_volumes(owner, args, "192.0.2.3")


def test_volume_observation_never_exports_levels_or_arbitrary_metadata():
    valid = dict(slider_observed=True, verified_level_changes=3, superseded_before_write=1,
                 manual_rebases=1, stream_mutes=1, stream_resumes=1)
    assert timed_lab_host._level_observation({**valid, "level": 38, "name": "private"}, True) == {
        "volume_control": valid,
    }
    assert timed_lab_host._level_observation(valid, False) == {}
    extended = {**valid, "expired_before_write": 1, "expired_before_resume": 1, "slider_floor_events": 2,
                "feedback_attempts": 2, "feedback_queued": 1, "feedback_matches": 0, "feedback_references": 1}
    assert timed_lab_host._level_observation(extended, True) == {"volume_control": extended}
    for field in ("stream_mutes", "manual_rebases", "verified_level_changes",
                  "expired_before_write", "expired_before_resume", "slider_floor_events",
                  "feedback_attempts", "feedback_queued", "feedback_matches", "feedback_references"):
        for value in (True, -1, 10001, "secret"):
            assert timed_lab_host._level_observation({**valid, field: value}, True) == {}


@pytest.mark.parametrize("flags", [
    ["--preserve-existing-levels", "--quiet-test"],
    ["--quiet-test", "--preserve-volume", "4"],
    ["--preserve-volume", "0"], ["--preserve-volume", "6"],
])
def test_host_does_not_accept_ambiguous_or_unbounded_volume(flags):
    with pytest.raises(SystemExit) as exc:
        timed_lab_host.parser().parse_args([
            "--owner-config", "owner.json", "--scope", "scope.json", "--candidate", "/opt/test",
            "--planner-image", "sha256:" + "a" * 64, "--confirm", "EXPLICIT_TIMED_RADIO_TRIAL", *flags,
        ])
    assert exc.value.code == 2


def test_live_progress_binds_rooms_and_never_relays_untrusted_content():
    bundle = {"deployment_digest": "a" * 64, "receivers": [
        {"target": {"device_id": key}} for key in ("private-a", "private-b")]}
    observed = {"private-b": {"trial_stage": "ENDED"}, "private-a": {
        "trial_stage": "STREAMING", "producer_seen": True, "radio_readback_verified": True,
        "timed_output_released": True, "since_producer_ms": dict.fromkeys(timed_lab_host._MILESTONES, 170),
        "startup_pcm_frames": 44100, "startup_pcm_band": "M36_TO_M18_DBFS",
        "first_pcm_sent_ms": 8, "first_signal_sent_ms": 45,
        "track": "private-song", "terminal_cause": "private-url", "audible_audio_verified": True}}
    data = {"status": "WAITING_FOR_APPLE", "deployment_digest": "a" * 64, "progress": observed}
    report = timed_lab_host._progress_report(data, bundle)
    assert report["status"] == "TRIAL_PROGRESS"
    first, second = report["rooms"]
    assert first["room"] == 1 and first["stage"] == "STREAMING"
    assert first["startup_pcm_band"] == "M36_TO_M18_DBFS"
    assert first["first_pcm_sent_ms"] == 8 and first["first_signal_sent_ms"] == 45
    for bad_values in ((True, 66), (8, 7), (0, 600001), (None, 42), ("private", "private")):
        sent, signal = bad_values
        filtered = timed_lab_host._room_observation(
            {**observed["private-a"], "first_pcm_sent_ms": sent, "first_signal_sent_ms": signal}, 1)
        assert filtered["first_signal_sent_ms"] is None
        assert "private" not in json.dumps(filtered)
    assert second["room"] == 2 and second["stage"] == "ENDED"
    assert not first["audible_audio_verified"] and not report["audible_audio_verified"]
    assert "private" not in json.dumps(report)
    assert timed_lab_host._room_observation(
        {"terminal_cause": "APSERVER_PULL_TIMEOUT"}, 1)["close_reason"] == "APSERVER_PULL_TIMEOUT"
    assert timed_lab_host._progress_report({**data, "status": "FINISHED"}, bundle) is None
    for changed in ({"deployment_digest": "b" * 64}, {"progress": {"private-a": {}, "other": {}}},
                    {"progress": {**observed, "private-b": {"timed_output_released": True}}}):
        with pytest.raises(ValueError):
            timed_lab_host._progress_report({**data, **changed}, bundle)


@pytest.mark.parametrize("value", [None, False, True, 0, 1, 2, 3, 1.0, "private", ["private"]])
def test_host_reports_only_bounded_startup_timeouts(value):
    observed = timed_lab_host._room_observation({"startup_status_timeouts": value}, 1)
    if type(value) is int and value in (1, 2):
        assert observed["startup_status_timeouts"] == value
    else:
        assert "startup_status_timeouts" not in observed
    assert not observed["producer_seen"] and not observed["timed_output_released"]


def test_host_timing_filter_has_fixed_routes_and_bounded_integer_observations():
    from basswiesn.app.services.airplay_bridge import timed_xml_latency

    assert set(timed_lab_host._XML_ROUTES) == set(timed_xml_latency._ROUTES.values())
    assert set(timed_lab_host._XML_PHASES) == set(timed_xml_latency._PHASES)
    row = {"calls": 3, "raised": 1, "total": 15, "max": 6}
    for invalid in (
        None, "private", [], {}, dict(row, raised=4), dict(row, calls=True), dict(row, calls=10_001),
        dict(row, max=-1), dict(row, total=700_001), dict(row, total=5), dict(row, total=21),
    ):
        assert timed_lab_host._xml_latency_ms({"CLOSING": {"GET_INFO": invalid}}) == {}
    forged = {"private-phase": {"GET_INFO": row}, "CLOSING": {
        "private-address": row, "GET_INFO": dict(row, body="private-device")}}
    assert timed_lab_host._xml_latency_ms(forged) == {"CLOSING": {"GET_INFO": row}}


def test_ready_time_excludes_elapsed_and_reserved_restore_window():
    bundle = {"deployment_digest": "a" * 64}
    status = {**bundle, "status": "WAITING_FOR_APPLE", "waiting_since_monotonic_ns": 10_000_000_000,
              "producer_window_seconds": 75, "lifetime_seconds": 180, "private": "do not echo"}
    report = timed_lab_host._waiting_report(status, bundle, now_ns=15_500_000_000, owner_deadline=400)
    assert report == {"status": "READY_FOR_IPHONE", "select_within_seconds": 69,
                      "configured_trial_seconds": 180, "audible_audio_verified": False}
    short = timed_lab_host._waiting_report(status, bundle, now_ns=15_500_000_000, owner_deadline=150)
    assert short["select_within_seconds"] == 24
    for changed in ({"deployment_digest": "b" * 64}, {"producer_window_seconds": True},
                    {"waiting_since_monotonic_ns": 999_000_000_000}, {"lifetime_seconds": 601}):
        with pytest.raises(ValueError):
            timed_lab_host._waiting_report({**status, **changed}, bundle, now_ns=15_500_000_000, owner_deadline=400)
    with pytest.raises(ValueError, match="expired"):
        timed_lab_host._waiting_report(status, bundle, now_ns=85_000_000_000, owner_deadline=400)


@pytest.mark.parametrize(('sidecar_exit', 'interrupted', 'deadline', 'reason', 'result_status'), [
    (0, False, 180, 'SIDECAR_EXITED', 'TRIAL_FAILED'),
    (137, False, 180, 'SIDECAR_EXITED', 'TRIAL_FAILED'),
    (None, True, 180, 'OPERATOR_STOP', 'TRIAL_FINISHED'),
    (None, False, 100, 'ROLLBACK_WINDOW_REACHED', 'TRIAL_FINISHED'),
])
def test_host_stops_app_and_reports_unexpected_sidecar_exit_separately_from_restore(
    tmp_path, monkeypatch, sidecar_exit, interrupted, deadline, reason, result_status,
):
    process_calls = []

    class App:
        code = None

        def poll(self):
            return self.code

        def terminate(self):
            process_calls.append('terminate')

        def wait(self, *, timeout):
            assert timeout == 105 and process_calls == ['terminate']
            process_calls.append('wait')
            self.code = 0
            return self.code

    app = App()
    owner = SimpleNamespace(activation=SimpleNamespace(poll=lambda: sidecar_exit), deadline=deadline,
                            activation_bundle={'deployment_digest': 'b' * 64,
                                               'receivers': [{'target': {'device_id': 'synthetic'}}]},
                            cfg=config(provider_ports={'one verified radio': [8098]}),
                            assert_lease_current=lambda: None)
    args = SimpleNamespace(scope=tmp_path / 'scope.json')
    monkeypatch.setattr(timed_lab_host, 'time', SimpleNamespace(monotonic=lambda: 0))
    monkeypatch.setattr(timed_lab_host, '_app_command', lambda *_: ['isolated fixture'])
    monkeypatch.setattr(timed_lab_host.subprocess, 'Popen', lambda *_args, **_kwargs: app)
    receipt = {'status': 'FINISHED', 'deployment_digest': 'b' * 64,
               'targets': [{'restore': 'CAPTURED_STATE_RESTORED', 'device_id': 'synthetic',
               'station_cleanup': 'DELETED_EXACT_OWNED_ROW', 'producer_seen': True,
               'since_producer_ms': dict.fromkeys(timed_lab_host._MILESTONES, 88),
               'timed_output_released': True, 'radio_readback_verified': True}]}

    def read_receipt(path, *, limit):
        assert path == tmp_path / 'receipt.json'
        assert process_calls == ['terminate', 'wait']
        return json.dumps(receipt).encode('ascii')

    monkeypatch.setattr(timed_lab_host, '_read_material', read_receipt)
    result = timed_lab_host._run_guarded_app(owner, args, installed(tmp_path), '', '', lambda: interrupted)

    assert result['status'] == result_status
    assert result['host_stop_reason'] == reason
    assert result.get('sidecar_exit_code') == sidecar_exit
    assert result['restore'] == 'VERIFIED'
    assert result['application_status'] == 'FINISHED'
    assert result['audio_release_count'] == result['radio_readback_count'] == 1
    assert result['output_coverage'] == 'ALL_RELEASED'
    assert result['rooms'][0]['since_producer_ms']['output_released'] == 88
    assert result['rooms'][0]['startup_pcm_band'] is None
    assert result['rooms'][0]['startup_pcm_frames'] == 0
    assert 'synthetic' not in json.dumps(result)


@pytest.mark.parametrize(("scenario", "expected"), [
    ("idle", "TRIAL_NO_AUDIO_RELEASE"), ("partial", "TRIAL_PARTIAL"),
    ("failed", "TRIAL_FAILED"), ("retained", "TRIAL_FAILED"),
    ("duplicate", "TRIAL_FAILED"), ("foreign", "TRIAL_FAILED"),
    ("digest", "TRIAL_FAILED"), ("impossible", "TRIAL_FAILED"),
    ("timeline", "TRIAL_FAILED"), ("secret", "TRIAL_PARTIAL"),
])
def test_host_requires_bound_and_consistent_evidence_per_room(tmp_path, monkeypatch, scenario, expected):
    a = {"device_id": "first-device", "restore": "NO_RADIO_WRITE_ATTEMPTED",
         "station_cleanup": "DELETED_EXACT_OWNED_ROW", "producer_seen": False,
         "radio_readback_verified": False, "timed_output_released": False,
         "trial_stage": "WAITING_FOR_PRODUCER"}
    b = dict(a, device_id="second-device")
    bundle = {"deployment_digest": "a" * 64, "receivers": [
        {"target": {"device_id": t["device_id"]}} for t in (a, b)]}
    receipt = {"status": "FINISHED", "deployment_digest": bundle["deployment_digest"], "targets": [b, a]}
    if scenario != "idle":
        b.update(restore="CAPTURED_STATE_RESTORED", producer_seen=True, radio_readback_verified=True,
                 timed_output_released=True, since_producer_ms=dict.fromkeys(timed_lab_host._MILESTONES, 170),
                 trial_stage="STREAMING", producer_wait_ms=2000)
    if scenario == "failed":
        receipt["status"] = "FAILED"
    if scenario == "retained":
        b["station_cleanup"] = "RETAINED"
    if scenario == "duplicate":
        receipt["targets"] = [b, b]
    if scenario == "foreign":
        b["device_id"] = "wrong-device"
    if scenario == "digest":
        receipt["deployment_digest"] = "b" * 64
    if scenario == "impossible":
        b["radio_readback_verified"] = False
    if scenario == "timeline":
        b["since_producer_ms"]["output_released"] = 100
    if scenario == "secret":
        b.update(terminal_cause="PRIVATE TRACK", trial_stage="PRIVATE TRACK", error_code="PRIVATE TRACK",
                 startup_pcm_band="PRIVATE TRACK", startup_pcm_frames=123)
        b["since_producer_ms"]["PRIVATE TRACK"] = 8
        receipt["xml_latency_ms"] = [{"PREPARING_RADIO": {
            "GET_INFO": {"calls": 3, "raised": 0, "total": 9, "max": 5, "body": "PRIVATE"},
            "PRIVATE ROUTE": {"calls": 1, "raised": 0, "total": 9, "max": 9},
        }}, {}]
    app = SimpleNamespace(poll=lambda: 0, wait=lambda **kw: 0)
    monkeypatch.setattr(timed_lab_host, "_app_command", lambda *_: [])
    monkeypatch.setattr(timed_lab_host.subprocess, "Popen", lambda *args, **kwargs: app)
    monkeypatch.setattr(timed_lab_host, "_read_material", lambda *args, **kwargs: json.dumps(receipt).encode())
    owner = SimpleNamespace(activation=object(), activation_bundle=bundle, deadline=600, cfg=config())
    args = SimpleNamespace(scope=tmp_path / "scope.json")
    result = timed_lab_host._run_guarded_app(owner, args, installed(tmp_path), "", "", lambda: False)
    assert result["status"] == expected
    assert not result["audible_audio_verified"]
    assert not any(token in json.dumps(result) for token in ("PRIVATE", "first-device", "second-device"))
    if scenario == "secret":
        assert result["rooms"][0]["xml_latency_ms"] == {}
        assert result["rooms"][1]["xml_latency_ms"] == {"PREPARING_RADIO": {
            "GET_INFO": {"calls": 3, "raised": 0, "total": 9, "max": 5}}}
    if scenario in ("idle", "partial", "secret", "failed", "retained"):
        assert result["restore"] == "VERIFIED"
        assert result["rooms"][0]["producer_seen"] is False
        assert result["rooms"][1]["producer_seen"] == (scenario != "idle")
    else:
        assert result["restore"] == "MANUAL_REQUIRED"


def config(**overrides):
    # RFC1918 values are synthetic here; the runtime deliberately will not
    # accept documentation, public, multicast or unspecified subnets.
    return {'trial_id': 'a' * 24, 'image_id': 'sha256:' + 'b' * 64,
        'run_dir': '/run/timed-fixture/trial-a', 'lifetime_seconds': 180,
        'host_ip': '10.77.240.2', 'network': '10.77.240.0/24', 'dhcp_server': '10.77.240.1',
        'protected_ips': ['10.77.240.3'], 'radio_ips': ['10.77.240.3', '10.77.240.4', '10.77.240.5'],
        'provider_ports': {'10.77.240.4': [8098], '10.77.240.5': [8099]}, **overrides}


def installed(directory, *env):
    ips, ids = timed_lab_host._installed_policy(list(env))
    return timed_lab_host._InstalledApp(directory, "c" * 64, ips, ids)


@pytest.mark.parametrize("count,pair,radio_volume,joint,accepted", [
    (1, False, True, False, True), (2, True, True, False, True),
    (2, False, True, False, False), (1, True, True, False, False), (2, True, False, False, False),
    (2, True, True, True, True), (1, False, True, True, False), (2, True, False, True, False),
    (2, "long", True, True, True), (1, "long", True, True, False), (2, "long", True, False, False),
    (2, False, True, True, True),
])
def test_held_station_profile_checked_before_dhcp(tmp_path, monkeypatch, capsys, count, pair, radio_volume,
                                                  joint, accepted):
    provisioned = []

    def setup():
        provisioned.append(True)
        raise RuntimeError("end simulation before DHCP")

    devices = [{"device_id": f"ROOM{i}", "ip_address": f"10.77.240.{4+i}"} for i in range(count)]
    scope = tmp_path / "trial" / "scope.json"
    scope.parent.mkdir()
    scope.touch()
    raw = {"pilot": {"devices": devices}, "receivers": {item["device_id"]: {} for item in devices}}
    ports = {item["ip_address"]: [8098+i] for i, item in enumerate(devices)}
    owner = timed.TimedNamespaceOwner(config(lifetime_seconds=400, provider_ports=ports))
    monkeypatch.setattr(timed_lab_host, "_read_material", lambda *_a, **_kw: json.dumps(raw).encode())
    monkeypatch.setattr(timed_lab_host, "_production_data", lambda _: installed(
        tmp_path, "PROTECTED_DEVICE_IDS=OTHER", "PROTECTED_DEVICE_IPS=10.77.240.3"))
    monkeypatch.setattr(owner, "setup", setup)
    monkeypatch.setattr(owner, "cleanup", lambda: True)
    flags = ["--owner-config", "owner.json", "--scope", str(scope), "--candidate", "/opt/test",
             "--planner-image", "sha256:" + "a" * 64, "--confirm", "EXPLICIT_TIMED_RADIO_TRIAL",
             "--preserve-existing-levels", "--trial-held-station"]
    if pair == "long":
        flags.append("--trial-pair-realtime")
    elif pair:
        flags.append("--trial-pair-buffer")
    if radio_volume:
        flags.append("--trial-radio-volume")
    if joint:
        flags.append("--trial-joint-start")
    args = timed_lab_host.parser().parse_args(flags)
    if not accepted:
        with pytest.raises(ValueError, match="matching live room profile|joint start requires held pair|requires joint start"):
            timed_lab_host.arm(owner, args, None)
        assert not provisioned
        return
    assert timed_lab_host.arm(owner, args, None) == 1
    assert provisioned == [True] and json.loads(capsys.readouterr().out)["stage"] == "BIND_LEASE"
    from tools.run_timed_airplay_app import parser as app_parser
    argv = timed_lab_host._app_command(owner, args, tmp_path, "b" * 64, "10.77.240.42")
    parsed = app_parser().parse_args(argv[argv.index("tools.run_timed_airplay_app") + 1:])
    assert parsed.trial_held_station and parsed.trial_radio_volume
    assert parsed.trial_pair_buffer is (pair is True) and parsed.volume_policy == "live"
    assert parsed.trial_pair_realtime is (joint and pair is not True)
    assert parsed.trial_joint_start is joint


def test_host_inherits_only_bounded_denials_from_the_exact_running_predecessor(tmp_path, monkeypatch):
    owner = timed.TimedNamespaceOwner(config())
    image = "sha256:" + "d" * 64
    (tmp_path / "basswiesn.db").touch()
    container = {"Id": "c" * 64, "Image": image, "State": {"Running": True},
                 "Mounts": [{"Type": "bind", "Source": str(tmp_path), "Destination": "/app/data"}],
                 "Config": {"Env": [
                     "PROTECTED_DEVICE_IPS=::ffff:10.77.240.3,10.77.220.7",
                     "BASSWIESN_PROTECTED_DEVICE_IPS=10.77.220.8",
                     "PROTECTED_DEVICE_IDS= Protected-One , protected-two ",
                     "BASSWIESN_PROTECTED_DEVICE_IDS=protected-three,Protected-One",
                     "ADMIN_PASSWORD=never-forward", "PYTHONPATH=never-forward", "PATH=never-forward",
                 ]}}

    def inspect(argv, **kwargs):
        assert argv == [timed.DOCKER, "container", "inspect", "basswiesn-release-basswiesn-1"]
        assert kwargs["env"] == timed.ENV and kwargs["capture_output"]
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps([container]).encode())

    monkeypatch.setattr(timed_lab_host.subprocess, "run", inspect)
    data = timed_lab_host._production_data(image)
    assert data.directory == tmp_path
    env = data.app_env(owner)
    assert set(env) == set(timed.ENV) | set(timed_lab_host._POLICY_KEYS)
    assert "never-forward" not in repr(env) and "PROTECTED-ONE" not in repr(data)
    for key in ("PROTECTED_DEVICE_IDS", "BASSWIESN_PROTECTED_DEVICE_IDS"):
        assert set(env[key].split(",")) == {"PROTECTED-ONE", "PROTECTED-TWO", "PROTECTED-THREE"}
    for key in ("PROTECTED_DEVICE_IPS", "BASSWIESN_PROTECTED_DEVICE_IPS"):
        assert set(env[key].split(",")) == {"10.77.240.3", "10.77.220.7", "10.77.220.8"}
    args = SimpleNamespace(verify_guarded=True, preserve_volume=None, quiet_test=False,
                           candidate=tmp_path, scope=tmp_path / "scope.json", planner_image=image)
    command = timed_lab_host._app_command(owner, args, data.directory, "a" * 64, "10.77.240.42")
    for key in timed_lab_host._POLICY_KEYS:
        assert command[command.index(key) - 1] == "--env"
    assert "PROTECTED-ONE" not in repr(command) and "never-forward" not in repr(command)


def test_host_accepts_only_exact_mirrored_deny_lists_with_empty_legacy_prefix(tmp_path):
    rows = ["PROTECTED_DEVICE_IPS=,10.77.240.3,10.77.220.7",
            "BASSWIESN_PROTECTED_DEVICE_IPS=10.77.240.3,10.77.220.7",
            "BASSWIESN_PROTECTED_DEVICE_IDS=guarded",
            "PROTECTED_DEVICE_IDS=,guarded"]
    for ordering in (rows, list(reversed(rows))):
        data = installed(tmp_path, *ordering)
        assert data.protected_ips == {"10.77.240.3", "10.77.220.7"}
        assert data.protected_ids == {"GUARDED"}
        env = data.app_env(timed.TimedNamespaceOwner(config()))
        assert env["PROTECTED_DEVICE_IDS"] == "GUARDED"
        assert set(env["PROTECTED_DEVICE_IPS"].split(",")) == data.protected_ips


@pytest.mark.parametrize("env", [
    ["PROTECTED_DEVICE_IPS=,10.77.240.3"],
    ["PROTECTED_DEVICE_IPS=,10.77.240.3", "BASSWIESN_PROTECTED_DEVICE_IPS=10.77.240.4"],
    ["PROTECTED_DEVICE_IDS=,guarded,", "BASSWIESN_PROTECTED_DEVICE_IDS=guarded,"],
    ["PROTECTED_DEVICE_IDS=,", "BASSWIESN_PROTECTED_DEVICE_IDS="],
    None, {}, [None], ["PROTECTED_DEVICE_IDS"], ["PROTECTED_DEVICE_IDS=bad;id"],
    ["PROTECTED_DEVICE_IDS=one\nADMIN_PASSWORD=never-forward"], ["PROTECTED_DEVICE_IDS=" + "a" * 129],
    ["PROTECTED_DEVICE_IPS=bad-ip"], ["BASSWIESN_PROTECTED_DEVICE_IPS=10.77.240.4,"],
    ["PROTECTED_DEVICE_IDS=one", "PROTECTED_DEVICE_IDS=two"],
])
def test_host_rejects_malformed_installed_protection_without_echoing_values(env):
    with pytest.raises(ValueError) as error:
        timed_lab_host._installed_policy(env)
    assert "never-forward" not in str(error.value) and "bad-ip" not in str(error.value)


@pytest.mark.parametrize("policy", [
    "PROTECTED_DEVICE_IDS=guarded",
    "BASSWIESN_PROTECTED_DEVICE_IDS=GUARDED",
    "PROTECTED_DEVICE_IPS=::ffff:10.77.240.4",
    "BASSWIESN_PROTECTED_DEVICE_IPS=10.77.240.7",
])
def test_guarded_host_rejects_protected_identity_or_incomplete_lease_before_setup(tmp_path, monkeypatch, policy):
    owner = timed.TimedNamespaceOwner(config(lifetime_seconds=400, provider_ports={"10.77.240.4": [8098]}))
    scope = tmp_path / "trial" / "scope.json"
    scope.parent.mkdir()
    scope.touch()
    args = SimpleNamespace(verify_guarded=False, confirm="EXPLICIT_TIMED_RADIO_TRIAL",
                           preserve_volume=None, scope=scope, planner_image="production")
    raw = {"pilot": {"devices": [{"device_id": "GUARDED", "ip_address": "10.77.240.4"}]},
           "receivers": {"GUARDED": {}}}
    monkeypatch.setattr(timed_lab_host, "_read_material", lambda *_a, **_kw: json.dumps(raw).encode())
    monkeypatch.setattr(timed_lab_host, "_production_data", lambda _: installed(tmp_path, policy))
    monkeypatch.setattr(owner, "setup", lambda: pytest.fail("must stop before provisioning"))
    with pytest.raises(ValueError, match="inventory|mismatch"):
        timed_lab_host.arm(owner, args, None)


@pytest.mark.parametrize("changed", ["protected_ids", "device_mapping", "container", "late_error", "none"])
def test_host_rechecks_predecessor_and_bound_targets_before_app(
    tmp_path, monkeypatch, capsys, changed,
):
    owner = timed.TimedNamespaceOwner(config(lifetime_seconds=400, provider_ports={"10.77.240.4": [8098]}))
    scope = tmp_path / "trial" / "scope.json"
    scope.parent.mkdir()
    scope.touch()
    args = SimpleNamespace(verify_guarded=False, confirm="EXPLICIT_TIMED_RADIO_TRIAL",
                           preserve_volume=None, scope=scope, planner_image="production", observe_network=False)
    raw = {"pilot": {"devices": [{"device_id": "ROOM", "ip_address": "10.77.240.4"}]},
           "receivers": {"ROOM": {}}}
    before = installed(tmp_path, "PROTECTED_DEVICE_IDS=OTHER", "PROTECTED_DEVICE_IPS=10.77.240.3")
    after = before
    if changed == "protected_ids":
        after = installed(tmp_path, "PROTECTED_DEVICE_IDS=ROOM", "PROTECTED_DEVICE_IPS=10.77.240.3")
    elif changed == "container":
        after = timed_lab_host._InstalledApp(tmp_path, "d" * 64, before.protected_ips, before.protected_ids)
    inspections = iter([before, after])
    target = {"device_id": "OTHER" if changed == "device_mapping" else "ROOM", "radio_ip": "10.77.240.4"}
    owner.netns, owner.deadline = "fixture", timed.time.monotonic() + 400
    owner.activation_bundle = {"receivers": [{"target": target}]}
    monkeypatch.setattr(timed_lab_host, "_read_material", lambda *_a, **_kw: json.dumps(raw).encode())
    monkeypatch.setattr(timed_lab_host, "_production_data", lambda _: next(inspections))
    monkeypatch.setattr(timed_lab_host, "_validate_runtime_receipt", lambda *_a, **_kw: "a" * 64)
    monkeypatch.setattr(owner, "setup", lambda: {"address": "10.77.240.42"})
    monkeypatch.setattr(owner, "launch", lambda **_: SimpleNamespace(poll=lambda: None))
    monkeypatch.setattr(owner, "runtime_receipt", lambda: {"state": "READY"})
    monkeypatch.setattr(owner, "assert_lease_current", lambda: None)
    monkeypatch.setattr(owner, "cleanup", lambda: True)

    def run(_owner, _args, data, *_):
        if changed == "late_error":
            raise timed_lab_host._InitialProbeRejected("AIRPLAY_TIMED_PREFLIGHT_NATIVE_AIRPLAY")
        assert changed == "none" and data is before
        return {"status": "TRIAL_FINISHED"}

    monkeypatch.setattr(timed_lab_host, "_run_guarded_app", run)
    code = timed_lab_host.arm(owner, args, lambda *_: None)
    output = capsys.readouterr().out
    assert "ROOM" not in output and "OTHER" not in output and "10.77." not in output
    if changed == "none":
        assert code == 0
    elif changed == "late_error":
        result = json.loads(output)
        assert code == 1 and result["restore"] == "MANUAL_REQUIRED"
        assert result["reason"] != "PREFLIGHT_REJECTED"
        assert "radio_writes" not in result and "error_code" not in result
    else:
        assert code == 1 and json.loads(output)["stage"] == "VERIFY_INSTALLED_POLICY"


@pytest.mark.parametrize('bad', [
    {'provider_ports': {'10.77.240.3': [8098]}}, {'provider_ports': {'10.77.240.6': [8098]}},
    {'provider_ports': {'10.77.240.4': [80]}}, {'provider_ports': {'10.77.240.4': [8098, 8098]}},
    {'provider_ports': {'10.77.240.4': ['8098']}}, {'protected_ips': []},
    {'protected_ips': ['10.77.240.255']}, {'radio_ips': ['10.77.240.1']},
    {'radio_ips': ['10.77.240.4', '10.77.240.4']}, {'host_ip': '10.77.241.2'},
    {'network': '192.0.2.0/24'}, {'run_dir': '/tmp/not-an-owner'},
    {'run_dir': '/run/timed-fixture/../state'}, {'run_dir': '/run/timed-fixture/a,b'},
    {'run_dir': '/run/only-parent'}, {'image_id': 'basswiesn:latest'},
    {'trial_id': 'bad; arg'}, {'lifetime_seconds': True}, {'lifetime_seconds': 601},
    {'requested_ip': '10.77.240.42'},
])
def test_invalid_config_never_provisions_anything(bad):
    with pytest.raises(ValueError):
        timed.TimedNamespaceOwner(config(**bad))


def test_per_radio_pulls_do_not_allow_lease_or_outbound_radio_control():
    cfg = timed.validate_owner_config(config())
    assert cfg['receiver']['deny_ips'] == ['10.77.240.3', '10.77.240.4', '10.77.240.5']
    rules = timed.timed_firewall(cfg)
    assert 'ip saddr 10.77.240.4 tcp dport { 8098 } ct state { new, established } accept' in rules
    assert 'ip daddr 10.77.240.4 tcp sport { 8098 } ct state established ct direction reply accept' in rules
    assert 'ip saddr 10.77.240.5 tcp dport { 8099 }' in rules
    assert '10.77.240.3 tcp' not in rules
    assert 'ip daddr { 10.77.240.3, 10.77.240.4, 10.77.240.5 } counter drop' in rules
    assert 'ip saddr 10.77.240.1 udp sport 67 udp dport 68 accept' in rules
    ack = {'interface': 'ap2', 'serverid': '10.77.240.1', 'subnet': '255.255.255.0', 'lease': '3600'}
    for denied in ('10.77.240.1', '10.77.240.2', '10.77.240.3', '10.77.240.4', '10.77.240.5'):
        with pytest.raises(ValueError, match='excluded lease'):
            dhcp.validate_lease(cfg['receiver'], dict(ack, ip=denied))
    with pytest.raises(ValueError, match='unexpected DHCP'):
        dhcp.validate_lease(cfg['receiver'], dict(ack, ip='10.77.240.42', serverid='10.77.240.88'))
    assert dhcp.validate_lease(cfg['receiver'], dict(ack, ip='10.77.240.42'))['address'] == '10.77.240.42'


def test_holder_has_no_release_or_network_privileges():
    owner = timed.TimedNamespaceOwner(config())
    args = timed.holder_command(owner.cfg, owner.name, owner.config_dir, owner.cidfile)
    for flag, value in (('--network', 'none'), ('--user', '10001:10001'), ('--cap-drop', 'ALL'),
                        ('--security-opt', 'no-new-privileges:true'), ('--ipc', 'private')):
        assert args[args.index(flag) + 1] == value
    assert '--read-only' in args and '--pull=never' in args
    assert '--privileged' not in args and not any('docker.sock' in arg for arg in args)
    assert args[-2:] == [owner.cfg['image_id'], '190']
    assert sum('noexec,mode=0700,uid=10001,gid=10001' in arg for arg in args) == 2
    assert args[args.index('--mount') + 1].endswith('dst=/run/basswiesn-ap2-config,readonly')
    assert f'type=bind,src={owner.control_dir},dst={timed.CONTAINER_CONTROL}' in args
    no_output = timed.validate_owner_config(config(provider_ports={}))
    assert not any(timed.CONTAINER_CONTROL in arg for arg in
                   timed.holder_command(no_output, owner.name, owner.config_dir, owner.cidfile))
    compile(timed.ACTIVATE_SCRIPT, '<owner fixture>', 'exec')
    compile(timed.STOP_SCRIPT, '<stop fixture>', 'exec')
    compile(timed.READ_RECEIPT_SCRIPT, '<receipt fixture>', 'exec')
    compile(timed.VERIFY_CONTROL_SCRIPT, '<mount fixture>', 'exec')


def test_route_readback_ignores_only_volatile_countdowns():
    rows = [{'dst': 'default', 'gateway': '10.77.240.1', 'expires': 100}, {'dst': '10.77.240.0/24'}]
    same = [rows[1], {**rows[0], 'expires': 99}]
    different = [rows[1], {**rows[0], 'gateway': '10.77.240.3'}]
    assert timed._stable_route_readback(rows) == timed._stable_route_readback(same)
    assert timed._stable_route_readback(rows) != timed._stable_route_readback(different)


def test_activation_matches_lease_and_exact_nonprotected_firewall_peers():
    address = '10.77.240.42'
    bundle = {'interface': 'ap2', 'namespace_address': address, 'config_root': timed.CONTAINER_CONFIG,
              'receivers': [{'target': {'provider_host': address, 'radio_ip': '10.77.240.4', 'provider_port': 8098}},
                            {'target': {'provider_host': address, 'radio_ip': '10.77.240.5', 'provider_port': 8099}}]}
    cfg = timed.validate_owner_config(config())
    timed.validate_activation_targets(bundle, cfg, address)
    with pytest.raises(ValueError, match='owned namespace'):
        timed.validate_activation_targets(bundle, cfg, '10.77.240.97')
    bundle['receivers'][0]['target']['provider_port'] = 8100
    with pytest.raises(ValueError, match='firewall permissions'):
        timed.validate_activation_targets(bundle, cfg, address)
    bundle['receivers'][0]['target']['radio_ip'] = '10.77.240.3'
    with pytest.raises(ValueError, match='nonprotected radio'):
        timed.validate_activation_targets(bundle, cfg, address)


def test_guarded_output_is_explicit_and_needs_media_permission():
    with pytest.raises(ValueError, match='must match owned'):
        timed.TimedNamespaceOwner(config(provider_ports={})).launch(guarded_output=True)
    with pytest.raises(ValueError, match='must match owned'):
        timed.TimedNamespaceOwner(config()).launch()


def test_cleanup_refuses_replaced_container_and_mac(monkeypatch):
    owner = timed.TimedNamespaceOwner(config())
    owner.cid = 'c' * 64
    owner.link_created = True
    seen = []

    def call(args, **kwargs):
        seen.append(args)
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps([
            {'ifname': owner.link, 'address': '02:00:00:00:00:01'},
        ]).encode())

    monkeypatch.setattr(owner, 'call', call)
    monkeypatch.setattr(owner, 'inspect', lambda *args: {'Id': owner.cid,
        'Image': owner.cfg['image_id'], 'Name': '/' + owner.name,
        'Config': {'Labels': {timed.LABEL: 'd' * 24}}})
    assert not owner.cleanup()
    assert seen == [[timed.IP, '-j', 'link', 'show']]


def test_lease_attestation_requires_current_pinned_bound_namespace(monkeypatch):
    owner = timed.TimedNamespaceOwner(config())
    owner.dhcp = SimpleNamespace(poll=lambda: None)
    owner.deadline = 200
    owner.host_routes = {'-4': [], '-6': []}
    owner.guard = ([], [])
    lease = {'address': '10.77.240.42', 'prefix': 24, 'server': '10.77.240.1', 'lease_seconds': 120,
             'state': 'BOUND', 'expires_monotonic': 200,
             'guard_sha256': timed.sha256(dhcp.firewall_rules(owner.cfg['receiver']).encode()).hexdigest()}
    link_info = [{'ifindex': 11, 'ifname': 'ap2', 'address': owner.mac, 'flags': ['UP']}]
    # Real iproute2 -4 output can omit the link-layer and flags entirely.
    ipv4_info = [{'ifindex': 11, 'ifname': 'ap2', 'addr_info': [{'local': lease['address'], 'prefixlen': 24}]}]
    monkeypatch.setattr(timed, 'time', SimpleNamespace(monotonic=lambda: 100))
    monkeypatch.setattr(owner, 'routes', lambda: owner.host_routes)
    monkeypatch.setattr(owner, '_namespace', lambda: ['fake-namespace'])
    monkeypatch.setattr(timed, 'read_root_json', lambda *args: lease)

    def call(args, **kwargs):
        payload = link_info if 'link' in args else ipv4_info if 'addr' in args else []
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(payload).encode())

    monkeypatch.setattr(owner, 'call', call)
    attestation = owner.network_attestation('a' * 64)
    assert attestation == {'schema': 1, 'state': 'BOUND', 'mode': 'DEDICATED_L2_NAMESPACE',
                           'interface': 'ap2', 'address': '10.77.240.42', 'deployment_digest': 'a' * 64}
    owner.lease = dict(lease, address='10.77.240.43')
    with pytest.raises(ValueError, match='address changed'):
        owner.assert_lease_current()
    owner.lease = dict(lease)
    ipv4_info[0]['ifindex'] = 12
    with pytest.raises(ValueError, match='does not match the DHCP lease'):
        owner.assert_lease_current()
    ipv4_info[0]['ifindex'] = 11
    link_info[0]['address'] = '02:00:00:00:00:00'
    with pytest.raises(ValueError, match='does not match the DHCP owner'):
        owner.assert_lease_current()
    lease['expires_monotonic'] = 99
    with pytest.raises(ValueError, match='lease expired'):
        owner.assert_lease_current()


@pytest.mark.parametrize(('grants', 'clean', 'code', 'setup_called'), [
    ({}, True, 0, True), ({}, False, 1, True), ({'10.77.240.4': [8098]}, True, 1, False),
])
def test_dhcp_cli_never_starts_listener_and_reports_only_clean_verified_lease(
        grants, clean, code, setup_called, monkeypatch, capsys):
    actions = []
    cfg = config(provider_ports=grants)
    monkeypatch.setattr(timed, 'os', SimpleNamespace(geteuid=lambda: 0, fsencode=os.fsencode))
    monkeypatch.setattr(timed, 'read_root_json', lambda *args, **kwargs: cfg)

    def setup(owner):
        owner.stage = 'DHCP_VERIFIED'
        actions.append('setup')
        return {'address': '10.77.240.42', 'prefix': 24}

    def cleanup(_owner):
        actions.append('cleanup')
        return clean

    monkeypatch.setattr(timed.TimedNamespaceOwner, 'setup', setup)
    monkeypatch.setattr(timed.TimedNamespaceOwner, 'cleanup', cleanup)
    assert timed.main(['--verify-dhcp', '/run/timed-fixture/config.json']) == code
    result = json.loads(capsys.readouterr().out)
    assert result['receiver_started'] is False and result['radio_writes'] == 0
    assert result['cleanup'] == ('VERIFIED' if clean else 'MANUAL_REQUIRED')
    assert ('address' in result) is (code == 0)
    assert ('setup' in actions) is setup_called
    assert actions[-1] == 'cleanup'


def test_dhcp_refusal_survives_deconfig_without_including_bad_addresses(tmp_path, monkeypatch):
    journal = tmp_path / 'lease.json'
    recorded = {}
    monkeypatch.setattr(hook, 'save_json', lambda path, value, **kw: recorded.update({path.name: value}))
    cfg = timed.validate_owner_config(config(provider_ports={}))['receiver']
    commands = []

    def run(argv, **kwargs):
        commands.append(argv)
        return subprocess.CompletedProcess(argv, 0)

    env = {'interface': 'ap2', 'ip': '10.77.240.42', 'subnet': '255.255.255.0', 'lease': '3600',
           'serverid': '10.77.240.88'}
    assert hook.apply_lease('bound', cfg, journal, env, run=run, diagnostics=True) == {'state': 'REJECTED'}
    assert hook.apply_lease('deconfig', cfg, journal, {}, run=run, diagnostics=True) == {'state': 'UNBOUND'}
    assert recorded == {'lease.json': {'state': 'UNBOUND'}, 'last-refusal.json': {'code': 'DHCP_SERVER_MISMATCH'}}
    assert len(commands) == 2 and all('flush' in command for command in commands)


def test_dhcp_cli_reports_non_sensitive_readback_failure_stage(monkeypatch, capsys):
    monkeypatch.setattr(timed, 'os', SimpleNamespace(geteuid=lambda: 0))
    monkeypatch.setattr(timed, 'read_root_json', lambda *args, **kwargs: config(provider_ports={}))

    def setup(owner):
        owner.stage = 'VERIFY_NAMESPACE_IPV4'
        raise dhcp.LeaseRejected('DHCP_READBACK_MISMATCH', 'private observation at 10.77.240.42')

    monkeypatch.setattr(timed.TimedNamespaceOwner, 'setup', setup)
    monkeypatch.setattr(timed.TimedNamespaceOwner, 'cleanup', lambda owner: True)
    assert timed.main(['--verify-dhcp', '/run/timed-fixture/config.json']) == 1
    output = capsys.readouterr().out
    assert '10.77.240.42' not in output
    assert json.loads(output) == {'status': 'DHCP_VERIFY_FAILED', 'stage': 'VERIFY_NAMESPACE_IPV4',
        'cleanup': 'VERIFIED', 'reason': 'DHCP_READBACK_MISMATCH', 'receiver_started': False, 'radio_writes': 0}


def _receiver_receipts():
    address, contract, deployment, owner_digest = '10.77.240.42', 'a' * 64, 'b' * 64, 'c' * 64
    netns = 'net:[4001]'
    backend, metadata = timed.RUNTIME_DIR + '/shared/test.socket', timed.RUNTIME_DIR + '/shared/test.fifo'
    bundle = {'deployment_digest': deployment, 'namespace_address': address, 'receivers': [{
        'role': 'receiver-one', 'runtime_contract_digest': contract,
        'receiver': {'port': 7000, 'nqptp_shared_memory_interface': '/nqptp-one'},
        'target': {'instance_id': 'one', 'backend_socket': backend, 'metadata_fifo': metadata,
                   'provider_host': address, 'provider_port': 8098, 'radio_ip': '10.77.240.4'},
    }]}
    ready = {'schema': 1, 'state': 'READY', 'maturity': 'LAB', 'hardware_validation': 'NOT_RUN',
        'radio_writes': 0, 'deployment_digest': deployment, 'runtime_contract_digest': contract,
        'activation_owner_digest': owner_digest,
        'network': {'network_namespace': netns, 'address': address, 'interface': 'ap2',
                    'capabilities': 'NONE', 'network_mode': 'DEDICATED_L2_NAMESPACE'},
        'receivers': [{'role': 'receiver-one', 'instance_id': 'one', 'endpoint': address + ':7000',
            'nqptp_shared_memory_interface': '/nqptp-one', 'backend_socket': backend,
            'metadata_fifo': metadata, 'provider_endpoint': address + ':8098', 'radio_ip': '10.77.240.4'}],
        'children': [{'role': name, 'pid': index + 10}
                     for index, name in enumerate(('dbus', 'avahi', 'nqptp', 'receiver-one'))],
        'providers': [{'instance_id': 'one', 'output_enabled': False,
                       'endpoint': address + ':8098', 'backend_socket': backend}],
        'event_consumers': [{'instance_id': 'one', 'alive': True, 'error': None, 'metadata_fifo': metadata}],
    }
    stopped = dict(ready, state='STOPPED', children=[], providers=[], event_consumers=[],
                   resources=[{'kind': 'STATUS_RECEIPT', 'path': timed.RUNTIME_RECEIPT}])
    return bundle, netns, ready, stopped


@pytest.mark.parametrize(('fault', 'expected_actions'), [
    (None, ['setup', 'stage', 'launch', 'read', 'lease', 'stop', 'read', 'cleanup']),
    ('wrong-owner', ['setup', 'stage', 'launch', 'read', 'lease', 'stop', 'read', 'cleanup']),
    ('audio-enabled', ['setup', 'stage', 'launch', 'read', 'cleanup']),
    ('partial-stop', ['setup', 'stage', 'launch', 'read', 'lease', 'stop', 'read', 'cleanup']),
    ('cleanup-fails', ['setup', 'stage', 'launch', 'read', 'lease', 'stop', 'read', 'cleanup']),
    ('media-grants', ['cleanup']),
])
def test_receiver_only_verify_requires_exact_ready_and_stop_and_always_cleans(fault, expected_actions, monkeypatch):
    bundle, netns, ready, stopped = _receiver_receipts()
    if fault == 'wrong-owner':
        stopped['activation_owner_digest'] = 'f' * 64
    elif fault == 'audio-enabled':
        ready['providers'][0]['output_enabled'] = True
    elif fault == 'partial-stop':
        stopped['resources'].append({'kind': 'OWNER_LOCK', 'path': timed.RUNTIME_DIR + '/some.lock'})
    grants = {'10.77.240.4': [8098]} if fault == 'media-grants' else {}
    owner = timed.TimedNamespaceOwner(config(provider_ports=grants))
    owner.netns, owner.activation_bundle, owner.deadline = netns, bundle, timed.time.monotonic() + 120
    actions = []
    notes = iter([ready, stopped])

    def command(name, result=None):
        actions.append(name)
        return result

    def stage(bound_owner, lease):
        assert bound_owner is owner and lease == {'address': bundle['namespace_address'], 'prefix': 24}
        command('stage')

    def launch(*, guarded_output):
        assert guarded_output is False
        return command('launch', SimpleNamespace(poll=lambda: None))

    monkeypatch.setattr(owner, 'setup', lambda: command('setup', {
        'address': bundle['namespace_address'], 'prefix': 24,
    }))
    monkeypatch.setattr(owner, 'launch', launch)
    monkeypatch.setattr(owner, 'runtime_receipt', lambda: command('read', next(notes)))
    monkeypatch.setattr(owner, 'assert_lease_current', lambda: command('lease'))
    monkeypatch.setattr(owner, 'stop_activation', lambda: command('stop', True))
    monkeypatch.setattr(owner, 'cleanup', lambda: command('cleanup', fault != 'cleanup-fails'))
    result = timed.verify_receiver(owner, stage_receiver=stage)
    assert actions == expected_actions
    assert result['status'] == ('RECEIVER_VERIFIED' if fault is None else 'RECEIVER_VERIFY_FAILED')
    assert result['cleanup'] == ('MANUAL_REQUIRED' if fault == 'cleanup-fails' else 'VERIFIED')
    assert result['hardware_validation'] == 'NOT_RUN' and result['radio_writes'] == 0
    assert '10.77.240' not in json.dumps(result)


def test_receiver_cli_requires_an_explicit_trusted_stager(monkeypatch, capsys):
    monkeypatch.setattr(timed, 'os', SimpleNamespace(geteuid=lambda: 0))
    monkeypatch.setattr(timed, 'read_root_json', lambda *args, **kwargs: pytest.fail('must not provision'))
    assert timed.main(['--verify-receiver', '/run/timed-fixture/config.json']) == 1
    assert json.loads(capsys.readouterr().out)['status'] == 'RECEIVER_VERIFY_FAILED'
