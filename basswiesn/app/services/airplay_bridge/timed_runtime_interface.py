"""Packet-free Linux IPv4 ownership readback for the timed LAB sidecar.

BusyBox ``ip`` does not consistently support iproute2's JSON mode.  This
module therefore asks libc ``getifaddrs(3)`` for the local kernel interface
table.  It sends no packet, invokes no command and performs no discovery.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
import ctypes
from dataclasses import dataclass
import ipaddress
import re
import socket
from typing import Final


_INTERFACE: Final[re.Pattern[str]] = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,14}\Z"
)
MAX_INTERFACE_IPV4: Final[int] = 32


class TimedRuntimeInterfaceError(ValueError):
    """The local kernel interface state could not be proven safely."""


class _SockAddr(ctypes.Structure):
    _fields_ = [
        ("sa_family", ctypes.c_ushort),
        ("sa_data", ctypes.c_ubyte * 14),
    ]


class _SockAddrIn(ctypes.Structure):
    _fields_ = [
        ("sin_family", ctypes.c_ushort),
        ("sin_port", ctypes.c_ushort),
        ("sin_addr", ctypes.c_ubyte * 4),
        ("sin_zero", ctypes.c_ubyte * 8),
    ]


class _IfAddrs(ctypes.Structure):
    pass


_IfAddrsPointer = ctypes.POINTER(_IfAddrs)
_IfAddrs._fields_ = [
    ("ifa_next", _IfAddrsPointer),
    ("ifa_name", ctypes.c_char_p),
    ("ifa_flags", ctypes.c_uint),
    ("ifa_addr", ctypes.POINTER(_SockAddr)),
    ("ifa_netmask", ctypes.POINTER(_SockAddr)),
    ("ifa_ifu", ctypes.POINTER(_SockAddr)),
    ("ifa_data", ctypes.c_void_p),
]


@dataclass(frozen=True)
class InterfaceIPv4Readback:
    interface: str
    addresses: frozenset[str]
    source: str = "LINUX_GETIFADDRS"


AddressReader = Callable[[str], Iterable[str]]


def read_interface_ipv4(
    interface: str,
    *,
    reader: AddressReader | None = None,
) -> InterfaceIPv4Readback:
    """Return every IPv4 address assigned to exactly ``interface``.

    ``reader`` exists for deterministic tests. Production callers omit it and
    use the packet-free libc implementation.
    """

    if type(interface) is not str or _INTERFACE.fullmatch(interface) is None:
        raise TimedRuntimeInterfaceError("runtime interface name is invalid")
    addresses: set[str] = set()
    count = 0
    try:
        values = (reader or _linux_getifaddrs_ipv4)(interface)
        for value in values:
            count += 1
            if count > MAX_INTERFACE_IPV4:
                raise TimedRuntimeInterfaceError(
                    "runtime interface address readback is excessive"
                )
            if type(value) is not str:
                raise TimedRuntimeInterfaceError(
                    "runtime interface address is not a string"
                )
            try:
                parsed = ipaddress.IPv4Address(value)
            except ipaddress.AddressValueError as exc:
                raise TimedRuntimeInterfaceError(
                    "runtime interface address is invalid"
                ) from exc
            canonical = str(parsed)
            if canonical != value:
                raise TimedRuntimeInterfaceError(
                    "runtime interface address is not canonical"
                )
            addresses.add(canonical)
    except TimedRuntimeInterfaceError:
        raise
    except Exception as exc:
        raise TimedRuntimeInterfaceError("runtime interface readback failed") from exc
    return InterfaceIPv4Readback(interface=interface, addresses=frozenset(addresses))


def _linux_getifaddrs_ipv4(interface: str) -> tuple[str, ...]:
    """Read the local AF_INET rows through libc, without LAN traffic."""

    try:
        expected_name = interface.encode("ascii", errors="strict")
    except UnicodeError as exc:
        raise TimedRuntimeInterfaceError("runtime interface name is invalid") from exc
    libc = ctypes.CDLL(None, use_errno=True)
    getifaddrs = libc.getifaddrs
    freeifaddrs = libc.freeifaddrs
    getifaddrs.argtypes = [ctypes.POINTER(_IfAddrsPointer)]
    getifaddrs.restype = ctypes.c_int
    freeifaddrs.argtypes = [_IfAddrsPointer]
    freeifaddrs.restype = None
    head = _IfAddrsPointer()
    if getifaddrs(ctypes.byref(head)) != 0:
        error = ctypes.get_errno()
        raise TimedRuntimeInterfaceError(
            f"getifaddrs failed with errno {error}"
        )
    seen_interface = False
    addresses: list[str] = []
    cursor = head
    try:
        while bool(cursor):
            row = cursor.contents
            if row.ifa_name == expected_name:
                seen_interface = True
                address = row.ifa_addr
                if bool(address) and address.contents.sa_family == socket.AF_INET:
                    ipv4 = ctypes.cast(
                        address,
                        ctypes.POINTER(_SockAddrIn),
                    ).contents
                    addresses.append(
                        socket.inet_ntop(socket.AF_INET, bytes(ipv4.sin_addr))
                    )
            cursor = row.ifa_next
    finally:
        if bool(head):
            freeifaddrs(head)
    if not seen_interface:
        raise TimedRuntimeInterfaceError("runtime interface is unavailable")
    return tuple(addresses)
