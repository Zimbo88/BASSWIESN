"""Fixture-only reporting: virtual time and one isolated SQLite database."""

import asyncio
from collections import Counter
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.services.reporting_scheduler import (
    DEFAULT_RETRY_BACKOFF_SECONDS, REPORT_MAX_ATTEMPTS, REPORT_QUEUE_CAPACITY,
    ReportPayload, ReportingCancelled, ReportingQueueFull,
    ReportingScheduler, ReportingStatus,
)
from basswiesn.app.services.reporting_store import SqlAlchemyReportingStore, reporting_session_key

pytestmark = pytest.mark.integration
START = datetime(2030, 1, 1, tzinfo=UTC)
KEY = reporting_session_key("LONG-A", "PROVIDER")
URL = "https://provider.example.invalid/reports"


class Accepted:
    status_code = 200

    @staticmethod
    def json() -> dict:
        return {"nextReportIn": 0}


def test_fresh_event_during_scheduled_post_never_duplicates_the_inflight_report():
    async def simulate() -> None:
        entered, release, completed = asyncio.Event(), asyncio.Event(), asyncio.Event()
        calls = []

        async def post(url, payload):
            calls.append(payload["eventType"])
            if len(calls) == 1:
                entered.set()
                await release.wait()
            if payload["eventType"] == "stop":
                completed.set()
            return Accepted()

        scheduler = ReportingScheduler(post)
        for event in ("start", "stop"):
            await scheduler.enqueue(KEY, ReportPayload(START.isoformat(), event), report_url=URL, due_at=START)
            scheduler.schedule_due(KEY, now=lambda: START)
            await asyncio.wait_for(entered.wait(), 2)
        release.set()
        await asyncio.wait_for(completed.wait(), 2)
        await scheduler.shutdown()
        assert calls == ["start", "stop"]

    asyncio.run(simulate())


@pytest.mark.parametrize("legacy", [False, True])
def test_restart_after_unconfirmed_post_only_sends_untouched_tail(legacy):
    async def simulate() -> None:
        store = SqlAlchemyReportingStore(app_db.SessionLocal)
        calls = []
        entered = asyncio.Event()

        async def post(url, payload):
            calls.append(payload["eventType"])
            if len(calls) == 1:
                entered.set()
                await asyncio.Event().wait()
            return Accepted()

        scheduler = ReportingScheduler(post, store=store)
        for event in ("start", "stop"):
            await scheduler.enqueue(KEY, ReportPayload(START.isoformat(), event), report_url=URL, due_at=START)
        scheduler.schedule_due(KEY, now=lambda: START)
        await asyncio.wait_for(entered.wait(), 2)
        # Capture what a replacement process could see after power loss,
        # before the old process has run any cancellation cleanup.
        persisted, = store.load_sessions()
        await scheduler.shutdown()
        if legacy:
            # Older versions recorded SENDING but no per-item delivery marker.
            persisted.status = ReportingStatus.SENDING
            persisted.queue[0].last_error = None
            await store.save(persisted)
            persisted, = store.load_sessions()
        renewed = ReportingScheduler(post, store=store)
        await renewed.restore(persisted)
        await renewed.update_report_url(KEY, URL + "/current")
        for _ in range(2):
            await renewed.process_due(KEY, now=START)
        assert calls == ["start", "stop"]
        assert renewed.session(KEY).queue_depth == 0
        await renewed.shutdown()

    asyncio.run(simulate())


