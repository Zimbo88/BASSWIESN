"""Saved media and reference snapshots, without device or HTTP access."""
from sqlalchemy.orm import Session

from basswiesn.app.models import MediaPlaylist, Preset, ReferenceSetup, Station


class MediaRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def playlists(self) -> list[MediaPlaylist]:
        return self.db.query(MediaPlaylist).order_by(MediaPlaylist.name).all()

    def playlist_for_edit(self, name: str) -> MediaPlaylist:
        row = self.db.query(MediaPlaylist).filter_by(name=name).one_or_none()
        if row is None:
            row = MediaPlaylist(name=name)
            self.db.add(row)
        return row

    def delete_playlists(self) -> int:
        return self.db.query(MediaPlaylist).delete(synchronize_session=False)

    def references(self) -> list[ReferenceSetup]:
        return self.db.query(ReferenceSetup).order_by(ReferenceSetup.name).all()

    def reference(self, setup_id: int) -> ReferenceSetup | None:
        return self.db.query(ReferenceSetup).filter_by(id=setup_id).one_or_none()

    def reference_for_edit(self, name: str) -> ReferenceSetup:
        row = self.db.query(ReferenceSetup).filter_by(name=name).one_or_none()
        if row is None:
            row = ReferenceSetup(name=name)
            self.db.add(row)
        return row

    def reference_slots(self, device_id: str) -> list[tuple[Preset, Station | None]]:
        # A local station can disappear while the hardware slot is still occupied.
        results = (
            self.db.query(Preset, Station)
            .outerjoin(Station, Station.id == Preset.station_id)
            .filter(Preset.device_id == device_id)
            .order_by(Preset.button)
        )
        return [(slot, station if slot.station_id else None) for slot, station in results]
