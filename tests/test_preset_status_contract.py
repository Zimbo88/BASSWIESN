"""Preset diagnostics are not preset writes or evidence of audible playback."""
from __future__ import annotations

import asyncio
from ipaddress import ip_address

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import event

from basswiesn.app import db as app_db
from basswiesn.app.models import ConfigBackup, Device, Preset, PresetMutation, RuntimeState, Station
from basswiesn.app.routers import stations_presets as router
from basswiesn.app.services import network_security, preset_status, stream_compat
from basswiesn.app.services.offline_mode import ExternalDecision

pytestmark = pytest.mark.integration
RADIO = "CHECK-PRESETS"
SOURCE = "LOCAL_INTERNET_RADIO"
URL = "http://example.invalid/radio.mp3"
ITEM = f'<ContentItem source="{SOURCE}" location="{URL}"><itemName>Station</itemName></ContentItem>'
DATA = f'<presets deviceID="{RADIO}"><preset id="1">{ITEM}</preset><preset id="2">{ITEM}</preset></presets>'


class Reader:
    def __init__(self) -> None:
        self.xml = DATA
        self.calls: list[str] = []
        self.extra = {
            "/sources": f'<sources><sourceItem source="{SOURCE}" status="READY" /></sources>',
            "/serviceAvailability": f'<services><service type="{SOURCE}" isAvailable="true"/></services>',
            "/info": f'<info deviceID="{RADIO}"/>',
        }

    def factory(self, device: Device, *, purpose: str, trigger: str) -> Reader:
        assert device.device_id == RADIO and trigger == "explicit_user_action"
        self.calls.append(purpose)
        return self

    async def get_xml(self, path: str) -> str:
        self.calls.append(path)
        return self.xml if path == "/presets" else self.extra[path]

    async def stream(self, url: str) -> dict[str, object]:
        self.calls.append(url)
        return {"status": "VALID", "reason": "synthetic audio response", "reachable": True}


@pytest.fixture
def catalogue(monkeypatch):
    reader = Reader()
    monkeypatch.setattr(router, "_soundtouch_client_for", reader.factory)
    monkeypatch.setattr(router, "probe_stream_reachability", reader.stream)
    with app_db.SessionLocal() as db:
        station = Station(name="Station", stream_url=URL)
        db.add_all([station, Device(device_id=RADIO, ip_address="192.0.2.111"),
                    RuntimeState(key=f"preset_sync:{RADIO}", value='{"status":"idle"}')])
        db.flush()
        for button in (1, 2):
            db.add(Preset(device_id=RADIO, button=button, source=SOURCE, station_id=station.id,
                          content_item_xml=ITEM, location=URL))
        for revision, diverged in ((2, True), (1, False)):
            db.add(PresetMutation(device_id=RADIO, button=2, mutation_id=f"change-{revision}",
                                  operation="WRITE", revision=revision, diverged=diverged))
        db.commit()
        yield db, reader


def test_six_slots_share_one_explicit_probe_and_keep_divergence_separate(catalogue):
    db, reader = catalogue
    result = asyncio.run(router.preset_status(RADIO, probe=True, db=db))
    assert reader.calls == ["preset_status_explicit_read", "/presets", "/sources", "/serviceAvailability", URL]
    assert result["verification_scope"] == "READ_ONLY_CONFIGURATION_AND_REACHABILITY"
    assert result["audio_playback_verified"] is result["physical_button_verified"] is False
    assert result["sync_state"] == {"status": "idle"}
    assert [row["verdict"] for row in result["slots"]] == ["VALID", "BROKEN"] + ["VALID"] * 4
    first, second = result["slots"][:2]
    assert first["radio"]["title"] == first["basswiesn"]["title"] == "Station"
    assert first["location_match"] and first["changed_fields"] == []
    assert [item["id"] for item in first["checks"]] == [
        "radio_readback", "location", "source", "source_account", "station_mapping",
        "codec", "stream_reachability", "provider_availability", "hardware_button_playability",
    ]
    assert second["mutation"]["id"] == "change-2"
    assert second["checks"][-1]["id"] == "mutation"
    assert db.query(ConfigBackup).one().content == DATA

    reader.calls.clear()
    cached = asyncio.run(router.preset_status(RADIO, probe=False, db=db))
    assert not reader.calls
    assert cached["radio_observed_at"] == result["radio_observed_at"]
    assert [row["verdict"] for row in cached["slots"]] == ["UNKNOWN", "BROKEN"] + ["UNKNOWN"] * 4
    assert db.query(ConfigBackup).count() == 1


