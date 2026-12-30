"""Explicit split between persistent radio settings and volatile runtime state."""

from dataclasses import asdict, dataclass, field
from datetime import datetime
import json
import re
from typing import Any
import xml.etree.ElementTree as ET

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.db.repositories import DeviceRepository, EndpointRevision
from basswiesn.app.core.rejections import StateConflict
from basswiesn.app.services.protected_devices import is_protected_device, require_unprotected_device
from basswiesn.app.services.radio_client_factory import radio_client_for
from basswiesn.app.services.settings_contract import SettingValue, read_setting_element, setting_response
from basswiesn.app.models import Device, RuntimeState, utc_now
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.core.xml_safety import parse_xml
from basswiesn.app.services.provider_registry import SERVICE_MANIFEST

RUNTIME_FIELDS = {"current_source", "now_playing", "playback_state", "selected_content_item", "provider_initialized", "provider_state", "service_availability", "providers", "current_preset", "errors"}


def runtime_state_key(device_id: str) -> str:
    return f"device:{device_id}:runtime_state"


def read_runtime_snapshot(db: Session, device_id: str) -> tuple[RuntimeState | None, dict[str, Any] | None]:
    """An absent snapshot is normal. An unreadable one must not authorize recovery."""
    row = db.query(RuntimeState).filter(RuntimeState.key == runtime_state_key(device_id)).one_or_none()
    if row is None:
        return None, {}
    try:
        decoded = json.loads(row.value or "{}")
    except (TypeError, ValueError, RecursionError):
        return row, None
    return row, decoded if isinstance(decoded, dict) else None


def load_runtime_state(db: Session, device_id: str) -> tuple[RuntimeState | None, dict[str, Any]]:
    row, decoded = read_runtime_snapshot(db, device_id)
    if decoded is None:
        raise StateConflict("Stored playback snapshot is unreadable.")
    return row, decoded


def save_runtime_state(db: Session, device_id: str, payload: dict[str, Any], *, commit: bool = True) -> RuntimeState:
    key = runtime_state_key(device_id)
    row = db.query(RuntimeState).filter(RuntimeState.key == key).one_or_none()
    if row is None:
        row = RuntimeState(key=key)
        db.add(row)
    row.value = json.dumps(payload, ensure_ascii=False)
    row.updated_at = utc_now()
    if commit:
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            row = db.query(RuntimeState).filter(RuntimeState.key == key).one()
            row.value = json.dumps(payload, ensure_ascii=False)
            row.updated_at = utc_now()
            db.commit()
    return row


def update_runtime_state(db: Session, device_id: str, **changes: object) -> dict[str, Any]:
    _row, current = load_runtime_state(db, device_id)
    current.update({key: value for key, value in changes.items() if key in RUNTIME_FIELDS})
    save_runtime_state(db, device_id, current)
    return current


def needs_fresh_identity(device: Device) -> bool:
    # A cached <info> is retained for diagnosis. A heartbeat or SSDP descriptor
    # cannot undo a later conflict and make that old XML authoritative again.
    return device.discovery_method in {"setup_ssdp_info_failed", "live_identity_conflict"}


def conflicted_discovery_method(previous: str) -> str:
    return previous if previous == "setup_ssdp_info_failed" else "live_identity_conflict"


def invalidate_live_identity(device: Device) -> None:
    device.identity_verified = False
    device.discovery_method = conflicted_discovery_method(device.discovery_method)


def confirm_live_identity(device: Device) -> None:
    # Only the explicit setup identity check may lift its stricter block.
    if device.discovery_method == "setup_ssdp_info_failed":
        return
    if device.discovery_method == "live_identity_conflict":
        device.discovery_method = "live_info"
    device.identity_verified = True


def _has_backoff(keepalive: dict[str, Any]) -> bool:
    return bool(
        keepalive.get("consecutive_failures") or keepalive.get("failure_count")
        # A skipped poll (e.g. safe mode) is not itself a transport failure.
        or keepalive.get("next_retry_at")
        or keepalive.get("backoff_seconds") or keepalive.get("rediscovery_failure_count")
        or keepalive.get("circuit_state") in ("open", "half_open")
    )


