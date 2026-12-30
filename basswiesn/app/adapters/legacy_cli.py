"""Existing CLI batch transport for setup and maintenance.

Command transmission is not a verified outcome. Device ownership and the
independent state read-back stay with the invoking transaction.
"""
import asyncio
import socket
import time

from basswiesn.app.services.action_journal import record_transport_attempt
from basswiesn.app.services.network_security import validate_outbound_host
from basswiesn.app.services.protected_devices import reject_protected_write_ip


async def send_cli17000(ip_address: str, commands: list[str], timeout: float = 8.0) -> str:
    reject_protected_write_ip(
        ip_address,
        action="cli17000",
        requester="api",
        method="TELNET",
        endpoint="cli17000",
    )
    validation = validate_outbound_host(ip_address, port=17000)
    if not validation.ok:
        raise PermissionError(validation.reason)
    target = validation.addresses[0]

    def run() -> str:
        chunks: list[bytes] = []
        with socket.create_connection((target, 17000), timeout=timeout) as sock:
            sock.settimeout(0.8)
            time.sleep(0.25)
            for command in commands:
                sock.sendall((command + "\n").encode("utf-8"))
                time.sleep(0.75)
                while True:
                    try:
                        data = sock.recv(4096)
                    except socket.timeout:
                        break
                    if not data:
                        break
                    chunks.append(data)
        return b"".join(chunks).decode("utf-8", errors="replace")
    def is_write(command: str) -> bool:
        normalized = " ".join(str(command or "").strip().lower().split())
        return not (
            normalized.startswith("getpdo ")
            or normalized.endswith(" get")
            or normalized == "sys configuration"
        )

    writes = [command for command in commands if is_write(command)]
    started = time.monotonic()
    try:
        output = await asyncio.to_thread(run)
        if writes:
            record_transport_attempt(
                ip_address=ip_address,
                action="CLI17000 legacy batch",
                trigger="api",
                requested_state={"commands": writes},
                result="command_sent",
                duration_ms=int((time.monotonic() - started) * 1000),
            )
        return output
    except Exception as exc:
        if writes:
            record_transport_attempt(
                ip_address=ip_address,
                action="CLI17000 legacy batch",
                trigger="api",
                requested_state={"commands": writes},
                result="failed",
                duration_ms=int((time.monotonic() - started) * 1000),
                error_category=exc.__class__.__name__,
            )
        raise
