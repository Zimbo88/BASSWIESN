"""The query reaches the simulated receiver, not the action journal or masterlog."""
import asyncio

import httpx
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.adapters import soundtouch_client
from basswiesn.app.models import Device, DeviceActionJournal

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("operation", ["navigate", "search", "select"])
@pytest.mark.parametrize("status", [200, 503])
def test_query_body_never_logged(operation, status, monkeypatch):
    if operation == "select":
        with app_db.SessionLocal() as db:
            db.add(Device(device_id="EXAMPLE", ip_address="192.0.2.42"))
            db.commit()
    log = []
    sent = []
    body = f'<{operation} sourceAccount="never-in-log/1"><name>private track</name></{operation}>'
    monkeypatch.setattr(soundtouch_client, "write_masterlog", lambda kind, **kw: log.append(kw))

    def handle(request):
        sent.append(request.content.decode())
        return httpx.Response(status, text=body)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as transport:
            radio = soundtouch_client.SoundTouchClient(
                "192.0.2.42", device_id="EXAMPLE", http_client=transport,
                request_purpose="native_album" if operation == "select" else "native_browse",
            )
            return await radio.post_xml("/" + operation, body)

    if status == 200:
        assert asyncio.run(run()) == body
    else:
        with pytest.raises(httpx.HTTPStatusError):
            asyncio.run(run())
    assert sent == [body]
    with app_db.SessionLocal() as db:
        event = db.query(DeviceActionJournal).filter_by(device_id="EXAMPLE").one()
        assert operation in event.action and not event.verified
        assert log and str(status) in str(log)
        for secret in ("never-in-log", "private track"):
            assert secret not in str(log) + event.requested_state + event.result
