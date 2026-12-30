"""Exercise the real foreground series with synthetic process and terminal boundaries."""

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from test_airplay_timed_namespace_owner import installed, timed_lab_host as host
from test_airplay_timed_rearm import _session

pytestmark = pytest.mark.integration


def _material(session):
    nonce = session.args["controller_nonce"]
    cfg = session.owner.cfg
    tag = sha256(b"BASSWIESN-AP2-LAB-LABEL\0" + bytes.fromhex(nonce)).hexdigest()[:6]
    devices, receivers = [], {}
    for i, receiver in enumerate(session.owner.activation_bundle["receivers"]):
        target = receiver["target"]
        key = target["device_id"]
        devices.append({"device_id": key, "ip_address": target["radio_ip"], "fingerprint": list(target["fingerprint"])})
        receiver["receiver"]["name"] = f"AP2 Room {i} Test {tag}"
        receivers[key] = {"identity_seed": sha256((key + nonce).encode()).hexdigest(),
                          "display_name": f"Room {i} Test {tag}", "pcm_port": target["provider_port"]}
    return {"pilot": {"devices": devices, "listen_host": cfg["host_ip"], "controller_nonce": nonce},
            "receivers": receivers, "lan": cfg["network"],
            "code_manifest_sha256": session.owner.activation_bundle["code_manifest_sha256"]}


@pytest.fixture
def series(tmp_path, monkeypatch):
    cases = [_session(1, rooms=2), _session(2, rooms=2)]
    events, configs, files = [], {}, {}
    argv = ["--candidate", "/opt/fixture", "--planner-image", "sha256:" + "a" * 64,
            "--confirm", "EXPLICIT_TIMED_RADIO_TRIAL", "--trial-pair-buffer", "--trial-radio-volume"]
    data = installed(tmp_path)
    fake = SimpleNamespace(tty=True, answer="START abcdef\n", data=data)
    ticks = [100.0]
    supervisor = host.TimedRearmSupervisor(clock=lambda: ticks[0], jitter=lambda _: 25)

    def advance(delay):
        ticks[0] += delay

    def prepare(i, case):
        owner = case.owner
        scope = tmp_path / str(i) / "scope.json"
        scope.parent.mkdir()
        scope.touch()
        files[scope] = case.scope = _material(case)
        case.status_path = scope.with_name("status.json")
        files[scope.with_name("receipt.json")] = case.receipt
        cfg = tmp_path / f"owner-{i}"
        configs[cfg] = owner
        argv.extend(["--next-trial", str(cfg), str(scope)] if i else ["--owner-config", str(cfg), "--scope", str(scope)])

        def setup():
            events.append(f"setup{i}")
            return {"address": owner.activation_bundle["namespace_address"]}

        owner.setup = setup
        owner.launch = lambda **_kw: owner.activation
        owner.runtime_receipt = lambda: case.stopped if "stop" in case.actions else case.args["ready"]
        owner.cleanup = lambda: events.append(f"cleanup{i}") is None and not getattr(case, "dirty", False)

    for i, case in enumerate(cases):
        prepare(i, case)

    def reply(_size):
        events.append("decision")
        if hasattr(fake, "during"):
            fake.during()
        return fake.answer

    def popen(*_a, **_kw):
        case = cases[events.count("app")]
        case.status_path.touch()
        files[case.status_path] = dict(status="WAITING_FOR_APPLE", deployment_digest=case.receipt["deployment_digest"],
                                       waiting_since_monotonic_ns=int(ticks[0] * 1e9), producer_window_seconds=75,
                                       lifetime_seconds=180)
        events.append("app")
        polls = iter([None])
        return SimpleNamespace(poll=lambda: next(polls, 0), wait=lambda **kw: 0)

    monkeypatch.setattr(host, "_production_data", lambda image: fake.data)
    monkeypatch.setattr(host, "TimedNamespaceOwner", lambda instance: instance)
    monkeypatch.setattr(host, "read_root_json", lambda config, **kw: configs[config])
    monkeypatch.setattr(host, "_stage_for", lambda args: lambda *a: events.append("stage"))
    monkeypatch.setattr(host, "_read_material", lambda path, **kw: json.dumps(files[path]).encode())
    monkeypatch.setattr(host, "TimedRearmSupervisor", lambda: supervisor)
    monkeypatch.setattr(host, "time", SimpleNamespace(monotonic=lambda: ticks[0], sleep=advance,
                                                      monotonic_ns=lambda: int(ticks[0] * 1e9)))
    monkeypatch.setattr(host, "sys", SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: fake.tty, readline=reply)))
    monkeypatch.setattr(host, "select", SimpleNamespace(select=lambda *_a: ([1], [], [])))
    monkeypatch.setattr(host, "secrets", SimpleNamespace(token_hex=lambda _n: "abcdef"))
    monkeypatch.setattr(host, "_app_command", lambda *a: ["simulated"])
    monkeypatch.setattr(host, "subprocess", SimpleNamespace(Popen=popen, DEVNULL=-3))
    fake.cases, fake.events, fake.supervisor = cases, events, supervisor
    fake.run = lambda: host._series(host.parser().parse_args(argv))
    return fake


