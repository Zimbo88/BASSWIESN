"""One explicit LAB selection. A BMX offer is not a second /select or a retry."""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
import json
import re
from typing import Any
import unicodedata
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi import Request
from sqlalchemy.orm import Session

from basswiesn.app.core.device_ingress import canonical_peer
from basswiesn.app.models import Device, RuntimeState, Setting, Station
from basswiesn.app.services.device_transactions import device_fingerprint
from basswiesn.app.services.offline_mode import offline_mode
from basswiesn.app.services.playback_safety_gate import is_private_timed_airplay_reference
from basswiesn.app.services.protected_devices import is_device_access_protected
from basswiesn.app.services.setup_rebuild.audio_safety import load_audio_safety
from basswiesn.app.services.stream_compat import blocked_station_format, is_hls_stream, probe_stream_reachability
from basswiesn.app.services.stream_tuning import StationTuning, StreamChoice


class ReserveUnavailable(ValueError):
    pass


def catalog_revision(row: Station) -> str:
    # Include the resolved URL actually embedded in the provider contract.
    fields = [row.id, row.name, row.stream_url, row.stream_url_original, row.stream_url_resolved,
              row.provider, row.provider_station_id, row.image_url, row.stream_format, row.stream_codec,
              row.stream_mime, row.is_direct_audio, row.is_hls, row.internal, row.purpose, row.lab_only]
    return sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()


def _address(row: Station) -> str:
    url = row.stream_url_resolved or row.stream_url
    try:
        parsed = urlsplit(url)
        if (row.provider in {"LOCAL_INTERNET_RADIO", "RADIO_BROWSER"}
                and not (row.internal or row.lab_only or row.purpose or row.is_hls)
                and row.is_direct_audio == 1 and parsed.hostname and not parsed.username
                and parsed.password is None and not parsed.fragment and not parsed.query
                and parsed.scheme in {"http", "https"} and parsed.port in {None, 80, 443}):
            return url
    except ValueError:
        pass
    raise ReserveUnavailable


def _allowed(db: Session) -> bool:
    return (db.query(Setting.value).filter_by(key="ui_mode").scalar() == "lab"
            and offline_mode(db) != "strict")


async def _check(url: str) -> dict[str, Any]:
    try:
        return await asyncio.wait_for(probe_stream_reachability(url, timeout=2, public_only=True), 5)
    except (TimeoutError, OSError, ValueError):
        raise ReserveUnavailable from None


def _direct(proof: dict[str, Any]) -> bool:
    return (proof.get("status") == "VALID" and proof.get("http_status") in {200, 206}
            and proof.get("reachable") is True and not proof.get("protected")
            and proof.get("mime") in {"audio/mpeg", "audio/mp3", "audio/aac", "audio/aacp"})


def confirmed_unavailable(proof: dict[str, Any]) -> bool:
    """Local timeouts or policy refusals are not evidence that a station is gone."""
    return (proof.get("status") == "BROKEN" and proof.get("reachable") is False
            and proof.get("http_status") in {404, 410} and not proof.get("protected"))


def _reserve(db: Session, primary: Station, request: object) -> Station:
    if not isinstance(request, dict) or set(request) != {"id", "primary_revision", "reserve_revision"}:
        raise ReserveUnavailable
    identity = request["id"]
    if type(identity) is not int or not 0 < identity < 2**63 or identity == primary.id or not _allowed(db):
        raise ReserveUnavailable
    reserve = db.get(Station, identity)
    if reserve is None:
        raise ReserveUnavailable
    pair = primary, reserve
    expected = request["primary_revision"], request["reserve_revision"]
    if tuple(map(catalog_revision, pair)) != expected:
        raise ReserveUnavailable
    first, second = map(_address, pair)
    if first == second:
        raise ReserveUnavailable
    return reserve


