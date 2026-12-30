"""Provider reports are sent only to checked destinations. No network sockets."""
import asyncio
import json
import socket

import httpx
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device
from basswiesn.app.services.report_delivery import ReportDelivery, validate_reporting_origin

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(("url", "address", "host"), [
    ("https://provider.example:8843/update?seq=4", "2001:db8::11", "provider.example:8843"),
    ("https://provider.example/update?seq=4", "192.0.2.11", "provider.example"),
    ("http://[2001:db8::11]:8081/update?seq=4", "2001:db8::11", "[2001:db8::11]:8081"),
])
def test_one_resolution_preserves_provider_authority_and_does_not_follow_redirects(
    monkeypatch, url, address, host,
):
    calls = []
    requests = []

    def resolve(name, port, *, type):
        calls.append((name, port))
        assert type == socket.SOCK_STREAM
        answer = (None, None, None, None, (address, port))
        return [answer, answer]

    def respond(request):
        requests.append(request)
        return httpx.Response(307, headers={"location": "https://other.example/redirect"})

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    sender = ReportDelivery(app_db.SessionLocal, None, httpx.MockTransport(respond))
    response = asyncio.run(sender.post(url, {"eventType": "timed"}))
    assert response.status_code == 307
    assert len(calls) == len(requests) == 1
    request = requests[0]
    assert request.url.host == address
    assert request.url.raw_path == b"/update?seq=4"
    assert request.headers["Host"] == host
    assert request.extensions.get("sni_hostname") == ("provider.example" if url.startswith("https:") else None)
    assert json.loads(request.content) == {"eventType": "timed"}


@pytest.mark.parametrize("response", [(), ("not-an-address",), OSError("no address"), ("192.0.2.3", "bad")])
def test_unconfirmed_resolution_stops_before_transport(response):
    async def resolve(_host, _port):
        if isinstance(response, Exception):
            raise response
        return response

    transport = httpx.MockTransport(lambda request: pytest.fail("unexpected provider request"))
    sender = ReportDelivery(app_db.SessionLocal, resolve, transport)
    with pytest.raises(PermissionError):
        asyncio.run(sender.post("https://provider.example/report", {}))


def test_unreadable_inventory_is_not_an_empty_inventory():
    with app_db.SessionLocal() as db:
        db.add(Device(device_id="REPORT_BAD", name="Incomplete", ip_address="invalid"))
        db.commit()

    async def resolve(_host, _port):
        return ("192.0.2.55",)

    transport = httpx.MockTransport(lambda request: pytest.fail("unexpected provider request"))
    sender = ReportDelivery(app_db.SessionLocal, resolve, transport)
    with pytest.raises(PermissionError, match="inventory"):
        asyncio.run(sender.post("https://provider.example/report", {}))


@pytest.mark.parametrize("target", [
    "https://provider.example:invalid/report",
    "https://other.example/report",
    "https://provider.example:8443/report",
    "http://provider.example/report",
    "",
])
def test_only_same_origin_links_are_accepted(target):
    origin = "https://provider.example/select"
    validate_reporting_origin(origin, "https://PROVIDER.example:443/report")
    with pytest.raises(ValueError):
        validate_reporting_origin(origin, target)