def test_python_call_without_query_parameter_is_also_passive(catalogue):
    db, reader = catalogue
    result = asyncio.run(router.preset_status(RADIO, db=db))
    assert not reader.calls and result["probe_performed"] is False
    assert db.query(ConfigBackup).count() == 0


def test_protected_status_never_constructs_radio_or_probes_stream(catalogue):
    db, reader = catalogue
    db.query(Device).filter_by(device_id=RADIO).one().ip_address = "192.168.50.25"
    db.commit()
    with pytest.raises(HTTPException) as blocked:
        asyncio.run(router.preset_status(RADIO, probe=True, db=db))
    assert blocked.value.status_code == 403
    assert not reader.calls and db.query(ConfigBackup).count() == 0


@pytest.mark.parametrize("invalid", [
    "<presets>", "<error/>", "<presets>failed</presets>", "<presets><error/></presets>",
    DATA.replace(RADIO, "ANOTHER-RADIO"), DATA.replace('id="2"', 'id="1"'),
    DATA.replace('id="1"', 'id="7"'), DATA.replace('id="1"', 'id="1" button="3"'),
    DATA.replace(ITEM, f"<wrapper>{ITEM}{ITEM}</wrapper>"),
    DATA.replace(ITEM, f"<wrapper>{ITEM}error</wrapper>"),
    '<!DOCTYPE presets><presets/>',
])
def test_untrusted_xml_never_overwrites_good_cache_or_claims_green_empty_slots(catalogue, invalid):
    db, reader = catalogue
    db.add(ConfigBackup(device_id=RADIO, path="/presets", content=DATA))
    db.commit()
    reader.xml = invalid
    result = asyncio.run(router.preset_status(RADIO, probe=True, db=db))
    assert result["radio_error"] and not result["radio_observed_at"]
    assert all(row["verdict"] == "BROKEN" for row in result["slots"])
    assert db.query(ConfigBackup).one().content == DATA
    assert reader.calls == ["preset_status_explicit_read", "/presets"]


def test_malformed_stored_observation_is_not_empty_slot_evidence(catalogue):
    db, reader = catalogue
    db.add(ConfigBackup(device_id=RADIO, path="/presets", content=DATA.replace('id="1"', 'id="abc"')))
    db.commit()
    result = asyncio.run(router.preset_status(RADIO, probe=False, db=db))
    assert not reader.calls and result["radio_error"]
    assert result["slots"][0]["verdict"] == "UNKNOWN"
    assert not any(c["id"] in {"slot_content", "radio_slot"} for slot in result["slots"] for c in slot["checks"])


@pytest.mark.parametrize(("path", "reply"), [
    ("/sources", '<sources deviceID="OTHER"/>'),
    ("/sources", f'<sources deviceID="{RADIO}"><sourceItem deviceId="OTHER"/></sources>'),
    ("/serviceAvailability", '<services deviceID="OTHER"/>'),
    ("/serviceAvailability", '<serviceAvailability><services><service deviceID=""/></services></serviceAvailability>'),
    ("/info", '<info deviceID="OTHER"/>'),
    ("/info", "<info/>"),
    ("/info", "<invalid"),
])
def test_unbound_snapshot_never_replaces_cache_or_sends_stream_probe(catalogue, path, reply):
    db, reader = catalogue
    db.add(ConfigBackup(device_id=RADIO, path="/presets", content=DATA))
    db.commit()
    reader.xml = DATA.replace(f' deviceID="{RADIO}"', "").replace("Station", "Different Room")
    reader.extra[path] = reply
    result = asyncio.run(router.preset_status(RADIO, probe=True, db=db))
    assert result["radio_error"] and result["radio_observed_at"] is None
    assert result["radio_snapshot_source"] == "" and "Different Room" not in repr(result)
    assert path in reader.calls and reader.calls[-1] == path and URL not in reader.calls
    assert db.query(ConfigBackup).one().content == DATA
    reader.calls.clear()
    cached = asyncio.run(router.preset_status(RADIO, db=db))
    assert not reader.calls and cached["slots"][0]["radio"]["title"] == "Station"


