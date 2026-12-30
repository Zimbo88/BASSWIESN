"""Station, slot and profile lookups. Callers own writes and transaction boundaries."""

from itertools import chain

from sqlalchemy.orm import Session

from basswiesn.app.config import is_safe_radio_host
from basswiesn.app.models import PlayHistory, Preset, PresetMutation, PresetProfile, Station
from basswiesn.app.models.history_time import readable_times


class CatalogRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def station(self, station_id: int) -> Station | None:
        return self.session.query(Station).filter(Station.id == station_id).one_or_none()

    def activation_preview(self) -> Station | None:
        return self.session.query(Station).filter(
            Station.stream_url.ilike("http://%") | Station.stream_url.ilike("https://%"),
        ).order_by(Station.compatibility_score.desc(), Station.id).first()

    def station_snapshot(self, station_id: int) -> Station | None:
        """Reuse the identity map within an already established session snapshot."""
        return self.session.get(Station, station_id)

    def station_by_url(self, url: str) -> Station | None:
        return self.session.query(Station).filter(Station.stream_url == url).one_or_none()

    def dlna_import_target(
        self, origin: str, path: str, *, prior_format: str | None, station_id: int | None,
    ) -> Station | None:
        """Repair an imported callback only, never adopt a similar external station."""
        target = origin + path
        query = self.session.query(Station).filter(Station.stream_url.endswith(path, autoescape=True))
        found = None
        for row in query:
            url = row.stream_url
            # Old versions stored either a relative path or the cloud listener
            # at a former LAN IP. A suffix alone could match another service.
            host = url.removesuffix(path).removeprefix("http://").removesuffix(":1516")
            if url not in (path, target) and not (
                is_safe_radio_host(host) and url == f"http://{host}:1516{path}"
            ):
                continue
            if (prior_format is None or (station_id is not None and row.id != station_id)
                    or row.internal or row.lab_only or row.purpose or row.provider_station_id
                    or row.provider != "LOCAL_INTERNET_RADIO" or not row.is_direct_audio
                    or row.stream_url_resolved != url or row.stream_format != prior_format):
                if url == target:
                    raise ValueError("DLNA callback URL already used by another station")
                continue
            if found is not None:
                raise ValueError("ambiguous legacy DLNA import")
            found = row
        return found

    def match_stream(self, url: str) -> Station | None:
        """For imports, an exact URL wins over an older alias, then lowest ID wins."""
        query = self.session.query(Station).order_by(Station.id)
        match = query.filter(Station.stream_url == url).first()
        if match is None:
            match = query.filter(Station.stream_url_original == url).first()
        return match

    def station_for_artwork(self, key: str) -> Station | None:
        if not key:
            return None
        match = self.session.query(Station).filter(Station.provider_station_id == key).one_or_none()
        if match is None and key.isdigit():
            return self.station(int(key))
        return match

    def stations(self, include_internal: bool = False) -> list[Station]:
        query = self.session.query(Station)
        if not include_internal:
            query = query.filter(Station.lab_only.is_(False), Station.internal.is_(False))
        return query.order_by(Station.name).all()

    def routine_choices(self) -> list[Station]:
        return (
            self.session.query(Station)
            .filter(
                Station.internal.is_(False), Station.lab_only.is_(False), Station.purpose == "",
                Station.provider.in_(["LOCAL_INTERNET_RADIO", "RADIO_BROWSER"]),
            )
            .order_by(Station.name, Station.id)
            .limit(1000)
            .all()
        )

    def history_entry(self, history_id: int) -> PlayHistory | None:
        return self.session.query(PlayHistory).filter(PlayHistory.id == history_id).one_or_none()

    def recent_stations(self) -> list[Station]:
        # Preserve listening order (not station ID order), then fill gaps from presets.
        # A damaged session is not evidence that a station was played recently.
        history = self.session.query(
            PlayHistory.station_id, PlayHistory.started_at, PlayHistory.ended_at, PlayHistory.last_confirmed_playing_at,
        ).order_by(PlayHistory.started_at.desc()).limit(300)
        presets = self.session.query(Preset.station_id).order_by(Preset.updated_at.desc())
        ids: list[int] = []
        for station_id in chain((row.station_id for row in history if readable_times(row)),
                                (slot for slot, in presets)):
            if station_id and station_id not in ids:
                ids.append(station_id)
            if len(ids) == 30:
                break
        if not ids:
            return []
        rows = self.session.query(Station).filter(Station.id.in_(ids))
        stations = {row.id: row for row in rows}
        return [stations[key] for key in ids if key in stations]

    def presets(self, device_id: str) -> list[Preset]:
        return self.session.query(Preset).filter(Preset.device_id == device_id).order_by(Preset.button).all()

    def preset(self, device_id: str, button: int) -> Preset | None:
        return self.session.query(Preset).filter(
            Preset.device_id == device_id, Preset.button == button
        ).one_or_none()

    def pending_callback(self, device_id: str, button: int, *, deletion: bool) -> PresetMutation | None:
        # Inbound evidence must be staged even while verification/reconciliation
        # is pending. This is intentionally broader than active_delete_buttons.
        query = self.session.query(PresetMutation).filter(
            PresetMutation.device_id == device_id,
            PresetMutation.button == button,
            PresetMutation.state.in_(("PREPARED", "RADIO_WRITE", "RADIO_READBACK", "VERIFIED", "RECONCILE")),
        )
        if deletion:
            query = query.filter(PresetMutation.operation == "DELETE")
        return query.order_by(PresetMutation.revision.desc()).first()

    def profiles(self) -> list[PresetProfile]:
        return self.session.query(PresetProfile).order_by(PresetProfile.name).all()

    def profile(self, profile_id: int) -> PresetProfile | None:
        return self.session.query(PresetProfile).filter(PresetProfile.id == profile_id).one_or_none()

    def profile_by_name(self, name: str) -> PresetProfile | None:
        return self.session.query(PresetProfile).filter(PresetProfile.name == name).one_or_none()
