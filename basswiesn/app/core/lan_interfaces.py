"""Local OS inventory only; configuration and device policy belong to callers."""
from __future__ import annotations

from ipaddress import IPv4Interface
import subprocess


def is_virtual_interface(name: str) -> bool:
    interface = name.strip().lower()
    return interface == "lo" or interface.startswith(("br-", "cni", "docker", "podman", "veth", "virbr"))


def interface_owners(rows: list[tuple[str, str]]) -> dict[str, str]:
    """Prefer a physical owner regardless of interface enumeration order.

    An address absent from the container namespace is not evidence of a
    virtual interface: it may be the explicitly configured Docker host.
    """
    owners: dict[str, str] = {}
    for name, address in rows:
        if address not in owners or is_virtual_interface(owners[address]):
            owners[address] = name
    return owners


def interface_addresses() -> list[tuple[str, str]]:
    """Retain bridge ownership so DNS or a route cannot reintroduce a known bridge."""
    try:
        result = subprocess.run(
            ["ip", "-o", "-4", "addr", "show", "scope", "global"],
            capture_output=True, text=True, timeout=2, check=False,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return []
    rows: dict[tuple[str, str], None] = {}
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) < 4 or fields[2] != "inet" or "/" not in fields[3]:
            continue
        name = fields[1].partition("@")[0]
        if not name:
            continue
        try:
            address = IPv4Interface(fields[3])
        except ValueError:
            continue
        rows[name, str(address.ip)] = None
    return list(rows)
