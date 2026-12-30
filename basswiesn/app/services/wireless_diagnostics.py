"""Identity-bound wireless reads and an explicitly requested, one-shot survey.

A survey is a radio command, not a harmless GET option. Its firmware-specific
completion schema is not established here: an acknowledgement never certifies
completion. This module does not add profiles, reconnect or change credentials.
"""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from hashlib import sha256
import json
from typing import Any, cast
from uuid import uuid4
from xml.etree import ElementTree as ET

from defusedxml import ElementTree as SafeXML  # type: ignore[import-untyped]
from sqlalchemy.orm import Session

from basswiesn.app.models import ConfigBackup, Device
from basswiesn.app.services.action_journal import record_action, record_transport_attempt
from basswiesn.app.services.device_settings_writer import ClientFactory, IdentityMismatch, verify_settings_identity
from basswiesn.app.services.device_transactions import device_fingerprint, device_transaction
from basswiesn.app.services.radio_snapshot import snapshot_root
from basswiesn.app.services.protected_devices import require_unprotected_device
from basswiesn.app.services.zone_changes import Zone


# NetworkService.proto enum order also matters for captured numeric events.
INTERFACE_TYPES = ("NO_INTERFACE", "WIFI_INTERFACE", "ETHERNET_INTERFACE")
NETWORK_STATES = (
    "NETWORK_UNKNOWN", "NETWORK_WIFI_CONNECTED", "NETWORK_WIFI_CONNECTING",
    "NETWORK_WIFI_DISCONNECTED", "NETWORK_ENTERED_AP_MODE", "NETWORK_EXITED_AP_MODE",
    "NETWORK_WIFI_RADIO_OFF", "NETWORK_ETHERNET_CONNECTED", "NETWORK_ETHERNET_DISCONNECTED",
)
NETWORK_SIGNALS = ("INVALID_SIGNAL", "POOR_SIGNAL", "MARGINAL_SIGNAL", "GOOD_SIGNAL", "EXCELLENT_SIGNAL")
STATS_SIGNALS = dict(zip(("Invalid", "Poor", "Marginal", "Good", "Excellent"), NETWORK_SIGNALS, strict=True))


class WirelessDiagnosticError(Exception):
    def __init__(self, detail: dict[str, Any]) -> None:
        self.detail = detail
        super().__init__(str(detail["code"]))


def _profile(xml: str, identity: str) -> ET.Element:
    # Do not invent a root-name allowlist from undocumented firmware variants.
    # We only expose the already observed direct child `ssid`, never secrets or
    # unknown attributes. Bounded DTD-free XML and contradictory IDs still fail.
    if not xml or len(xml.encode()) > 131072:
        raise ValueError("missing or excessive profile response")
    root = cast(ET.Element, SafeXML.fromstring(xml, forbid_dtd=True))
    if root.get("deviceID", identity).upper() != identity.upper():
        raise IdentityMismatch("wireless profile belongs to another radio")
    if len(root.findall("ssid")) != 1:
        raise ValueError("active SSID missing or ambiguous")
    return root


def network_observation(network: str, active: str, identity: str) -> dict[str, Any]:
    """One credential-free projection shared by diagnostics and Wi-Fi writes."""
    parsed = snapshot_root(network, "networkInfo", identity)
    count = parsed.get("wifiProfileCount", "")
    if count and (not count.isascii() or not count.isdecimal() or len(count) > 5):
        raise ValueError("invalid profile count")
    public_network = ET.Element("networkInfo", {"wifiProfileCount": count} if count else {})
    interface_types: list[str] = []
    # The protobuf contract and retained SoundTouch 20/30 responses wrap the
    # repeated rows in ``<interfaces>``.  Do not silently accept an invented
    # flattened shape here: otherwise a valid response is projected as if it
    # contained no interface evidence at all.
    for interface in parsed.findall("./interfaces/interface"):
        interface_type = interface.get("type", "")
        if (
            interface_type in INTERFACE_TYPES
            and interface_type not in interface_types
        ):
            interface_types.append(interface_type)
        public_attributes: dict[str, str] = {}
        if interface_type in INTERFACE_TYPES:
            public_attributes["type"] = interface_type
        state = interface.get("state", "")
        if state in NETWORK_STATES:
            public_attributes["state"] = state
        signal = interface.get("signal", "")
        if signal in NETWORK_SIGNALS:
            public_attributes["signal"] = signal
        interface_ssid = interface.get("ssid", "")
        if (
            len(interface_ssid) <= 128
            and not any(ord(char) < 32 for char in interface_ssid)
        ):
            public_attributes["ssid"] = interface_ssid
        ET.SubElement(public_network, "interface", public_attributes)
    profile = _profile(active, identity)
    return {"wifi_profile_count": int(count) if count else None,
            "active_ssid": profile.findtext("ssid", ""),
            "network_interface_types": interface_types,
            "network_xml": ET.tostring(public_network, encoding="unicode"),
            "unknown_fields_omitted": True}


