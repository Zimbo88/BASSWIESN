"""Foreground repeatability with a fake host, never Docker, a LAN or a real radio."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import importlib
import json
import sys
from types import SimpleNamespace

import pytest

from basswiesn.app.services.airplay_bridge.runtime_contract import RADIO_VOLUME_PATCH_SHA256
from test_airplay_timed_lab_app_500 import trial  # noqa: F401 (fixture)
from test_airplay_timed_namespace_owner import MODULES, _receiver_receipts, config, timed
from test_station_playback_safety import rig  # noqa: F401 (fixture)

sys.path.insert(0, str(MODULES))
try:
    rearm = importlib.import_module("timed_rearm")
finally:
    sys.path.remove(str(MODULES))

pytestmark = pytest.mark.integration


def _hash(label):
    return sha256(label.encode()).hexdigest()


def test_ready_owner_is_pinned_on_first_valid_private_read(monkeypatch):
    session = _session()
    owner = timed.TimedNamespaceOwner(config())
    owner.activation = session.owner.activation
    owner.activation_bundle = session.owner.activation_bundle
    owner.netns = session.owner.netns
    ready = session.args["ready"]
    monkeypatch.setattr(owner, "_runtime_command", lambda: [])
    monkeypatch.setattr(owner, "call", lambda *_a, **_kw: SimpleNamespace(
        returncode=0, stdout=json.dumps(ready).encode()))
    ready["network"]["network_namespace"] = "net:[0]"
    with pytest.raises(ValueError):
        owner.runtime_receipt()
    assert owner.ready_digest is None
    ready["network"]["network_namespace"] = owner.netns
    assert owner.runtime_receipt() == ready
    pinned = owner.ready_digest
    assert pinned == ready["activation_owner_digest"]
    ready["activation_owner_digest"] = _hash("replaced")
    with pytest.raises(ValueError):
        owner.runtime_receipt()
    assert owner.ready_digest == pinned


def _session(index=1, *, rooms=1, app=None):
    bundle, _, ready, _ = _receiver_receipts()
    deployment = app.plan.deployment_digest if app else _hash(f"deployment-{index}")
    activation_nonce = _hash(f"activation-{index}")[:32]
    # The receiver creates a separate nonce inside the process. The host
    # nonce is only the stop marker, never the source of the runtime digest.
    runtime = _hash(f"private-receiver-{index}")
    ns = f"net:[{3100+index}]"
    address = "10.77.0.10"
    bundle.update(interface="ap2", config_root=timed.CONTAINER_CONFIG, namespace_address=address,
                  deployment_digest=deployment, code_manifest_sha256=_hash("code"))
    ready.update(activation_owner_digest=runtime, deployment_digest=deployment)
    ready["network"].update(network_namespace=ns, address=address)
    ready["children"].pop()
    for obj, key in ((bundle, "receivers"), (ready, "receivers"),
                     (ready, "providers"), (ready, "event_consumers")):
        obj[key] = [deepcopy(obj[key][0]) for _ in range(rooms)]
    grants = {}
    rows = []
    for i, receiver in enumerate(bundle["receivers"]):
        target = app.plan.targets[i] if app else None
        ip = target.radio_ip if target else f"10.77.0.{41+i}"
        device = target.device_id if target else f"radio-{i}"
        fingerprint = list(target.fingerprint) if target else [device, ip, "model", "firmware", "board"]
        instance = target.instance_id if target else f"fixture-{index}-{i}"
        port = target.provider_port if target else 18091 + i
        role = f"receiver-{i}"
        grants[ip] = [port]
        receiver["role"] = role
        receiver["receiver"].update(port=7000+i, nqptp_shared_memory_interface=f"/clock-{i}")
        receiver["target"].update(device_id=device, fingerprint=fingerprint, radio_ip=ip, instance_id=instance,
                                  provider_host=address, provider_port=port, backend_socket=f"/run/test-{i}.sock",
                                  metadata_fifo=f"/run/test-{i}.fifo")
        ready["children"].append({"role": role, "pid": 42+i})
        ready["receivers"][i].update(
            role=role, instance_id=instance, radio_ip=ip, endpoint=f"{address}:{7000+i}",
            provider_endpoint=f"{address}:{port}", backend_socket=f"/run/test-{i}.sock",
            metadata_fifo=f"/run/test-{i}.fifo", nqptp_shared_memory_interface=f"/clock-{i}",
        )
        ready["providers"][i].update(instance_id=instance, endpoint=f"{address}:{port}",
                                     backend_socket=f"/run/test-{i}.sock")
        ready["event_consumers"][i].update(instance_id=instance, metadata_fifo=f"/run/test-{i}.fifo")
        rows.append(dict(device_id=device, station_cleanup="DELETED_EXACT_OWNED_ROW",
                         restore="CAPTURED_STATE_RESTORED", error_type=None, error_code=None,
                         source_failure=None, producer_seen=True, radio_readback_verified=True,
                         timed_output_released=True, backup_id=i+1, trial_stage="STREAMING",
                         since_producer_ms=dict(zip(("held", "radio_prepared", "silent_pull_verified",
                                                     "radio_readback_verified", "output_released"),
                                                    (0, 100, 110, 150, 152), strict=True)),
                         terminal_cause="PRODUCER_END_RECEIVED"))
    stopped = dict(deepcopy(ready), state="STOPPED", children=[], providers=[], event_consumers=[], resources=[])
    cfg = timed.validate_owner_config(config(
        trial_id=_hash(f"trial-{index}")[:24], network="10.77.0.0/24", host_ip="10.77.0.80",
        run_dir=f"/run/timed-fixture/run-{index}", lifetime_seconds=450, dhcp_server="10.77.0.1",
        radio_ips=list(grants), protected_ips=["10.77.0.3"], provider_ports=grants,
    ))
    actions = []

    def observe(name, value):
        actions.append(name)
        return value

    owner = SimpleNamespace(
        cfg=cfg, activation_mode="guarded-output", activation_bundle=bundle, netns=ns, deadline=510,
        activation_nonce=activation_nonce, ready_digest=runtime, activation=SimpleNamespace(poll=lambda: None),
        assert_lease_current=lambda: observe("lease", {"address": address}),
        stop_activation=lambda: observe("stop", True), runtime_receipt=lambda: observe("read", stopped),
        cleanup=lambda: observe("cleanup", True),
    )
    args = dict(ready=ready, controller_nonce=app.config.controller_nonce if app else _hash(f"scope-{index}")[:32],
                confirm="EXPLICIT_TIMED_RADIO_TRIAL")
    receipt = dict(version=1, mode="TIMED_LAB", hardware_validation="MANUAL_REQUIRED", deployment_digest=deployment,
                   station_cleanup="DELETED_EXACT_OWNED_ROW", status="FINISHED",
                   restore="CAPTURED_STATE_RESTORED", targets=rows)
    return SimpleNamespace(owner=owner, args=args, actions=actions, receipt=receipt, stopped=stopped)


@pytest.fixture
def watch():
    ticks = [100.0]
    return rearm.TimedRearmSupervisor(clock=lambda: ticks[0], jitter=lambda _: 250), ticks


def _observe(manager, session, *, reason=None):
    with manager.watch(session.owner, **session.args) as observation:
        observation.record(session.receipt, returncode=0, host_stop_reason=reason)
    return manager.review()


def test_fresh_followup_needs_confirmation_and_is_single_flight(watch):
    manager, ticks = watch
    first, second = _session(rooms=2), _session(2, rooms=2)
    with manager.watch(first.owner, **first.args) as observation:
        assert manager.review().state == "ACTIVE"
        with pytest.raises(ValueError):
            _observe(manager, second)
        observation.record(first.receipt, returncode=0, host_stop_reason=None)
    assert first.actions == ["lease", "stop", "read", "cleanup"]
    assert manager.review().state == "COOLDOWN"
    ticks[0] += 2
    with pytest.raises(ValueError):
        _observe(manager, second)
    ticks[0] += .25
    assert manager.review().state == "AWAITING_CONFIRMATION"
    with pytest.raises(ValueError):
        with manager.watch(second.owner, **{**second.args, "confirm": ""}):
            pytest.fail("the last confirmation is not reusable")
    assert not second.actions
    assert _observe(manager, second).reason == "NATIVE_END"
    assert second.actions == first.actions and manager.review().attempts == 2
    assert not any(secret in json.dumps(asdict(manager.review())) for secret in
                   ["radio-", "10.77", first.args["controller_nonce"], first.receipt["deployment_digest"]])


@pytest.mark.parametrize("change", ["nonce", "app", "owner", "stale", "missing", "replay", "dead", "namespace", "scope", "trial", "receiver",
                                    "fingerprint", "wrong-lease", "short-deadline", "unmuted", "code"])
def test_scope_and_ready_evidence_cannot_be_replayed_or_retargeted(watch, change):
    manager, ticks = watch
    first, next_run = _session(), _session(2)
    _observe(manager, first)
    ticks[0] += 3
    second = next_run.owner
    if change == "nonce":
        next_run.args["controller_nonce"] = first.args["controller_nonce"]
    if change == "app":
        second.activation_bundle["deployment_digest"] = first.receipt["deployment_digest"]
        next_run.args["ready"]["deployment_digest"] = first.receipt["deployment_digest"]
    if change == "owner":
        second.activation_nonce = first.owner.activation_nonce
    if change == "missing":
        second.ready_digest = None
    if change == "replay":
        second.ready_digest = first.owner.ready_digest
    if change in ("replay", "stale"):
        next_run.args["ready"]["activation_owner_digest"] = first.args["ready"]["activation_owner_digest"]
    if change == "dead":
        second.activation.poll = lambda: 0
    if change == "namespace":
        second.netns = first.owner.netns
        next_run.args["ready"]["network"]["network_namespace"] = second.netns
    if change == "scope":
        second.cfg["run_dir"] = first.owner.cfg["run_dir"]
    if change == "trial":
        second.cfg["trial_id"] = first.owner.cfg["trial_id"]
    if change == "receiver":
        second.activation_bundle["receivers"][0]["target"]["instance_id"] = "fixture-1-0"
        for key in ("receivers", "providers", "event_consumers"):
            next_run.args["ready"][key][0]["instance_id"] = "fixture-1-0"
    if change == "fingerprint":
        second.activation_bundle["receivers"][0]["target"]["fingerprint"][-1] = "changed"
    if change == "code":
        second.activation_bundle["code_manifest_sha256"] = _hash("other")
    if change == "wrong-lease":
        second.assert_lease_current = lambda: {"address": "10.77.0.11"}
    if change == "short-deadline":
        second.deadline = ticks[0] + 289
    if change == "unmuted":
        next_run.args["ready"]["providers"][0]["output_enabled"] = True
    with pytest.raises(ValueError, match="BINDING_REJECTED"):
        _observe(manager, next_run)
    assert manager.review().state == "MANUAL_REQUIRED"
    assert "stop" not in next_run.actions  # Caller retains ownership on failed entry.


@pytest.mark.parametrize("fault", ["wrong-owner", "leftover", "cleanup", "stop", "app", "interrupted",
                                   "missing", "duplicate", "progress", "target", "backup", "catalog",
                                   "manual", "heartbeat", "timeout", "old-lease", "readback", "clock"])
def test_no_repeat_on_incomplete_cleanup_or_ambiguous_evidence(watch, fault):
    manager, ticks = watch
    session = _session(rooms=2)
    target = session.receipt["targets"][1]
    if fault == "wrong-owner":
        session.stopped["activation_owner_digest"] = _hash("other")
    if fault == "leftover":
        session.stopped["children"] = [{"role": "dbus", "pid": 100}]
    if fault == "cleanup":
        session.owner.cleanup = lambda: session.actions.append("cleanup")
    if fault == "stop":
        session.owner.stop_activation = lambda: (_ for _ in ()).throw(TimeoutError())
    if fault == "app":
        session.receipt["deployment_digest"] = _hash("other")
    if fault == "target":
        target["device_id"] = "radio-0"
    if fault == "progress":
        session.receipt["status"] = "WAITING_FOR_APPLE"
    if fault == "backup":
        target["backup_id"] = None
    if fault == "catalog":
        target["station_cleanup"] = "RETAINED"
    if fault == "manual":
        target["restore"] = "MANUAL_REQUIRED"
    if fault == "heartbeat":
        target["terminal_cause"] = "CONTROL_RENEW_REJECTED"
    if fault == "timeout":
        session.receipt["cleanup_timeout"] = True
    if fault == "old-lease":
        target["terminal_cause"] = "OWNER_LEASE_EXPIRED"
    if fault == "readback":
        target["radio_readback_verified"] = False
    if fault == "clock":
        target["since_producer_ms"]["output_released"] = 1
    if fault == "interrupted":
        with pytest.raises(KeyboardInterrupt):
            with manager.watch(session.owner, **session.args):
                raise KeyboardInterrupt
    elif fault == "missing":
        with manager.watch(session.owner, **session.args):
            pass
    elif fault == "duplicate":
        with pytest.raises(ValueError, match="ALREADY_RECORDED"):
            with manager.watch(session.owner, **session.args) as observation:
                for _ in range(2):
                    observation.record(session.receipt, returncode=0, host_stop_reason=None)
    else:
        _observe(manager, session)
    assert session.actions[-1] == "cleanup" and session.actions.count("cleanup") == 1
    ticks[0] += 60
    assert manager.review().state == "MANUAL_REQUIRED"
    with pytest.raises(ValueError):
        _observe(manager, _session(2, rooms=2))


def test_bounded_backoff_resets_only_after_a_verified_native_end(watch):
    manager, ticks = watch
    for index, wait in enumerate((6, 11, 3, 6, 11, 0), 1):
        session = _session(index)
        if index != 3:
            session.receipt["restore"] = "NO_RADIO_WRITE_ATTEMPTED"
            session.receipt["targets"][0].update(
                restore="NO_RADIO_WRITE_ATTEMPTED", trial_stage="WAITING_FOR_PRODUCER",
                producer_seen=False, radio_readback_verified=False, timed_output_released=False,
                since_producer_ms={}, backup_id=None, terminal_cause=None,
            )
        review = _observe(manager, session)
        assert review.wait_seconds == wait
        ticks[0] += wait
    assert manager.review().state == "CIRCUIT_OPEN"
    ticks[0] += 60
    with pytest.raises(ValueError):
        _observe(manager, _session(7))


def test_operator_stop_never_rearms(watch):
    manager, ticks = watch
    assert _observe(manager, _session(), reason="OPERATOR_STOP").state == "STOPPED"
    ticks[0] += 10
    with pytest.raises(ValueError):
        _observe(manager, _session(2))


def test_extra_room_with_no_producer_does_not_count_as_a_full_native_end(watch):
    manager, _ = watch
    session = _session(rooms=2)
    session.receipt["restore"] = "PER_TARGET"
    session.receipt["targets"][1].update(
        restore="NO_RADIO_WRITE_ATTEMPTED", trial_stage="WAITING_FOR_PRODUCER",
        producer_seen=False, radio_readback_verified=False, timed_output_released=False,
        since_producer_ms={}, backup_id=None, terminal_cause=None,
    )
    assert _observe(manager, session).reason == "PARTIAL_END"


@pytest.mark.parametrize("terminal,outcome", [
    ("PRODUCER_END_RECEIVED", "NATIVE_END"),
    ("APSERVER_DISCONNECTED", "DISCONNECTED"),
    ("OWNER_LEASE_EXPIRED", "UNSETTLED"),
])
def test_existing_timed_app_closes_and_restores_before_namespace_cleanup(watch, trial, rig, terminal, outcome):
    manager, _ = watch
    make, sidecar, config = trial
    with_slider = sidecar.backend_patch_sha256 == RADIO_VOLUME_PATCH_SHA256
    sidecar.slider = lambda _request: None
    app = make(current=True, trial_radio_volume=with_slider)
    session = _session(app=app)
    before = rig.raw.copy()
    exchange = app.exchange
    # The existing in-memory sidecar deliberately has a fixed fixture token.
    # Exercise the app with the nonce-bound owner instead, translating only
    # at that stub boundary.
    stub_owner = app.owner_digest
    app.owner_digest = session.args["ready"]["activation_owner_digest"]

    async def close_on_renew(request):
        assert request["owner"] == app.owner_digest
        if request["operation"] == "renew" and sidecar.phase == "RELEASED":
            sidecar.phase = "CLOSED"
            sidecar.active = False
            raise OSError("simulated terminal generation")
        reply = await exchange({**request, "owner": stub_owner})
        if sidecar.phase == "CLOSED":
            reply["output"].update(close_reason=terminal, has_silent_pull=True)
        return reply

    app.exchange = close_on_renew
    with manager.watch(session.owner, **session.args) as observation:
        receipt = asyncio.run(app.run())
        assert receipt == json.loads(config.receipt_path.read_text())
        assert rig.raw == before and rig.posts[-1][0] == "/standby"
        assert sidecar.events[-1] == "listener_close" and session.actions == ["lease"]
        assert receipt["targets"][0]["terminal_cause"] == terminal
        observation.record(receipt, returncode=0 if receipt["status"] == "FINISHED" else 1, host_stop_reason=None)
    assert manager.review().reason == outcome, (
        receipt["status"], receipt["targets"][0]["error_type"],
        receipt["targets"][0]["error_code"], receipt["targets"][0]["source_failure"],
    )
    assert session.actions == ["lease", "stop", "read", "cleanup"]