def test_identityless_catalogue_uses_one_final_info_on_explicit_refresh_only(catalogue):
    db, reader = catalogue
    reader.xml = DATA.replace(f' deviceID="{RADIO}"', "")
    result = asyncio.run(router.preset_status(RADIO, probe=True, db=db))
    assert reader.calls == ["preset_status_explicit_read", "/presets", "/sources", "/serviceAvailability", "/info", URL]
    assert result["slots"][0]["verdict"] == "VALID"
    assert db.query(ConfigBackup).one().content == reader.xml
    reader.calls.clear()
    cached = asyncio.run(router.preset_status(RADIO, probe=False, db=db))
    assert not reader.calls and cached["radio_observed_at"] == result["radio_observed_at"]


def test_foreign_availability_invalidates_even_a_matching_initial_read(catalogue):
    db, reader = catalogue
    reader.extra["/serviceAvailability"] = '<services deviceID="OTHER"/>'
    result = asyncio.run(router.preset_status(RADIO, probe=True, db=db))
    assert result["radio_error"] and not result["radio_observed_at"]
    assert reader.calls[-1] == "/serviceAvailability" and URL not in reader.calls
    assert db.query(ConfigBackup).count() == 0


@pytest.mark.parametrize("allowed", [False, True])
def test_stream_failure_or_policy_denial_never_invalidates_radio_observation(catalogue, monkeypatch, allowed):
    db, reader = catalogue
    decisions = []

    def decide(session, **request):
        assert session is db
        decisions.append(request)
        return ExternalDecision(allowed, "strict", "preset_checker", "example.invalid", "test", True, False)

    async def timeout(url):
        reader.calls.append(url)
        raise TimeoutError("do not echo transport details")

    monkeypatch.setattr(preset_status, "external_request_decision", decide)
    monkeypatch.setattr(router, "probe_stream_reachability", timeout)
    result = asyncio.run(router.preset_status(RADIO, probe=True, db=db))
    assert len(decisions) == 1 and decisions[0]["url_or_host"] == URL
    assert reader.calls.count(URL) == int(allowed)
    assert not result["radio_error"] and result["radio_observed_at"]
    checks = {item["id"]: item for item in result["slots"][0]["checks"]}
    assert checks["stream_reachability"]["status"] == "UNKNOWN"
    assert checks["radio_readback"]["status"] == checks["provider_availability"]["status"] == "VALID"
    assert "do not echo" not in repr(result)


@pytest.fixture
def stream_http(monkeypatch):
    """Run the real validator and pinned GET; DNS and HTTP are both synthetic."""
    hosts = {"example.invalid": "93.184.216.34", "cdn.invalid": "93.184.216.35"}
    requests = []
    responses = []
    client = httpx.AsyncClient

    def answer(request):
        requests.append(request)
        reply = responses.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(network_security, "_resolve", lambda host: (ip_address(hosts.get(host, host)),))
    monkeypatch.setattr(stream_compat.httpx, "AsyncClient",
                        lambda **opts: client(transport=httpx.MockTransport(answer), **opts))
    monkeypatch.setattr(router, "probe_stream_reachability", stream_compat.probe_stream_reachability)
    return requests, responses


def test_stream_check_uses_only_effective_catalogue_url(catalogue, stream_http, monkeypatch):
    db, reader = catalogue
    requests, responses = stream_http
    resolved = "https://cdn.invalid/live.mp3"
    db.query(Station).one().stream_url_resolved = resolved
    db.commit()
    reader.xml = DATA.replace(URL, "http://untrusted.invalid/from-radio.mp3")
    responses.append(httpx.Response(206, headers={"content-type": "audio/mpeg"}, content=b"test"))
    decisions = []
    decide = preset_status.external_request_decision

    def capture(session, **request):
        decisions.append(request["url_or_host"])
        return decide(session, **request)

    monkeypatch.setattr(preset_status, "external_request_decision", capture)
    asyncio.run(router.preset_status(RADIO, probe=False, db=db))
    assert not requests and not decisions
    slot = asyncio.run(router.preset_status(RADIO, probe=True, db=db))["slots"][0]
    assert decisions == [URL, resolved]
    request, = requests
    assert request.method == "GET" and request.headers["range"] == "bytes=0-4095"
    assert request.headers["host"] == "cdn.invalid" and request.url.path == "/live.mp3"
    assert not slot["location_match"] and slot["verdict"] == "BROKEN"
    assert next(c for c in slot["checks"] if c["id"] == "stream_reachability")["status"] == "VALID"


