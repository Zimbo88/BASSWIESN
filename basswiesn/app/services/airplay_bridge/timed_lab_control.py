"""Private, generation-bound control plane for the audible timed LAB.

No device command is implemented here. A separate, explicitly authorized
owner can hold a producer at silence and renew/release it after independently
verifying the radio. Neither the Apple peer nor a radio can reach this socket.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict
import json
import os
from pathlib import Path
import re
import socket
import stat
import struct
import threading
import time
from typing import Final

from .timed_provider_runtime import (
    TIMED_OUTPUT_COMMAND_MAX_NS,
    TIMED_OUTPUT_LEASE_MAX_NS,
    TimedOutputGeneration,
    TimedOutputPhase,
    TimedProviderRuntime,
)


_LIMIT: Final = 2048
_PEERCRED: Final = struct.Struct("3i")
_DIGEST = re.compile(r"[a-f0-9]{64}\Z")
DisplayReader = Callable[[str, TimedOutputGeneration], dict[str, object] | None]


class TimedLabControlError(RuntimeError):
    pass


def _wire_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _encode(value: Mapping[str, object]) -> bytes:
    packet = _wire_json(value).encode("ascii")
    if not packet or len(packet) >= _LIMIT:
        raise TimedLabControlError("control packet size")
    return packet


def _display_copy(value: object) -> dict[str, object] | None:
    """Keep the sidecar independent of the database-backed DisplayPublisher."""
    if value is None:
        return None
    if type(value) is not dict or set(value) != {
        "version", "session", "sequence", "observed_monotonic", "active", "fields",
    }:
        raise TimedLabControlError("invalid display observation")
    observation = value.copy()
    session, sequence = observation["session"], observation["sequence"]
    stamp, active, fields = observation["observed_monotonic"], observation["active"], observation["fields"]
    now = time.monotonic()
    if (
        type(observation["version"]) is not int or observation["version"] != 1
        or type(session) is not str or re.fullmatch(r"[a-f0-9]{32}", session) is None
        or type(sequence) is not int or not 1 <= sequence <= 2**53 - 1
        or type(stamp) not in (int, float) or not 0 <= stamp <= now or now - stamp >= 5
        or type(active) is not bool or type(fields) is not dict or (not active and fields)
        or not set(fields) <= {"track", "artist", "album", "genre"}
        or any(type(text) is not str or len(text) > 256 or not text.isprintable()
               for text in fields.values())
    ):
        raise TimedLabControlError("invalid display observation")
    observation["fields"] = fields.copy()
    return observation


def _fit_display(reply: dict[str, object]) -> None:
    """Bound the *escaped* JSON; never split a code point or mix batches."""
    observation = reply["display"]
    if not isinstance(observation, dict) or len(_wire_json(reply)) < _LIMIT:
        return
    fields = observation["fields"]
    for secondary in ("genre", "album"):
        if fields.get("track") or fields.get("artist"):
            fields.pop(secondary, None)
            if len(_wire_json(reply)) < _LIMIT:
                return
    # Allocate short values first. A non-BMP character takes twelve ASCII
    # bytes in JSON, so counting UTF-8 bytes would break the packet cap.
    ordered = sorted(fields.items(), key=lambda item: (len(_wire_json(item[1])), item[0]))
    fields.update(dict.fromkeys(fields, ""))
    budget = _LIMIT - 1 - len(_wire_json(reply))
    for index, (key, text) in enumerate(ordered):
        allowance = budget // (len(ordered) - index)
        if len(_wire_json(text)) - 2 > allowance:
            length = 3  # visible continuation marker
            for position, char in enumerate(text):
                length += len(_wire_json(char)) - 2
                if length > allowance:
                    text = text[:position] + "..."
                    break
        fields[key] = text
        budget -= len(_wire_json(text)) - 2
    _encode(reply)


def _require_released(runtime: TimedProviderRuntime, generation: TimedOutputGeneration) -> None:
    producer = runtime.session_readback
    output = runtime.output_readback
    expiry = output.expires_monotonic_ns
    if (
        producer.active is not True
        or type(producer.process_epoch) is not int or producer.process_epoch != generation.process_epoch
        or type(producer.session_generation) is not int or producer.session_generation != generation.session_generation
        or output.phase is not TimedOutputPhase.RELEASED or output.generation != generation
        or output.has_silent_pull is not True or output.close_reason is not None
        or type(expiry) is not int or not 0 < expiry - time.monotonic_ns() <= TIMED_OUTPUT_LEASE_MAX_NS
    ):
        raise TimedLabControlError("display session not released")


def _no_duplicates(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in items:
        if key in result:
            raise TimedLabControlError("duplicate control field")
        result[key] = value
    return result


def _receive(connection: socket.socket) -> dict[str, object]:
    packet, _, flags, _ = connection.recvmsg(_LIMIT)
    if not packet or len(packet) >= _LIMIT or flags & socket.MSG_TRUNC:
        raise TimedLabControlError("control packet size")
    result: object = json.loads(packet.decode("ascii"), object_pairs_hook=_no_duplicates)
    if not isinstance(result, dict):
        raise TimedLabControlError("control object required")
    return result


def _check_path(path: Path, uid: int) -> None:
    if (
        not path.is_absolute()
        or path.parent.resolve(strict=True) != path.parent
        or not 1 <= len(os.fsencode(path)) <= 107
    ):
        raise TimedLabControlError("invalid control path")
    directory = path.parent.lstat()
    if (not stat.S_ISDIR(directory.st_mode) or directory.st_uid != uid
            or stat.S_IMODE(directory.st_mode) != 0o700):
        raise TimedLabControlError("private control directory required")


def _peer_uid(connection: socket.socket) -> int:
    return int(_PEERCRED.unpack(connection.getsockopt(
        socket.SOL_SOCKET, socket.SO_PEERCRED, _PEERCRED.size,
    ))[1])


class TimedLabControl:
    def __init__(self, path: Path, *, owner_digest: str, deployment_digest: str, uid: int,
                 runtimes: Mapping[str, TimedProviderRuntime], display_reader: DisplayReader | None = None) -> None:
        if not _DIGEST.fullmatch(owner_digest) or not runtimes:
            raise TimedLabControlError("unbound control owner")
        if not isinstance(deployment_digest, str) or not _DIGEST.fullmatch(deployment_digest):
            raise TimedLabControlError("invalid deployment digest")
        self.path = path
        self.uid = uid
        self.owner_digest = owner_digest
        self.deployment_digest = deployment_digest
        self.runtimes = dict(runtimes)
        self._display_reader = display_reader
        self._stop = threading.Event()
        self._listener: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._inode: tuple[int, int] | None = None

    def dispatch(self, request: Mapping[str, object]) -> dict[str, object]:
        operation = request.get("operation")
        instance = request.get("instance")
        fields = {"owner", "instance", "operation", "deployment_digest"}
        if (request.get("owner") != self.owner_digest or not isinstance(instance, str)
                or instance not in self.runtimes):
            raise TimedLabControlError("control ownership mismatch")
        if request.get("deployment_digest") != self.deployment_digest:
            raise TimedLabControlError("control deployment mismatch")
        runtime = self.runtimes[instance]
        if operation in ("volume", "volume_resume", "volume_feedback"):
            epoch, seq = request.get("epoch"), request.get("generation")
            required = fields | {"epoch", "generation"}
            deadline = request.get("not_after_monotonic_ns")
            sequence = request.get("sequence")
            if operation in ("volume_resume", "volume_feedback"):
                required |= {"sequence", "not_after_monotonic_ns"}
                if (type(sequence) is not int or not 1 <= sequence < 1 << 64
                        or type(deadline) is not int or not 0 < deadline < 1 << 64
                        or deadline > time.monotonic_ns() + TIMED_OUTPUT_COMMAND_MAX_NS):
                    raise TimedLabControlError("invalid volume command")
                if operation == "volume_feedback":
                    required.add("level")
                elif deadline <= time.monotonic_ns():
                    raise TimedLabControlError("invalid volume release")
            if (set(request) != required or type(epoch) is not int or type(seq) is not int
                    or not 0 <= epoch < 1 << 64 or not 0 <= seq < 1 << 64):
                raise TimedLabControlError("invalid volume generation")
            generation = TimedOutputGeneration(epoch, seq)
            _require_released(runtime, generation)
            if operation == "volume_feedback":
                level = request["level"]
                if (type(level) is not int or not 1 <= level <= 100
                        or type(sequence) is not int or type(deadline) is not int):
                    raise TimedLabControlError("invalid volume feedback")
                queued = runtime.queue_volume_feedback(
                    generation, sequence=sequence, level=level, not_after_monotonic_ns=deadline,
                )
                _require_released(runtime, generation)
                return {"status": "OK", "deployment_digest": self.deployment_digest,
                        "instance": instance, "epoch": epoch, "generation": seq, "queued": queued}
            sample = runtime.volume_observation(
                generation, resume_sequence=sequence if type(sequence) is int else None,
                not_after_monotonic_ns=deadline if type(deadline) is int else None,
            )
            _require_released(runtime, generation)
            return {"status": "OK", "deployment_digest": self.deployment_digest,
                    "instance": instance, "epoch": epoch, "generation": seq, "volume": sample}
        if operation == "display":
            epoch, seq = request.get("epoch"), request.get("generation")
            if (set(request) != fields | {"epoch", "generation"}
                    or type(epoch) is not int or type(seq) is not int
                    or not 0 <= epoch < 1 << 64 or not 0 <= seq < 1 << 64):
                raise TimedLabControlError("invalid display generation")
            generation = TimedOutputGeneration(epoch, seq)
            _require_released(runtime, generation)
            try:
                observation = self._display_reader(instance, generation) if self._display_reader is not None else None
            except Exception:
                # Do not log, return or persist raw provider exceptions.
                raise TimedLabControlError("display reader unavailable") from None
            reply: dict[str, object] = {
                "status": "OK", "deployment_digest": self.deployment_digest,
                "instance": instance, "epoch": epoch, "generation": seq,
                "display": _display_copy(observation),
            }
            _fit_display(reply)
            _require_released(runtime, generation)
            return reply
        if operation in ("hold", "release", "renew"):
            if set(request) != fields | {"epoch", "generation", "not_after_monotonic_ns"}:
                raise TimedLabControlError("control generation required")
            epoch, seq, deadline = request["epoch"], request["generation"], request["not_after_monotonic_ns"]
            if type(epoch) is not int or type(seq) is not int:
                raise TimedLabControlError("control generation type")
            now = time.monotonic_ns()
            if type(deadline) is not int or not now < deadline <= now + TIMED_OUTPUT_COMMAND_MAX_NS:
                raise TimedLabControlError("control deadline rejected")
            generation = TimedOutputGeneration(epoch, seq)
            match operation:
                case "hold":
                    runtime.hold_output(generation, not_after_monotonic_ns=deadline)
                case "release":
                    runtime.release_output(generation, not_after_monotonic_ns=deadline)
                case "renew":
                    runtime.renew_output(generation, not_after_monotonic_ns=deadline)
        elif set(request) == fields and operation == "close":
            runtime.close_output()
        elif set(request) != fields or operation != "status":
            raise TimedLabControlError("control operation rejected")
        output = asdict(runtime.output_readback)
        # Leave pre-audio and older control replies byte-shape compatible.
        if not output.get("startup_pcm_frames"):
            output.pop("startup_pcm_band", None)
            output.pop("startup_pcm_frames", None)
        for field in ("first_pcm_sent_ms", "first_signal_sent_ms", "provider_failure"):
            if output.get(field) is None:
                output.pop(field, None)
        return {"status": "OK", "deployment_digest": self.deployment_digest,
                "output": output,
                "producer": asdict(runtime.session_readback)}

    def start(self) -> None:
        _check_path(self.path, self.uid)
        if self._listener is not None or self._stop.is_set():
            raise TimedLabControlError("control owner is one-use")
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        try:
            listener.bind(str(self.path))
            bound = self.path.lstat()
            self._inode = (bound.st_dev, bound.st_ino)
            os.chmod(self.path, 0o600)
            listener.listen(4)
            listener.settimeout(0.25)
            self._listener = listener
            self._thread = threading.Thread(target=self._serve, daemon=True)
            self._thread.start()
        except BaseException:
            listener.close()
            self.stop()
            raise

    def _serve(self) -> None:
        listener = self._listener
        if listener is None:
            return
        while not self._stop.is_set():
            try:
                connection, _ = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with connection:
                connection.settimeout(0.15)
                try:
                    if _peer_uid(connection) != self.uid:
                        continue
                    response = self.dispatch(_receive(connection))
                    connection.sendall(_encode(response))
                except (ValueError, RuntimeError, OSError):
                    try:
                        connection.sendall(_encode({
                            "status": "REJECTED", "deployment_digest": self.deployment_digest,
                        }))
                    except OSError:
                        pass

    def stop(self) -> None:
        self._stop.set()
        if self._listener is not None:
            self._listener.close()
        if self._thread is not None:
            self._thread.join(timeout=1)
        for runtime in self.runtimes.values():
            runtime.close_output()
        try:
            node = self.path.lstat()
        except FileNotFoundError:
            return
        if stat.S_ISSOCK(node.st_mode) and self._inode == (node.st_dev, node.st_ino):
            self.path.unlink()


def timed_control_request(path: Path, *, uid: int, deployment_digest: str,
                          request: Mapping[str, object]) -> dict[str, object]:
    if not isinstance(deployment_digest, str) or not _DIGEST.fullmatch(deployment_digest):
        raise TimedLabControlError("invalid deployment digest")
    if "deployment_digest" in request:
        raise TimedLabControlError("deployment envelope field is reserved")
    _check_path(path, uid)
    node = path.lstat()
    if (not stat.S_ISSOCK(node.st_mode) or node.st_uid != uid
            or stat.S_IMODE(node.st_mode) != 0o600):
        raise TimedLabControlError("private control socket required")
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as connection:
        connection.settimeout(0.5)
        connection.connect(str(path))
        if _peer_uid(connection) != uid:
            raise TimedLabControlError("control peer mismatch")
        connection.sendall(_encode({**request, "deployment_digest": deployment_digest}))
        response = _receive(connection)
    if response.get("deployment_digest") != deployment_digest:
        raise TimedLabControlError("control deployment mismatch")
    if response.get("status") != "OK":
        raise TimedLabControlError("control request rejected")
    operation = request.get("operation")
    if operation in ("display", "volume", "volume_resume", "volume_feedback"):
        key_name = "display" if operation == "display" else "queued" if operation == "volume_feedback" else "volume"
        if (set(response) != {"status", "deployment_digest", "instance", "epoch", "generation", key_name}
                or response["instance"] != request.get("instance")
                or any(type(response[key]) is not int or response[key] != request.get(key)
                       for key in ("epoch", "generation"))):
            raise TimedLabControlError(f"{key_name} acknowledgement mismatch")
        if key_name == "display":
            response["display"] = _display_copy(response["display"])
        elif key_name == "queued" and type(response["queued"]) is not bool:
            raise TimedLabControlError("invalid volume feedback acknowledgement")
    return response