def test_restart_does_not_reset_retry_budget_or_charge_untouched_tail():
    async def simulate() -> None:
        store = SqlAlchemyReportingStore(app_db.SessionLocal)
        calls = []

        async def post(url, payload):
            calls.append(payload["eventType"])
            return SimpleNamespace(status_code=503) if payload["eventType"] == "start" else Accepted()

        scheduler = ReportingScheduler(post, store=store)
        await scheduler.enqueue(KEY, ReportPayload(START.isoformat(), "start"), report_url=URL, due_at=START)
        now = START
        for attempt in range(1, REPORT_MAX_ATTEMPTS):
            result = await scheduler.process_due(KEY, now=now)
            assert result.status == ReportingStatus.RETRY_WAIT
            now += timedelta(seconds=DEFAULT_RETRY_BACKOFF_SECONDS[attempt - 1])
            assert result.next_due_at == now
            if attempt == 1:
                # The session changes to QUEUED; the head is still on backoff.
                await scheduler.enqueue(KEY, ReportPayload(START.isoformat(), "stop"), due_at=START)
            await scheduler.shutdown()
            persisted, = store.load_sessions()
            assert [item.attempts for item in persisted.queue] == [attempt, 0]
            assert persisted.queue[0].due_at == now
            assert persisted.queue[0].created_at.tzinfo == UTC
            scheduler = ReportingScheduler(post, store=store)
            await scheduler.restore(persisted)
            await scheduler.update_report_url(KEY, URL)
            assert scheduler.session(KEY).next_due_at == now
        assert (await scheduler.process_due(KEY, now=now)).status == ReportingStatus.FAILED
        await scheduler.shutdown()
        persisted, = store.load_sessions()
        assert [item.attempts for item in persisted.queue] == [0]
        scheduler = ReportingScheduler(post, store=store)
        await scheduler.restore(persisted)
        await scheduler.update_report_url(KEY, URL)
        await scheduler.process_due(KEY, now=now)
        assert calls == ["start"] * REPORT_MAX_ATTEMPTS + ["stop"]
        await scheduler.shutdown()
        persisted, = store.load_sessions()
        assert persisted.last_success_at == now
        assert persisted.next_due_at is None and not persisted.queue

    asyncio.run(simulate())


def test_late_timeout_cannot_replace_the_new_sessions_due_date():
    async def simulate() -> None:
        entered, release = asyncio.Event(), asyncio.Event()

        async def post(url, payload):
            entered.set()
            await release.wait()
            raise TimeoutError("superseded contract")

        scheduler = ReportingScheduler(post)
        await scheduler.enqueue(KEY, ReportPayload(START.isoformat(), "start"), report_url=URL, due_at=START)
        old = asyncio.create_task(scheduler.process_due(KEY, now=START))
        await asyncio.wait_for(entered.wait(), 2)
        await scheduler.cancel(KEY, clear_queue=True)
        next_due = START + timedelta(minutes=5)
        await scheduler.enqueue(KEY, ReportPayload(next_due.isoformat(), "start"), report_url=URL + "/new", due_at=next_due)
        release.set()
        with pytest.raises(ReportingCancelled):
            await old
        active = scheduler.session(KEY)
        assert active.next_due_at == next_due and active.status == ReportingStatus.QUEUED
        assert active.last_failure is None and active.queue_depth == 1
        await scheduler.shutdown()

    asyncio.run(simulate())


def test_cancel_inflight_then_immediately_rearm_never_resends_the_old_head():
    async def simulate() -> None:
        entered = asyncio.Event()
        delivered = asyncio.Event()
        calls = []

        async def post(url, payload):
            calls.append(payload["eventType"])
            if len(calls) == 1:
                entered.set()
                await asyncio.Event().wait()
            delivered.set()
            return Accepted()

        scheduler = ReportingScheduler(post)
        for event in ("start", "stop"):
            await scheduler.enqueue(KEY, ReportPayload(START.isoformat(), event), report_url=URL, due_at=START)
        scheduler.schedule_due(KEY, now=lambda: START)
        await asyncio.wait_for(entered.wait(), 2)
        await scheduler.cancel(KEY, clear_queue=False)
        await scheduler.update_report_url(KEY, URL + "/latest")
        scheduler.schedule_due(KEY, now=lambda: START)
        await asyncio.wait_for(delivered.wait(), 2)
        await scheduler.shutdown()
        assert calls == ["start", "stop"]

    asyncio.run(simulate())


@pytest.mark.parametrize("hint", [
    {"_links": {"bmx_reporting": {"href": "https://["}}},
    {"_links": {"bmx_reporting": {"href": URL.replace("/reports", ":bad/reports")}}},
    {"nextReportIn": float("inf")},
])
def test_invalid_optional_hint_cannot_strand_accepted_report(hint):
    async def simulate() -> None:
        calls = []

        async def post(url, payload):
            calls.append((url, payload["eventType"]))
            return SimpleNamespace(status_code=200, json=lambda: hint)

        scheduler = ReportingScheduler(post)
        for event in ("start", "stop"):
            await scheduler.enqueue(KEY, ReportPayload(START.isoformat(), event), report_url=URL, due_at=START)
        for _ in range(2):
            await scheduler.process_due(KEY, now=START)
        session = scheduler.session(KEY)
        assert calls == [(URL, "start"), (URL, "stop")]
        assert session.status == ReportingStatus.SUCCESS
        assert not session.queue and session.next_due_at is None
        assert session.report_url == URL
        await scheduler.shutdown()

    asyncio.run(simulate())


