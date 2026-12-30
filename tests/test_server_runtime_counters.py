"""One installation clock across separate application listeners."""
import asyncio
from contextlib import AsyncExitStack
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import event

from basswiesn.app import db as database, main
from basswiesn.app.models import RuntimeState

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("validation", [False, True])
def test_listeners_share_one_runtime_counter_without_counting_validation(monkeypatch, validation):
    settings = main.get_settings()
    monkeypatch.setattr(settings, "update_validation_mode", validation)
    web = main.create_web_app(title="Primary", background_tasks=False)
    companions = (main.create_cloud_app(), main.create_debug_app(),
                  main.create_web_app(title="Primary", role=main.RuntimeRole.HTTPS))
    for app in (web, *companions):
        app.state.database_schema_prepared = True

    def counters():
        with database.SessionLocal() as db:
            return {r.key: r.value for r in db.query(RuntimeState).filter(RuntimeState.key.like("server:%"))}

    async def exercise():
        async with main.lifespan(web):
            before = counters()
            async with AsyncExitStack() as stack:
                for app in companions:
                    await stack.enter_async_context(main.lifespan(app))
                assert counters() == before
            assert counters() == before

    asyncio.run(exercise())
    state = counters()
    if validation:
        assert not state
    else:
        assert state["server:restart_count"] == "1"
        assert state["server:first_boot"] == state["server:last_boot"]
        assert json.loads(state["server:last_checkpoint"])["service"] == "Primary"


def test_server_counters_roundtrip_with_existing_keys_and_one_lookup_per_transition() -> None:
    now = datetime.now(UTC)
    first = now - timedelta(minutes=5)
    reads = []
    with database.SessionLocal() as db:
        db.add(RuntimeState(key="device:XYZ:runtime_state", value="untouched"))
        db.add(RuntimeState(key="server:total_runtime_seconds", value="20"))
        db.commit()

    def observe(_conn: Any, _cur: Any, sql: str, *_: Any) -> None:
        if sql.startswith("SELECT") and "runtime_state" in sql:
            reads.append(sql)

    event.listen(database.engine, "before_cursor_execute", observe)
    try:
        main._record_server_boot("web", first)
        main._record_server_shutdown("web", first)
        main._record_server_boot("cloud", now)
    finally:
        event.remove(database.engine, "before_cursor_execute", observe)

    with database.SessionLocal() as db:
        rows = {row.key: row for row in db.query(RuntimeState).all()}
    assert rows["device:XYZ:runtime_state"].value == "untouched"
    assert rows["server:restart_count"].value == "2"
    assert rows["server:first_boot"].value == first.isoformat()
    assert rows["server:last_boot"].value == now.isoformat()
    assert rows["server:last_service"].value == "cloud"
    checkpoint = json.loads(rows["server:last_checkpoint"].value)
    assert checkpoint["service"] == "web"
    assert checkpoint["runtime_seconds"] >= 300
    assert int(rows["server:total_runtime_seconds"].value) == 20 + checkpoint["runtime_seconds"]
    assert rows["server:first_boot"].updated_at.utcoffset() == timedelta(0)
    assert len(reads) == 3
