"""Resolve one setup station and construct its matching local Orion selection."""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from basswiesn.app.models import Station
from basswiesn.app.services.orion import ORION_STATION_PATH, StationDescriptor, encode_orion_data
from basswiesn.app.services.xml import content_item_xml

from .server_target import ServerTarget

_SETUP_PLAYBACK_STATION = {
    "name": "BASSWIESN Setup-Wiedergabeprüfung",
    "stream_url": "https://dispatcher.rndfnk.com/br/br1/obb/mp3/mid",
    "stream_format": "mp3",
    "stream_mime": "audio/mpeg",
}


def _probe(session: Session) -> Station:
    # Setup runs under the coordinator lease. Reuse only an unchanged internal
    # fallback; an arbitrary LAB entry with the same name is not a trusted probe.
    station = session.query(Station).filter_by(
        **_SETUP_PLAYBACK_STATION, provider="LOCAL_INTERNET_RADIO", stream_codec="mp3",
        internal=True, purpose="setup_playback", lab_only=True, stream_url_resolved="",
        image_url="", provider_station_id="", compatibility_warning="",
    ).order_by(Station.id).first()
    if station is None:
        station = Station(
            **_SETUP_PLAYBACK_STATION, provider="LOCAL_INTERNET_RADIO", stream_codec="mp3",
            compatibility_score=100, is_direct_audio=1, internal=True, purpose="setup_playback", lab_only=True,
        )
        session.add(station)
        session.flush()
    return station


def setup_selection(session: Session, target: ServerTarget) -> tuple[str, str]:
    """Build both location and metadata from the same row, never by display name."""
    station = session.query(Station).filter(
        Station.lab_only.is_(False), Station.stream_url != "", Station.name != "Protected Test",
    ).order_by(Station.id).first()
    if station is None:
        station = _probe(session)
    url = str(station.stream_url_resolved or station.stream_url or "").strip()
    if not re.fullmatch(r"https?://[^\s\"']+", url):
        raise RuntimeError("setup playback station URL is not safe")
    descriptor = StationDescriptor(
        name=str(station.name),
        stream_url=str(station.stream_url or url),
        stream_url_resolved=str(station.stream_url_resolved or ""),
        image_url=str(station.image_url or ""),
        tunein_id=str(station.provider_station_id or ""),
        stream_format=str(station.stream_format or station.stream_codec or ""),
        stream_mime=str(station.stream_mime or ""),
        compatibility_warning=str(station.compatibility_warning or ""),
    )
    # Radios must receive the BASSWIESN Orion adapter URL.  Sending
    # the external stream URL directly bypasses the local adapter and
    # is rejected by some SoundTouch firmware versions.
    location = (
        f"{target.urls['cloud']}{ORION_STATION_PATH}"
        f"?data={encode_orion_data(descriptor)}"
    )
    xml = content_item_xml(station, location, include_container_art=bool(station.image_url),
                           source="LOCAL_INTERNET_RADIO")
    return station.name, xml