@pytest.mark.parametrize(("configured", "resolved", "redirect"), [
    ("http://192.168.50.25/original", "https://cdn.invalid/live.mp3", None),
    ("http://192.168.1.20/original", "https://cdn.invalid/live.mp3", None),
    (URL, "http://192.168.50.25/resolved", None),
    (URL, "http://192.168.1.20/resolved", None),
    (URL, "https://cdn.invalid/live.mp3", "http://192.168.1.20/redirect"),
    (URL, "https://cdn.invalid/live.mp3", "http://192.168.50.25/redirect"),
])
def test_distinct_stream_target_requires_public_endpoints_and_redirects(
    catalogue, stream_http, configured, resolved, redirect,
):
    db, _ = catalogue
    requests, responses = stream_http
    station = db.query(Station).one()
    station.stream_url, station.stream_url_resolved = configured, resolved
    db.commit()
    if redirect:
        responses.append(httpx.Response(302, headers={"Location": redirect}))
    slot = asyncio.run(router.preset_status(RADIO, probe=True, db=db))["slots"][0]
    assert [r.headers["host"] for r in requests] == (["cdn.invalid"] if redirect else [])
    check = next(c for c in slot["checks"] if c["id"] == "stream_reachability")
    assert check["status"] == "UNKNOWN" and check["evidence"]["reachable"] is None


def test_direct_configured_lan_stream_still_uses_normal_probe(catalogue, stream_http):
    db, _ = catalogue
    requests, responses = stream_http
    station = db.query(Station).one()
    station.stream_url_resolved = station.stream_url = "http://192.168.1.20/local.mp3"
    db.commit()
    responses.append(httpx.Response(200, headers={"content-type": "audio/mpeg"}, content=b"test"))
    slot = asyncio.run(router.preset_status(RADIO, probe=True, db=db))["slots"][0]
    assert [r.headers["host"] for r in requests] == ["192.168.1.20"]
    assert slot["verdict"] == "VALID"


class TimedOutBody(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b""
        raise httpx.ReadTimeout("private-data")


@pytest.mark.parametrize(("response", "expected"), [
    (httpx.ConnectTimeout("private-data"), "UNKNOWN"),
    (httpx.ReadTimeout("private-data"), "UNKNOWN"),
    (httpx.Response(200, stream=TimedOutBody()), "UNKNOWN"),
    (httpx.Response(404, stream=TimedOutBody()), "BROKEN"),
    (httpx.Response(404), "BROKEN"),
    (httpx.Response(502), "BROKEN"),
])
def test_live_probe_distinguishes_timeout_from_http_error(catalogue, stream_http, response, expected):
    db, _ = catalogue
    requests, responses = stream_http
    responses.append(response)
    result = asyncio.run(router.preset_status(RADIO, probe=True, db=db))
    assert len(requests) == 1 and "private-data" not in repr(result)
    first, second = result["slots"][:2]
    checks = {item["id"]: item for item in first["checks"]}
    assert checks["stream_reachability"]["status"] == first["verdict"] == expected
    assert checks["stream_reachability"]["evidence"]["reachable"] is (None if expected == "UNKNOWN" else False)
    assert checks["radio_readback"]["status"] == "VALID" and second["verdict"] == "BROKEN"


def test_passive_views_batch_queries_and_agree_on_latest_revision_per_device(catalogue):
    db, reader = catalogue
    station_id = db.query(Station).one().id
    for button in range(3, 7):
        db.add(Preset(device_id=RADIO, button=button, source=SOURCE, station_id=station_id, location=URL))
    db.add_all([
        PresetMutation(device_id=RADIO, button=2, mutation_id="repaired", operation="WRITE",
                       revision=2, state="LOCAL_COMMIT", diverged=False),
        PresetMutation(device_id="OTHER", button=2, mutation_id="foreign", operation="WRITE",
                       revision=42, diverged=True),
    ])
    db.commit()
    conn, queries = db.connection(), []

    def capture(_conn, _cursor, sql, *_):
        queries.append(sql.lower())

    event.listen(conn, "before_cursor_execute", capture)
    try:
        rows = asyncio.run(router.get_presets(RADIO, db=db))
        assert rows[1]["revision"] == 2 and not rows[1]["diverged"]
        assert sum("from preset_mutations" in q for q in queries) == 1
        queries.clear()
        check = asyncio.run(router.preset_status(RADIO, probe=False, db=db))
    finally:
        event.remove(conn, "before_cursor_execute", capture)
    assert not reader.calls
    assert check["slots"][1]["mutation"]["id"] == "repaired"
    for table in ("preset_mutations", "stations", "settings"):
        assert sum(f"from {table}" in q for q in queries) == 1