def pending_recovery(db: Session, device: Device) -> EndpointRevision | None:
    """Freeze the failed observation before I/O, not after an ORM refresh."""
    if needs_fresh_identity(device):
        return None
    row, state = load_runtime_state(db, device.device_id)
    keepalive = state.get("playback_keepalive") if isinstance(state, dict) else None
    if device.reachable and not device.failure_count and not device.last_failed_at:
        if not isinstance(keepalive, dict) or not _has_backoff(keepalive):
            return None
    return endpoint_revision(device, row)


def endpoint_revision(device: Device, row: RuntimeState | None) -> EndpointRevision:
    """Pin the endpoint and the runtime snapshot from the same observation."""
    return EndpointRevision(
        device.id, device.device_id, device.ip_address, device.discovery_method,
        device.reachable, device.failure_count, device.last_failed_at,
        runtime_state_key(device.device_id), row.updated_at if row else None,
    )


def recover_verified_endpoint(db: Session, device: Device, before: EndpointRevision | None) -> bool:
    """Reconcile transport health on a complete, identity-bound foreground read.

    The caller owns the transaction. Never promote a stored identity, change
    playback history or write on each poll of an already healthy remote.
    """
    if before is None or (before.identity, before.address) != (device.device_id, device.ip_address):
        return False
    if needs_fresh_identity(device) or is_protected_device(device):
        return False
    if not DeviceRepository(db).recover_endpoint(before, utc_now()):
        return False
    clear_verified_endpoint_backoff(db, device)
    return True


def clear_verified_endpoint_backoff(
    db: Session, device: Device, *, rediscovered_from_ip: str | None = None,
) -> None:
    """Reconcile a verified endpoint in the caller's transaction, not playback.

    A matching /info or validated SSDP descriptor supersedes the old transport
    failures. Neither proves a source is playing or authorizes another write.
    """
    row, stored = load_runtime_state(db, device.device_id)
    if not isinstance(stored, dict):
        return
    keepalive = stored.get("playback_keepalive", {})
    if not isinstance(keepalive, dict):
        return
    if rediscovered_from_ip is None and not _has_backoff(keepalive):
        return
    keepalive.update({
        "consecutive_failures": 0, "failure_count": 0, "paused": False,
        "next_retry_at": "", "backoff_seconds": 0, "circuit_state": "closed",
        "skip_reason": "", "last_error": "", "rediscovery_failure_count": 0,
        "next_rediscovery_interval_seconds": 5 * 60,
    })
    if rediscovered_from_ip is not None:
        moved = rediscovered_from_ip and rediscovered_from_ip != device.ip_address
        keepalive.update({
            "last_rediscovery_at": utc_now().isoformat(),
            "rediscovery_status": "ip_changed" if moved else "endpoint_verified",
            "rediscovered_from_ip": rediscovered_from_ip,
            "rediscovered_to_ip": device.ip_address,
        })
    stored["playback_keepalive"] = keepalive
    if row is None:
        row = RuntimeState(key=runtime_state_key(device.device_id))
        db.add(row)
    row.value = json.dumps(stored, ensure_ascii=False)
    row.updated_at = utc_now()


def runtime_from_now_playing(xml: str) -> dict[str, Any]:
    root = _safe_root(xml)
    if root is None:
        return {}
    content = root.find(".//ContentItem")
    metadata_tags = {
        "track",
        "title",
        "artist",
        "album",
        "imageurl",
        "arturl",
        "art",
    }
    now_playing: dict[str, str | None] = {}
    for child in root:
        normalized_tag = child.tag.rsplit("}", 1)[-1].casefold()
        if child.text is not None:
            now_playing[child.tag] = child.text.strip()
        elif normalized_tag in metadata_tags:
            # Presence is meaningful for live metadata: an explicit empty
            # optional field clears the previous value for this selection.
            now_playing[child.tag] = None
    return {
        "current_source": root.attrib.get("source", "") or (content.attrib.get("source", "") if content is not None else ""),
        "playback_state": root.findtext("playStatus", root.attrib.get("playStatus", "")),
        "now_playing": now_playing,
        "selected_content_item": dict(content.attrib) if content is not None else {},
    }


@dataclass
class SettingsState:
    bass: object = None
    language: object = None
    clockDisplay: object = None
    systemtimeout: object = None
    errors: dict[str, str] = field(default_factory=dict)