def test_local_store_failure_after_http_success_cannot_schedule_a_phantom_retry():
    class Store:
        async def save(self, session):
            if session.status == ReportingStatus.SUCCESS:
                raise OSError("no space")

    async def simulate() -> None:
        calls = []

        async def post(url, payload):
            calls.append(payload["eventType"])
            return Accepted()

        scheduler = ReportingScheduler(post, store=Store())
        await scheduler.enqueue(KEY, ReportPayload(START.isoformat(), "start"), report_url=URL, due_at=START)
        with pytest.raises(OSError, match="no space"):
            await scheduler.process_due(KEY, now=START)
        assert scheduler.session(KEY).next_due_at is None
        await scheduler.process_due(KEY, now=START + timedelta(minutes=5))
        assert calls == ["start"]
        await scheduler.shutdown()

    asyncio.run(simulate())


def test_four_queues_for_one_virtual_week_recover_without_cross_device_replays():
    """28 successive six-hour sessions per radio; a burst fills every queue."""
    async def simulate() -> None:
        keys = [reporting_session_key(f"LONG-{index}", "PROVIDER") for index in range(4)]
        deliveries = {key: [] for key in keys}
        attempts = Counter()
        limit = REPORT_QUEUE_CAPACITY

        async def post(url, payload):
            key = keys[int(url.rsplit("/", 1)[1])]
            value = payload["timeIntoTrack"]
            token = key, value
            attempts[token] += 1
            await asyncio.sleep(0)
            if value % limit == 0:
                # The first item of each burst hits either a transient
                # transport failure or a full retry-budget exhaustion.
                if key == keys[1] and attempts[token] <= 2:
                    raise TimeoutError("provider temporarily unreachable")
                if key == keys[2]:
                    return SimpleNamespace(status_code=503)
            deliveries[key].append(value)
            return Accepted()

        scheduler = ReportingScheduler(post)
        for cycle in range(28):
            start = START + timedelta(hours=cycle * 6)
            for index, key in enumerate(keys):
                await scheduler.cancel(key, clear_queue=True)
                for slot in range(limit):
                    payload = ReportPayload(start.isoformat(), "timed", timeIntoTrack=cycle * limit + slot)
                    await scheduler.enqueue(key, payload, report_url=f"{URL}/{index}", due_at=start)
                with pytest.raises(ReportingQueueFull):
                    await scheduler.enqueue(key, ReportPayload(start.isoformat(), "overflow"), due_at=start)
                assert scheduler.session(key).queue_depth == limit

            async def drain(key):
                now = start
                results = []
                while scheduler.session(key).queue:
                    result = await scheduler.process_due(key, now=now)
                    assert result.playback_action == "NONE"
                    assert result.queue_depth <= limit
                    results.append(result.status)
                    assert len(results) <= limit + REPORT_MAX_ATTEMPTS - 1
                    if result.status == ReportingStatus.RETRY_WAIT:
                        expected = now + timedelta(seconds=DEFAULT_RETRY_BACKOFF_SECONDS[result.retry_count])
                        assert result.next_due_at == expected
                        early = await scheduler.process_due(key, now=expected - timedelta(seconds=1))
                        assert early.status == ReportingStatus.RETRY_WAIT and early.next_due_at == expected
                        now = expected
                assert scheduler.session(key).next_due_at is None
                if key == keys[1]:
                    assert results[:3] == [ReportingStatus.RETRY_WAIT] * 2 + [ReportingStatus.RECOVERED]
                if key == keys[2]:
                    assert results.count(ReportingStatus.FAILED) == 1
                    assert results[REPORT_MAX_ATTEMPTS] == ReportingStatus.RECOVERED

            await asyncio.gather(*(drain(key) for key in keys))
        await scheduler.shutdown()
        for key in keys:
            expected = [n for n in range(28 * limit) if key != keys[2] or n % limit]
            assert deliveries[key] == expected
            for n in range(28 * limit):
                first = n % limit == 0
                budget = {keys[1]: 3, keys[2]: REPORT_MAX_ATTEMPTS}.get(key, 1)
                assert attempts[key, n] == (budget if first else 1)

    asyncio.run(simulate())
