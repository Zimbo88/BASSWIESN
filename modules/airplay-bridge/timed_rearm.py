"""Passive LAB supervision between explicitly armed, one-use timed sessions.

No launcher, privileged setup, radio transport, control writer or background
loop lives here. The caller already owns a guarded namespace. Once watch()
has yielded, it takes responsibility for stopping and checking that owner.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
import math
import re
import secrets
from threading import Lock
import time
from typing import Any

from timed_namespace import TimedNamespaceOwner, _validate_runtime_receipt, validate_activation_targets


_RESTORED = {"CAPTURED_STATE_RESTORED", "CAPTURED_SOURCE_RESTORED_OPERATOR_VOLUME_PRESERVED"}
_DELETED = "DELETED_EXACT_OWNED_ROW"
_MILESTONES = ("held", "radio_prepared", "silent_pull_verified", "radio_readback_verified", "output_released")
_DISCONNECTS = {"APSERVER_DISCONNECTED", "APSERVER_PULL_TIMEOUT", "APSERVER_SEND_TIMEOUT",
                "PRODUCER_GENERATION_ENDED"}
_HEARTBEAT_FAILED = "AIRPLAY_TIMED_OWNER_HEARTBEAT_FAILED"
_MAX_SESSIONS = 32


def _digest(value: object) -> bytes:
    return sha256(json.dumps(value, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()).digest()


@dataclass(frozen=True, repr=False)
class TrialSeal:
    """Keep the original target selection pinned across a foreground series."""

    nonce: str
    content: bytes
    tag: str
    targets: bytes

    def check(self, data: bytes) -> None:
        if sha256(data).digest() != self.content:
            raise ValueError("TIMED_SCOPE_REPLACED")

    def check_bundle(self, bundle: Mapping[str, Any]) -> None:
        # A self-consistent runtime can still describe a different trial.
        rows = bundle["receivers"]
        actual = {row["target"]["device_id"]: [row["target"]["fingerprint"],
                                               row["target"]["provider_port"]] for row in rows}
        if (len(actual) != len(rows)
                or _digest([bundle["code_manifest_sha256"], actual]) != self.targets
                or any(not row["receiver"]["name"].endswith(" Test " + self.tag) for row in rows)):
            raise ValueError("TIMED_SCOPE_BUNDLE_MISMATCH")


class SeriesInventory:
    """Reject changed targets and recycled inputs before DHCP or a level probe."""

    def __init__(self) -> None:
        self._selection: bytes | None = None
        self._used: set[bytes] = set()

    def add(self, cfg: Mapping[str, Any], data: bytes) -> TrialSeal:
        def unique(rows: list[tuple[str, Any]]) -> dict[str, Any]:
            if len(dict(rows)) != len(rows):
                raise ValueError("TIMED_DUPLICATE_SCOPE_FIELD")
            return dict(rows)

        raw = json.loads(data, object_pairs_hook=unique)
        pilot = raw["pilot"]
        nonce = pilot.pop("controller_nonce")
        if (not re.fullmatch("[a-f0-9]{32}", nonce) or cfg["lifetime_seconds"] < 360
                or raw["lan"] != cfg["network"] or pilot["listen_host"] != cfg["host_ip"]
                or not 1 <= len(raw["receivers"]) <= 2):
            raise ValueError("TIMED_SERIES_BINDING_REQUIRED")
        tag = sha256(b"BASSWIESN-AP2-LAB-LABEL\0" + bytes.fromhex(nonce)).hexdigest()[:6]
        one_use = [cfg["trial_id"], cfg["run_dir"], nonce, tag]
        for item in raw["receivers"].values():
            seed = item.pop("identity_seed")
            label, marker, suffix = item["display_name"].rpartition(" Test ")
            if (not marker or not label or suffix != tag or not re.fullmatch("[a-f0-9]{64}", seed)):
                raise ValueError("TIMED_FRESH_RECEIVER_REQUIRED")
            item["display_name"] = label
            one_use.append(seed)
        fresh = {_digest(value) for value in one_use}
        if len(fresh) != len(one_use) or fresh & self._used:
            raise ValueError("TIMED_ONE_USE_SCOPE_REQUIRED")
        stable = {k: v for k, v in cfg.items() if k not in ("trial_id", "run_dir")}
        selection = _digest([stable, raw])
        if self._selection is not None and selection != self._selection:
            raise ValueError("TIMED_INVENTORY_CHANGED")
        devices = pilot["devices"]
        expected = {d["device_id"]: [d["fingerprint"], raw["receivers"][d["device_id"]]["pcm_port"]]
                    for d in devices}
        if (len(expected) != len(devices) or set(expected) != set(raw["receivers"])
                or any(cfg["provider_ports"][d["ip_address"]] != [expected[d["device_id"]][1]]
                       for d in devices)):
            raise ValueError("TIMED_SERIES_BINDING_REQUIRED")
        targets = _digest([raw["code_manifest_sha256"], expected])
        self._selection = selection
        self._used.update(fresh)
        return TrialSeal(nonce, sha256(data).digest(), tag, targets)


@dataclass(frozen=True)
class Review:
    """Redacted state only. No result here is permission to send a command."""

    state: str
    reason: str
    attempts: int
    wait_seconds: int = 0


@dataclass(frozen=True, repr=False)
class _Binding:
    deployment: str
    runtime_owner: str
    namespace: str
    bundle_digest: bytes
    targets: frozenset[str]


def _room_outcome(room: Mapping[str, Any]) -> str:
    if room["station_cleanup"] != _DELETED:
        return "UNSETTLED"
    ok = room["error_type"] is None and room["error_code"] is None and room["source_failure"] is None
    if room["producer_seen"] is False:
        if (ok and room["trial_stage"] == "WAITING_FOR_PRODUCER" and room["terminal_cause"] is None
                and room["restore"] == "NO_RADIO_WRITE_ATTEMPTED" and room["backup_id"] is None
                and room["radio_readback_verified"] is False and room["timed_output_released"] is False
                and room["since_producer_ms"] == {}):
            return "IDLE"
        return "UNSETTLED"
    if (room["producer_seen"] is not True or room["radio_readback_verified"] is not True
            or room["timed_output_released"] is not True or room["trial_stage"] != "STREAMING"
            or type(room["backup_id"]) is not int or room["backup_id"] < 1
            or room["restore"] not in _RESTORED):
        return "UNSETTLED"
    previous = 0
    for key in _MILESTONES:
        tick = room["since_producer_ms"][key]
        if type(tick) is not int or not previous <= tick <= 600_000:
            return "UNSETTLED"
        previous = tick
    # Only the existing owner can attest a closed, matching generation.
    # Silence, an expired grant or a generic transport failure is not END.
    if ok and room["terminal_cause"] == "PRODUCER_END_RECEIVED":
        return "END"
    if (room["terminal_cause"] in _DISCONNECTS and room["error_type"] == "TimedLabOwnerError"
            and room["error_code"] == _HEARTBEAT_FAILED
            and room["source_failure"] == {"error_type": "CancelledError", "error_code": _HEARTBEAT_FAILED}):
        return "DISCONNECTED"
    return "UNSETTLED"


def _outcome(binding: _Binding, receipt: Mapping[str, Any], code: int, stop_reason: str | None) -> str:
    if (type(receipt["version"]) is not int or receipt["version"] != 1
            or receipt["mode"] != "TIMED_LAB" or receipt["hardware_validation"] != "MANUAL_REQUIRED"
            or receipt["deployment_digest"] != binding.deployment or "error_type" in receipt
            or receipt.get("cleanup_timeout", False) is not False or type(code) is not int
            or receipt["station_cleanup"] != _DELETED):
        return "UNSETTLED"
    rows = receipt["targets"]
    if (not isinstance(rows, list) or len(rows) != len(binding.targets)
            or {row["device_id"] for row in rows} != binding.targets):
        return "UNSETTLED"
    restores = {row["restore"] for row in rows}
    if (not restores <= _RESTORED | {"NO_RADIO_WRITE_ATTEMPTED"}
            or receipt["restore"] != (next(iter(restores)) if len(restores) == 1 else "PER_TARGET")
            or any(row["station_cleanup"] != _DELETED for row in rows)):
        return "UNSETTLED"
    finished = code == 0 and receipt["status"] == "FINISHED"
    if stop_reason is not None or "stop_reason" in receipt:
        if (finished and stop_reason in (None, "OPERATOR_STOP", "ROLLBACK_WINDOW_REACHED")
                and receipt.get("stop_reason") in (None, "STOP_REQUESTED", "LIFETIME_EXPIRED")):
            return "STOPPED"
        return "UNSETTLED"
    outcomes = {_room_outcome(row) for row in rows}
    if finished and outcomes <= {"END", "IDLE"}:
        if len(outcomes) == 2:
            return "PARTIAL_END"
        return "NATIVE_END" if "END" in outcomes else "NO_PRODUCER"
    if (code == 1 and receipt["status"] == "FAILED" and "DISCONNECTED" in outcomes
            and outcomes <= {"END", "IDLE", "DISCONNECTED"}):
        return "DISCONNECTED"
    return "UNSETTLED"


class Observation:
    """Accept the final private receipt exactly once, never a progress event."""

    def __init__(self, binding: _Binding) -> None:
        self._binding = binding
        self._recorded = False
        self._reason = "UNSETTLED"
        self.retired = False

    def record(self, receipt: Mapping[str, Any], *, returncode: int, host_stop_reason: str | None) -> None:
        self._reason = "UNSETTLED"
        if self._recorded:
            raise ValueError("TIMED_FINAL_RESULT_ALREADY_RECORDED")
        self._recorded = True
        try:
            self._reason = _outcome(self._binding, receipt, returncode, host_stop_reason)
        except (AttributeError, KeyError, TypeError, ValueError):
            pass  # Stay closed. Never surface identifiers or untrusted values.


class TimedRearmSupervisor:
    """One foreground review series. No saved consent across attempts or restarts."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic,
                 jitter: Callable[[int], int] = secrets.randbelow) -> None:
        self._clock = clock
        self._jitter = jitter
        self._single = Lock()
        self._inventory: bytes | None = None
        self._used: set[bytes] = set()
        self._attempts = 0
        self._faults = 0
        self._not_before = 0.0
        self._state = "AWAITING_CONFIRMATION"
        self._reason = "INITIAL"

    def review(self) -> Review:
        if self._state == "COOLDOWN":
            remaining = math.ceil(self._not_before - self._clock())
            if remaining > 0:
                return Review("COOLDOWN", self._reason, self._attempts, remaining)
            return Review("AWAITING_CONFIRMATION", self._reason, self._attempts)
        return Review(self._state, self._reason, self._attempts)

    def _bind(self, owner: TimedNamespaceOwner, ready: Mapping[str, Any], nonce: str) -> _Binding:
        bundle, netns, cfg = owner.activation_bundle, owner.netns, owner.cfg
        if (bundle is None or netns is None or owner.activation_mode != "guarded-output"
                or owner.activation is None or owner.activation.poll() is not None
                or owner.activation_nonce is None or not re.fullmatch("[a-f0-9]{32}", owner.activation_nonce)
                or not cfg["provider_ports"] or not re.fullmatch("[a-f0-9]{32}", nonce)
                or not re.fullmatch("[a-f0-9]{64}", bundle["deployment_digest"])):
            raise ValueError("TIMED_GUARDED_RUNTIME_REQUIRED")
        lease = owner.assert_lease_current()
        validate_activation_targets(bundle, cfg, lease["address"])
        if owner.ready_digest is None or not re.fullmatch("[a-f0-9]{64}", owner.ready_digest):
            raise ValueError("TIMED_READY_OWNER_REQUIRED")
        runtime = _validate_runtime_receipt(ready, bundle, netns, state="READY", owner_digest=owner.ready_digest)
        if owner.deadline is None or not 290 <= owner.deadline - self._clock() <= 600:
            raise ValueError("TIMED_RESTORE_WINDOW_REQUIRED")
        targets = [row["target"] for row in bundle["receivers"]]
        ids = frozenset(target["device_id"] for target in targets)
        if len(ids) != len(targets) or any(
            not isinstance(target["fingerprint"], list) or len(target["fingerprint"]) != 5
            or target["fingerprint"][:2] != [target["device_id"], target["radio_ip"]]
            or not all(isinstance(part, str) for part in target["fingerprint"]) for target in targets
        ):
            raise ValueError("TIMED_TARGET_BINDING_REQUIRED")
        # A new DHCP address is legitimate; target, code, protection and
        # firewall changes require a separate inventory review instead.
        inventory = _digest([bundle["code_manifest_sha256"], cfg["image_id"], cfg["network"],
                             cfg["host_ip"], cfg["protected_ips"], cfg["radio_ips"], cfg["provider_ports"],
                             [target["fingerprint"] for target in targets]])
        if self._inventory is not None and inventory != self._inventory:
            raise ValueError("TIMED_INVENTORY_CHANGED")
        fresh = {_digest(value) for value in (cfg["trial_id"], cfg["run_dir"], nonce, owner.activation_nonce, runtime,
                                              netns, bundle["deployment_digest"])}
        fresh.update(_digest(target["instance_id"]) for target in targets)
        if len(fresh) != 7 + len(targets) or fresh & self._used:
            raise ValueError("TIMED_ONE_USE_SCOPE_REQUIRED")
        self._used.update(fresh)
        self._inventory = inventory
        return _Binding(bundle["deployment_digest"], runtime, netns, _digest(bundle), ids)

    @staticmethod
    def _retire(owner: TimedNamespaceOwner, bound: _Binding) -> bool:
        checked = False
        try:
            if owner.stop_activation() is True:
                stopped = owner.runtime_receipt()
                bundle = owner.activation_bundle
                if (stopped is not None and bundle is not None and owner.netns == bound.namespace
                        and _digest(bundle) == bound.bundle_digest):
                    _validate_runtime_receipt(stopped, bundle, bound.namespace, state="STOPPED",
                                              owner_digest=bound.runtime_owner)
                    checked = True
        except Exception:
            checked = False
        finally:
            try:
                clean = owner.cleanup() is True
            except Exception:
                clean = False
        return checked and clean

    def _settle(self, reason: str) -> None:
        self._reason = reason
        if reason == "UNSETTLED":
            self._state = "MANUAL_REQUIRED"
        elif reason == "STOPPED" or self._attempts >= _MAX_SESSIONS:
            self._state = "STOPPED"
        else:
            self._faults = 0 if reason == "NATIVE_END" else self._faults + 1
            if self._faults >= 3:
                self._state = "CIRCUIT_OPEN"
                return
            delay = 2 if not self._faults else 5 * 2 ** (self._faults - 1)
            self._not_before = self._clock() + delay + self._jitter(1000) / 1000
            self._state = "COOLDOWN"

    @contextmanager
    def watch(self, owner: TimedNamespaceOwner, *, ready: Mapping[str, Any],
              controller_nonce: str, confirm: str) -> Iterator[Observation]:
        """Caller owns cleanup on failed entry. After yield we own cleanup, even on exceptions."""
        if confirm != "EXPLICIT_TIMED_RADIO_TRIAL" or not self._single.acquire(blocking=False):
            raise ValueError("TIMED_CONFIRMATION_OR_EXCLUSIVE_OWNER_REQUIRED")
        try:
            if self.review().state != "AWAITING_CONFIRMATION":
                raise ValueError("TIMED_REARM_NOT_AVAILABLE")
            try:
                bound = self._bind(owner, ready, controller_nonce)
            except Exception:
                self._settle("UNSETTLED")
                raise ValueError("TIMED_REARM_BINDING_REJECTED") from None
            self._attempts += 1
            self._state, self._reason = "ACTIVE", "OBSERVING"
            observation = Observation(bound)
            outcome = "UNSETTLED"
            try:
                yield observation
                outcome = observation._reason
            finally:
                observation.retired = self._retire(owner, bound)
                if not observation.retired:
                    outcome = "UNSETTLED"
                self._settle(outcome)
        finally:
            self._single.release()
