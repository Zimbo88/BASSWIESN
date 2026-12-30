"""Failure injection for persistent CLI-17000 route writes.

All transports are in-memory fakes.  These tests must never contact a radio.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from basswiesn.app.services.setup_rebuild import cli17000, radio_adapter
from basswiesn.app.services.setup_rebuild.radio_adapter import RadioSetupAdapter
from basswiesn.app.services.setup_rebuild.server_target import ServerTarget


DEVICE_ID = "AA11BB22CC33"
RADIO_ADDRESS = "192.0.2.42"


def _route_readback(target: ServerTarget) -> str:
    base = f"http://{target.host}:{target.cloud_port}"
    return (
        "<CurrentSystemConfiguration>"
        f"<bmxRegistryUrl>{base}/bmx/registry/v1/services</bmxRegistryUrl>"
        f"<margeServerUrl>{base}</margeServerUrl>"
        f"<swUpdateUrl>{base}/updates/soundtouch</swUpdateUrl>"
        f"<statsServerUrl>{base}</statsServerUrl>"
        "</CurrentSystemConfiguration>"
    )


def test_activation_captures_the_four_new_fields_for_setup_and_rollback():
    target = ServerTarget(host="192.0.2.185", web_port=1328, cloud_port=1516, debug_port=1860)
    desired = cli17000.extract_route_values(_route_readback(target))
    for batch in (cli17000.route_commands(target), cli17000.route_commands_from_values(desired)):
        runtime = dict.fromkeys(desired, "before")
        committed = []
        for line in batch:
            if line.startswith("sys configuration "):
                _, _, key, value = line.split()
                runtime[key] = value
            else:
                assert line == f'envswitch boseurls set "{desired["margeServerUrl"]}" "{desired["swUpdateUrl"]}"'
                committed.append(runtime.copy())
        assert committed == [desired] and len(batch) == 5


def test_rejected_field_cannot_commit_partial_environment(monkeypatch):
    from unittest.mock import AsyncMock, Mock

    radio = SimpleNamespace(write=Mock(), drain=AsyncMock(), close=Mock(), wait_closed=AsyncMock())
    reader = SimpleNamespace(read=AsyncMock(side_effect=[b"welcome", b"error setting field", b""]))
    monkeypatch.setattr(cli17000, "assert_transport_allowed", lambda host, **_kw: host)
    monkeypatch.setattr(cli17000.asyncio, "open_connection", AsyncMock(return_value=(reader, radio)))
    monkeypatch.setattr(cli17000.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(cli17000, "record_transport_attempt", Mock())
    target = ServerTarget(host="192.0.2.185", web_port=1328, cloud_port=1516, debug_port=1860)
    with pytest.raises(cli17000.CliWriteOutcomeUnknown) as exc:
        asyncio.run(cli17000.apply_route(RADIO_ADDRESS, DEVICE_ID, target))
    assert exc.value.commands_started == 1
    radio.write.assert_called_once_with((cli17000.route_commands(target)[0] + "\r\n").encode())
    radio.close.assert_called_once()


def test_drain_timeout_reconciles_without_replaying_route_batch(monkeypatch):
    """Bytes may be buffered before drain times out, so the batch is sent once."""

    target = ServerTarget(
        host="192.0.2.185",
        web_port=1328,
        cloud_port=1516,
        debug_port=1860,
    )
    row = SimpleNamespace(
        device_id=DEVICE_ID,
        ip_address=RADIO_ADDRESS,
        expected_model="SoundTouch 20",
    )
    writer_writes: list[bytes] = []
    connection_calls = 0
    journal: list[dict[str, object]] = []

    class Reader:
        async def read(self, _size: int) -> bytes:
            return b""

    class Writer:
        def write(self, data: bytes) -> None:
            writer_writes.append(data)

        async def drain(self) -> None:
            # writer.write() has already accepted the first command.  A timeout
            # here cannot establish whether the radio applied that command.
            raise asyncio.TimeoutError("injected timeout after write")

        def close(self) -> None:
            return None

        async def wait_closed(self) -> None:
            return None

    async def open_connection(_host: str, _port: int):
        nonlocal connection_calls
        connection_calls += 1
        return Reader(), Writer()

    monkeypatch.setattr(cli17000, "assert_transport_allowed", lambda host, **_kw: host)
    monkeypatch.setattr(cli17000.asyncio, "open_connection", open_connection)
    monkeypatch.setattr(cli17000, "record_transport_attempt", lambda **fields: journal.append(fields))
    monkeypatch.setattr(
        "basswiesn.app.services.setup_rebuild.radio_adapter.assert_transport_allowed",
        lambda host, **_kw: host,
    )

    adapter = RadioSetupAdapter.__new__(RadioSetupAdapter)
    adapter.reboot_timeout = 30
    readbacks = 0

    async def read_current(_row):
        nonlocal readbacks
        readbacks += 1
        output = "<CurrentSystemConfiguration />" if readbacks == 1 else _route_readback(target)
        return cli17000.CliResult("read_current_config", (), output)

    monkeypatch.setattr(adapter, "_read_current_route_with_retry", read_current)

    result = asyncio.run(adapter._apply_route_with_retry(row, target))

    assert result.operation == "apply_route_reconciled"
    assert result.responses == ()
    assert readbacks == 2  # readiness, then ambiguous-outcome reconciliation
    assert connection_calls == 1  # no second write connection/batch
    assert writer_writes == [
        (cli17000.route_commands(target)[0] + "\r\n").encode("ascii")
    ]
    assert journal[-1]["result"] == "outcome_unknown; readback required"


def test_preconnect_route_failure_is_distinct_from_unknown_write(monkeypatch):
    commands = ("fixed test command",)
    cli17000._active_route_commands.update(commands)

    async def unavailable(_host: str, _port: int):
        raise OSError("injected connect failure")

    monkeypatch.setattr(cli17000, "assert_transport_allowed", lambda host, **_kw: host)
    monkeypatch.setattr(cli17000.asyncio, "open_connection", unavailable)
    try:
        with pytest.raises(cli17000.CliConnectionUnavailableBeforeWrite):
            asyncio.run(
                cli17000._send_fixed_batch(
                    RADIO_ADDRESS,
                    DEVICE_ID,
                    commands,
                    response_pause=0,
                )
            )
    finally:
        cli17000._active_route_commands.difference_update(commands)


def test_ambiguous_divergent_readback_requires_reconciliation_without_replay(monkeypatch):
    target = ServerTarget(
        host="192.0.2.185",
        web_port=1328,
        cloud_port=1516,
        debug_port=1860,
    )
    row = SimpleNamespace(
        device_id=DEVICE_ID,
        ip_address=RADIO_ADDRESS,
        expected_model="SoundTouch 20",
    )
    write_batches = 0
    readbacks = 0

    async def ambiguous_write(_host: str, _device_id: str, _target: ServerTarget):
        nonlocal write_batches
        write_batches += 1
        raise cli17000.CliWriteOutcomeUnknown(1)

    async def current_route(_row):
        nonlocal readbacks
        readbacks += 1
        return cli17000.CliResult("read_current_config", (), "<CurrentSystemConfiguration />")

    monkeypatch.setattr(radio_adapter, "assert_transport_allowed", lambda host, **_kw: host)
    monkeypatch.setattr(radio_adapter, "apply_route", ambiguous_write)
    adapter = RadioSetupAdapter.__new__(RadioSetupAdapter)
    adapter.reboot_timeout = 30
    monkeypatch.setattr(adapter, "_read_current_route_with_retry", current_route)

    with pytest.raises(RuntimeError, match="reconciliation is required"):
        asyncio.run(adapter._apply_route_with_retry(row, target))

    assert write_batches == 1
    assert readbacks == 2  # read-only readiness and reconciliation only


def test_cancellation_after_write_reconciles_without_replaying_route_batch(monkeypatch):
    """A cancelled caller cannot turn an already-buffered write into a safe retry."""

    target = ServerTarget(
        host="192.0.2.185",
        web_port=1328,
        cloud_port=1516,
        debug_port=1860,
    )
    row = SimpleNamespace(
        device_id=DEVICE_ID,
        ip_address=RADIO_ADDRESS,
        expected_model="SoundTouch 20",
    )
    writer_writes: list[bytes] = []
    connection_calls = 0

    class Reader:
        async def read(self, _size: int) -> bytes:
            return b""

    class Writer:
        def write(self, data: bytes) -> None:
            writer_writes.append(data)

        async def drain(self) -> None:
            raise asyncio.CancelledError()

        def close(self) -> None:
            return None

        async def wait_closed(self) -> None:
            return None

    async def open_connection(_host: str, _port: int):
        nonlocal connection_calls
        connection_calls += 1
        return Reader(), Writer()

    monkeypatch.setattr(cli17000, "assert_transport_allowed", lambda host, **_kw: host)
    monkeypatch.setattr(cli17000.asyncio, "open_connection", open_connection)
    monkeypatch.setattr(cli17000, "record_transport_attempt", lambda **_fields: None)
    monkeypatch.setattr(
        "basswiesn.app.services.setup_rebuild.radio_adapter.assert_transport_allowed",
        lambda host, **_kw: host,
    )

    adapter = RadioSetupAdapter.__new__(RadioSetupAdapter)
    adapter.reboot_timeout = 30
    readbacks = 0

    async def read_current(_row):
        nonlocal readbacks
        readbacks += 1
        output = "<CurrentSystemConfiguration />" if readbacks == 1 else _route_readback(target)
        return cli17000.CliResult("read_current_config", (), output)

    monkeypatch.setattr(adapter, "_read_current_route_with_retry", read_current)

    result = asyncio.run(adapter._apply_route_with_retry(row, target))

    assert result.operation == "apply_route_reconciled"
    assert connection_calls == 1
    assert readbacks == 2
    assert writer_writes == [
        (cli17000.route_commands(target)[0] + "\r\n").encode("ascii")
    ]


def test_pair_account_refuses_success_when_route_readback_diverges(monkeypatch, tmp_path):
    account_id = "3147386"

    class InfoClient:
        async def get_xml(self, path: str) -> str:
            assert path == "/info"
            return (
                f'<info deviceID="{DEVICE_ID}"><name>Example</name>'
                f"<margeAccountUUID>{account_id}</margeAccountUUID></info>"
            )

    target = ServerTarget(
        host="192.0.2.185",
        web_port=1328,
        cloud_port=1516,
        debug_port=1860,
    )
    row = SimpleNamespace(
        device_id=DEVICE_ID,
        ip_address=RADIO_ADDRESS,
        expected_model="SoundTouch 20",
    )
    adapter = RadioSetupAdapter.__new__(RadioSetupAdapter)
    adapter.timestamp = "20261127T000000Z"
    monkeypatch.setattr(adapter, "_client", lambda _row: InfoClient())
    monkeypatch.setattr(
        radio_adapter,
        "_baseline_for",
        lambda _row, _timestamp: tmp_path,
    )

    writes = 0

    async def apply_once(_row, _target):
        nonlocal writes
        writes += 1
        return cli17000.CliResult("apply_route", (), "")

    async def divergent_readback(_row):
        return cli17000.CliResult(
            "read_current_config",
            (),
            "<CurrentSystemConfiguration />",
        )

    monkeypatch.setattr(adapter, "_apply_route_with_retry", apply_once)
    monkeypatch.setattr(adapter, "_read_current_route_with_retry", divergent_readback)

    with pytest.raises(RuntimeError, match="route readback does not match"):
        asyncio.run(adapter.pair_account(row, target))

    assert writes == 1
