from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterable

from fastapi import HTTPException
from sqlalchemy import Engine, bindparam, func, literal, select
from sqlalchemy.orm import Session

from basswiesn.app.config import (
    IMMUTABLE_PROTECTED_DEVICE_IDS,
    IMMUTABLE_PROTECTED_IPS,
    get_settings,
)
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.core.errors import ProtectionPolicyUnavailable
from basswiesn.app.models import Device
from basswiesn.app.models.core import Setting


WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE", "TELNET", "SSH"}
_immediate_policy = ContextVar("immediate_policy", default=False)


@contextmanager
def immediate_policy_reads() -> Iterator[None]:
    """Fail closed immediately if optional work would block on SQLite."""
    token = _immediate_policy.set(True)
    try:
        yield
    finally:
        _immediate_policy.reset(token)


def _policy_session() -> Session:
    from basswiesn.app.db import SessionLocal

    if not _immediate_policy.get():
        return SessionLocal()
    # Never use a caller's catalog or transaction for authorization. Keep
    # the authoritative mapping and both policy reads fresh and independent.
    from basswiesn.app.db.database import immediate_sqlite_engine

    with SessionLocal() as source:
        bind = source.get_bind()
        if not isinstance(bind, Engine):
            raise ProtectionPolicyUnavailable()
        return Session(immediate_sqlite_engine(bind, readonly=True), autoflush=False)


def canonical_ip(value: str) -> str:
    """Compare equivalent socket addresses; invalid inputs must fail validation."""
    address = ipaddress.ip_address(str(value or "").strip())
    # An IPv4-mapped IPv6 literal reaches the same host. Protection must
    # compare identities, not two spellings of the destination address.
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return str(address.ipv4_mapped)
    return str(address)


def _normalize_ip(value: str) -> str:
    try:
        return canonical_ip(value)
    except ValueError:
        return str(value or "").strip()


def _normalize_device_id(value: str | None) -> str:
    return str(value or "").strip().upper()


def _parse_ip_list(value: str) -> set[str]:
    ips: set[str] = set()
    for item in re.split(r"[\s,;]+", str(value or "").strip()):
        if not item:
            continue
        try:
            ipaddress.ip_address(item)  # Reject malformed persisted policy entries.
            ips.add(_normalize_ip(item))
        except ValueError:
            raise ProtectionPolicyUnavailable() from None
    return ips


def _configured_ips(value: str) -> set[str]:
    env = get_settings().protected_device_ips
    fixed = {_normalize_ip(ip) for ip in (*IMMUTABLE_PROTECTED_IPS, *env) if str(ip or "").strip()}
    return fixed | _parse_ip_list(value)


def _configured_ids(value: str) -> set[str]:
    ids = (*get_settings().protected_device_ids, *re.split(r"[\s,;]+", value))
    return set(IMMUTABLE_PROTECTED_DEVICE_IDS) | {_normalize_device_id(item) for item in ids if _normalize_device_id(item)}


def _policy_value(key: str) -> str:
    try:
        with _policy_session() as db:
            row = db.execute(select(Setting.value).where(Setting.key == key)).one_or_none()
            if row is None:
                return ""
            if not isinstance(row[0], str):
                raise ProtectionPolicyUnavailable()
            return row[0]
    except Exception:
        raise ProtectionPolicyUnavailable() from None


def protected_device_ips() -> set[str]:
    return _configured_ips(_policy_value("protected_device_ips"))


def protected_device_ids() -> set[str]:
    return _configured_ids(_policy_value("protected_device_ids"))


# Compile the query shape once, never the result. UNION ALL preserves duplicate
# keys in damaged stores, so ambiguity can never silently grant access.
_RULES = select(Setting.key, Setting.value).where(
    Setting.key.in_(("protected_device_ips", "protected_device_ids"))
)
_TARGET_POLICY = _RULES.union_all(
    select(literal("mapped_ip"), Device.ip_address).where(
        func.upper(func.trim(Device.device_id)) == bindparam("target_id")
    )
)


def _device_row_by_id(device_id: str | None) -> tuple[dict[str, str] | None, bool]:
    """One current database snapshot for both deny lists and the binding."""
    try:
        with _policy_session() as db:
            values: dict[str, str] = {}
            rows = db.execute(_RULES) if device_id is None else db.execute(_TARGET_POLICY, {"target_id": device_id})
            for key, value in rows:
                if key in values:
                    return None, True
                if not isinstance(value, str):
                    raise ProtectionPolicyUnavailable()
                values[key] = value
            return values, False
    except Exception:
        raise ProtectionPolicyUnavailable() from None


def is_device_access_protected(ip_address: str | None = None, device_id: str | None = None) -> bool:
    """Check the live policy on every call, including after any await or write."""
    ip = _normalize_ip(ip_address)
    identity = _normalize_device_id(device_id)
    if ip in IMMUTABLE_PROTECTED_IPS or identity in IMMUTABLE_PROTECTED_DEVICE_IDS:
        return True
    if not identity:
        return ip in protected_device_ips()
    row, failed = _device_row_by_id(identity)
    if failed or row is None:
        return True
    ips = _configured_ips(row.get("protected_device_ips", ""))
    if ip in ips or identity in _configured_ids(row.get("protected_device_ids", "")):
        return True
    # Discovery can see a new identity before its first catalog commit.
    # An existing mapping to a protected or different IP must still block.
    mapped = _normalize_ip(row.get("mapped_ip"))
    return mapped in ips or bool(ip and mapped and mapped != ip)


