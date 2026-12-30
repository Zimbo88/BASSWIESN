"""Deterministic, fail-closed manifest for the timed AirPlay LAB Python code.

This module is deliberately self-contained and imports only the Python
standard library.  It never imports code from the directory being verified,
starts a process, opens a network socket or contacts a radio.  The caller must
provide an explicit allowlist; directory discovery is intentionally absent.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
from typing import Final


SCHEMA_VERSION: Final[int] = 1
BUNDLE_KIND: Final[str] = "BASSWIESN_TIMED_AIRPLAY_PYTHON_BUNDLE"
BUNDLE_STATUS: Final[str] = "LAB_NOT_HARDWARE_VALIDATED"
MAX_MANIFEST_BYTES: Final[int] = 262_144
MAX_SOURCE_BYTES: Final[int] = 16 * 1024 * 1024
MAX_TOTAL_SOURCE_BYTES: Final[int] = 64 * 1024 * 1024
_HEX_SHA256 = re.compile(r"[a-f0-9]{64}\Z")


# This is the reviewed import closure of tools/run_timed_airplay_runtime.py.
# It is an allowlist, not a glob: adding a file requires a code review and a
# new manifest.  Package initialisers are included because the staged sidecar
# must also be importable under ``python -S`` without the BASSWIESN image.
DEFAULT_TIMED_RUNTIME_CODE_FILES: Final[tuple[str, ...]] = (
    "basswiesn/__init__.py",
    "basswiesn/app/__init__.py",
    "basswiesn/app/services/airplay_bridge/__init__.py",
    "basswiesn/app/services/airplay_bridge/lifecycle.py",
    "basswiesn/app/services/airplay_bridge/metadata.py",
    "basswiesn/app/services/airplay_bridge/metadata_wire.py",
    "basswiesn/app/services/airplay_bridge/multi_instance_topology.py",
    "basswiesn/app/services/airplay_bridge/planning.py",
    "basswiesn/app/services/airplay_bridge/runtime_code_bundle.py",
    "basswiesn/app/services/airplay_bridge/runtime_contract.py",
    "basswiesn/app/services/airplay_bridge/shairport_runtime_config.py",
    "basswiesn/app/services/airplay_bridge/timed_lab_control.py",
    "basswiesn/app/services/airplay_bridge/timed_provider.py",
    "basswiesn/app/services/airplay_bridge/timed_provider_contract.py",
    "basswiesn/app/services/airplay_bridge/timed_provider_plan.py",
    "basswiesn/app/services/airplay_bridge/timed_provider_runtime.py",
    "basswiesn/app/services/airplay_bridge/timed_receiver_events.py",
    "basswiesn/app/services/airplay_bridge/timed_runtime_bundle.py",
    "basswiesn/app/services/airplay_bridge/timed_runtime_interface.py",
    "basswiesn/app/services/airplay_bridge/timed_runtime_linux.py",
    "basswiesn/app/services/airplay_bridge/timed_runtime_supervisor.py",
    "basswiesn/app/services/display_composition.py",
    "basswiesn/app/services/metadata_engine.py",
    "tools/run_timed_airplay_runtime.py",
)


class RuntimeCodeBundleError(ValueError):
    """The staged Python bundle could not prove its reviewed identity."""


@dataclass(frozen=True, order=True)
class RuntimeCodeFile:
    """One exact regular file in the reviewed sidecar source closure."""

    path: str
    size: int
    sha256: str

    def as_mapping(self) -> dict[str, object]:
        return {"path": self.path, "sha256": self.sha256, "size": self.size}


@dataclass(frozen=True)
class RuntimeCodeManifest:
    """Canonical manifest plus its content digest.

    ``manifest_sha256`` covers the payload without the digest field.
    ``document_sha256`` covers the exact canonical serialized file bytes and
    is the value bound into ``TimedRuntimeLaunchSpec.code_manifest_sha256``.
    """

    files: tuple[RuntimeCodeFile, ...]
    manifest_sha256: str
    schema: int = SCHEMA_VERSION
    kind: str = BUNDLE_KIND
    status: str = BUNDLE_STATUS

    def payload(self) -> dict[str, object]:
        return {
            "files": [item.as_mapping() for item in self.files],
            "kind": self.kind,
            "schema": self.schema,
            "status": self.status,
        }

    def as_mapping(self) -> dict[str, object]:
        return {**self.payload(), "manifest_sha256": self.manifest_sha256}

    def canonical_bytes(self) -> bytes:
        """Return the only accepted on-disk representation."""

        return _canonical_json(self.as_mapping()) + b"\n"

    @property
    def document_sha256(self) -> str:
        return sha256(self.canonical_bytes()).hexdigest()


def build_runtime_code_manifest(
    root: Path,
    *,
    allowlist: Sequence[str] = DEFAULT_TIMED_RUNTIME_CODE_FILES,
    required_owner_uid: int | None = None,
) -> RuntimeCodeManifest:
    """Hash exactly ``allowlist`` below ``root`` without importing it."""

    root = _secure_root(root, required_owner_uid=required_owner_uid)
    paths = _normalize_allowlist(allowlist)
    entries: list[RuntimeCodeFile] = []
    total_size = 0
    for relative in paths:
        data = _read_secure_regular(
            root / relative,
            root=root,
            required_owner_uid=required_owner_uid,
            maximum_bytes=MAX_SOURCE_BYTES,
        )
        total_size += len(data)
        if total_size > MAX_TOTAL_SOURCE_BYTES:
            raise RuntimeCodeBundleError("timed runtime source bundle is excessive")
        entries.append(
            RuntimeCodeFile(
                path=relative,
                size=len(data),
                sha256=sha256(data).hexdigest(),
            )
        )
    payload: dict[str, object] = {
        "files": [item.as_mapping() for item in entries],
        "kind": BUNDLE_KIND,
        "schema": SCHEMA_VERSION,
        "status": BUNDLE_STATUS,
    }
    return RuntimeCodeManifest(
        files=tuple(entries),
        manifest_sha256=sha256(_canonical_json(payload)).hexdigest(),
    )


def load_and_verify_runtime_code_manifest(
    root: Path,
    manifest_path: Path,
    *,
    allowlist: Sequence[str] = DEFAULT_TIMED_RUNTIME_CODE_FILES,
    expected_document_sha256: str | None = None,
    required_owner_uid: int | None = None,
) -> RuntimeCodeManifest:
    """Parse a canonical manifest and read back every allowlisted source file."""

    if expected_document_sha256 is not None and _HEX_SHA256.fullmatch(
        expected_document_sha256
    ) is None:
        raise RuntimeCodeBundleError("expected code-manifest digest is invalid")
    manifest_data = _read_secure_regular(
        manifest_path,
        required_owner_uid=required_owner_uid,
        maximum_bytes=MAX_MANIFEST_BYTES,
    )
    document_digest = sha256(manifest_data).hexdigest()
    if (
        expected_document_sha256 is not None
        and document_digest != expected_document_sha256
    ):
        raise RuntimeCodeBundleError("timed runtime code-manifest hash mismatch")
    manifest = _decode_manifest(manifest_data, allowlist=allowlist)
    expected = build_runtime_code_manifest(
        root,
        allowlist=allowlist,
        required_owner_uid=required_owner_uid,
    )
    if manifest != expected:
        raise RuntimeCodeBundleError("timed runtime source bundle changed")
    return manifest


def write_runtime_code_manifest(path: Path, manifest: RuntimeCodeManifest) -> None:
    """Create, fsync and never replace one canonical manifest file."""

    if not path.is_absolute() or path == Path("/") or ".." in path.parts:
        raise RuntimeCodeBundleError("code-manifest output path is unsafe")
    parent = path.parent
    try:
        parent_info = parent.lstat()
    except OSError as exc:
        raise RuntimeCodeBundleError("code-manifest parent is unavailable") from exc
    if (
        not stat.S_ISDIR(parent_info.st_mode)
        or stat.S_ISLNK(parent_info.st_mode)
        or parent.resolve(strict=True) != parent
        or parent_info.st_mode & stat.S_IWOTH
    ):
        raise RuntimeCodeBundleError("code-manifest parent is unsafe")
    data = manifest.canonical_bytes()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_CLOEXEC", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags, 0o644)
    except OSError as exc:
        raise RuntimeCodeBundleError("code manifest already exists or is unavailable") from exc
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        try:
            path.unlink()
        except OSError:
            pass
        raise


def _decode_manifest(
    data: bytes,
    *,
    allowlist: Sequence[str],
) -> RuntimeCodeManifest:
    try:
        text = data.decode("utf-8")
        raw = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_pairs,
            parse_constant=_reject_json_constant,
        )
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeCodeBundleError("timed runtime code manifest is unreadable") from exc
    expected_fields = {"files", "kind", "manifest_sha256", "schema", "status"}
    if not isinstance(raw, dict) or set(raw) != expected_fields:
        raise RuntimeCodeBundleError("timed runtime code-manifest schema mismatch")
    if (
        raw["schema"] != SCHEMA_VERSION
        or type(raw["schema"]) is not int
        or raw["kind"] != BUNDLE_KIND
        or raw["status"] != BUNDLE_STATUS
        or not isinstance(raw["manifest_sha256"], str)
        or _HEX_SHA256.fullmatch(raw["manifest_sha256"]) is None
        or not isinstance(raw["files"], list)
    ):
        raise RuntimeCodeBundleError("timed runtime code-manifest contract mismatch")
    expected_paths = _normalize_allowlist(allowlist)
    entries: list[RuntimeCodeFile] = []
    for item in raw["files"]:
        if not isinstance(item, dict) or set(item) != {"path", "sha256", "size"}:
            raise RuntimeCodeBundleError("timed runtime code-manifest entry is invalid")
        path = item["path"]
        size = item["size"]
        digest = item["sha256"]
        if (
            not isinstance(path, str)
            or type(size) is not int
            or not 0 <= size <= MAX_SOURCE_BYTES
            or not isinstance(digest, str)
            or _HEX_SHA256.fullmatch(digest) is None
        ):
            raise RuntimeCodeBundleError("timed runtime code-manifest entry is invalid")
        entries.append(RuntimeCodeFile(path=path, size=size, sha256=digest))
    if tuple(item.path for item in entries) != expected_paths:
        raise RuntimeCodeBundleError("timed runtime code-manifest file set changed")
    payload: dict[str, object] = {
        "files": [item.as_mapping() for item in entries],
        "kind": BUNDLE_KIND,
        "schema": SCHEMA_VERSION,
        "status": BUNDLE_STATUS,
    }
    inner_digest = sha256(_canonical_json(payload)).hexdigest()
    if raw["manifest_sha256"] != inner_digest:
        raise RuntimeCodeBundleError("timed runtime manifest content hash mismatch")
    manifest = RuntimeCodeManifest(
        files=tuple(entries),
        manifest_sha256=inner_digest,
    )
    if manifest.canonical_bytes() != data:
        raise RuntimeCodeBundleError("timed runtime code manifest is not canonical")
    return manifest


def _normalize_allowlist(allowlist: Sequence[str]) -> tuple[str, ...]:
    normalized: list[str] = []
    seen: set[str] = set()
    for value in allowlist:
        if not isinstance(value, str):
            raise RuntimeCodeBundleError("runtime source allowlist path is not a string")
        if not value or "\x00" in value or "\\" in value:
            raise RuntimeCodeBundleError("runtime source allowlist path is unsafe")
        pure = PurePosixPath(value)
        if (
            pure.is_absolute()
            or pure == PurePosixPath(".")
            or ".." in pure.parts
            or pure.as_posix() != value
        ):
            raise RuntimeCodeBundleError("runtime source allowlist path is unsafe")
        if value in seen:
            raise RuntimeCodeBundleError("runtime source allowlist path is duplicated")
        seen.add(value)
        normalized.append(value)
    if not normalized:
        raise RuntimeCodeBundleError("runtime source allowlist is empty")
    return tuple(sorted(normalized))


def _secure_root(root: Path, *, required_owner_uid: int | None) -> Path:
    if not root.is_absolute() or root == Path("/") or ".." in root.parts:
        raise RuntimeCodeBundleError("runtime code root is unsafe")
    try:
        info = root.lstat()
        resolved = root.resolve(strict=True)
    except OSError as exc:
        raise RuntimeCodeBundleError("runtime code root is unavailable") from exc
    if (
        not stat.S_ISDIR(info.st_mode)
        or stat.S_ISLNK(info.st_mode)
        or resolved != root
        or _unsafe_write_mode(info.st_mode, required_owner_uid)
        or (required_owner_uid is not None and info.st_uid != required_owner_uid)
    ):
        raise RuntimeCodeBundleError("runtime code root permissions are unsafe")
    return resolved


def _read_secure_regular(
    path: Path,
    *,
    root: Path | None = None,
    required_owner_uid: int | None,
    maximum_bytes: int,
) -> bytes:
    if not path.is_absolute() or ".." in path.parts:
        raise RuntimeCodeBundleError("runtime code file path is unsafe")
    try:
        lexical = path
        resolved = path.resolve(strict=True)
        before = path.lstat()
    except OSError as exc:
        raise RuntimeCodeBundleError("runtime code file is missing") from exc
    if root is not None:
        try:
            resolved.relative_to(root)
        except ValueError as exc:
            raise RuntimeCodeBundleError("runtime code file escaped its root") from exc
    if (
        resolved != lexical
        or not stat.S_ISREG(before.st_mode)
        or stat.S_ISLNK(before.st_mode)
        or _unsafe_write_mode(before.st_mode, required_owner_uid)
        or before.st_size > maximum_bytes
        or (required_owner_uid is not None and before.st_uid != required_owner_uid)
    ):
        raise RuntimeCodeBundleError("runtime code file permissions are unsafe")
    flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as exc:
        raise RuntimeCodeBundleError("runtime code file could not be opened safely") from exc
    with os.fdopen(descriptor, "rb") as handle:
        opened = os.fstat(handle.fileno())
        if not _same_file(before, opened):
            raise RuntimeCodeBundleError("runtime code file changed before readback")
        data = handle.read(maximum_bytes + 1)
        after = os.fstat(handle.fileno())
    if len(data) > maximum_bytes or len(data) != opened.st_size:
        raise RuntimeCodeBundleError("runtime code file size is invalid")
    if not _same_file(opened, after):
        raise RuntimeCodeBundleError("runtime code file changed during readback")
    return data


def _same_file(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        left.st_dev,
        left.st_ino,
        left.st_mode,
        left.st_size,
        left.st_mtime_ns,
    ) == (
        right.st_dev,
        right.st_ino,
        right.st_mode,
        right.st_size,
        right.st_mtime_ns,
    )


def _unsafe_write_mode(mode: int, required_owner_uid: int | None) -> bool:
    # Development worktrees commonly use a collaborative group-write umask.
    # A runtime tree with an enforced owner must be stricter: only that owner
    # may alter code between review and process start.
    mask = stat.S_IWOTH
    if required_owner_uid is not None:
        mask |= stat.S_IWGRP
    return bool(mode & mask)


def _canonical_json(value: Mapping[str, object]) -> bytes:
    return json.dumps(
        value,
        allow_nan=False,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _reject_duplicate_pairs(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in items:
        if key in result:
            raise RuntimeCodeBundleError("timed runtime manifest contains duplicate fields")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> object:
    raise RuntimeCodeBundleError(f"unsupported JSON constant: {value}")
