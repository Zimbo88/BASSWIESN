"""Compare the stored /info endpoint, never radio ownership or setup eligibility."""
from __future__ import annotations

from collections.abc import Set
from ipaddress import IPv4Address
import re
from typing import Literal
from xml.etree.ElementTree import ParseError

from basswiesn.app.core.xml_safety import parse_xml

TargetMatch = Literal["SAME", "DIFFERENT", "UNKNOWN"]
_ID = re.compile(r"[0-9A-Fa-f]{12}")
_RESERVED_IDS = {"00" * 6, "FF" * 6}  # Unspecified and broadcast, never device identities.
# A Marge base URL, not a navigation URL. Do not repair malformed input or
# accept userinfo, escapes, paths, query strings, fragments or control bytes.
_BASE = re.compile(r"(https?)://([a-z0-9.-]{1,253})(?::([1-9][0-9]{0,4}))?/?", re.ASCII | re.I)
_DNS = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")


def _valid_ipv4(host: str) -> bool:
    try:
        ip = IPv4Address(host)
    except ValueError:
        return False
    return not (ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved
                or ip.is_unspecified or host.startswith("0."))


def saved_marge_target(
    info_xml: str, *, device_id: str, identity_verified: bool, target_host: str,
    cloud_port: int, protected_ips: Set[str],
) -> TargetMatch:
    """Return only a comparison code for a preselected, unprotected device."""
    if (not identity_verified or not _ID.fullmatch(device_id)
            or device_id.upper() in _RESERVED_IDS
            or not info_xml or len(info_xml) > 65536
            or not _valid_ipv4(target_host) or target_host in protected_ips
            or type(cloud_port) is not int or not 1 <= cloud_port <= 65535):
        return "UNKNOWN"
    try:
        root = parse_xml(info_xml)
    except (ParseError, ValueError, LookupError):
        return "UNKNOWN"
    observed = root.get("deviceID", "")
    if (root.tag != "info" or not _ID.fullmatch(observed)
            or observed.upper() != device_id.upper()):
        return "UNKNOWN"
    nodes = root.findall("margeURL")
    if len(nodes) != 1 or len(nodes[0]) or nodes[0].attrib:
        return "UNKNOWN"
    address = _BASE.fullmatch(nodes[0].text or "")
    if not address:
        return "UNKNOWN"
    scheme, host, port = address.groups()
    host = host.lower()
    number = int(port) if port else (443 if scheme.lower() == "https" else 80)
    if number > 65535 or host in protected_ips:
        return "UNKNOWN"
    if not _valid_ipv4(host) and host != "basswiesn" and not _DNS.fullmatch(host):
        return "UNKNOWN"
    # This compares literal endpoints. In particular a DNS name is not
    # resolved and cannot establish that two servers are distinct machines.
    return "SAME" if (host, number) == (target_host, cloud_port) else "DIFFERENT"
