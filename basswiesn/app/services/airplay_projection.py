"""Project AirPlay evidence from stored radio readbacks, without starting workers."""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
import json
from typing import Any, Mapping
import xml.etree.ElementTree as ET

from sqlalchemy.orm import Session

from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.models import (
    AirPlayReadinessState,
    Device,
    DeviceCapabilitiesState,
    DeviceFirmwareProfile,
    utc_now,
)
from basswiesn.app.repositories.research_state_repository import ResearchStateRepository, aware_utc
from basswiesn.app.services.airplay_readiness import assess_airplay_readiness
from basswiesn.app.services.protected_devices import is_protected_device

AIRPLAY_TRANSIENT_EVIDENCE_TTL_SECONDS = 300


def _safe_json(value: str | None, fallback: Any) -> Any:
    try:
        decoded = json.loads(value or "")
    except (TypeError, ValueError):
        return fallback
    return decoded


def _xml_fields(xml_text: str) -> dict[str, str]:
    try:
        root = parse_xml(xml_text or "")
    except (ET.ParseError, ValueError, LookupError):
        return {}
    result = {str(key).lower(): str(value).strip() for key, value in root.attrib.items()}
    for node in root.iter():
        name = node.tag.rsplit("}", 1)[-1].lower()
        text = str(node.text or "").strip()
        if text and name not in result:
            result[name] = text
        for key, value in node.attrib.items():
            result.setdefault(str(key).lower(), str(value).strip())
    return result


def _first_text(values: Mapping[str, Any], *names: str) -> str | None:
    for name in names:
        value = str(values.get(name.lower()) or "").strip()
        if value:
            return value
    return None


def _profile_for_device(
    db: Session, device: Device, capabilities: DeviceCapabilitiesState | None,
) -> DeviceFirmwareProfile | None:
    if capabilities is not None and capabilities.firmware_profile_key:
        return (
            db.query(DeviceFirmwareProfile)
            .filter(DeviceFirmwareProfile.profile_key == capabilities.firmware_profile_key)
            .one_or_none()
        )
    # Without an explicit device/profile binding, accept only one exact
    # firmware match.  Model-family guesses are not readiness evidence.
    firmware = str(device.firmware or "").strip()
    if not firmware:
        return None
    matches: list[DeviceFirmwareProfile] = []
    for candidate in db.query(DeviceFirmwareProfile).all():
        version = str(candidate.version or "").strip()
        build = str(candidate.build or "").strip()
        if firmware == version or (
            version
            and build
            and firmware.startswith(f"{version}.")
            and build in firmware
        ):
            matches.append(candidate)
            if len(matches) > 1:
                break
    return matches[0] if len(matches) == 1 else None


def _source_visibility(
    capabilities: DeviceCapabilitiesState | None,
    runtime_state: Mapping[str, Any],
) -> tuple[bool | None, list[dict[str, Any]]]:
    evidence: list[dict[str, Any]] = []
    current = str(runtime_state.get("current_source") or "").strip().upper()
    if current == "AIRPLAY":
        return True, [{"source": "persisted_radio_now_playing", "value": "AIRPLAY"}]

    provider_rows = runtime_state.get("provider_state")
    if isinstance(provider_rows, list) and provider_rows:
        visible = any(
            str(row.get("source") or "").strip().upper() == "AIRPLAY"
            for row in provider_rows
            if isinstance(row, Mapping)
        )
        evidence.append({"source": "persisted_sources_readback", "airplay": visible})
        return visible, evidence

    providers = runtime_state.get("providers")
    if isinstance(providers, Mapping) and providers:
        item = next(
            (
                value
                for name, value in providers.items()
                if str(name).strip().upper() == "AIRPLAY" and isinstance(value, Mapping)
            ),
            None,
        )
        if item is not None:
            visible = bool(item.get("visible_in_sources"))
            evidence.append({"source": "persisted_provider_map", "airplay": visible})
            return visible, evidence

    if capabilities is not None:
        sources = _safe_json(capabilities.sources_json, [])
        if isinstance(sources, list) and sources:
            visible = any(str(value).strip().upper() == "AIRPLAY" for value in sources)
            evidence.append({"source": "persisted_capability_sources", "airplay": visible})
            return visible, evidence
        if capabilities.supports_airplay is False:
            evidence.append({"source": "persisted_capability", "supports_airplay": False})
            return False, evidence
    return None, evidence