def channel_hint(khz: int | None, running: bool) -> tuple[str | None, int | None]:
    """Conservative frequency-grid hint. Never use as a tuning instruction."""
    if not running or not khz or khz % 1000:
        return None, None
    mhz = khz // 1000
    if 2412 <= mhz <= 2472 and (mhz - 2407) % 5 == 0:
        return "2.4", (mhz - 2407) // 5
    if mhz == 2484:
        return "2.4", 14
    number, remainder = divmod(mhz - 5000, 5)
    if not remainder and number in (*range(36, 65, 4), *range(100, 145, 4), *range(149, 166, 4)):
        return "5", number
    return None, None


def net_stats_observation(xml: str, identity: str) -> dict[str, Any]:
    """Project only evidenced, non-identifying wireless fields from ``/netStats``.

    Hardware captures also contain the SSID, MAC address, IPv4 address and a
    device serial number.  None of those values are needed to diagnose link
    quality, so this parser deliberately never returns them.  ``frequencyKHz``
    has repeatedly been observed as ``0``; it is exposed as an opaque firmware
    value and must not be interpreted as a measured channel frequency.
    """
    if not xml or len(xml.encode()) > 131072:
        raise ValueError("missing or excessive netStats response")
    root = cast(ET.Element, SafeXML.fromstring(xml, forbid_dtd=True))
    return net_stats_fields(root, identity)


def net_stats_fields(root: ET.Element, identity: str) -> dict[str, Any]:
    """Same non-identifying projection for bounded live and saved XML."""
    if root.tag.split("}")[-1] != "network-data":
        raise ValueError("unexpected netStats root")
    devices = root.findall("./devices/device")
    if len(devices) != 1 or not devices[0].get("deviceID"):
        raise ValueError("netStats device missing or ambiguous")
    if devices[0].get("deviceID", "").upper() != identity.upper():
        raise IdentityMismatch("netStats belongs to another radio")
    wireless = [
        interface
        for interface in devices[0].findall("./interfaces/interface")
        if (interface.findtext("kind", "").strip().lower() == "wireless")
    ]
    if len(wireless) != 1:
        raise ValueError("wireless interface missing or ambiguous")
    interface = wireless[0]
    if any(len(interface.findall(field)) > 1 for field in ("kind", "running", "rssi", "frequencyKHz")):
        raise ValueError("ambiguous wireless measurement")
    running_text = interface.findtext("running", "").strip().lower()
    if running_text not in {"true", "false"}:
        raise ValueError("invalid wireless running state")
    signal = interface.findtext("rssi", "").strip()
    if signal and signal not in STATS_SIGNALS:
        signal = ""
    frequency_text = interface.findtext("frequencyKHz", "").strip()
    if frequency_text and (
        not frequency_text.isascii()
        or not frequency_text.isdecimal()
        or len(frequency_text) > 12
    ):
        raise ValueError("invalid wireless frequency value")
    frequency = int(frequency_text) if frequency_text else None
    band, channel = channel_hint(frequency, running_text == "true")
    return {
        "net_stats_available": True,
        "wireless_interface_kind": "Wireless",
        "wireless_interface_running": running_text == "true",
        "wireless_signal_label": signal or None,
        "wireless_frequency_khz_raw": frequency,
        "wireless_band_ghz": band,
        "wireless_channel_hint": channel,
        "net_stats_unknown_fields_omitted": True,
    }