async def choose(db: Session, primary: Station, request: object, *, preview: bool) -> Station:
    reserve = _reserve(db, primary, request)
    if preview:
        return primary
    pair = primary, reserve
    expected = tuple(map(catalog_revision, pair))
    first, second = map(_address, pair)
    proof = await _check(first)
    if _direct(proof):
        selected = primary
    elif confirmed_unavailable(proof):
        if not _direct(await _check(second)):
            raise ReserveUnavailable
        selected = reserve
    else:
        raise ReserveUnavailable
    # Neither a browser selection nor a provider response owns the catalogue.
    for row in pair:
        db.refresh(row)
    if tuple(map(catalog_revision, pair)) != expected or not _allowed(db):
        raise ReserveUnavailable
    return selected


# A name is a pre-filter, not proof of programme identity. The LAB user
# confirms this explicitly. Do not silently drop regions or channel numbers.
_FORMAT = re.compile(r" (?:[-–—] )?[(\[]?(?:mp3|aac[p+]?|\d{2,3} ?k(?:bit/s|bps))[)\]]?$")
_TTL_SECONDS = 30


def _programme(name: str) -> str:
    value = " ".join(unicodedata.normalize("NFC", name).lower().split())
    for _ in range(2):
        value = _FORMAT.sub("", value)
    if len(value) > 100 or not any(c.isalpha() for c in value):
        raise ReserveUnavailable
    return value


def _endpoint(url: str) -> tuple[str, str, int, str]:
    # A query may be a transient redirect signature, not a different feed.
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise ReserveUnavailable from None
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None
            or parts.fragment or blocked_station_format(url) or is_hls_stream(url)
            or parts.path.lower().endswith((".m3u", ".pls", ".ogg", ".oga"))
            or is_private_timed_airplay_reference(url)):
        raise ReserveUnavailable
    return parts.scheme, parts.hostname, port or (443 if parts.scheme == "https" else 80), parts.path or "/"


def _origin(row: Station) -> str:
    url = _address(row)
    for address in {row.stream_url, row.stream_url_original or url, url}:
        _endpoint(address)
        if not re.fullmatch(r"https?://[a-zA-Z0-9.-]+(?::\d+)?(?:/[a-zA-Z0-9_./~-]*)?", address):
            raise ReserveUnavailable
    return url


def _confirmed_endpoint(proof: dict[str, Any]) -> tuple[str, str, int, str]:
    resolved = proof.get("resolved_url")
    if not _direct(proof) or proof.get("has_payload") is not True or not isinstance(resolved, str):
        raise ReserveUnavailable
    return _endpoint(resolved)


def _binding(device: Device, data: str) -> str:
    return sha256(json.dumps([device_fingerprint(device), data]).encode()).hexdigest()


def _key(device: Device) -> str:
    return f"device:{device.device_id}:stream_offer"


@dataclass(frozen=True)
class StreamOffer:
    primary: int
    alternate: int | None
    revisions: tuple[str, ...]
    nonce: str
    checked: int
    tuning: StationTuning | None = None

    def available(self, db: Session) -> StreamChoice:
        if not 0 <= datetime.now(UTC).timestamp() - self.checked < _TTL_SECONDS or not _allowed(db):
            raise ReserveUnavailable
        first = db.get(Station, self.primary, populate_existing=True)
        if self.tuning is not None:
            if (self.alternate is not None or first is None or self.revisions != (catalog_revision(first),)
                    or self.tuning.revision != self.revisions[0]):
                raise ReserveUnavailable
            _origin(first)
            return StreamChoice(tuning=self.tuning)
        if self.alternate is None:
            raise ReserveUnavailable
        second = db.get(Station, self.alternate, populate_existing=True)
        if first is None or second is None or self.revisions != (catalog_revision(first), catalog_revision(second)):
            raise ReserveUnavailable
        return StreamChoice(alternate=_origin(second))

    def stage(self, db: Session, device: Device, station: Station, location: str) -> None:
        """Publish with the existing SELECT intent, under the radio lock."""
        self.available(db)
        data = parse_qs(urlsplit(location).query, strict_parsing=True, max_num_fields=1).get("data")
        if not data or station.id != self.primary:
            raise ReserveUnavailable
        # A single bounded row per device, shared by API and cloud workers.
        # Never persist redirect targets, response bodies or credentials.
        key = _key(device)
        row = db.query(RuntimeState).filter_by(key=key).one_or_none() or RuntimeState(key=key)
        row.value = json.dumps([_binding(device, data[0]), self.primary, self.alternate,
                                self.revisions, self.nonce, self.checked,
                                self.tuning.model_dump() if self.tuning else None])
        row.updated_at = datetime.now(UTC)
        db.add(row)


