"""In-process ownership for long-lived asyncio tasks."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
import logging
from threading import Lock
from typing import Awaitable, Callable

from basswiesn.app.core.masterlog import write_masterlog
from basswiesn.app.core.request_context import correlation_scope, current_context, new_correlation_id


logger = logging.getLogger(__name__)


@dataclass
class TaskHandle:
    name: str
    task: asyncio.Task[None] = field(init=False)
    stop_event: asyncio.Event | None = None
    job_id: str = ""
    request_id: str | None = None
    failed: bool = False

    def snapshot(self) -> dict[str, object]:
        done = self.task.done()
        cancelled = self.task.cancelled()
        code = None
        if self.failed:
            status, code = "failed", "BACKGROUND_TASK_FAILED"
        elif cancelled:
            status, code = "cancelled", "BACKGROUND_TASK_CANCELLED"
        elif done and self.stop_event is not None and not self.stop_event.is_set():
            status, code = "exited", "BACKGROUND_TASK_EXITED"
        else:
            status = "completed" if done else "running"
        return {
            "name": self.name, "done": done, "cancelled": cancelled,
            "job_id": self.job_id, "request_id": self.request_id,
            "status": status, "error_code": code,
        }


_TASKS: dict[str, TaskHandle] = {}
_PRIMARY = Lock()


@contextmanager
def primary_workers() -> Iterator[None]:
    """A second ASGI lifespan must not borrow the first one's schedulers and stop them on exit."""
    if not _PRIMARY.acquire(blocking=False):
        raise RuntimeError("another primary listener already owns the worker registry")
    try:
        yield
    finally:
        _PRIMARY.release()


def start_owned_task(
    name: str, factory: Callable[[], Awaitable[object]], *,
    stop_event: asyncio.Event | None = None, job_id: str | None = None,
) -> asyncio.Task[None]:
    """A task with a stop event is continuous; an early return is not success."""

    current = _TASKS.get(name)
    if current and not current.task.done():
        if job_id is not None:
            raise RuntimeError("another job is already active")
        return current.task

    job_id = job_id or new_correlation_id()
    request_id = current_context().get("request_id")
    handle = TaskHandle(name, stop_event, job_id, request_id)

    async def runner() -> None:
        with correlation_scope(request_id=request_id, job_id=job_id):
            try:
                await factory()
            except asyncio.CancelledError:
                write_masterlog("background_task_cancelled", task=name)
                raise
            except Exception as exc:  # task exceptions must never disappear
                # Raw exception text/tracebacks may contain credentials or URLs.
                handle.failed = True
                logger.error("BASSWIESN background task failed: job=%s type=%s", job_id, type(exc).__name__)
                write_masterlog("background_task_failed", task=name, error_type=type(exc).__name__)
                return
            if stop_event is not None and not stop_event.is_set():
                write_masterlog("background_task_exited", task=name)
            else:
                write_masterlog("background_task_completed", task=name)

    with correlation_scope(request_id=request_id, job_id=job_id):
        work = runner()
        try:
            handle.task = asyncio.create_task(work, name=f"basswiesn:{name}")
        except BaseException:
            work.close()
            raise
        _TASKS[name] = handle
        write_masterlog("background_task_started", task=name)
    return handle.task


def retire_finished_task(name: str, task: asyncio.Task[None]) -> None:
    """Finite jobs keep durable results elsewhere. Never drop a replacement."""
    handle = _TASKS.get(name)
    if handle is not None and handle.task is task and task.done():
        del _TASKS[name]


async def stop_owned_task(name: str, *, grace_seconds: float = 2.0) -> None:
    handle = _TASKS.get(name)
    if handle is None:
        return
    try:
        if handle.stop_event is not None:
            handle.stop_event.set()
            if not handle.task.done() and grace_seconds > 0:
                await asyncio.wait({handle.task}, timeout=grace_seconds)
    finally:
        # Keep ownership visible while the worker persists its final state.
        if not handle.task.done():
            handle.task.cancel()
        await asyncio.gather(handle.task, return_exceptions=True)
        retire_finished_task(name, handle.task)
    with correlation_scope(request_id=handle.request_id, job_id=handle.job_id):
        write_masterlog("background_task_stopped", task=name)


async def stop_all_owned_tasks() -> None:
    for name in list(_TASKS):
        await stop_owned_task(name)


def owned_task_status() -> list[dict[str, object]]:
    return [handle.snapshot() for _, handle in sorted(_TASKS.items())]


def clear_owned_tasks_for_tests() -> None:
    """Only test cleanup may clear completed registry entries synchronously."""

    _TASKS.clear()
