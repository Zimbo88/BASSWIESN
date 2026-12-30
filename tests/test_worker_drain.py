"""An orderly shutdown gives the current operation a chance to persist evidence."""
import asyncio

import pytest

from basswiesn.app.services import task_registry as tasks

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("cooperative", [True, False])
def test_stop_keeps_ownership_until_finally(monkeypatch, cooperative):
    monkeypatch.setattr(tasks, "_TASKS", {})

    async def run():
        stop, running = asyncio.Event(), asyncio.Event()
        seen = []

        async def loop():
            try:
                running.set()
                await stop.wait()
                if not cooperative:
                    await asyncio.Event().wait()
                await asyncio.sleep(0)
                seen.append("committed")
            finally:
                seen.append(tuple(row["name"] for row in tasks.owned_task_status()))

        worker = tasks.start_owned_task("test-loop", loop, stop_event=stop)
        await running.wait()
        await tasks.stop_owned_task("test-loop", grace_seconds=1 if cooperative else 0)
        assert stop.is_set() and worker.done() and worker.cancelled() is not cooperative
        assert seen == (["committed"] if cooperative else []) + [("test-loop",)]
        assert not tasks.owned_task_status()

    asyncio.run(run())
