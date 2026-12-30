"""Publish optional text only after verified foreground radio readback."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import Enum, auto
import sqlite3

from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from basswiesn.app.core.errors import ProtectionPolicyUnavailable
from basswiesn.app.db.database import immediate_sqlite_engine
from basswiesn.app.services.device_policy import device_lock
from basswiesn.app.services.protected_devices import immediate_policy_reads

from .display_session import DisplayPublisher
from .timed_lab_control import TimedLabControlError
from .timed_lab_owner import Exchange
from .timed_lab_station import TimedPilotProvider
from .timed_provider_runtime import TimedOutputGeneration


class _Issue(Enum):
    TIMEOUT = auto()
    DATABASE_BUSY = auto()
    DATABASE_ERROR = auto()
    POLICY_UNAVAILABLE = auto()
    GUARD_REJECTED = auto()
    EXCHANGE_FAILED = auto()
    SESSION_UNVERIFIED = auto()
    CLOSE_FAILED = auto()


def _store_issue(exc: OperationalError | ProtectionPolicyUnavailable) -> _Issue:
    # A protection read can wrap a failed SQLite query. Only a driver code,
    # never SQL text or a generic OperationalError, proves contention.
    error = exc if isinstance(exc, OperationalError) else exc.__context__
    if isinstance(error, OperationalError) and isinstance(error.orig, sqlite3.Error):
        code = getattr(error.orig, "sqlite_errorcode", None)
        if type(code) is int and (code & 0xFF) in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
            return _Issue.DATABASE_BUSY
    return _Issue.POLICY_UNAVAILABLE if isinstance(exc, ProtectionPolicyUnavailable) else _Issue.DATABASE_ERROR


@dataclass
class TimedDisplay:
    factory: Callable[[], Session]
    exchange: Exchange
    guard: Callable[[], None]
    owner: str
    deployment: str
    provider: TimedPilotProvider
    projected: bool = False
    degraded: bool = False
    end_race: bool = field(default=False, init=False)
    confirm_end: Callable[[TimedOutputGeneration], Awaitable[bool]] | None = field(default=None, repr=False)
    _publisher: DisplayPublisher | None = field(default=None, repr=False)
    _engine: Engine | None = field(default=None, repr=False)
    _issues: dict[_Issue, int] = field(default_factory=dict, init=False, repr=False)

    def _record(self, issue: _Issue) -> None:
        self.degraded = True
        self._issues[issue] = min(9999, self._issues.get(issue, 0) + 1)

    def issue_counts(self) -> dict[str, int]:
        """Only fixed categories, never session IDs, text, SQL or a timeline."""
        return {issue.name: self._issues[issue] for issue in _Issue if issue in self._issues}

    def _session(self) -> Session:
        # A regular SQLite busy wait can outlast EVERY room's audio lease.
        # A disposable connection avoids both the main pool's checkout wait
        # and a persistent PRAGMA change on any borrowed connection.
        if self._engine is None:
            with self.factory() as source:
                bind = source.get_bind()
                if not isinstance(bind, Engine) or bind.dialect.name != 'sqlite':
                    raise ValueError('unsupported display store')
                self._engine = immediate_sqlite_engine(bind, readonly=False)
        return Session(self._engine, expire_on_commit=False)

    async def after_readback(self, generation: TimedOutputGeneration) -> None:
        # A separate, read-only exchange cannot renew the audio lease. Don't
        # hold the owner's command lock while waiting for optional metadata.
        failure = _Issue.GUARD_REJECTED
        try:
            target = self.provider.target
            self.guard()
            failure = _Issue.EXCHANGE_FAILED
            async with asyncio.timeout(.2):
                reply = await self.exchange({
                    "owner": self.owner, "instance": target.instance_id, "operation": "display",
                    "epoch": generation.process_epoch, "generation": generation.session_generation,
                })
            failure = _Issue.GUARD_REJECTED
            self.guard()
            failure = _Issue.SESSION_UNVERIFIED
            if (reply.get("status") != "OK" or reply.get("instance") != target.instance_id
                    or reply.get("deployment_digest") != self.deployment
                    or type(reply.get("epoch")) is not int or type(reply.get("generation")) is not int
                    or reply["epoch"] != generation.process_epoch
                    or reply["generation"] != generation.session_generation):
                raise ValueError("unbound display reply")
            observation = reply.get("display")
            if observation is None:
                # Never renew cached text from a missing observation.
                return
            if not isinstance(observation, dict) or not isinstance(observation.get("session"), str):
                raise ValueError("invalid display observation")
            # Keep metadata commits/rollbacks independent of the restore ledger.
            failure = _Issue.DATABASE_ERROR
            with immediate_policy_reads(), self._session() as db:
                failure = _Issue.GUARD_REJECTED
                self.provider._checked_device(db, target.radio_ip, target.device_id)
                # The publisher deliberately merges malformed, stale and
                # replaced sessions. Do not guess which one from its message.
                failure = _Issue.SESSION_UNVERIFIED
                if self._publisher is None:
                    if observation.get("active") is not True:
                        return
                    self._publisher = DisplayPublisher.begin(
                        db, target.device_id, self.provider.station_id, device_lock(target.device_id),
                        receiver_session=observation["session"],
                    )
                self._publisher = self._publisher.accept_after_verified_readback(db, observation)
                self.projected |= bool(self._publisher.active and observation.get("fields"))
        except TimedLabControlError:
            # A room may be deselected between the live guard and the
            # metadata request. Do not retry the title or infer a clean end
            # from a rejected request without an independent status read.
            if failure is _Issue.EXCHANGE_FAILED and self.confirm_end is not None:
                try:
                    async with asyncio.timeout(.2):
                        self.end_race = await self.confirm_end(generation)
                except (OSError, RuntimeError, ValueError, TypeError):
                    self.end_race = False
            if not self.end_race:
                self._record(failure)
            self.close()
        except TimeoutError:
            self._record(_Issue.TIMEOUT)
        except (OperationalError, ProtectionPolicyUnavailable) as exc:
            # A missed read or busy database cannot renew a previous title.
            # Keep the existing session and replay cursor for the next tick.
            self._record(_store_issue(exc))
        except (OSError, RuntimeError, ValueError, TypeError, SQLAlchemyError) as exc:
            # No exception text or media in diagnostics. Do not retry an
            # unverified grant, disturb audio or overwrite a replacement.
            self._record(_Issue.DATABASE_ERROR if isinstance(exc, SQLAlchemyError) else failure)
            self.close()

    def close(self) -> None:
        if self._publisher is None or not self._publisher.active:
            return
        try:
            with self._session() as db:
                self._publisher.end(db)
        except (OSError, RuntimeError, ValueError, TypeError, SQLAlchemyError):
            # An unreachable projection also expires on its own short lease.
            self._record(_Issue.CLOSE_FAILED)
