"""Verify the fixed read in a temporary filesystem and fake the SSH boundary."""
import asyncio
from dataclasses import replace
import hashlib
import os
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from basswiesn.app.services.setup_rebuild import presentation_transport as wire
from basswiesn.app.services.setup_rebuild.presentation_model import PresentationError
from basswiesn.app.services.setup_rebuild.ssh_runner import SshConfig
from test_setup_presentation import TARGET

pytestmark = pytest.mark.integration
OPERATION = "factory_route_digest"
FAKE = b"fixture".ljust(551, b"x")
DIGEST = hashlib.sha256(FAKE).hexdigest().encode("ascii")


@pytest.mark.parametrize("kind", [
    "valid", "short", "long", "missing", "directory", "link", "linked_parent", "hardlink", "fifo",
])
def test_fixed_digest_shell_reads_only_the_regular_configuration(tmp_path, kind):
    script = wire.factory_route_digest_command()
    assert "/opt/Bose/etc/SoundTouchSdkPrivateCfg.xml" in script
    regular = next(line for line in wire.envelope(TARGET).splitlines() if line.startswith("regular()"))
    # Only the read fragment runs here, not the radio-specific envelope.
    command = "set -eu\n" + regular + "\n" + script.replace("/opt", "./opt")
    root = tmp_path / "opt/Bose/etc"
    root.mkdir(parents=True)
    cfg = root / "SoundTouchSdkPrivateCfg.xml"
    if kind == "fifo":
        os.mkfifo(cfg)
    elif kind == "directory":
        cfg.mkdir()
    elif kind != "missing":
        cfg.write_bytes({"short": FAKE[:-1], "long": FAKE + b"x"}.get(kind, FAKE))
        if kind == "link":
            other = cfg.rename(tmp_path / "other")
            cfg.symlink_to(other)
        if kind == "hardlink":
            (tmp_path / "other").hardlink_to(cfg)
        if kind == "linked_parent":
            other = root.rename(tmp_path / "other")
            root.symlink_to(other, target_is_directory=True)
    result = subprocess.run(
        ["/bin/sh", "-c", command], cwd=tmp_path, env={"PATH": "/usr/bin:/bin"},
        stdin=subprocess.DEVNULL, capture_output=True, timeout=3,
    )
    if kind == "valid":
        assert result.returncode == 0 and result.stdout == DIGEST + b"\n"
        assert cfg.read_bytes() == FAKE
        # Where present, also exercise BusyBox ash and its own stat/sha256sum
        # applets. This is not a hardware or firmware validation.
        if busybox := shutil.which("busybox"):
            for applet in ("stat", "sha256sum"):
                (tmp_path / applet).symlink_to(busybox)
            busy = subprocess.run(
                [busybox, "ash", "-c", command], cwd=tmp_path, env={"PATH": str(tmp_path)},
                stdin=subprocess.DEVNULL, capture_output=True, timeout=3,
            )
            assert busy.returncode == 0 and busy.stdout == result.stdout
    else:
        assert result.returncode != 0 and not result.stdout


@pytest.mark.parametrize("change", ["", "build", "server", "manager", "xml-size", "link"])
def test_reference_binds_build_before_fingerprinting_local_xml(tmp_path, monkeypatch, change):
    files = []
    for (path, _, _), component in zip(wire._REFERENCE_FILES, ("build", "server", "manager"), strict=True):
        blob = component.encode("ascii")
        dest = tmp_path / path.lstrip("/")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(blob if change != component else blob.upper())
        files.append((path, len(blob), hashlib.sha256(blob).hexdigest()))
    monkeypatch.setattr(wire, "_REFERENCE_FILES", tuple(files))
    cfg = tmp_path / "opt/Bose/etc/SoundTouchSdkPrivateCfg.xml"
    cfg.parent.mkdir()
    xml = b"modified".ljust(800 if change == "xml-size" else 793, b"x")
    cfg.write_bytes(xml)
    if change == "link":
        cfg.symlink_to(cfg.rename(tmp_path / "other"))
    helpers = [line for line in wire.envelope(TARGET).splitlines() if line.startswith(("regular()", "hash()"))]
    script = wire.factory_route_digest_command(reference=True).replace("/etc/FS_VERSION", "./etc/FS_VERSION")
    command = "\n".join(["set -eu", *helpers, script.replace("/opt", "./opt")])
    result = subprocess.run(["/bin/sh", "-c", command], cwd=tmp_path, stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=3)
    if change:
        assert result.returncode != 0 and not result.stdout
    else:
        assert result.returncode == 0 and result.stdout == hashlib.sha256(xml).hexdigest().encode() + b"\n"