@dataclass
class RuntimeStateSnapshot:
    current_source: str = ""
    now_playing: dict[str, str] = field(default_factory=dict)
    playback_state: str = ""
    selected_content_item: dict[str, str] = field(default_factory=dict)
    provider_initialized: bool = False
    provider_state: list[dict[str, object]] = field(default_factory=list)
    service_availability: list[dict[str, str]] = field(default_factory=list)
    providers: dict[str, dict[str, Any]] = field(default_factory=dict)
    current_preset: int | None = None
    errors: dict[str, str] = field(default_factory=dict)


def _safe_root(xml: str) -> ET.Element | None:
    try:
        return ET.fromstring(xml or "")
    except ET.ParseError:
        return None


PROVIDER_ALIASES = {
    "LOCAL INTERNET RADIO": "LOCAL_INTERNET_RADIO",
    "INTERNET RADIO": "INTERNET_RADIO",
    "RADIO BROWSER": "RADIO_BROWSER",
    "SPOTIFY CONNECT": "SPOTIFY",
    "STORED MUSIC": "STORED_MUSIC",
    "LOCAL MUSIC": "LOCAL_MUSIC",
}


def _provider_name(value: str) -> str:
    name = (value or "").strip().upper().replace("-", "_").replace(" ", "_")
    return PROVIDER_ALIASES.get(name.replace("_", " "), PROVIDER_ALIASES.get(name, name or "unknown_provider"))


def _status_ready(value: str) -> bool | None:
    """Reduce an explicit wire status without manufacturing readiness.

    Retained hardware ``/sources`` snapshots use the explicit values READY and
    UNAVAILABLE.  A missing or future status value is therefore evidence of an
    observed row, but not evidence for either availability outcome.
    """

    status = (value or "").strip().upper()
    if status in {"READY", "AVAILABLE", "OK", "TRUE", "1"}:
        return True
    if status in {"UNAVAILABLE", "ERROR", "FALSE", "0"}:
        return False
    return None


def _merge_status_observation(
    previous: bool | None,
    current: bool | None,
    *,
    previous_observed: bool,
) -> bool | None:
    """Summarize account rows while retaining an unknown outcome.

    A provider is usable if any observed account is explicitly ready.  It is
    unavailable only when every observed account is explicitly unavailable;
    otherwise its aggregate availability remains unknown.
    """

    if not previous_observed:
        return current
    if previous is True or current is True:
        return True
    if previous is None or current is None:
        return None
    return False


def _provider_entry(name: str, last_seen: str) -> dict[str, Any]:
    config = SERVICE_MANIFEST.get(name, {})
    return {
        "available": None,
        "ready": None,
        "visible_in_sources": False,
        "source_observed": False,
        "source_available": None,
        "service_observed": False,
        "service_available": None,
        "can_add": bool(config.get("can_add", False)),
        "can_remove": bool(config.get("can_remove", False)),
        "provider_id": config.get("provider_id"),
        "source_status": "",
        "service_status": "",
        "last_seen": last_seen,
    }


def _provider_root(xml: str, envelopes: set[str], expected_device_id: str) -> ET.Element | None:
    try:
        root = parse_xml(xml)
    except (ET.ParseError, LookupError, ValueError):
        return None
    if root.tag not in envelopes:
        return None
    # Some firmware omits deviceID. An explicit but empty or foreign ID is
    # different: no part of that response can be attributed to this room.
    if expected_device_id and any(
        value.strip().upper() != expected_device_id.upper()
        for node in root.iter()
        for key, value in node.attrib.items() if key.lower() == "deviceid"
    ):
        return None
    return root