def is_protected_ip(value: str) -> bool:
    return _normalize_ip(value) in protected_device_ips()


def is_explicit_discovery_target_protected(
    ip_address: str | None,
    advertised_device_id: str | None,
) -> bool:
    """Apply configured protection before an explicit discovery follow-up.

    A legitimate radio may receive a new DHCP address after a factory reset,
    so discovery cannot treat an old database IP mapping as permanent. The
    multicast-advertised identity and literal reply IP are checked directly
    against the current protection policy before any unicast descriptor read.
    Normal transports continue to use :func:`is_device_access_protected` and
    therefore retain the stricter stored-mapping consistency check.
    """

    row, failed = _device_row_by_id(None)
    return (
        failed or row is None
        or _normalize_ip(ip_address) in _configured_ips(row.get("protected_device_ips", ""))
        or _normalize_device_id(advertised_device_id) in _configured_ids(row.get("protected_device_ids", ""))
    )


def first_protected_ip(values: Iterable[str]) -> str | None:
    """Return the first protected address from an already resolved target.

    Generic URL transports use this after DNS resolution.  Keeping the
    configured and immutable policy lookup here prevents each HTTP caller
    from growing a subtly different protected-device check.
    """

    protected = protected_device_ips()
    for value in values:
        normalized = _normalize_ip(value)
        if normalized and normalized in protected:
            return normalized
    return None


def is_protected_device(device: Device | None) -> bool:
    if device is None:
        return False
    return is_device_access_protected(getattr(device, "ip_address", ""), getattr(device, "device_id", ""))


def filter_unprotected_devices(devices):
    """Filter device objects before creating clients or opening sockets."""
    return [device for device in devices if not is_protected_device(device)]


def _protected_access_detail(
    ip_address: str | None,
    *,
    action: str,
    requester: str = "",
    device_id: str = "",
    method: str = "",
    endpoint: str = "",
) -> dict[str, Any]:
    target = " ".join(part for part in (method, endpoint) if part)
    return {
        "error": "protected_device",
        "message": (
            "Dieses Radio ist vollstaendig geschuetzt. Weder automatische "
            "noch manuelle Netzwerkzugriffe werden serverseitig zugelassen."
        ),
        "action": action,
        "requester": requester,
        "method": method,
        "endpoint": endpoint,
        "target": target,
        "device_id": _normalize_device_id(device_id),
        "ip_address": _normalize_ip(ip_address),
        "protected_device_ips": sorted(protected_device_ips()),
        "protected_device_ids": sorted(protected_device_ids()),
    }


def reject_protected_device_access(
    ip_address: str | None,
    *,
    device_id: str = "",
    action: str,
    requester: str = "",
    method: str = "GET",
    endpoint: str = "",
) -> None:
    """Raise before any HTTP, socket, WebSocket, Telnet, or SSH access."""
    if not is_device_access_protected(ip_address, device_id):
        return
    detail = _protected_access_detail(
        ip_address,
        action=action,
        requester=requester,
        device_id=device_id,
        method=method,
        endpoint=endpoint,
    )
    write_masterlog(
        "protected_device_access_blocked",
        **detail,
    )
    raise HTTPException(status_code=403, detail=detail)


def protected_device_detail(device: Device | None, *, action: str, requester: str = "") -> dict[str, Any]:
    detail = _protected_access_detail(
        getattr(device, "ip_address", "") if device is not None else "",
        action=action,
        requester=requester,
        device_id=getattr(device, "device_id", "") if device is not None else "",
    )
    detail["device_name"] = getattr(device, "name", "") if device is not None else ""
    return detail


def log_protected_block(device: Device | None, *, action: str, requester: str = "", method: str = "", endpoint: str = "") -> None:
    write_masterlog(
        "protected_device_access_blocked",
        device_id=getattr(device, "device_id", "") if device is not None else "",
        device_name=getattr(device, "name", "") if device is not None else "",
        radio_ip=getattr(device, "ip_address", "") if device is not None else "",
        action=action,
        requester=requester,
        method=method,
        endpoint=endpoint,
        protected_device_ips=sorted(protected_device_ips()),
    )


def require_unprotected_device(device: Device | None, *, action: str, requester: str = "", method: str = "", endpoint: str = "") -> None:
    if device is None:
        return
    if not is_protected_device(device):
        return
    log_protected_block(device, action=action, requester=requester, method=method, endpoint=endpoint)
    raise HTTPException(status_code=403, detail=protected_device_detail(device, action=action, requester=requester))


def reject_protected_write_ip(ip_address: str, *, device_id: str = "", action: str, requester: str = "", method: str, endpoint: str = "") -> None:
    reject_protected_device_access(
        ip_address,
        device_id=device_id,
        action=action,
        requester=requester,
        method=method,
        endpoint=endpoint,
    )