async def prepare_offer(db: Session, primary: Station, request: object, *, preview: bool) -> StreamOffer | None:
    reserve = _reserve(db, primary, request)
    if _programme(primary.name) != _programme(reserve.name):
        raise ReserveUnavailable
    first, second = _origin(primary), _origin(reserve)
    if _endpoint(first) == _endpoint(second):
        raise ReserveUnavailable
    if preview:
        return None
    identities = primary.id, reserve.id
    revisions = catalog_revision(primary), catalog_revision(reserve)
    # Both probes are bounded, public-only, and close before any radio I/O.
    # On error wait for the other probe as well, never orphan a network task.
    proofs = await asyncio.gather(_check(first), _check(second), return_exceptions=True)
    if any(not isinstance(proof, dict) for proof in proofs):
        raise ReserveUnavailable
    if len({_confirmed_endpoint(proof) for proof in proofs if isinstance(proof, dict)}) != 2:
        raise ReserveUnavailable
    offer = StreamOffer(*identities, revisions, uuid4().hex, int(datetime.now(UTC).timestamp()))
    offer.available(db)
    return offer


async def prepare_tuning(db: Session, station: Station, raw: object, *, preview: bool) -> StreamOffer | None:
    try:
        tuning = StationTuning.model_validate(raw)
    except ValueError:
        raise ReserveUnavailable from None
    if (not _allowed(db) or catalog_revision(station) != tuning.revision
            or tuning.timing == tuning.metadata == "default"):
        raise ReserveUnavailable
    address = _origin(station)
    if preview:
        return None
    _confirmed_endpoint(await _check(address))
    offer = StreamOffer(station.id, None, (tuning.revision,), uuid4().hex,
                        int(datetime.now(UTC).timestamp()), tuning)
    offer.available(db)
    return offer


def claim_offer(db: Session, request: Request, device: Device | None, nonce: object) -> StreamChoice | None:
    """Only one exact callback can receive the second URL, after the audio gate.

    A later replay of the saved ContentItem remains a normal single stream.
    The callback never initiates a probe or follows a client-provided link.
    """
    if (device is None or not request.client or not isinstance(nonce, str)
            or not re.fullmatch("[0-9a-f]{32}", nonce) or len(request.query_params.multi_items()) != 1):
        return None
    peer = canonical_peer(request.client.host)
    if not peer or peer != canonical_peer(device.ip_address):
        return None
    if any(value.strip().upper() != device.device_id.upper()
           for name in ("x-basswiesn-device-id", "x-bose-device-id", "x-device-id")
           for value in request.headers.getlist(name)):
        return None
    row = db.query(RuntimeState).filter_by(key=_key(device)).one_or_none()
    if row is None:
        return None
    try:
        record = json.loads(row.value)
        if not isinstance(record, list) or len(record) not in (6, 7):
            return None
        binding, primary, alternate, revisions, issued, checked = record[:6]
        options = record[6] if len(record) == 7 else None
        tuning = StationTuning.model_validate(options) if options is not None else None
        if (issued != nonce or binding != _binding(device, request.query_params.get("data", ""))
                or type(checked) is not int or type(primary) is not int or not 0 < primary < 2**63
                or not isinstance(revisions, list) or len(revisions) != (1 if tuning else 2)):
            return None
        if tuning is None and (type(alternate) is not int or not 0 < alternate < 2**63 or primary == alternate):
            return None
        offer = StreamOffer(primary, alternate, tuple(revisions), nonce, checked, tuning)
        choice = offer.available(db)
    except (ValueError, TypeError, RecursionError):
        return None
    if is_device_access_protected(peer, device.device_id) or load_audio_safety(db, device.device_id).locked:
        return None
    # Compare-and-delete: a concurrent callback or a newer selection wins once.
    if db.query(RuntimeState).filter_by(key=row.key, value=row.value).delete(synchronize_session=False) != 1:
        db.rollback()
        return None
    db.commit()
    return choice
