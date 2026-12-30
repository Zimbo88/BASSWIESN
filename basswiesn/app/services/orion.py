import base64
import binascii
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlparse

from sqlalchemy.orm import Session

from basswiesn.app.config import get_settings, is_safe_radio_host
from basswiesn.app.models import Setting, Station
from basswiesn.app.services.stream_compat import analyze_stream_url
from basswiesn.app.services.stream_tuning import StationTuning


ORION_STATION_PATH = "/core02/svc-bmx-adapter-orion/prod/orion/station"


class OrionLocationError(ValueError):
    pass


@dataclass(frozen=True)
class StationDescriptor:
    name: str
    stream_url: str
    image_url: str = ""
    tunein_id: str = ""
    stream_url_resolved: str = ""
    stream_format: str = ""
    stream_mime: str = ""
    compatibility_warning: str = ""
    # Opaque reference to a one-start LAB offer. Never encode a second URL
    # from the browser here; only our verified catalogue can supply that.
    stream_offer: str = ""


def station_by_contract_key(db: Session, station_id: str) -> Station | None:
    """Resolve stored identity without fetching a descriptor or probing a stream."""
    station = db.query(Station).filter(Station.provider_station_id == str(station_id)).one_or_none()
    if station is None and str(station_id).isdigit():
        station = db.query(Station).filter(Station.id == int(station_id)).one_or_none()
    if station is None:
        for candidate in db.query(Station).order_by(Station.id).all():
            descriptor = StationDescriptor(candidate.name, candidate.stream_url, candidate.image_url,
                candidate.provider_station_id, stream_url_resolved=candidate.stream_url_resolved,
                stream_format=candidate.stream_format, stream_mime=candidate.stream_mime,
                compatibility_warning=candidate.compatibility_warning)
            if station_contract_key(descriptor) == str(station_id):
                return candidate
    return station


def encode_orion_data(descriptor: StationDescriptor) -> str:
    payload = {
        "name": descriptor.name,
        "streamUrl": descriptor.stream_url,
        "imageUrl": descriptor.image_url,
    }
    if descriptor.stream_url_resolved:
        payload["streamUrlResolved"] = descriptor.stream_url_resolved
    if descriptor.stream_format:
        payload["streamFormat"] = descriptor.stream_format
    if descriptor.stream_mime:
        payload["streamMime"] = descriptor.stream_mime
    if descriptor.compatibility_warning:
        payload["compatibilityWarning"] = descriptor.compatibility_warning
    if descriptor.tunein_id:
        payload["tuneinId"] = descriptor.tunein_id
    if descriptor.stream_offer:
        payload["streamOffer"] = descriptor.stream_offer
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return quote(base64.urlsafe_b64encode(raw).decode("ascii"))