def project_airplay_readiness_from_persisted(
    db: Session,
    device: Device,
    *,
    runtime_state: Mapping[str, Any] | None = None,
) -> AirPlayReadinessState | None:
    """Derive readiness only from already persisted/read-back evidence.

    No discovery, mDNS lookup, radio request or socket operation is performed.
    """

    if is_protected_device(device):
        return None
    runtime = dict(runtime_state or {})
    info = _xml_fields(device.info_xml)
    capabilities = (
        db.query(DeviceCapabilitiesState)
        .filter(DeviceCapabilitiesState.device_id == device.device_id)
        .one_or_none()
    )
    profile = _profile_for_device(db, device, capabilities)
    previous = (
        db.query(AirPlayReadinessState)
        .filter(AirPlayReadinessState.device_id == device.device_id)
        .one_or_none()
    )
    firmware = (
        str(device.firmware or "").strip()
        or (str(profile.version or "").strip() if profile is not None else "")
        or (_first_text(info, "softwareversion", "firmwareversion") or "")
        or None
    )
    product_id = (
        (str(profile.product_id or "").strip() if profile is not None else "")
        or (_first_text(info, "productid", "product_id", "productcode") or "")
        or None
    )
    variant = (
        (str(profile.variant or "").strip() if profile is not None else "")
        or (_first_text(info, "variant", "variantmode") or "")
        or None
    )
    platform = (str(profile.platform or "").strip() if profile is not None else "") or None
    observed = utc_now()
    previous_expiry = (
        aware_utc(previous.expires_at)
        if previous is not None and previous.expires_at is not None
        else None
    )
    previous_transient_fresh = bool(
        previous_expiry is not None and previous_expiry > observed
    )
    source_visible, evidence = _source_visibility(capabilities, runtime)
    source_observed_now = source_visible is not None
    if (
        source_visible is None
        and previous is not None
        and previous_transient_fresh
    ):
        source_visible = previous.source_visible

    carried = {
        "auth_hardware_detected": previous.auth_hardware_detected if previous and previous_transient_fresh else None,
        "sts_registered": previous.sts_registered if previous and previous_transient_fresh else None,
        "mdns_visible": previous.mdns_visible if previous and previous_transient_fresh else None,
        "pairing_ready": previous.pairing_ready if previous and previous_transient_fresh else None,
        "ptp_ready": previous.ptp_ready if previous and previous_transient_fresh else None,
        "audio_ready": previous.audio_ready if previous and previous_transient_fresh else None,
    }
    if previous is not None and previous_expiry is not None and not previous_transient_fresh:
        evidence.append(
            {
                "source": "transient_airplay_evidence_expired",
                "expired_at": previous_expiry.isoformat(),
            }
        )
    if profile is not None:
        evidence.append(
            {
                "source": "firmware_profile",
                "profile_key": profile.profile_key,
                "evidence_class": "persisted",
            }
        )
    if firmware or product_id or variant or platform:
        evidence.append(
            {
                "source": "persisted_identity",
                "firmware_present": bool(firmware),
                "product_id_present": bool(product_id),
                "variant_present": bool(variant),
                "platform_present": bool(platform),
            }
        )
    if not evidence and previous is None:
        # Creating rows for completely evidence-free placeholders would make
        # an UNKNOWN assessment look newly observed.
        return None

    readiness = assess_airplay_readiness(
        firmware_version=firmware,
        product_id=product_id,
        variant=variant,
        platform=platform,
        source_visible=source_visible,
        evidence=tuple(evidence),
        **carried,
    )
    if profile is not None and profile.auth_hardware_expected is not None:
        readiness = replace(
            readiness,
            auth_hardware_expected=bool(profile.auth_hardware_expected),
        )
    carries_transient_gate = any(value is not None for value in carried.values())
    expires_at = (
        previous_expiry
        if carries_transient_gate and previous_expiry is not None
        else observed + timedelta(seconds=AIRPLAY_TRANSIENT_EVIDENCE_TTL_SECONDS)
        if source_observed_now
        else None
    )
    return ResearchStateRepository(db).upsert_airplay_readiness(
        device.device_id,
        readiness,
        observed_at=observed,
        expires_at=expires_at,
        provenance="PERSISTED_RADIO_READBACK",
    )
