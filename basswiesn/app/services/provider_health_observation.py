"""Persisted provider-health observation, independent of polling and recovery.

This reads local evidence only. Selected source, metadata and reporting remain
separate signals; a successful report does not prove speaker output.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from sqlalchemy.orm import Session

from basswiesn.app.config import get_settings
from basswiesn.app.models import MetadataState, ReportingState
from basswiesn.app.services.device_state import _provider_name, availability_label, provider_readiness
from basswiesn.app.services.health_models import MetadataHealth, ProviderSignals, ReportingHealth, reduce_provider_health
from basswiesn.app.services.provider_registry import SERVICE_MANIFEST
from basswiesn.app.services.reporting_store import historical_receipts


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_timestamp(value: Any) -> datetime | None:
    try:
        if isinstance(value, datetime):
            return _as_utc(value)
        if isinstance(value, str) and value.strip():
            return _as_utc(datetime.fromisoformat(value.strip().replace("Z", "+00:00")))
    except (ValueError, OverflowError):
        return None
    return None


def current_provider_sample(
    sample: datetime | None,
    observed_at: datetime,
    binding_started_at: datetime | None,
) -> bool:
    """Only dated evidence from this playback and the current poll window."""
    at = _as_utc(sample)
    now = _as_utc(observed_at)
    start = _as_utc(binding_started_at)
    return (
        at is not None
        and now is not None
        and (start is None or at >= start)
        and 0 <= (now - at).total_seconds() <= get_settings().playback_state_stale_after_seconds
    )


def fresh_provider_sample(
    item: dict[str, Any],
    kind: str,
    observed_at: datetime,
    binding_started_at: datetime | None,
) -> datetime | None:
    """Return the usable UTC sample time for one source or service observation."""
    if kind not in {"source", "service"}:
        return None
    if item.get(f"{kind}_observed") is not True:
        return None
    # Older snapshots had a single poll timestamp. Once the two clocks are
    # present, a fresh /sources row must never refresh /serviceAvailability.
    field = f"{kind}_seen_at" if "source_seen_at" in item or "service_seen_at" in item else "last_seen"
    sample = _parse_timestamp(item.get(field))
    return sample if current_provider_sample(sample, observed_at, binding_started_at) else None


def preset_provider_availability(
    item: dict[str, Any] | None,
    observed_at: datetime,
    binding_started_at: datetime | None,
) -> bool | None:
    """A preset may have only one supported endpoint. Never reuse a stored verdict."""
    if not isinstance(item, dict):
        return None
    signals = []
    for kind in ("source", "service"):
        if item.get(f"{kind}_observed") is True:
            stamp = fresh_provider_sample(item, kind, observed_at, binding_started_at)
            value = item.get(f"{kind}_available")
            signals.append(value if stamp and isinstance(value, bool) else None)
    return provider_readiness(*signals)


def playback_binding_started_at(stored: dict[str, Any]) -> datetime | None:
    """Return BASSWIESN's normalized playback-binding boundary, if valid.

    The radio HTTP API exposes no STSCertified PID or process generation.  A
    playback start is therefore the strongest local boundary available for
    separating old metadata/reporting observations from a newly selected
    source.  It must not be described as a firmware-process generation.
    """

    keepalive = stored.get("playback_keepalive")
    if not isinstance(keepalive, dict):
        return None
    return _parse_timestamp(keepalive.get("playback_started_at"))


def _provider_health_projection(
    db: Session,
    device_id: str,
    stored: dict[str, Any],
    *,
    current_source: str,
    previous_source: str,
    observed_at: datetime,
    incident_provider: ProviderSignals | None = None,
) -> dict[str, Any] | None:
    """Reduce persisted subsystem evidence for the current radio source."""

    source_invalid = current_source == "INVALID_SOURCE"
    selected = (previous_source if source_invalid else current_source).strip().upper()
    if not selected or selected in {"INVALID_SOURCE", "STANDBY"}:
        return None
    provider_id = _provider_name(selected)
    providers = stored.get("providers")
    matches = [
        value
        for key, value in (providers.items() if isinstance(providers, dict) else ())
        if isinstance(key, str) and _provider_name(key) == provider_id
    ]
    item = matches[0] if len(matches) == 1 and isinstance(matches[0], dict) else {}
    binding_started_at = playback_binding_started_at(stored)
    provider_observed_at = _parse_timestamp(item.get("last_seen"))
    provider_in_binding = (
        None
        if binding_started_at is None or provider_observed_at is None
        else provider_observed_at >= binding_started_at
    )
    if source_invalid:
        # The incident probes supersede both caches, even if inconclusive.
        source_seen_at = service_seen_at = None
        incident = incident_provider or ProviderSignals()
        source_visible = incident.source_visible
        source_available = incident.source_available
        service_available = incident.service_available
    else:
        # /now_playing proves selection, not provider readiness.
        source_visible = True
        source_seen_at = fresh_provider_sample(item, "source", observed_at, binding_started_at)
        service_seen_at = fresh_provider_sample(item, "service", observed_at, binding_started_at)
        source_available = (
            item.get("source_available")
            if source_seen_at and isinstance(item.get("source_available"), bool) else None
        )
        service_available = (
            item.get("service_available")
            if service_seen_at and isinstance(item.get("service_available"), bool) else None
        )
    auth_model = str(SERVICE_MANIFEST.get(provider_id, {}).get("auth_model") or "")
    anonymous_contract = auth_model in {"anonymous", "local"}
    account_available = True if anonymous_contract and source_available is True else None
    auth_valid = account_available
    metadata_row = (
        db.query(MetadataState)
        .filter(MetadataState.device_id == device_id)
        .one_or_none()
    )
    metadata_matches = bool(
        metadata_row is not None
        and provider_id
        in {
            _provider_name(metadata_row.provider or ""),
            _provider_name(metadata_row.source or ""),
        }
    )
    metadata_time = (
        _as_utc(metadata_row.updated_at)
        if metadata_row is not None and metadata_matches
        else None
    )
    metadata_in_binding = (
        None
        if binding_started_at is None or metadata_time is None
        else metadata_time >= binding_started_at
    )
    if metadata_in_binding is False:
        metadata_matches = False
    metadata_health = (
        MetadataHealth.STALE
        if metadata_row is not None and metadata_matches and bool(metadata_row.stale)
        else MetadataHealth.CURRENT
        if metadata_matches
        else MetadataHealth.UNKNOWN
    )

    reporting_row = (
        db.query(ReportingState)
        .filter(
            ReportingState.device_id == device_id,
            ReportingState.provider_id == provider_id,
        )
        .one_or_none()
    )
    reporting_state = str(reporting_row.state or "").strip().upper() if reporting_row else ""
    reporting_time = _as_utc(reporting_row.updated_at) if reporting_row else None
    reporting_in_binding = (
        None
        if binding_started_at is None or reporting_time is None
        else reporting_time >= binding_started_at
    )
    if reporting_row is not None and historical_receipts(db, [reporting_row]):
        reporting_in_binding = False
    if reporting_in_binding is False:
        reporting_state = ""
    reporting_health = (
        ReportingHealth.FAILED
        if reporting_state == "FAILED"
        else ReportingHealth.DEGRADED
        if reporting_state in {"DEGRADED", "RETRY_WAIT"}
        else ReportingHealth.RECOVERED
        if reporting_state == "RECOVERED"
        else ReportingHealth.HEALTHY
        if reporting_state == "SUCCESS"
        else ReportingHealth.UNKNOWN
    )
    evidence: list[dict[str, Any]] = [
        {
            "type": "AUTHORITATIVE_RADIO_SOURCE_READBACK",
            "source": current_source or None,
            "previous_source": previous_source or None,
            "source_invalid": source_invalid,
        },
        {
            "type": "PERSISTED_RADIO_PROVIDER_READBACK",
            "source_observed": source_seen_at is not None,
            "source_visible": source_visible if source_seen_at else None,
            "source_available": source_available if source_seen_at else None,
            "source_seen_at": source_seen_at.isoformat() if source_seen_at else None,
            "service_observed": service_seen_at is not None,
            "service_available": service_available if service_seen_at else None,
            "service_seen_at": service_seen_at.isoformat() if service_seen_at else None,
            "auth_model": auth_model or None,
            "updated_at": (
                provider_observed_at.isoformat()
                if provider_observed_at is not None
                else None
            ),
            "current_playback_binding": provider_in_binding,
        },
        {
            "type": "METADATA_HEALTH",
            "state": metadata_health.value,
            "matching_contract": metadata_matches,
            "updated_at": metadata_time.isoformat() if metadata_time is not None else None,
            "current_playback_binding": metadata_in_binding,
        },
        {
            "type": "REPORTING_HEALTH",
            "state": reporting_health.value,
            "contract_state": reporting_state or None,
            "last_http_status": reporting_row.last_http_status if reporting_row else None,
            "updated_at": reporting_time.isoformat() if reporting_time is not None else None,
            "current_playback_binding": reporting_in_binding,
        },
        {
            "type": "PLAYBACK_BINDING_BOUNDARY",
            "started_at": (
                binding_started_at.isoformat()
                if binding_started_at is not None
                else None
            ),
            "firmware_process_generation": "NOT_ESTABLISHED",
        },
    ]
    if source_invalid and incident_provider is not None:
        evidence.extend(incident_provider.evidence)
    assessment = reduce_provider_health(
        ProviderSignals(
            source_invalid=source_invalid,
            source_visible=source_visible,
            source_available=source_available,
            service_available=service_available,
            account_available=account_available,
            auth_valid=auth_valid,
            metadata_health=metadata_health,
            reporting_health=reporting_health,
            last_success=(
                min(service_seen_at, source_seen_at)
                if service_seen_at is not None and source_seen_at is not None
                and source_available is True
                and service_available is True
                and account_available is True
                and auth_valid is True
                else None
            ),
            evidence=evidence,
        ),
        since=observed_at,
    )
    return {
        "provider_id": provider_id,
        "assessment": assessment,
        "source_invalid": source_invalid,
        "source_visible": source_visible,
        "source_available": source_available,
        "service_available": service_available,
        "account_available": account_available,
        "auth_valid": auth_valid,
        "auth_model": auth_model,
        "metadata_health": metadata_health,
        "reporting_health": reporting_health,
        "evidence": evidence,
        "availability": availability_label(provider_readiness(source_available, service_available)),
        "association": availability_label(account_available),
        "observed_at": observed_at,
    }
