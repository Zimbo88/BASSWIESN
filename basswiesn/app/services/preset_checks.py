"""Evaluate complementary preset evidence without a transport, DB query or write.

A matching stored selection, an available provider and audible playback are
different propositions. In particular a missing read is *not* an empty slot.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from basswiesn.app.models import Preset, PresetMutation, Station
from basswiesn.app.services.logo_validation import validate_logo_reference
from basswiesn.app.services.preset_contract import (
    _canonical_preset_source_account, _canonical_xml, _locations_match, _locations_select_same_station,
)
from basswiesn.app.services.provider_health_observation import preset_provider_availability
from basswiesn.app.services.provider_registry import SERVICE_MANIFEST, normalize_source_name
from basswiesn.app.services.stream_compat import analyze_stream_url

Record = dict[str, Any]


@dataclass(frozen=True)
class Readback:
    live: bool
    rows: dict[int, Record]
    observed_at: str | None
    providers: dict[str, Record]
    error: str = ""
    binding: datetime | None = None


def _preset_check(
    check_id: str,
    status: str,
    message: str,
    *,
    evidence: Record | None = None,
    affects_verdict: bool = True,
) -> Record:
    return {
        "id": check_id,
        "status": status,
        "message": message,
        "evidence": evidence or {},
        "affects_verdict": affects_verdict,
    }


def _preset_verdict(checks: list[Record]) -> str:
    statuses = {
        str(item.get("status") or "UNKNOWN").upper()
        for item in checks
        if item.get("affects_verdict", True)
    }
    if "BROKEN" in statuses:
        return "BROKEN"
    if "WARNING" in statuses:
        return "WARNING"
    if "UNKNOWN" in statuses:
        return "UNKNOWN"
    return "VALID"


def _radio_check(readback: Readback) -> Record:
    status = "UNKNOWN"
    if readback.live:
        status = "BROKEN" if readback.error else "VALID"
    return _preset_check(
        "radio_readback", status,
        readback.error or ("live /presets readback received" if readback.live else "using persisted radio snapshot"),
        evidence={"live": readback.live, "observed_at": readback.observed_at},
    )


def _location_check(local: str, radio: str, matches: bool) -> Record:
    if not local and not radio:
        return _preset_check("slot_content", "VALID", "slot is empty on both sides")
    if not local:
        return _preset_check("local_mapping", "WARNING", "radio slot exists without a BASSWIESN mapping")
    if not radio:
        return _preset_check("radio_slot", "BROKEN", "BASSWIESN mapping exists but radio slot is empty")
    if matches:
        return _preset_check("location", "VALID", "radio and BASSWIESN locations match")
    evidence = {"local": local, "radio": radio}
    if _locations_select_same_station(local, radio):
        return _preset_check("location", "WARNING",
            "same station selection uses a different BASSWIESN origin or normalized payload", evidence=evidence)
    return _preset_check("location", "BROKEN", "radio and BASSWIESN locations differ", evidence=evidence)


def _source_check(source: str) -> Record:
    contract = SERVICE_MANIFEST.get(source)
    if not source or contract is None:
        status, message = "BROKEN", "preset source is missing or unrecognized"
    elif contract.get("contract_status") == "CONFIRMED":
        status, message = "VALID", "source uses a confirmed BASSWIESN contract"
    elif contract.get("contract_status") == "UNSUPPORTED":
        status, message = "WARNING", "source depends on an unsupported or obsolete provider contract"
    else:
        status, message = "WARNING", "source contract is not confirmed for local preset playback"
    return _preset_check("source", status, message, evidence={"source": source})


def _provider_check(readback: Readback, source: str, checked_at: datetime) -> Record:
    provider = readback.providers.get(source) if source else None
    available = preset_provider_availability(provider, checked_at, readback.binding)
    if available is True:
        status, message = "VALID", "provider is reported available"
    elif available is False:
        status, message = "BROKEN", "provider is reported unavailable"
    else:
        status, message = "UNKNOWN", "provider availability was not observed"
    return _preset_check("provider_availability", status, message, evidence=provider)


def _station_checks(row: Preset | None, station: Station | None, stream: Record) -> list[Record]:
    if row is None:
        return []
    if station is None:
        if row.station_id:
            return [_preset_check("station_mapping", "BROKEN", "referenced BASSWIESN station no longer exists")]
        return [_preset_check("station_mapping", "WARNING", "preset has no BASSWIESN station mapping")]
    info = analyze_stream_url(station.stream_url_resolved or station.stream_url, station.stream_mime)
    if info.is_hls or info.compatibility_score < 40:
        status = "BROKEN"
    elif not info.is_direct_audio or info.compatibility_score < 70:
        status = "WARNING"
    else:
        status = "VALID"
    message = info.compatibility_warning or f"{info.stream_format or 'unknown'} compatibility score {info.compatibility_score}"
    return [
        _preset_check("station_mapping", "VALID", "BASSWIESN station mapping exists", evidence={"station_id": station.id}),
        _preset_check("codec", status, message, evidence=info.to_dict()),
        _preset_check("stream_reachability", str(stream.get("status") or "UNKNOWN"),
                      str(stream.get("reason") or "run an explicit checker refresh to test the stream"), evidence=stream),
    ]


def _local_data(row: Preset | None, station: Station | None, art_mode: str) -> Record:
    source = row.source if row else ""
    return {
        "source": source,
        "source_account": _canonical_preset_source_account(source, row.source_account if row else ""),
        "location": row.location if row else "",
        "title": station.name if station else "",
        "provider": station.provider if station else source,
        "stream_url": station.stream_url if station else "",
        "logo_mode": art_mode,
        "logo": validate_logo_reference(station.image_url) if station else {
            "configured": False, "valid": False, "verification": "not_configured", "reason": "Kein lokaler Sender",
        },
        "xml": row.content_item_xml if row else "",
    }


def _radio_data(row: Record) -> Record:
    return {
        "source": row.get("source", ""), "source_account": str(row.get("source_account") or ""),
        "location": row.get("location", ""), "title": row.get("item_name", ""),
        "provider": row.get("source", ""), "container_art": row.get("container_art", ""),
        "xml": row.get("content_item_xml", ""),
    }


def _changed_fields(local: Record, radio: Record) -> list[str]:
    fields = [key for key in ("source", "location") if local[key] != radio[key]]
    if local["xml"] and radio["xml"] and _canonical_xml(local["xml"]) != _canonical_xml(radio["xml"]):
        fields.append("xml")
    return fields


def _account_checks(row: Preset | None, local: str, radio: str, observed: bool) -> list[Record]:
    checks = []
    if observed:
        checks.append(_preset_check(
            "source_account", "VALID" if local == radio else "BROKEN",
            "sourceAccount matches" if local == radio else "sourceAccount differs between radio and BASSWIESN",
            evidence={"local": local, "radio": radio},
        ))
    stored = str(row.source_account or "") if row else ""
    if stored != local:
        checks.append(_preset_check(
            "local_source_account_storage", "WARNING",
            "stored legacy sourceAccount is ignored; LOCAL_INTERNET_RADIO requires an empty value",
            evidence={"stored": stored, "effective": local},
        ))
    return checks


def _mutation_data(mutation: PresetMutation | None) -> Record | None:
    if mutation is None:
        return None
    return {
        "id": mutation.mutation_id, "revision": mutation.revision, "state": mutation.state,
        "diverged": bool(mutation.diverged), "backup_ref": mutation.backup_ref, "error": mutation.error,
    }


def evaluate_slot(
    button: int, readback: Readback, checked_at: datetime, *, row: Preset | None, station: Station | None,
    stream: Record, mutation: PresetMutation | None, art_mode: str,
) -> Record:
    local = _local_data(row, station, art_mode)
    radio = _radio_data(readback.rows.get(button, {}))
    matches = _locations_match(local["location"], radio["location"])
    checks = [_radio_check(readback)]
    if not readback.error:
        checks.append(_location_check(local["location"], radio["location"], matches))
    if local["location"] or radio["location"]:
        source = normalize_source_name(radio["source"] or local["source"], fallback="")
        checks.append(_source_check(source))
        checks.extend(_account_checks(row, local["source_account"], radio["source_account"], not readback.error))
        checks.extend(_station_checks(row, station, stream))
        checks.append(_provider_check(readback, source, checked_at))
    checks.append(_preset_check("hardware_button_playability", "UNKNOWN",
                                "physical preset-button playback requires a manual step", affects_verdict=False))
    if mutation is not None and mutation.diverged:
        checks.append(_preset_check("mutation", "BROKEN", "preset mutation is marked divergent", evidence={
            "mutation_id": mutation.mutation_id, "revision": mutation.revision, "state": mutation.state,
        }))
    verdict = _preset_verdict(checks)
    return {
        "button": button, "state": verdict.lower(), "verdict": verdict,
        "message": next((item["message"] for item in checks if item["status"] == verdict), "preset checks complete"),
        "checks": checks, "changed_fields": [] if matches or readback.error else _changed_fields(local, radio),
        "location_match": matches, "mutation": _mutation_data(mutation), "basswiesn": local, "radio": radio,
        "local_location": local["location"], "radio_location": radio["location"],
        "local_source": local["source"], "radio_source": radio["source"],
    }