@pytest.fixture
def transport(monkeypatch, tmp_path):
    factory = AsyncMock()
    journal = Mock()
    config = SshConfig("root", 22, 3, 0, "", "", str(tmp_path / "known_hosts"), "strict")
    monkeypatch.setattr(wire.asyncio, "create_subprocess_exec", factory)
    monkeypatch.setattr(wire, "record_transport_attempt", journal)
    yield wire.PresentationTransport("192.0.2.42", TARGET, config), factory
    journal.assert_not_called()


@pytest.mark.parametrize(("response", "error"), [
    (DIGEST, None), (DIGEST + b"\n", None), (DIGEST[:-1], "HASH_INVALID"),
    (b"G" * 64, "HASH_INVALID"), (b"\xff" * 64, "HASH_INVALID"),
    (DIGEST + b" ", "HASH_INVALID"), (DIGEST + b"\n\n", "OUTPUT_LIMIT"),
    (b"unexpected data", "HASH_INVALID"),
])
def test_digest_envelope_and_strict_response(transport, response, error):
    client, factory = transport
    stdin = SimpleNamespace(write=Mock(), close=Mock(), drain=AsyncMock())
    factory.return_value = SimpleNamespace(
        stdout=SimpleNamespace(read=AsyncMock(side_effect=[response, b""])),
        stderr=SimpleNamespace(read=AsyncMock(side_effect=[b"invisible diagnostic", b""])),
        stdin=stdin, returncode=0, wait=AsyncMock(return_value=0),
    )
    if error:
        with pytest.raises(PresentationError, match=error):
            asyncio.run(client.exchange(OPERATION))
    else:
        assert asyncio.run(client.exchange(OPERATION)) == DIGEST
    factory.assert_awaited_once()
    args = factory.call_args.args
    assert args[-1] == wire.envelope(TARGET) + wire.factory_route_digest_command()
    assert "StrictHostKeyChecking=yes" in args and "ConnectionAttempts=1" in args
    stdin.write.assert_called_once_with(b"")


@pytest.mark.parametrize("kwargs", [
    {"directory": "other"}, {"entries": {}}, {"data": b"data"}, {"archive_sha": "a" * 64},
    {"before": {}}, {"hashes": {}}, {"components": ("display",)},
])
def test_digest_does_not_accept_paths_or_payloads(transport, kwargs):
    client, factory = transport
    with pytest.raises(PresentationError, match="INPUT_INVALID"):
        asyncio.run(client.exchange(OPERATION, **kwargs))
    factory.assert_not_awaited()


def test_digest_never_relaxes_profile_or_trust(transport):
    client, factory = transport
    client.target = replace(TARGET, protected=(TARGET.identity,))
    with pytest.raises(PresentationError, match="IDENTITY_REFUSED"):
        asyncio.run(client.exchange(OPERATION))
    client.target = TARGET
    client.config = replace(client.config, host_key_policy="accept-new")
    with pytest.raises(PresentationError, match="PINNED_ROOT_SSH_REQUIRED"):
        asyncio.run(client.exchange(OPERATION))
    factory.assert_not_awaited()