def decode_orion_data(data: str) -> dict[str, str]:
    if not isinstance(data, str) or not data or len(data) > 32_768:
        raise OrionLocationError("invalid Orion station descriptor")
    try:
        decoded_data = unquote(data)
        padded = decoded_data + "=" * (-len(decoded_data) % 4)
        raw = base64.urlsafe_b64decode(padded)
        value = json.loads(raw.decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise OrionLocationError("invalid Orion station descriptor") from exc
    if not isinstance(value, dict):
        raise OrionLocationError("invalid Orion station descriptor")
    return value


def _host_from_request_header(value: str) -> str:
    host = (value or "").split(",", 1)[0].strip()
    if not host:
        return ""
    parsed = urlparse(f"http://{host}" if "://" not in host else host)
    return parsed.hostname or ""


def _saved_lan_host(db: Session | None) -> str:
    if db is None:
        return ""
    row = db.query(Setting).filter(Setting.key == "lan_host").one_or_none()
    return (row.value if row and row.value else "").strip()


def _host_from_base_url(value: str) -> str:
    return (urlparse(value or "").hostname or "").strip()


def _orion_base_url(db: Session | None = None, request_host: str = "") -> str:
    settings = get_settings()
    candidates = (
        # A safe request host is direct evidence for the currently reachable
        # BASSWIESN instance.  Explicit process configuration comes next.
        # A UI-saved host from an older LAN remains a fallback only.
        _host_from_request_header(request_host),
        settings.lan_host if settings.lan_host_configured else "",
        _host_from_base_url(settings.local_base_url) if settings.local_base_url_configured else "",
        _saved_lan_host(db),
        settings.lan_host,
        _host_from_base_url(settings.local_base_url),
    )
    for host in candidates:
        if host and is_safe_radio_host(host):
            return f"http://{host}:{settings.cloud_port}"
    raise OrionLocationError("BASSWIESN Host IP setzen: keine sichere LAN Host-IP fuer Orion-Playback erkannt.")


def station_location_builder(
    db: Session | None = None, request_host: str = "",
) -> Callable[[StationDescriptor], str]:
    """Resolve the current LAN once per response, never cache it across requests."""
    base_url = _orion_base_url(db=db, request_host=request_host)

    def location(descriptor: StationDescriptor) -> str:
        return f"{base_url}{ORION_STATION_PATH}?data={encode_orion_data(descriptor)}"

    return location


def station_location(descriptor: StationDescriptor, db: Session | None = None, request_host: str = "") -> str:
    return station_location_builder(db=db, request_host=request_host)(descriptor)


def _is_playlist_url(url: str) -> bool:
    path = url.split("?", 1)[0].lower()
    return path.endswith((".m3u", ".m3u8", ".pls"))


def station_contract_key(descriptor: StationDescriptor) -> str:
    supplied = (descriptor.tunein_id or "").strip()
    if supplied:
        return supplied
    identity = f"{descriptor.name}\0{descriptor.stream_url}".encode("utf-8")
    return hashlib.sha256(identity).hexdigest()[:20]


def playback_response(
    descriptor: StationDescriptor, *, base_url: str | None = None, alternate_url: str | None = None,
    tuning: StationTuning | None = None,
) -> dict:
    stream_url = descriptor.stream_url_resolved or descriptor.stream_url
    analysis = analyze_stream_url(descriptor.stream_url, descriptor.stream_mime, resolved_url=stream_url)
    has_playlist = _is_playlist_url(stream_url) or analysis.is_hls
    stream = {
        "streamUrl": stream_url,
        "hasPlaylist": has_playlist,
        "isRealtime": True,
        "autoSelect": True,
        "connectingTimeout": 20,
        "bufferingTimeout": 30,
        "startAtLivePoint": True,
        "_links": {},
    }
    provider_base = (base_url or get_settings().local_base_url).rstrip("/")
    station_key = quote(station_contract_key(descriptor), safe="")
    streams = [stream]
    if tuning and not alternate_url and not has_playlist:
        stream.update(tuning.fields())
    if alternate_url and alternate_url != stream_url and not has_playlist:
        # The firmware's repeated BMX.Audio.Stream has no priority field.
        # Both inputs have passed the same direct-live-stream checks.
        streams.append({**stream, "streamUrl": alternate_url, "_links": {}})
    return {
        "name": descriptor.name,
        "imageUrl": descriptor.image_url,
        "streamType": "liveRadio",
        "isFavorite": False,
        "audio": {
            "streamUrl": stream_url,
            "hasPlaylist": has_playlist,
            "isRealtime": True,
            "maxTimeout": 60,
            # The protobuf field is repeated because a provider may offer
            # genuine alternatives.  Repeating one URL hundreds of times is
            # neither a fallback nor part of the confirmed contract.
            "streams": streams,
        },
        "_links": {
            "bmx_nowplaying": {
                "href": f"{provider_base}/bmx/orion/now-playing/station/{station_key}",
                "useInternalClient": "ALWAYS",
            },
            "bmx_reporting": {
                "href": f"{provider_base}/bmx/orion/reporting/station/{station_key}"
            },
        },
        # BASSWIESN's local provider explicitly disables provider inactivity.
        # This is a server policy value, not a guessed Bose firmware default.
        "restrictions": {"inactivityTimeout": 0},
    }