async def wireless_diagnostics(
    db: Session, device: Device, *, survey: bool, client_factory: ClientFactory,
    guard: Callable[[Session, Device], None],
) -> dict[str, Any]:
    frozen = device_fingerprint(device)
    identity, address = frozen[:2]
    result: dict[str, Any] = {"device_id": identity, "survey_xml": "", "survey_requested": survey,
        "verified": False, "automatic_retry": False, "reconciliation_required": False,
        "supports_multiple_profiles": None}
    backup_ref, attempted = "", False
    code = "WIRELESS_PREFLIGHT_FAILED"
    job = f"wireless-{uuid4().hex}"
    try:
        async with device_transaction([identity]):
            def unchanged() -> None:
                db.refresh(device)
                if device_fingerprint(device) != frozen:
                    raise IdentityMismatch("stored target changed")
                require_unprotected_device(device, action="wireless_diagnostics", requester="manual")
                if survey:
                    guard(db, device)

            unchanged()
            client = client_factory(address, device_id=identity, request_purpose="wireless_diagnostics", trigger="manual")

            async def observe() -> dict[str, Any]:
                unchanged()
                info = await client.get_xml("/info")
                root = snapshot_root(info, "info", identity)
                if root.get("deviceID", "").upper() != identity.upper():
                    raise IdentityMismatch("missing live identity")
                if survey:
                    snapshot_root(frozen[4], "info", identity)
                    verify_settings_identity(device, info)
                unchanged()
                network = await client.get_xml("/networkInfo")
                unchanged()
                active = await client.get_xml("/getActiveWirelessProfile")
                observation = network_observation(network, active, identity)
                unchanged()
                # /netStats is useful on the observed firmware family but is
                # not a universal API contract.  Its absence must not turn a
                # safe profile read into a false radio-health failure.
                try:
                    stats = net_stats_observation(await client.get_xml("/netStats"), identity)
                except IdentityMismatch:
                    raise
                except Exception:
                    stats = {"net_stats_available": False}
                observation.update(stats)
                observation["wireless_medium_not_reflected_by_network_info"] = bool(
                    stats.get("wireless_interface_kind") == "Wireless"
                    and "WIFI_INTERFACE" not in observation["network_interface_types"]
                )
                unchanged()
                # A diagnostic read is allowed for safe, unknown hardware; a
                # radio command additionally needs an exact known profile and
                # may not interfere with unowned group participants.
                if survey:
                    zone = await client.get_xml("/getZone")
                    snapshot_root(zone, "zone", identity)
                    if not Zone.parse(zone, device_id=identity).standalone(identity):
                        raise ValueError("survey requires a standalone radio")
                unchanged()
                return observation

            before = await observe()
            if not survey:
                return {**result, **before, "status": "OBSERVED"}
            result["job_id"] = job
            serialized = json.dumps({"schema": 1, "before": before}, sort_keys=True)
            digest = sha256(serialized.encode()).hexdigest()
            backup = ConfigBackup(device_id=identity, path="http8090:wireless-survey-start", content=serialized)
            db.add(backup)
            db.flush()
            backup_id = backup.id
            backup_ref = f"config-backup:{backup_id}:sha256:{digest}"
            result["backup_ref"] = backup_ref

            def ledger(phase: str) -> None:
                record_action(db, job_id=job, device_id=identity, ip_address=address, action="wireless_survey",
                    phase=phase, trigger="manual", backup_ref=backup_ref, verified=False, result="PENDING_READBACK")
                db.commit()

            def integrity() -> None:
                unchanged()
                stored = db.get(ConfigBackup, backup_id, populate_existing=True)
                if stored is None or stored.device_id != identity or sha256(stored.content.encode()).hexdigest() != digest:
                    raise ValueError("wireless START missing or changed")

            def same_profile(actual: dict[str, Any]) -> bool:
                # Signal strength is volatile. SSID/profile count are the
                # established stable fields, not the raw XML byte sequence.
                return all(before[key] == actual[key] for key in ("wifi_profile_count", "active_ssid"))

            ledger("WIRELESS_START")
            integrity()
            code = "WRITE_PRECONDITION_FAILED"
            if not same_profile(await observe()):
                raise ValueError("network changed while START persisted")
            ledger("WIRELESS_SURVEY_INTENT")
            integrity()
            if not same_profile(await observe()):
                raise ValueError("network changed while intent persisted")
            integrity()
            attempted = True
            code = "WIRELESS_SURVEY_OUTCOME_UNKNOWN"
            try:
                await client.post_xml("/performWirelessSiteSurvey", '<PerformWirelessSiteSurvey timeout="8" />')
                # No established schema to safely project. Withhold raw data:
                # regex redaction cannot identify arbitrary credential fields.
                result["response_received"] = True
            except Exception:
                result["response_received"] = False
            try:
                after = await observe()
                result.update(after)
                result["network_state_preserved"] = same_profile(after)
            except IdentityMismatch:
                raise
            except Exception:
                result["readback_unavailable"] = True
            integrity()
            ledger("WIRELESS_SURVEY_PENDING")
            return {**result, "ok": False, "status": "PENDING_READBACK", "code": code,
                    "reconciliation_required": True, "completion_verified": False,
                    "message": "Survey sent once. Completion is not established; no retry or network change was requested."}
    except (Exception, asyncio.CancelledError) as exc:
        db.rollback()
        if isinstance(exc, IdentityMismatch):
            code = "IDENTITY_MISMATCH"
        detail = {**result, "ok": False, "status": "DIVERGED" if attempted else "BLOCKED", "code": code,
                  "reconciliation_required": attempted}
        if survey:
            record_transport_attempt(device_id=identity, ip_address=address, action="wireless_survey", job_id=job, trigger="manual",
                phase=detail["status"], result=detail["status"], backup_ref=backup_ref, error_category=code, verified=False)
        if isinstance(exc, asyncio.CancelledError):
            raise
        raise WirelessDiagnosticError(detail) from None
