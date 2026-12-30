"""Read persisted evidence only. No fallback between devices or health domains."""

from datetime import datetime

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from basswiesn.app.models import (
    AirPlayReadinessState,
    ArtworkCacheEntry,
    DiagnosticEvent,
    MetadataState,
    PlaybackHealthState,
    ProviderHealthState,
    ReportingState,
    RestrictionState,
)


class ObservationRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def artwork(self, cache_key: str) -> ArtworkCacheEntry | None:
        return self.session.query(ArtworkCacheEntry).filter(ArtworkCacheEntry.cache_key == cache_key).one_or_none()

    def playback(self, device_id: str) -> PlaybackHealthState | None:
        return self.session.query(PlaybackHealthState).filter(
            PlaybackHealthState.device_id == device_id
        ).one_or_none()

    def providers(self, device_id: str, provider: str | None) -> list[ProviderHealthState]:
        query = self.session.query(ProviderHealthState).filter(ProviderHealthState.device_id == device_id)
        if provider:
            query = query.filter(ProviderHealthState.provider_id == provider)
        return query.order_by(ProviderHealthState.provider_id).all()

    def metadata(self, device_id: str) -> MetadataState | None:
        return self.session.query(MetadataState).filter(MetadataState.device_id == device_id).one_or_none()

    def restrictions(self, device_id: str) -> list[RestrictionState]:
        return self.session.query(RestrictionState).filter(
            RestrictionState.device_id == device_id
        ).order_by(RestrictionState.source_key).all()

    def reporting(self, device_id: str) -> list[ReportingState]:
        return self.session.query(ReportingState).filter(
            ReportingState.device_id == device_id
        ).order_by(ReportingState.provider_id).all()

    def airplay(self, device_id: str) -> AirPlayReadinessState | None:
        return self.session.query(AirPlayReadinessState).filter(
            AirPlayReadinessState.device_id == device_id
        ).one_or_none()

    def event_after(self, device_id: str, code: str, threshold: datetime) -> bool:
        return self.session.query(DiagnosticEvent.id).filter(
            DiagnosticEvent.device_id == device_id,
            DiagnosticEvent.code == code,
            DiagnosticEvent.occurred_at > threshold,
        ).first() is not None

    def timeline(
        self,
        device_id: str,
        *,
        from_time: datetime | None,
        to_time: datetime | None,
        domain: str | None,
        severity: str | None,
        before: tuple[datetime, int] | None,
        limit: int,
    ) -> tuple[list[DiagnosticEvent], bool]:
        query = self.session.query(DiagnosticEvent).filter(DiagnosticEvent.device_id == device_id)
        if from_time:
            query = query.filter(DiagnosticEvent.occurred_at >= from_time)
        if to_time:
            query = query.filter(DiagnosticEvent.occurred_at <= to_time)
        if domain:
            query = query.filter(DiagnosticEvent.domain == domain.strip().upper())
        if severity:
            query = query.filter(DiagnosticEvent.severity == severity.strip().upper())
        if before:
            # Several events can share one timestamp. The ID is the stable
            # tiebreaker in both the order and the exclusive cursor.
            timestamp, event_id = before
            query = query.filter(or_(
                DiagnosticEvent.occurred_at < timestamp,
                and_(DiagnosticEvent.occurred_at == timestamp, DiagnosticEvent.id < event_id),
            ))
        rows = query.order_by(DiagnosticEvent.occurred_at.desc(), DiagnosticEvent.id.desc()).limit(limit + 1).all()
        return rows[:limit], len(rows) > limit
