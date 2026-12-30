"""Application lifecycle integration for the independent 1.6 contracts.

The runtime deliberately owns one-shot/per-session asyncio tasks.  It has no
global reporting or metadata polling loop and never probes a radio while
rehydrating persisted state.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from hashlib import sha256
from typing import Any, Awaitable, Callable, Mapping

import httpx
from sqlalchemy.orm import Session

from basswiesn.app.config import get_settings
from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.models import (
    Device,
    MetadataState,
)
from basswiesn.app.repositories.observations import ObservationRepository
from basswiesn.app.repositories.research_state_repository import (
    ResearchStateRepository,
    aware_utc,
)
from basswiesn.app.repositories.runtime_state import RuntimeRepository
from basswiesn.app.services.airplay_projection import (
    project_airplay_readiness_from_persisted as project_airplay_readiness_from_persisted,
)
from basswiesn.app.services.report_delivery import ReportDelivery, ReportResolver, validate_reporting_origin
from basswiesn.app.services.recovery_execution import RecoveryExecution
from basswiesn.app.services.clock_metadata import is_clock_projection_echo
from basswiesn.app.services.metadata_engine import (
    BOSEAPP_COALESCE_SECONDS,
    DEFAULT_METADATA_STALE_AFTER_SECONDS,
    MetadataCoalescer,
    MetadataProvenance,
    MetadataScheduler,
    MetadataSnapshot,
    metadata_changes,
    normalize_metadata,
)
from basswiesn.app.services.protected_devices import is_protected_device
from basswiesn.app.services.recovery import (
    RecoveredCheck,
    RecoveryAction,
    RecoveryCoordinator,
    RecoveryPlan,
    RecoveryRun,
    RecoveryStage,
)
from basswiesn.app.services.reporting_scheduler import (
    DEFAULT_RETRY_BACKOFF_SECONDS,
    ReportPayload,
    ReportingResult,
    ReportingScheduler,
    ReportingSession,
    embedded_now_playing,
    reporting_link,
)
from basswiesn.app.services.reporting_store import (
    SqlAlchemyReportingStore,
    reporting_session_key,
    split_reporting_session_key,
)
from basswiesn.app.services.research_state_retention import apply_research_retention


SessionFactory = Callable[[], Session]
Clock = Callable[[], datetime]
ReportPost = Callable[[str, Mapping[str, Any]], Awaitable[Any]]
MetadataFetch = Callable[[], Awaitable[Mapping[str, Any]]]


class ProviderContractMode(StrEnum):
    """Why a freshly observed external provider contract is being attached."""

    SELECTION_START = "SELECTION_START"
    RESTART_REACQUIRE = "RESTART_REACQUIRE"


def _clock_utc(clock: Clock) -> datetime:
    return aware_utc(clock())


def _metadata_snapshot(row: MetadataState) -> MetadataSnapshot:
    try:
        provenance = MetadataProvenance(str(row.provenance or "UNKNOWN").upper())
    except ValueError:
        provenance = MetadataProvenance.UNKNOWN
    return MetadataSnapshot(
        station_name=row.station_name,
        station_id=row.station_id,
        track=row.track,
        artist=row.artist,
        album=row.album,
        image_url=row.artwork_url,
        provider=row.provider,
        source=row.source,
        updated_at=aware_utc(row.updated_at) if row.updated_at else None,
        provenance=provenance,
        confidence=int(row.confidence or 0),
        stale=bool(row.stale),
        display_projection=row.display_projection,
    )


class ResearchRuntime:
    """Own lifecycle state for reporting, metadata, retention and recovery."""

    def __init__(
        self,
        session_factory: SessionFactory,
        *,
        reporting_post: ReportPost | None = None,
        report_resolver: ReportResolver | None = None,
        reporting_transport: httpx.AsyncBaseTransport | None = None,
        clock: Clock | None = None,
        metadata_stale_after_seconds: int | None = None,
        metadata_coalesce_seconds: float = BOSEAPP_COALESCE_SECONDS,
        retention_interval_seconds: int = 24 * 60 * 60,
        reporting_backoff_seconds: tuple[int, ...] = DEFAULT_RETRY_BACKOFF_SECONDS,
        reporting_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._session_factory = session_factory
        self._clock = clock or (lambda: datetime.now(UTC))
        # A periodic readback can only refresh after the poll, device I/O
        # and coalesced publish. Expiring at the poll interval produces a
        # spurious STALE transition on every healthy five-minute cycle.
        self._metadata_stale_after = (
            max(DEFAULT_METADATA_STALE_AFTER_SECONDS,
                get_settings().playback_keepalive_interval_seconds + 60)
            if metadata_stale_after_seconds is None
            else max(5, int(metadata_stale_after_seconds))
        )
        self._retention_interval = max(60, int(retention_interval_seconds))
        self._delivery = ReportDelivery(session_factory, report_resolver, reporting_transport)
        self.reporting_store = SqlAlchemyReportingStore(session_factory)
        self.reporting = ReportingScheduler(
            reporting_post or self._post_report,
            store=self.reporting_store,
            backoff_seconds=reporting_backoff_seconds,
            sleep=reporting_sleep,
            result_handler=self._handle_reporting_result,
        )
        self.metadata = MetadataScheduler()
        self.metadata_coalescer = MetadataCoalescer(
            delay_seconds=metadata_coalesce_seconds
        )
        self.recovery = RecoveryCoordinator()
        self._retention_task: asyncio.Task[None] | None = None
        self._restored_reporting_keys: set[str] = set()
        self._provider_selections: dict[str, str] = {}
        self._active_provider_by_device: dict[str, str] = {}
        self._metadata_fetchers: dict[str, MetadataFetch] = {}
        self._metadata_snapshots: dict[str, MetadataSnapshot] = {}
        self._metadata_generations: dict[str, int] = {}
        self._metadata_ingest_locks: dict[str, asyncio.Lock] = {}
        self.started = False
        self._event_tasks_enabled = False
        self.last_retention_result: dict[str, int | bool] | None = None

    async def _post_report(self, url: str, payload: Mapping[str, Any]) -> httpx.Response:
        return await self._delivery.post(url, payload)

    def enable_event_tasks(self) -> None:
        """Allow request-driven one-shot tasks without starting background work."""

        self._event_tasks_enabled = True

    async def start(self) -> None:
        if self.started:
            return
        self.started = True
        self._event_tasks_enabled = True
        restored = self.reporting_store.load_sessions()
        for session in restored:
            await self.reporting.restore(session)
            self._restored_reporting_keys.add(session.key)
            # Startup never arms a restored outbound report, even for a
            # custom store that retained an operational URL. A fresh dynamic
            # link must flow through ``refresh_reporting_url`` first; this
            # prevents catch-up bursts and guarantees zero provider traffic
            # during application startup.

        db = self._session_factory()
        try:
            metadata_rows = db.query(MetadataState).all()
            device_ids = [row.device_id for row in metadata_rows]
            self._metadata_snapshots.update(
                {row.device_id: _metadata_snapshot(row) for row in metadata_rows}
            )
            for device in db.query(Device).order_by(Device.id).all():
                project_airplay_readiness_from_persisted(db, device)
            db.commit()
        except Exception as exc:
            db.rollback()
            write_masterlog(
                "research_runtime_start_projection_failed",
                error_type=type(exc).__name__,
            )
            device_ids = []
        finally:
            db.close()
        for device_id in device_ids:
            self.schedule_metadata_staleness(device_id)

        self.run_retention_once()
        self._schedule_retention()
        write_masterlog(
            "research_runtime_started",
            reporting_sessions=len(restored),
            metadata_sessions=len(device_ids),
            network_probe=False,
        )

    async def shutdown(self) -> None:
        # Stop accepting new timers before the first await yields to in-flight requests.
        self.started = False
        self._event_tasks_enabled = False
        if self._retention_task is not None:
            self._retention_task.cancel()
            await asyncio.gather(self._retention_task, return_exceptions=True)
            self._retention_task = None
        await self.reporting.shutdown()
        await self.metadata.shutdown()
        await self.metadata_coalescer.shutdown()
        self._metadata_fetchers.clear()
        self._provider_selections.clear()
        self._active_provider_by_device.clear()

    async def enqueue_report(
        self,
        key: str,
        payload: ReportPayload,
        *,
        report_url: str | None = None,
        due_at: datetime | None = None,
        item_id: str | None = None,
    ) -> ReportingSession:
        session = await self.reporting.enqueue(
            key,
            payload,
            report_url=report_url,
            due_at=due_at,
            item_id=item_id,
        )
        self.reporting.schedule_due(key, now=self._clock)
        return session

    async def refresh_reporting_url(self, key: str, report_url: str) -> ReportingSession:
        session = await self.reporting.update_report_url(key, report_url)
        self.reporting.schedule_due(key, now=self._clock)
        return session

    def _validate_provider_device(self, normalized_device: str) -> None:
        db = self._session_factory()
        try:
            device = (
                db.query(Device)
                .filter(Device.device_id == normalized_device)
                .one_or_none()
            )
            if device is None:
                raise ValueError("external provider contract device is unknown")
            if is_protected_device(device):
                raise PermissionError("external provider contract device is protected")
        finally:
            db.close()

    async def observe_external_provider_selection_response(
        self,
        device_id: str,
        provider_id: str,
        selection_id: str,
        response: Mapping[str, Any],
        *,
        provider_origin: str,
        mode: ProviderContractMode,
        metadata_fetch: MetadataFetch | None = None,
        source: str | None = None,
    ) -> ReportingSession:
        """Attach a genuinely external BMX contract to one device session.

        The local Orion/TuneIn/RadioBrowser facade is a provider *server*; its
        reporting link belongs to the radio and must never be posted to by
        BASSWIESN itself.  Consequently this entry point requires the origin
        of an independently received external response, checks same-origin,
        rejects configured local service origins, and distinguishes a fresh
        selection from restart reacquisition explicitly.
        """

        if not self._event_tasks_enabled:
            raise RuntimeError("research runtime event tasks are not enabled")
        normalized_device = str(device_id or "").strip()
        normalized_provider = str(provider_id or "").strip().upper()
        normalized_selection = str(selection_id or "").strip()
        if not normalized_device or not normalized_provider or not normalized_selection:
            raise ValueError("device, provider and selection identity are required")
        try:
            contract_mode = ProviderContractMode(mode)
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid provider contract observation mode") from exc

        self._validate_provider_device(normalized_device)

        report_url = reporting_link(response) or ""
        validate_reporting_origin(provider_origin, report_url)

        key = reporting_session_key(normalized_device, normalized_provider)
        # A stale restart event must not cancel an unrelated active selection.
        previous_selection = self._provider_selections.get(key)
        restored = key in self._restored_reporting_keys
        if contract_mode == ProviderContractMode.RESTART_REACQUIRE and not restored:
            raise ValueError("reporting session has no persisted contract to reacquire")

        previous_key = self._active_provider_by_device.get(normalized_device)
        if previous_key and previous_key != key:
            await self.reporting.cancel(previous_key, clear_queue=False)
            self.metadata.cancel(f"metadata-refresh::{previous_key}")
            self._metadata_fetchers.pop(previous_key, None)

        is_new_selection = (
            contract_mode == ProviderContractMode.SELECTION_START
            and previous_selection != normalized_selection
        )
        if is_new_selection and (previous_selection is not None or restored):
            # A queued report belongs to the previous source binding.  Cancel
            # it generation-safely rather than sending it under the new link.
            await self.reporting.cancel(key, clear_queue=True)
            self.metadata.cancel(f"metadata-refresh::{key}")
            self._metadata_fetchers.pop(key, None)

        self._provider_selections[key] = normalized_selection
        self._active_provider_by_device[normalized_device] = key
        session = await self.refresh_reporting_url(key, report_url)

        if is_new_selection:
            selection_digest = sha256(
                f"{normalized_device}\0{normalized_provider}\0{normalized_selection}".encode(
                    "utf-8"
                )
            ).hexdigest()
            session = await self.enqueue_report(
                key,
                ReportPayload(
                    timeStamp=_clock_utc(self._clock).isoformat(),
                    eventType="start",
                ),
                due_at=_clock_utc(self._clock),
                item_id=f"selection-start:{selection_digest}",
            )
        else:
            # Reacquisition only re-arms the already persisted absolute due
            # time/queue. It never fabricates or replays a start event.
            self.reporting.schedule_due(key, now=self._clock)

        embedded = embedded_now_playing(response)
        if embedded is not None:
            await self.observe_provider_now_playing_response(
                normalized_device,
                normalized_provider,
                normalized_selection,
                embedded,
                metadata_fetch=metadata_fetch,
                source=source,
            )
        elif metadata_fetch is not None:
            self._metadata_fetchers[key] = metadata_fetch
            self._schedule_metadata_refresh(
                key,
                normalized_selection,
                due_at=_clock_utc(self._clock),
                source=source,
            )
        return session

    async def observe_provider_now_playing_response(
        self,
        device_id: str,
        provider_id: str,
        selection_id: str,
        payload: Mapping[str, Any],
        *,
        metadata_fetch: MetadataFetch | None = None,
        source: str | None = None,
        observed_at: datetime | None = None,
    ) -> MetadataSnapshot | None:
        """Ingest one external BMX.NowPlaying response for the active source.

        Late responses from a cancelled provider/source generation are
        discarded.  Runtime fields are coalesced and persisted without any
        source selection, SetURL, Stop, rebuffer or radio request.
        """

        normalized_provider = str(provider_id or "").strip().upper()
        normalized_selection = str(selection_id or "").strip()
        normalized_device = str(device_id or "").strip()
        if not normalized_device or not normalized_provider or not normalized_selection:
            raise ValueError("device, provider and selection identity are required")
        key = reporting_session_key(normalized_device, normalized_provider)
        active_selection = self._provider_selections.get(key)
        if active_selection is not None and active_selection != normalized_selection:
            write_masterlog(
                "metadata_response_discarded",
                device_id=device_id,
                provider_id=normalized_provider,
                reason="stale_selection_generation",
            )
            return None
        if active_selection is None:
            self._provider_selections[key] = normalized_selection
        if metadata_fetch is not None:
            self._metadata_fetchers[key] = metadata_fetch

        snapshot = await self.ingest_metadata(
            normalized_device,
            payload,
            provenance=MetadataProvenance.PROVIDER,
            confidence=90,
            observed_at=observed_at,
            station_id=normalized_selection,
            provider=normalized_provider,
            source=(str(source or normalized_provider).strip().upper()),
        )
        fetch = self._metadata_fetchers.get(key)
        if fetch is not None and snapshot.next_due_at is not None:
            self._schedule_metadata_refresh(
                key,
                normalized_selection,
                due_at=snapshot.next_due_at,
                source=source,
            )
        return snapshot

    def _schedule_metadata_refresh(
        self,
        key: str,
        selection_id: str,
        *,
        due_at: datetime,
        source: str | None,
    ) -> None:
        if not self._event_tasks_enabled:
            return
        fetch = self._metadata_fetchers.get(key)
        if fetch is None:
            return
        device_id, provider_id = split_reporting_session_key(key)

        async def fetch_once() -> None:
            try:
                payload = await fetch()
                if not isinstance(payload, Mapping):
                    raise TypeError("metadata response must be a mapping")
                await self.observe_provider_now_playing_response(
                    device_id,
                    provider_id,
                    selection_id,
                    payload,
                    source=source,
                )
            except Exception as exc:
                self._record_metadata_ingest_failure(
                    device_id,
                    provider_id,
                    error_type=type(exc).__name__,
                    origin="scheduled_now_playing",
                )

        self.metadata.schedule(
            f"metadata-refresh::{key}",
            due_at=due_at,
            callback=fetch_once,
            now=self._clock,
        )

    async def _handle_reporting_result(
        self, key: str, result: ReportingResult
    ) -> None:
        if result.embedded_now_playing is None:
            return
        try:
            device_id, provider_id = split_reporting_session_key(key)
            selection_id = self._provider_selections.get(key)
            if not selection_id:
                raise ValueError("report metadata has no active selection identity")
            await self.observe_provider_now_playing_response(
                device_id,
                provider_id,
                selection_id,
                result.embedded_now_playing,
            )
        except Exception as exc:
            try:
                device_id, provider_id = split_reporting_session_key(key)
            except ValueError:
                device_id, provider_id = "", "UNKNOWN"
            self._record_metadata_ingest_failure(
                device_id or None,
                provider_id,
                error_type=type(exc).__name__,
                origin="report_response",
            )

    def _record_metadata_ingest_failure(
        self,
        device_id: str | None,
        provider_id: str,
        *,
        error_type: str,
        origin: str,
    ) -> None:
        db = self._session_factory()
        try:
            ResearchStateRepository(db).record_event(
                device_id=device_id,
                domain="METADATA",
                code="METADATA_INGEST_FAILED",
                message="A provider metadata response could not be ingested.",
                severity="WARNING",
                evidence={
                    "provider_id": provider_id,
                    "origin": origin,
                    "error_type": error_type,
                    "playback_action": "NONE",
                },
                occurred_at=_clock_utc(self._clock),
            )
            db.commit()
        except Exception:
            db.rollback()
        finally:
            db.close()

    def schedule_metadata_staleness(self, device_id: str) -> bool:
        schedule_key = f"metadata-stale::{device_id}"
        if not self._event_tasks_enabled:
            return False
        db = self._session_factory()
        try:
            row = (
                db.query(MetadataState)
                .filter(MetadataState.device_id == device_id)
                .one_or_none()
            )
            if row is None or row.updated_at is None or row.stale:
                self.metadata.cancel(schedule_key)
                return False
            expected_updated_at = aware_utc(row.updated_at)
            due_at = expected_updated_at + timedelta(seconds=self._metadata_stale_after)
        finally:
            db.close()

        async def mark_if_current() -> None:
            current_db = self._session_factory()
            reschedule = False
            try:
                detected_at = _clock_utc(self._clock)
                if detected_at < due_at:
                    # A wall-clock adjustment can move an absolute deadline.
                    reschedule = True
                    return
                marked = ResearchStateRepository(current_db).mark_metadata_stale_if_current(
                    device_id, last_observed=expected_updated_at, detected_at=detected_at,
                )
                current_db.commit()
                reschedule = not marked
            except Exception:
                current_db.rollback()
                raise
            finally:
                current_db.close()
                if reschedule:
                    self.schedule_metadata_staleness(device_id)

        self.metadata.schedule(
            schedule_key,
            due_at=due_at,
            callback=mark_if_current,
            now=self._clock,
        )
        return True

    def _resolve_clock_echo(
        self,
        normalized_device: str,
        previous: MetadataSnapshot,
        payload: Mapping[str, Any],
        station_id: str | None,
        source: str | None,
        provenance: MetadataProvenance,
    ) -> tuple[MetadataSnapshot, Mapping[str, Any], bool]:
        clock_echo = False
        if provenance == MetadataProvenance.RADIO and (source or previous.source) == "LOCAL_INTERNET_RADIO":
            db = self._session_factory()
            try:
                if is_clock_projection_echo(
                    db, normalized_device, station_id or previous.station_id,
                    payload.get("track", payload.get("title")),
                ):
                    clock_echo = True
                    row = db.query(MetadataState).filter(
                        MetadataState.device_id == normalized_device,
                    ).one_or_none()
                    if row is not None and row.station_id == (station_id or previous.station_id):
                        # Refresh the cross-process canonical metadata:
                        # an old display echo must not undo a newer title.
                        previous = _metadata_snapshot(row)
                    payload = {key: value for key, value in payload.items()
                               if key not in {"track", "title", "artist", "album"}}
            finally:
                db.close()
        return previous, payload, clock_echo

    def _publish_metadata(self, device_id: str, snapshot: MetadataSnapshot) -> None:
        # A cloud listener can commit a new selection during coalescing without
        # changing this process's generation. Serialize the check and write.
        with self._session_factory() as db:
            RuntimeRepository(db).begin_immediate()
            row = ObservationRepository(db).metadata(device_id)
            if row is not None and row.updated_at is not None:
                saved_at = aware_utc(row.updated_at)
                # Equal timestamps allow partial updates, but a clock echo
                # cannot refresh an observation that already expired.
                if (snapshot.updated_at is None or saved_at > snapshot.updated_at
                        or (row.stale and saved_at == snapshot.updated_at)):
                    self._metadata_snapshots[device_id] = _metadata_snapshot(row)
                    return
            ResearchStateRepository(db).upsert_metadata(device_id, snapshot)
            db.commit()

    async def ingest_metadata(
        self,
        device_id: str,
        payload: Mapping[str, Any],
        *,
        provenance: MetadataProvenance = MetadataProvenance.PROVIDER,
        confidence: int = 90,
        observed_at: datetime | None = None,
        station_name: str | None = None,
        station_id: str | None = None,
        provider: str | None = None,
        source: str | None = None,
    ) -> MetadataSnapshot:
        normalized_device = str(device_id or "").strip()
        if not normalized_device:
            raise ValueError("metadata device identity is required")
        if not isinstance(payload, Mapping):
            raise TypeError("metadata payload must be a mapping")
        lock = self._metadata_ingest_locks.setdefault(
            normalized_device, asyncio.Lock()
        )
        async with lock:
            previous = self._metadata_snapshots.get(normalized_device)
            if previous is None:
                db = self._session_factory()
                try:
                    row = (
                        db.query(MetadataState)
                        .filter(MetadataState.device_id == normalized_device)
                        .one_or_none()
                    )
                    previous = (
                        _metadata_snapshot(row)
                        if row is not None
                        else MetadataSnapshot()
                    )
                finally:
                    db.close()

            previous, payload, clock_echo = self._resolve_clock_echo(
                normalized_device, previous, payload, station_id, source, provenance
            )
            current = normalize_metadata(
                payload,
                previous=previous,
                provenance=provenance,
                confidence=confidence,
                observed_at=observed_at or _clock_utc(self._clock),
                station_name=station_name,
                station_id=station_id,
                provider=provider,
                source=source,
            )
            if clock_echo:
                # A changing clock is not evidence of a fresh track/provider
                # update. Keep the canonical metadata's age and provenance.
                current = replace(current, updated_at=previous.updated_at,
                                  provenance=previous.provenance, confidence=previous.confidence,
                                  stale=previous.stale)
            previous_identity = (
                previous.station_name,
                previous.station_id,
                previous.provider,
                previous.source,
            )
            current_identity = (
                current.station_name,
                current.station_id,
                current.provider,
                current.source,
            )
            identity_changed = previous_identity != current_identity
            if identity_changed:
                self._metadata_generations[normalized_device] = (
                    self._metadata_generations.get(normalized_device, 0) + 1
                )
                self.metadata_coalescer.cancel(normalized_device)
            generation = self._metadata_generations.get(normalized_device, 0)
            self._metadata_snapshots[normalized_device] = current
            changed = metadata_changes(previous, current)
            publish_fields = changed or (
                "selection" if identity_changed else "freshness",
            )

            async def publish(
                snapshot: MetadataSnapshot, _changed: tuple[str, ...]
            ) -> None:
                if self._metadata_generations.get(normalized_device, 0) != generation:
                    return
                self._publish_metadata(normalized_device, snapshot)
                self.schedule_metadata_staleness(normalized_device)

            self.metadata_coalescer.submit(
                normalized_device, current, publish_fields, publish
            )
            return current

    def run_retention_once(self) -> dict[str, int | bool]:
        db = self._session_factory()
        try:
            settings = get_settings()
            result = apply_research_retention(
                db,
                now=_clock_utc(self._clock),
                diagnostic_days=settings.retention_days,
                interaction_days=settings.interaction_retention_days,
                recovery_days=settings.retention_days,
            )
            self.last_retention_result = result
            write_masterlog("research_retention_completed", **result)
            return result
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _next_retention_delay(self) -> int:
        # Drain pre-existing backlogs one bounded transaction per minute,
        # never an unbounded purge during application startup.
        last = self.last_retention_result or {}
        if int(last.get("deleted_total", 0)) >= int(last.get("batch_size", 1)):
            return min(60, self._retention_interval)
        return self._retention_interval

    def _schedule_retention(self) -> None:
        if self._retention_task is not None and not self._retention_task.done():
            return

        async def run_once_then_rearm() -> None:
            current_task = asyncio.current_task()
            try:
                await asyncio.sleep(self._next_retention_delay())
                self.run_retention_once()
            except Exception as exc:
                # One locked/busy database must not kill all future retention.
                self.last_retention_result = None
                write_masterlog("research_retention_failed", error_type=type(exc).__name__)
            finally:
                if self._retention_task is current_task:
                    self._retention_task = None
            if self.started:
                self._schedule_retention()

        self._retention_task = asyncio.create_task(
            run_once_then_rearm(), name="research-retention"
        )

    async def execute_recovery(
        self,
        device_id: str,
        plan: RecoveryPlan,
        *,
        actions: dict[RecoveryStage, RecoveryAction],
        recovered: RecoveredCheck,
        provider_id: str | None = None,
        source: str | None = None,
        correlation_id: str | None = None,
    ) -> RecoveryRun:
        return await RecoveryExecution(self._session_factory, self.recovery).execute(
            device_id, plan, actions=actions, recovered=recovered, provider_id=provider_id,
            source=source, correlation_id=correlation_id,
        )