def test_foreground_series_requires_cleanup_and_new_decision(series, capsys):
    assert series.run() == 0
    assert series.events == ["setup0", "stage", "app", "cleanup0", "decision", "setup1", "stage", "app", "cleanup1"]
    assert all(case.actions.count("stop") == 1 for case in series.cases)
    assert series.supervisor.review().attempts == 2
    public = capsys.readouterr().out
    assert "radio-0" not in public and "10.77." not in public
    assert all(case.args["controller_nonce"] not in public for case in series.cases)
    reports = [json.loads(row) for row in public.splitlines()]
    labels = [r["test_label_suffix"] for r in reports if r["status"] == "READY_FOR_IPHONE"]
    assert len(set(labels)) == 2
    for label, case in zip(labels, series.cases, strict=True):
        assert all(r["display_name"].endswith(label) for r in case.scope["receivers"].values())
    assert "Room 0" not in public and "Room 1" not in public
    assert public.count('"reason": "NATIVE_END"') == 2


@pytest.mark.parametrize("problem", ["target", "scope", "seed", "policy", "tty", "tag"])
def test_series_rejects_reuse_or_drift_before_first_transport(series, problem):
    first, second = series.cases
    if problem == "target":
        second.scope["pilot"]["devices"][0]["fingerprint"][-1] = "changed"
    if problem == "scope":
        second.scope.update(deepcopy(first.scope))
    if problem == "seed":
        second.scope["receivers"]["radio-1"]["identity_seed"] = first.scope["receivers"]["radio-0"]["identity_seed"]
    if problem == "policy":
        second.owner.cfg["protected_ips"].append("10.77.0.4")
    if problem == "tty":
        series.tty = False
    if problem == "tag":
        second.scope["receivers"]["radio-0"]["display_name"] = "Misleading"
    with pytest.raises(ValueError):
        series.run()
    assert not series.events


@pytest.mark.parametrize("problem", ["receipt", "cleanup", "stop", "aborted", "no_input", "wrong", "ready"])
def test_series_does_not_repeat_when_first_attempt_unsettled_or_cancelled(series, problem):
    first = series.cases[0]
    if problem == "receipt":
        first.receipt["targets"][1]["terminal_cause"] = None
    if problem == "cleanup":
        first.dirty = True
    if problem == "stop":
        first.stopped["children"] = [{"role": "dbus", "pid": 88}]
    if problem == "aborted":
        first.receipt["stop_reason"] = "STOP_REQUESTED"
    if problem in {"no_input", "wrong"}:
        series.answer = "" if problem == "no_input" else "START 123456\n"
    if problem == "ready":
        first.owner.ready_digest = "9" * 64
    assert series.run() == 1
    assert series.events.count("cleanup0") == 1 and "setup1" not in series.events
    assert ("decision" in series.events) == (problem in {"no_input", "wrong"})
    if problem == "ready":
        assert "app" not in series.events


@pytest.mark.parametrize("problem", ["fingerprint", "label", "code"])
def test_ready_bundle_must_match_reviewed_scope_before_app_start(series, problem):
    bundle = series.cases[0].owner.activation_bundle
    receiver = bundle["receivers"][0]
    if problem == "fingerprint":
        receiver["target"]["fingerprint"][-1] = "changed"
    if problem == "label":
        receiver["receiver"]["name"] = "AP2 Room 0 Test stale"
    if problem == "code":
        bundle["code_manifest_sha256"] = "b" * 64
    assert series.run() == 1
    assert series.events == ["setup0", "stage", "cleanup0"]


@pytest.mark.parametrize("problem", ["restart", "retarget"])
def test_review_does_not_cross_container_or_target_changes_at_prompt(series, problem):
    def change():
        if problem == "restart":
            series.data = replace(series.data, container_id="d" * 64)
        else:
            series.cases[1].scope["pilot"]["devices"][0]["ip_address"] = "10.77.0.7"

    series.during = change
    with pytest.raises(ValueError):
        series.run()
    assert series.events[-1] == "decision" and "setup1" not in series.events