def parse_sources_xml(
    xml: str, last_seen: str = "", *, expected_device_id: str = "", require_valid: bool = False,
) -> tuple[list[dict[str, object]], dict[str, dict[str, Any]]]:
    root = _provider_root(xml, {"sources", "sourceList"}, expected_device_id)
    if root is None:
        if require_valid:
            raise ValueError("Invalid sources response")
        return [], {}
    rows: list[dict[str, object]] = []
    providers: dict[str, dict[str, Any]] = {}
    # The hardware WebAPI uses sourceItem. Older integrations/fixtures also
    # supply source: both are observations, not an absent provider. Do not
    # interpret arbitrary nested XML fields as source records.
    for source in root:
        if source.tag not in {"sourceItem", "source"}:
            continue
        raw_name = source.attrib.get("source") or source.attrib.get("type") or source.findtext("name", "")
        if not raw_name or not raw_name.strip():
            continue
        name = _provider_name(raw_name)
        status = source.attrib.get("status") or source.findtext("status") or ""
        item = {
            "source": name,
            "status": status,
            "source_account": source.attrib.get("sourceAccount", "") or source.findtext("sourceAccount", ""),
            "credential_present": bool(source.attrib.get("secret") or source.findtext("credential", "")),
        }
        rows.append(item)
        entry = providers.setdefault(name, _provider_entry(name, last_seen))
        previous_observed = bool(entry["source_observed"])
        entry["visible_in_sources"] = True
        entry["source_observed"] = True
        current = _status_ready(status)
        entry["source_available"] = _merge_status_observation(
            entry["source_available"],
            current,
            previous_observed=previous_observed,
        )
        entry["available"] = entry["source_available"]
        entry["ready"] = False if entry["available"] is False else None
        if entry["source_available"] is current:
            entry["source_status"] = status
        entry["source_seen_at"] = last_seen
    return rows, providers


def parse_service_availability_xml(
    xml: str, last_seen: str = "", *, expected_device_id: str = "", require_valid: bool = False,
) -> tuple[list[dict[str, str]], dict[str, dict[str, Any]]]:
    root = _provider_root(xml, {"serviceAvailability", "services"}, expected_device_id)
    if root is None:
        if require_valid:
            raise ValueError("Invalid service availability response")
        return [], {}
    rows: list[dict[str, str]] = []
    providers: dict[str, dict[str, Any]] = {}
    # 27.0.6 emits serviceAvailability/services/service with type and
    # isAvailable. Do not treat either XML envelope as a provider.
    nodes = root.findall("service")
    if root.tag == "serviceAvailability":
        nodes += root.findall("services/service")
    for node in nodes:
        names = {_provider_name(v) for v in (
            node.get("type"), node.get("service"), node.get("source"), node.get("name"),
            node.findtext("service"),
        ) if v and v.strip()}
        if len(names) != 1:
            continue
        name = names.pop()
        if not re.fullmatch(r"[A-Z0-9_]{1,80}", name):
            continue
        fields = [node.get(k, "").strip() for k in ("isAvailable", "status", "available") if k in node.attrib]
        fields.extend((field.text or "").strip() for field in node.findall("status"))
        if (node.text or "").strip():
            fields.append((node.text or "").strip())
        states = {_status_ready(value) if value.upper() != "FAILED" else False for value in fields}
        if "isAvailable" in node.attrib and node.get("isAvailable") not in {"true", "false", "0", "1"}:
            states.add(None)
        state = states.pop() if len(states) == 1 else None
        status = fields[0] if state is not None else ""
        item = {"service": name, "status": status, "raw_tag": node.tag}
        reason = node.get("reason", "")
        if re.fullmatch(r"[A-Z][A-Z0-9_]{1,95}", reason):
            item["reason"] = reason
        rows.append(item)
        entry = providers.setdefault(name, _provider_entry(name, last_seen))
        # Service records describe the same service, not separate accounts.
        # A conflicting duplicate must never turn into a positive observation.
        if entry["service_observed"] and entry["service_available"] != state:
            state = None
        entry["service_observed"] = True
        entry["service_available"] = state
        entry["available"] = state
        entry["ready"] = False if state is False else None
        entry["service_status"] = status if state is not None else ""
        entry["service_seen_at"] = last_seen
    return rows, providers


def service_observation(xml: str, source: str, *, expected_device_id: str = "") -> bool | None:
    _, providers = parse_service_availability_xml(xml, expected_device_id=expected_device_id)
    observation = providers.get(_provider_name(source), {}).get("service_available")
    return observation if isinstance(observation, bool) else None


def provider_readiness(*signals: bool | None) -> bool | None:
    """Require agreement across the signals being evaluated, preserving unknowns."""
    if any(signal is False for signal in signals):
        return False
    return True if signals and all(signal is True for signal in signals) else None


