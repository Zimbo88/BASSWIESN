"""Large local log tables must not prevent async radio readback completing."""
import asyncio
import inspect
from io import BytesIO
import threading
from zipfile import ZipFile

import httpx
import pytest
from sqlalchemy import event

from basswiesn.app import db as database
from basswiesn.app.main import create_web_app
from basswiesn.app.routers import devices, setup, system_api, telemetry

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("path,module,attribute,result", [
    ("/api/system/healthcheck", system_api.runtime_health, "release_healthcheck",
     {"status": "green", "summary": "fixture", "checks": []}),
    ("/api/maintenance/storage", devices, "storage_summary", {"request_log_count": 3}),
    ("/api/setup/wizard/server-info", setup, "_saved_lan_host", "192.168.50.77"),
])
def test_slow_diagnostics_leave_live_requests_responsive(monkeypatch, path, module, attribute, result):
    entered, release = threading.Event(), threading.Event()
    loop_thread = threading.get_ident()

    def slow_read(db=None):
        # Fail deterministically if a later refactor puts synchronous SQL back
        # onto the event loop; do not depend on timing a machine's disk.
        assert threading.get_ident() != loop_thread
        entered.set()
        assert release.wait(5), "concurrent liveness never completed"
        return result

    monkeypatch.setattr(module, attribute, slow_read)
    if module is setup:
        monkeypatch.setattr(setup.setup_inspection, "_tcp_port_open", lambda *a, **kw: (False, "fixture"))
        monkeypatch.setattr(setup.setup_planning, "_lan_ip_candidates", lambda: [])

    response = _while_live(path, entered, release)
    if module is setup:
        assert response.json()["recommended_host"] == result
    else:
        assert response.json() == result


def _while_live(path: str, entered: threading.Event, release: threading.Event) -> httpx.Response:
    async def scenario() -> httpx.Response:
        transport = httpx.ASGITransport(app=create_web_app(background_tasks=False))
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            pending = asyncio.create_task(client.get(path))
            # A cold ASGI dispatch uses a worker on a shared CI runner. Its
            # scheduling delay is not the latency of the concurrent health probe.
            started = asyncio.create_task(asyncio.to_thread(entered.wait, 15))
            try:
                done, _ = await asyncio.wait((pending, started), return_when=asyncio.FIRST_COMPLETED)
                if pending in done:
                    response = pending.result()
                    pytest.fail(f"{path} returned HTTP {response.status_code} before the read was blocked")
                assert started.result(), f"{path} did not reach the diagnostic read within 15s"
                live = await asyncio.wait_for(client.get("/api/health"), timeout=2)
                assert live.status_code == 200 and live.json()["ok"] is True
                assert not pending.done(), "the slow read should still be in progress"
            finally:
                release.set()
                entered.set()  # Unblock the waiter if the request failed before reaching SQL.
                await started
                response = await asyncio.wait_for(pending, timeout=10)
            assert response.status_code == 200
            return response

    return asyncio.run(scenario())


@pytest.mark.parametrize("path,media_type,filename", [
    ("/api/diagnostics/telemetry/summary?range=7d", "application/json", None),
    ("/api/diagnostics/telemetry/report?range=7d", "text/html", None),
    ("/api/diagnostics/telemetry/export?range=7d", "application/json", "basswiesn-telemetry.json"),
    ("/api/diagnostics/telemetry/export?range=7d&format=csv", "text/csv", "basswiesn-telemetry.csv"),
    ("/api/support-bundle", "application/zip", "support_bundle.zip"),
    ("/api/maintenance/cleanup-preview", "application/json", None),
])
def test_log_query_wait_does_not_hold_up_health_or_change_downloads(path, media_type, filename):
    entered, release = threading.Event(), threading.Event()
    loop_thread = threading.get_ident()

    def pause_log_read(_conn, _cursor, statement, *_):
        if "FROM request_log" not in statement:
            return
        entered.set()
        assert threading.get_ident() != loop_thread
        assert release.wait(5), "concurrent liveness never completed"

    event.listen(database.engine, "before_cursor_execute", pause_log_read)
    try:
        response = _while_live(path, entered, release)
    finally:
        event.remove(database.engine, "before_cursor_execute", pause_log_read)
    assert response.headers["content-type"].split(";")[0] == media_type
    if filename:
        assert response.headers["content-disposition"] == f'attachment; filename="{filename}"'
    if media_type == "application/zip":
        with ZipFile(BytesIO(response.content)) as bundle:
            assert "healthcheck.json" in bundle.namelist()
            assert bundle.testzip() is None
    elif media_type == "text/html":
        assert "Zeitraum: 7d" in response.text
    elif media_type == "text/csv":
        assert response.text.startswith("section,key,value")
    elif path.endswith("cleanup-preview"):
        assert response.json() == {"request_logs": 0, "telemetry_logs": 0, "test_devices": []}
    else:
        assert response.json()["range"] == "7d"


@pytest.mark.parametrize("endpoint", [
    telemetry.telemetry, telemetry.telemetry_summary,
    devices.device_live_comparison, devices.device_live_summary,
])
def test_log_read_handlers_use_worker_dispatch(endpoint):
    # Payloads are loaded from synchronous SQLAlchemy before serialization.
    assert not inspect.iscoroutinefunction(endpoint)
