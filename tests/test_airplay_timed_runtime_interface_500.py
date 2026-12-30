from __future__ import annotations

from collections.abc import Iterator
import socket
import subprocess

import pytest

from basswiesn.app.services.airplay_bridge.timed_runtime_interface import (
    MAX_INTERFACE_IPV4,
    TimedRuntimeInterfaceError,
    read_interface_ipv4,
)


def test_fake_reader_returns_all_canonical_addresses_without_duplicates() -> None:
    seen: list[str] = []

    def reader(interface: str) -> tuple[str, ...]:
        seen.append(interface)
        return ("192.0.2.42", "192.0.2.43", "192.0.2.42")

    value = read_interface_ipv4("ap2", reader=reader)

    assert seen == ["ap2"]
    assert value.interface == "ap2"
    assert value.addresses == frozenset({"192.0.2.42", "192.0.2.43"})
    assert value.source == "LINUX_GETIFADDRS"


@pytest.mark.parametrize(
    "interface",
    ["", "-ap2", "ap2/interface", "a" * 16, "ap2\n", "éth0"],
)
def test_invalid_interface_names_fail_before_reader(
    interface: str,
) -> None:
    called = False

    def reader(_interface: str) -> tuple[str, ...]:
        nonlocal called
        called = True
        return ()

    with pytest.raises(TimedRuntimeInterfaceError, match="name is invalid"):
        read_interface_ipv4(interface, reader=reader)
    assert called is False


@pytest.mark.parametrize("value", ["192.0.2.42/24", " 192.0.2.42", "::1", 42])
def test_invalid_or_non_string_addresses_fail_closed(value: object) -> None:
    def reader(_interface: str) -> Iterator[object]:
        yield value

    with pytest.raises(TimedRuntimeInterfaceError, match="address"):
        read_interface_ipv4("ap2", reader=reader)  # type: ignore[arg-type]


def test_excessive_reader_is_rejected() -> None:
    def reader(_interface: str) -> Iterator[str]:
        for index in range(MAX_INTERFACE_IPV4 + 1):
            yield f"192.0.2.{index + 1}"

    with pytest.raises(TimedRuntimeInterfaceError, match="excessive"):
        read_interface_ipv4("ap2", reader=reader)


def test_reader_failure_is_redacted_and_wrapped() -> None:
    def reader(_interface: str) -> tuple[str, ...]:
        raise RuntimeError("private implementation detail")

    with pytest.raises(TimedRuntimeInterfaceError, match="readback failed") as failure:
        read_interface_ipv4("ap2", reader=reader)
    assert "private implementation detail" not in str(failure.value)


def test_linux_loopback_readback_uses_no_command_or_socket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("external command or network socket attempted")

    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(socket, "socket", forbidden)

    try:
        value = read_interface_ipv4("lo")
    except TimedRuntimeInterfaceError as exc:
        if "errno 1" in str(exc):
            pytest.skip("sandbox blocks getifaddrs' local kernel readback")
        raise

    assert "127.0.0.1" in value.addresses
    assert all("/" not in address for address in value.addresses)
