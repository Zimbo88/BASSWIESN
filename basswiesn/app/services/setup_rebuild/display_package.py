"""Reproduce the private OLED package in memory. Never extract, execute or install it."""
from __future__ import annotations

import io
import json
import os
import stat
import tarfile
from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path

from . import display_resources as oled

_MEMBER_LIMIT = 65536
_TAR_LIMIT = 32 * (_MEMBER_LIMIT + 512) + 2 * tarfile.RECORDSIZE
_MANIFEST = "manifest.json"
_BACKUP = "original.private.tar"
_CANDIDATE = "candidate.private.tar"


def archive(files: Mapping[str, bytes]) -> bytes:
    if len(files) != 32 or files.keys() != oled.ORIGINALS.keys():
        raise ValueError("OLED_FILE_SCOPE")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:", format=tarfile.USTAR_FORMAT) as tar:
        for name, raw in sorted(files.items()):
            if not 0 < len(raw) <= _MEMBER_LIMIT:
                raise ValueError("OLED_MEMBER_SIZE")
            entry = tarfile.TarInfo(name)
            entry.size, entry.mode = len(raw), 0o400
            tar.addfile(entry, io.BytesIO(raw))
    return buf.getvalue()


def build_package(stock: Mapping[str, bytes], screen: bytes) -> tuple[bytes, bytes, bytes]:
    proposed = oled.candidates(stock, screen)
    backup, candidate = archive(stock), archive(proposed)
    report = {
        "format": "BASSWIESN-OLED-1", "status": "OFFLINE_ONLY", "firmware": "27.0.6.46330.5043500",
        "prompts": sorted(oled.PROMPTS), "original_sha256": sha256(backup).hexdigest(),
        "candidate_sha256": sha256(candidate).hexdigest(), "files": {
            name: {"before": oled.ORIGINALS[name], "after": sha256(raw).hexdigest()}
            for name, raw in proposed.items()
        },
    }
    return backup, candidate, json.dumps(report, sort_keys=True, indent=2).encode() + b"\n"


def _members(raw: bytes) -> dict[str, bytes]:
    # Read only fixed USTAR slots. Never invoke decompression, PAX, sparse
    # handling or path resolution on an input archive. The final byte-for-byte
    # comparison also covers all metadata, padding and end-of-archive records.
    offset = 0
    files: dict[str, bytes] = {}
    for name in sorted(oled.ORIGINALS):
        size_field = raw[offset + 124:offset + 135]
        if len(size_field) != 11 or any(c not in b"01234567" for c in size_field):
            raise ValueError("OLED_ARCHIVE_FORMAT")
        size = int(size_field, 8)
        offset += 512
        if not 0 < size <= _MEMBER_LIMIT or offset + size > len(raw):
            raise ValueError("OLED_MEMBER_SIZE")
        files[name] = raw[offset:offset + size]
        offset += (size + 511) // 512 * 512
    return files


def _read(directory: int, name: str, limit: int) -> bytes:
    initial = os.stat(name, dir_fd=directory, follow_symlinks=False)
    if not stat.S_ISREG(initial.st_mode):
        raise ValueError("OLED_PRIVATE_FILE_REQUIRED")
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (not os.path.samestat(initial, info) or not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) not in (0o400, 0o600)
                or info.st_nlink != 1 or not 0 < info.st_size <= limit):
            raise ValueError("OLED_PRIVATE_FILE_REQUIRED")
        data = stream.read(limit + 1)
        if len(data) != info.st_size:
            raise ValueError("OLED_FILE_CHANGED")
        return data


def _read_package(folder: Path, receipt_sha256: str) -> tuple[bytes, bytes, bytes]:
    # Pin each component, not just the leaf: a symlinked parent is also unsafe.
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    path = folder.absolute()
    directory = os.open(path.anchor, flags)
    try:
        for part in path.parts[1:]:
            if part == "..":
                raise ValueError("OLED_PRIVATE_DIRECTORY_REQUIRED")
            child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        info = os.fstat(directory)
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) not in (0o500, 0o700):
            raise ValueError("OLED_PRIVATE_DIRECTORY_REQUIRED")
        # Missing entries fail in _read; reject extras without listing a large directory.
        with os.scandir(directory) as entries:
            if any(item.name not in {_MANIFEST, _BACKUP, _CANDIDATE} for item in entries):
                raise ValueError("OLED_PRIVATE_DIRECTORY_REQUIRED")
        receipt = _read(directory, _MANIFEST, 16384)
        if sha256(receipt).hexdigest() != receipt_sha256:
            raise ValueError("OLED_RECEIPT_MISMATCH")
        return _read(directory, _BACKUP, _TAR_LIMIT), _read(directory, _CANDIDATE, _TAR_LIMIT), receipt
    finally:
        os.close(directory)


def verified_bundle(folder: Path, receipt_sha256: str) -> bytes:
    """Require the independently retained receipt digest, not one read from folder."""
    try:
        backup, candidate, receipt = _read_package(folder, receipt_sha256)
    except OSError:
        raise ValueError("OLED_PACKAGE_UNREADABLE") from None
    stock, proposed = _members(backup), _members(candidate)
    expected = build_package(stock, proposed["Download-Screen-English.png"])
    if (backup, candidate, receipt) != expected:
        raise ValueError("OLED_PACKAGE_DIVERGED")
    return candidate
