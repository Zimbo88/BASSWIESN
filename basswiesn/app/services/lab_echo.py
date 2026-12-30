"""An optional ICMP sample of the one XML-identified speaker, never a discovery tool."""
from __future__ import annotations

import asyncio
from ipaddress import IPv4Address, IPv4Network
import re
from typing import TypedDict

from basswiesn.app.config import is_safe_radio_host
from basswiesn.app.models import Device
from basswiesn.app.services.protected_devices import require_unprotected_device


class Echo(TypedDict):
    sent: int
    received: int
    missing_pct: float
    mean_ms: float | None


_LAN = tuple(IPv4Network(value) for value in ("192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12"))
_SUMMARY = re.compile(r"^3 packets transmitted, ([0-3]) (?:packets )?received,", re.M)


def parse_echo(output: bytes) -> Echo | None:
    text = output.decode("ascii", "ignore")
    counts = _SUMMARY.findall(text)
    if len(counts) != 1:
        return None
    received = int(counts[0])
    times = re.findall(r"^(?:rtt|round-trip) min/avg/max(?:/\w+)? = [0-9.]+/(\d+(?:\.\d+)?)/", text, re.M)
    mean = float(times[0]) if received and len(times) == 1 else None
    if mean is not None and not 0 <= mean <= 5000:
        return None
    return {"sent": 3, "received": received, "missing_pct": round(100*(3-received)/3, 1), "mean_ms": mean}


async def sample(device: Device) -> Echo | None:
    require_unprotected_device(device, action="lab_echo", requester="lab_tools")
    address = device.ip_address
    if not is_safe_radio_host(address) or not any(IPv4Address(address) in net for net in _LAN):
        return None
    try:
        # Fixed path and options. No lookup, shell, elevation or container capability changes.
        child = await asyncio.create_subprocess_exec(
            "/bin/ping", "-n", "-c", "3", "-W", "1", address,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, env={"LC_ALL": "C"},
        )
    except OSError:
        return None
    try:
        async with asyncio.timeout(5):
            out, _ = await child.communicate()
        return parse_echo(out) if child.returncode in {0, 1} else None
    except (TimeoutError, OSError):
        return None
    finally:
        if child.returncode is None:
            try:
                child.kill()
            except ProcessLookupError:
                pass
            await child.wait()