def availability_label(value: bool | None) -> str:
    return "AVAILABLE" if value is True else "UNAVAILABLE" if value is False else "UNKNOWN"


def merge_provider_maps(*maps: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for provider_map in maps:
        for name, item in provider_map.items():
            target = merged.setdefault(name, _provider_entry(name, item.get("last_seen", "")))
            for kind in ("source", "service"):
                if item.get(f"{kind}_observed"):
                    for field_name in ("observed", "available", "status", "seen_at"):
                        key = f"{kind}_{field_name}"
                        target[key] = item.get(key)
                    target["last_seen"] = item.get("last_seen", "")

    for target in merged.values():
        source_ok = target.get("source_available")
        service_ok = target.get("service_available")
        target["visible_in_sources"] = target["source_observed"]
        # Preserve the old availability signal for single-endpoint consumers.
        # Readiness is a different question: both planes must agree positively.
        target["available"] = service_ok if target["service_observed"] else source_ok
        target["ready"] = provider_readiness(source_ok, service_ok)
    return merged


def _persist_provider_health(
    db: Session,
    device_id: str,
    providers: dict[str, dict[str, Any]],
    *,
    observed_at: datetime,
) -> None:
    """Project explicit radio provider evidence into the 1.6 health model."""

    from basswiesn.app.repositories.research_state_repository import (
        ResearchStateRepository,
    )
    from basswiesn.app.services.health_models import (
        ProviderSignals,
        reduce_provider_health,
    )

    repository = ResearchStateRepository(db)
    for provider_id, item in providers.items():
        source_observed = bool(item.get("source_observed"))
        service_observed = bool(item.get("service_observed"))
        source_visible = bool(item.get("visible_in_sources")) if source_observed else None
        source_available = item.get("source_available") if source_observed else None
        service_available = item.get("service_available") if service_observed else None
        auth_model = str(SERVICE_MANIFEST.get(provider_id, {}).get("auth_model") or "")
        anonymous_contract = auth_model in {"anonymous", "local"}
        account_available = True if anonymous_contract and source_available is True else None
        assessment = reduce_provider_health(
            ProviderSignals(
                source_visible=source_visible,
                source_available=source_available,
                service_available=service_available,
                account_available=account_available,
                auth_valid=account_available,
                last_success=observed_at if item["ready"] is True and account_available is True else None,
                evidence=[
                    {
                        "type": "AUTHORITATIVE_RADIO_PROVIDER_READBACK",
                        "source_observed": source_observed,
                        "source_visible": source_visible,
                        "source_available": source_available,
                        "source_status": item.get("source_status") or None,
                        "service_observed": service_observed,
                        "service_available": service_available,
                        "auth_model": auth_model or None,
                    }
                ],
            ),
            since=observed_at,
        )
        repository.upsert_provider_health(
            device_id,
            provider_id,
            assessment,
            source=provider_id,
            availability=availability_label(item["ready"]),
            association=availability_label(account_available),
        )


def _setting_value(name: str, xml: str, identity: str) -> SettingValue:
    root = setting_response(xml, identity)
    if name == "clockDisplay":
        return read_setting_element("clockConfig", root)
    field = "powersaving" if name == "systemtimeout" and len(root) else name
    observed = read_setting_element(field, root)
    # Keep the older diagnostic API's language ID and timeout text. The
    # writer compares normalized values instead, using the same validation.
    if name == "language":
        return (root.text or "").strip()
    if name == "systemtimeout":
        return ET.tostring(root, encoding="unicode").strip() if len(root) else (root.text or "").strip()
    return observed


@dataclass(frozen=True)
class DiagnosticTarget:
    row_id: int
    identity: str
    address: str

    @classmethod
    def capture(cls, db: Session, device: Device) -> "DiagnosticTarget":
        target = cls(device.id, device.device_id, device.ip_address)
        target.check(db)
        return target

    def check(self, db: Session) -> None:
        # A long status/export request may outlive the room at this address.
        current = DeviceRepository(db).current_polling_target(self.row_id, self.identity, self.address)
        if current is None or needs_fresh_identity(current):
            raise StateConflict("Diagnostic target changed; refresh the device list.")
        require_unprotected_device(current, action="diagnostics", requester="radio_state")

    def reserve(self, db: Session) -> None:
        repository = DeviceRepository(db)
        # Under the short write lock, verify identity with this session only.
        current = (repository.current_polling_target(self.row_id, self.identity, self.address)
                   if repository.reserve_binding(self.row_id, self.identity, self.address) else None)
        if current is None or needs_fresh_identity(current):
            db.rollback()
            raise StateConflict("Diagnostic target changed; refresh the device list.")


async def read_device_state(device: Device, db: Session) -> dict[str, Any]:
    from basswiesn.app.repositories.research_state_repository import ResearchStateRepository
    from basswiesn.app.services.device_policy import policy_for_device

    target = DiagnosticTarget.capture(db, device)
    research = ResearchStateRepository(db)
    initial = research.provider_revisions(target.identity)
    policy = policy_for_device(device, db)
    client = radio_client_for(device, purpose="manual_diagnostics", trigger="api", policy=policy,
                              factory=SoundTouchClient)
    settings = SettingsState()
    runtime = RuntimeStateSnapshot()
    raw: dict[str, str] = {}

    for name, endpoint in (("bass", "/bass"), ("language", "/language"), ("clockDisplay", "/clockDisplay"), ("systemtimeout", "/systemtimeout")):
        try:
            raw[endpoint] = await client.get_xml(endpoint)
            setattr(settings, name, _setting_value(name, raw[endpoint], device.device_id))
        except Exception as exc:
            settings.errors[name] = str(exc)
        target.check(db)

    write_masterlog("runtime_state_parse_start", device_id=device.device_id)
    for endpoint in ("/sources", "/now_playing", "/serviceAvailability", "/presets"):
        try:
            raw[endpoint] = await client.get_xml(endpoint)
        except Exception as exc:
            runtime.errors[endpoint] = str(exc)
        target.check(db)

    source_providers: dict[str, dict[str, Any]] = {}
    availability_providers: dict[str, dict[str, Any]] = {}
    last_seen = utc_now().isoformat()
    if raw.get("/sources"):
        runtime.provider_state, source_providers = parse_sources_xml(
            raw["/sources"], last_seen, expected_device_id=device.device_id,
        )
        runtime.provider_initialized = len(runtime.provider_state) > 1
    if raw.get("/serviceAvailability"):
        runtime.service_availability, availability_providers = parse_service_availability_xml(
            raw["/serviceAvailability"], last_seen, expected_device_id=device.device_id,
        )
    runtime.providers = merge_provider_maps(source_providers, availability_providers)
    if raw.get("/now_playing"):
        from .remote_playback import preset_from_snapshot, radio_xml

        try:
            root = radio_xml(raw["/now_playing"], "nowPlaying", device.device_id)
        except ET.ParseError:
            runtime.errors["/now_playing"] = "malformed XML"
        except ValueError as exc:
            runtime.errors["/now_playing"] = str(exc)
        else:
            content = root.find(".//ContentItem")
            runtime.current_source = root.attrib.get("source", "") or (content.attrib.get("source", "") if content is not None else "")
            runtime.playback_state = root.findtext("playStatus", root.attrib.get("playStatus", ""))
            runtime.now_playing = {child.tag: (child.text or "").strip() for child in root if child.text}
            runtime.selected_content_item = dict(content.attrib) if content is not None else {}
            if raw.get("/presets"):
                try:
                    runtime.current_preset = preset_from_snapshot(root, raw["/presets"], device.device_id)
                except ET.ParseError:
                    runtime.errors["/presets"] = "malformed XML"
                except ValueError as exc:
                    runtime.errors["/presets"] = str(exc)

    payload = {"device_id": device.device_id, "settings_state": asdict(settings), "runtime_state": asdict(runtime)}
    if runtime.providers:
        target.reserve(db)
        current = research.provider_revisions(target.identity)
        unchanged = {key: value for key, value in runtime.providers.items() if current.get(key) == initial.get(key)}
        _persist_provider_health(db, target.identity, unchanged, observed_at=utc_now())
    # A player poll can commit a newer session during any of the XML reads.
    # The diagnostic snapshot is response-only; persist just provider health.
    db.commit()
    target.check(db)
    write_masterlog("runtime_state_parse_complete", device_id=device.device_id, providers=list(runtime.providers))
    return payload
