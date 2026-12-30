from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import json

import httpx
import pytest

from basswiesn.app import db as app_db
from basswiesn.app import config
from basswiesn.app.db.repositories import DeviceRepository
from basswiesn.app.models import Device, RuntimeState
from basswiesn.app.services.device_policy import device_lock, policy_for_device
from basswiesn.app.services.device_service import DeviceService
from basswiesn.app.services.device_state import runtime_state_key
from basswiesn.app.services.playback_connectivity import runtime_playback_at
from basswiesn.app.services.ssdp_discovery import (
    DiscoveryDevice,
    SSDPCandidate,
    discover_ssdp,
    rediscover_device_by_id,
    upsert_discovered_device,
)
from basswiesn.app.services.playback_keepalive import (
    _attempt_rediscovery,
    _rediscovery_due,
    _rediscovery_interval_seconds,
    run_playback_keepalive_for_device,
)


pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("failures", "seconds"),
    [
        (0, 300),
        (1, 300),
        (2, 300),
        (3, 900),
        (5, 900),
        (6, 1800),
        (600, 1800),
        (-1, 300),
        (True, 300),
        ("invalid", 300),
    ],
)
def test_rediscovery_cadence_is_prompt_then_bounded(failures, seconds):
    keepalive = {"rediscovery_failure_count": failures}
    assert _rediscovery_interval_seconds(keepalive) == seconds
    now = datetime(2030, 1, 1, 12, tzinfo=UTC)
    keepalive["last_rediscovery_attempt_at"] = (now - timedelta(seconds=seconds - 1)).isoformat()
    assert _rediscovery_due(keepalive, now) is False
    keepalive["last_rediscovery_attempt_at"] = (now - timedelta(seconds=seconds)).isoformat()
    assert _rediscovery_due(keepalive, now) is True


def test_failed_and_verified_rediscovery_persist_cadence_without_device_write():
    device_id = "A1B2C3D4E5F6"
    db = app_db.SessionLocal()
    device = Device(device_id=device_id, name="Offline", ip_address="192.0.2.47")
    db.add(device)
    db.commit()
    calls = []

    async def missed(_db, requested_id):
        calls.append(requested_id)
        return {"status": "not_found", "verified": False, "unicast_attempted": False}

    async def verified(_db, requested_id):
        calls.append(requested_id)
        return {"status": "endpoint_verified", "verified": True, "unicast_attempted": True}

    start = datetime(2030, 1, 1, 12, tzinfo=UTC)
    for index in range(3):
        result = asyncio.run(
            _attempt_rediscovery(
                db,
                device,
                now=start + timedelta(minutes=5 * index),
                handler=missed,
            )
        )
        assert result["verified"] is False
    row = db.query(RuntimeState).filter_by(key=runtime_state_key(device_id)).one()
    keepalive = json.loads(row.value)["playback_keepalive"]
    assert keepalive["rediscovery_failure_count"] == 3
    assert keepalive["next_rediscovery_interval_seconds"] == 900
    assert _rediscovery_due(keepalive, start + timedelta(minutes=24)) is False
    assert _rediscovery_due(keepalive, start + timedelta(minutes=25)) is True

    result = asyncio.run(
        _attempt_rediscovery(
            db,
            device,
            now=start + timedelta(minutes=25),
            handler=verified,
        )
    )
    row = db.query(RuntimeState).filter_by(key=runtime_state_key(device_id)).one()
    keepalive = json.loads(row.value)["playback_keepalive"]
    assert result["verified"] is True
    assert keepalive["rediscovery_failure_count"] == 0
    assert keepalive["next_rediscovery_interval_seconds"] == 300
    assert _rediscovery_due(keepalive, start + timedelta(minutes=25)) is False
    assert calls == [device_id, device_id, device_id, device_id]
    db.close()


def test_offline_cadence_survives_failed_reads_and_skipped_polls_until_recovery():
    """Keepalive persists its own status *after* discovery in both paths."""
    device_id = "A1B2C3D4E5F6"
    start = datetime(2030, 1, 1, 12, tzinfo=UTC)
    attempts: list[int] = []
    reads: list[tuple[int, str]] = []
    posts: list[str] = []

    async def missed(_session, requested_id):
        assert requested_id == device_id
        attempts.append(minute)
        return {"status": "not_found", "verified": False}

    class Readback:
        def __init__(self, _address, **_context):
            pass

        async def get_xml(self, endpoint):
            reads.append((minute, endpoint))
            if minute < 120:
                raise TimeoutError("offline")
            if endpoint == "/now_playing":
                return '<nowPlaying source="STANDBY"/>'
            return "<volume><actualvolume>4</actualvolume></volume>"

        async def post_xml(self, endpoint, _body):
            posts.append(endpoint)
            raise AssertionError("an absent radio must not trigger writes")

    with app_db.SessionLocal() as db:
        db.add(Device(device_id=device_id, name="Test", ip_address="192.0.2.47"))
        db.commit()
        for minute in range(0, 121, 5):
            # Use a fresh DB view every tick, as on a restarted worker.
            db.expire_all()
            device = db.query(Device).filter_by(device_id=device_id).one()
            result = asyncio.run(run_playback_keepalive_for_device(
                device, db, now=start + timedelta(minutes=minute),
                client_factory=Readback, rediscovery_handler=missed,
            ))
            row = db.query(RuntimeState).filter_by(key=runtime_state_key(device_id)).one()
            keepalive = json.loads(row.value)["playback_keepalive"]
            if minute < 120:
                assert result["ok"] is False
                assert keepalive["rediscovery_failure_count"] == len(attempts)
                assert keepalive["last_rediscovery_attempt_at"] == (
                    start + timedelta(minutes=attempts[-1])
                ).isoformat()
        assert attempts == [0, 5, 10, 25, 40, 55, 85, 115]
        assert reads == [
            *((m, "/now_playing") for m in (0, 5, 10, 15, 30, 60, 120)),
            (120, "/volume"),
        ]
        assert posts == []
        assert result["ok"] is True
        assert keepalive["rediscovery_failure_count"] == 0
        assert keepalive["next_rediscovery_interval_seconds"] == 300


def test_backoff_cannot_rediscover_or_save_state_while_another_operation_owns_radio():
    device_id = "A1B2C3D4E5F6"
    attempts: list[str] = []

    async def missed(_session, requested_id):
        attempts.append(requested_id)
        return {"status": "not_found", "verified": False}

    with app_db.SessionLocal() as db:
        device = Device(
            device_id=device_id, name="Test", ip_address="192.0.2.47",
            reachable=False, failure_count=5,
        )
        db.add(device)
        db.commit()

        async def run() -> dict:
            async with device_lock(device_id):
                return await run_playback_keepalive_for_device(
                    device, db, rediscovery_handler=missed,
                )

        result = asyncio.run(run())
        assert result["skipped"] and result["reads"] == []
        assert attempts == []
        assert db.query(RuntimeState).filter_by(key=runtime_state_key(device_id)).count() == 0


def test_future_rediscovery_timestamp_does_not_suppress_recovery_forever():
    now = datetime(2030, 1, 1, 12, tzinfo=UTC)
    keepalive = {
        "rediscovery_failure_count": 99,
        "last_rediscovery_attempt_at": (now + timedelta(hours=4)).isoformat(),
    }
    assert _rediscovery_due(keepalive, now) is True


def test_authoritative_keepalive_readback_resets_rediscovery_cadence_without_ssdp_or_write():
    device_id = "A1B2C3D4E5F6"
    db = app_db.SessionLocal()
    device = Device(
        device_id=device_id,
        name="Online",
        ip_address="192.0.2.47",
        reachable=True,
        failure_count=0,
    )
    db.add(device)
    db.add(
        RuntimeState(
            key=runtime_state_key(device_id),
            value=json.dumps(
                {
                    "playback_keepalive": {
                        "failure_count": 1,
                        "backoff_seconds": 300,
                        "rediscovery_failure_count": 17,
                        "next_rediscovery_interval_seconds": 1800,
                        "last_rediscovery_attempt_at": "2029-12-31T12:00:00+00:00",
                    }
                }
            ),
        )
    )
    db.commit()

    class ReadbackOnly:
        gets = []
        posts = []

        def __init__(self, _ip_address, **_context):
            pass

        async def get_xml(self, endpoint):
            self.gets.append(endpoint)
            if endpoint == "/now_playing":
                return '<nowPlaying source="STANDBY"><playStatus>STOP_STATE</playStatus></nowPlaying>'
            if endpoint == "/volume":
                return "<volume><actualvolume>1</actualvolume></volume>"
            raise AssertionError(f"unexpected endpoint {endpoint}")

        async def post_xml(self, endpoint, _body):
            self.posts.append(endpoint)
            raise AssertionError("authoritative keepalive readback must not write")

    result = asyncio.run(
        run_playback_keepalive_for_device(
            device,
            db,
            now=datetime(2030, 1, 1, 12, tzinfo=UTC),
            client_factory=ReadbackOnly,
        )
    )
    row = db.query(RuntimeState).filter_by(key=runtime_state_key(device_id)).one()
    keepalive = json.loads(row.value)["playback_keepalive"]
    assert result["ok"] is True
    assert keepalive["failure_count"] == keepalive["backoff_seconds"] == 0
    assert keepalive["rediscovery_failure_count"] == 0
    assert keepalive["next_rediscovery_interval_seconds"] == 300
    assert ReadbackOnly.gets == ["/now_playing", "/volume"]
    assert ReadbackOnly.posts == []
    db.close()


@pytest.mark.parametrize(("endpoint", "xml"), [
    ("/now_playing", '<nowPlaying deviceID="B1C2D3E4F5A6" source="STANDBY"/>'),
    ("/volume", '<volume deviceID="B1C2D3E4F5A6"><actualvolume>4</actualvolume></volume>'),
    ("/now_playing", '<error/>'),
    ("/volume", '<error/>'),
])
def test_heartbeat_cannot_reopen_from_another_radios_readback(endpoint, xml):
    reads = []

    class Readback:
        def __init__(self, _ip, **_context):
            pass

        async def get_xml(self, path):
            reads.append(path)
            if path == endpoint:
                return xml
            return '<nowPlaying deviceID="a1b2c3d4e5f6" source="STANDBY"/>'

    with app_db.SessionLocal() as db:
        device = Device(device_id="A1B2C3D4E5F6", ip_address="192.0.2.47",
                        reachable=False, failure_count=1, identity_verified=True)
        db.add(device)
        db.commit()
        db.refresh(device)
        previous_seen = device.last_seen
        result = asyncio.run(run_playback_keepalive_for_device(
            device, db, client_factory=Readback,
        ))
        db.refresh(device)
        assert not result["ok"] and not device.reachable and device.last_seen == previous_seen
        assert reads == (["/now_playing"] if endpoint == "/now_playing" else ["/now_playing", "/volume"])
        if "deviceID" in xml:
            assert not device.identity_verified
            assert "B1C2D3E4F5A6" not in result["error"]


def _candidate(device_id: str, ip_address: str) -> SSDPCandidate:
    return SSDPCandidate(
        location=f"http://{ip_address}:8091/XD/{device_id}.xml",
        usn=f"uuid:{device_id}::upnp:rootdevice",
        server="Bose SoundTouch",
        st="ssdp:all",
        remote_ip=ip_address,
    )


def _serve_descriptor(monkeypatch, device_fields):
    requests = []

    def respond(request):
        requests.append((request.method, str(request.url)))
        return httpx.Response(200, text=(
            '<root xmlns="urn:schemas-upnp-org:device-1-0"><device>'
            f'<manufacturer>Bose</manufacturer>{device_fields}</device></root>'
        ))

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    return requests


@pytest.mark.parametrize("targeted", [True, False], ids=["reconnect", "manual"])
@pytest.mark.parametrize("udn", [
    "",
    "<UDN/>",
    "<UDN>uuid:B1C2D3E4F5A6</UDN>",
    "<UDN>uuid:A1B2C3D4E5F6</UDN><UDN>uuid:B1C2D3E4F5A6</UDN>",
    "<UDN>uuid:A1B2C3D4E5F6::upnp:rootdevice</UDN>",
    "<deviceList><device><UDN>uuid:A1B2C3D4E5F6</UDN></device></deviceList>",
], ids=["missing", "empty", "wrong", "ambiguous", "usn-not-udn", "embedded-device"])
def test_ssdp_advertisement_cannot_confirm_its_own_address(monkeypatch, targeted, udn):
    device_id = "A1B2C3D4E5F6"
    old_ip = "192.0.2.47"
    candidate = _candidate(device_id, "192.0.2.147")
    requests = _serve_descriptor(monkeypatch, udn)
    with app_db.SessionLocal() as db:
        device = Device(device_id=device_id, name="Stored", ip_address=old_ip,
                        reachable=False, failure_count=7, offline_reason="stale endpoint")
        previous = json.dumps({"playback_keepalive": {"consecutive_failures": 7, "circuit_state": "open"}})
        runtime = RuntimeState(key=runtime_state_key(device_id), value=previous)
        db.add_all([device, runtime])
        db.commit()

        if targeted:
            result = asyncio.run(rediscover_device_by_id(db, device_id, candidates=[candidate]))
            assert result["status"] == "verification_failed"
            assert result["verified"] is False
        else:
            result = asyncio.run(discover_ssdp(db, candidates=[candidate]))
            assert result["devices"] == []
            assert result["errors"]

        db.flush()
        db.refresh(device)
        db.refresh(runtime)
        assert device.ip_address == old_ip and device.name == "Stored"
        assert not device.reachable and device.failure_count == 7
        assert device.offline_reason == "stale endpoint"
        assert runtime.value == previous
        assert requests == [("GET", candidate.location)]


def test_ssdp_reconnect_matches_wrapped_root_identity_not_embedded_device(monkeypatch):
    device_id = "A1B2C3D4E5F6"
    candidate = _candidate(device_id, "192.0.2.147")
    requests = _serve_descriptor(monkeypatch, (
        "<deviceList><device><friendlyName>Embedded</friendlyName>"
        "<UDN>uuid:B1C2D3E4F5A6</UDN></device></deviceList>"
        "<friendlyName>Radio</friendlyName>"
        f"<UDN>uuid:BO5EBO5E-F00D-F00D-FEED-{device_id.lower()}</UDN>"
    ))
    with app_db.SessionLocal() as db:
        device = Device(device_id=device_id, ip_address="192.0.2.47", reachable=False)
        db.add(device)
        db.commit()
        result = asyncio.run(rediscover_device_by_id(db, device_id, candidates=[candidate]))
        db.refresh(device)
        assert result["status"] == "ip_changed" and result["verified"] is True
        assert device.ip_address == candidate.remote_ip and device.name == "Radio"
        assert requests == [("GET", candidate.location)]


@pytest.mark.parametrize("targeted", [True, False], ids=["reconnect", "manual"])
def test_rediscovery_updates_verified_ip_and_closes_circuit(monkeypatch, targeted):
    device_id = "A1B2C3D4E5F6"
    old_ip = "192.0.2.47"
    new_ip = "192.0.2.147"
    db = app_db.SessionLocal()
    db.add(
        Device(
            device_id=device_id,
            name="Sound Big",
            model="SoundTouch 30",
            ip_address=old_ip,
            reachable=False,
            failure_count=7,
            offline_reason="stale endpoint",
        )
    )
    db.add(
        RuntimeState(
            key=runtime_state_key(device_id),
            value=json.dumps(
                {
                    "playback_keepalive": {
                        "consecutive_failures": 7,
                        "paused": True,
                        "next_retry_at": "2099-01-01T00:00:00+00:00",
                        "circuit_state": "open",
                    }
                }
            ),
        )
    )
    db.commit()

    async def descriptor(candidate, *, timeout_seconds):
        assert candidate.remote_ip == new_ip
        assert timeout_seconds >= 1
        return True, {
            "friendlyName": "Sound Big",
            "manufacturer": "Bose",
            "modelName": "SoundTouch 30",
            "modelDescription": "",
            "UDN": f"uuid:{device_id}",
        }, "ok"

    monkeypatch.setattr(
        "basswiesn.app.services.ssdp_discovery._fetch_descriptor", descriptor
    )
    candidates = [_candidate(device_id, new_ip)]
    if targeted:
        result = asyncio.run(rediscover_device_by_id(db, device_id, candidates=candidates))
        assert result["status"] == "ip_changed"
        assert result["verified"] is True
    else:
        result = asyncio.run(discover_ssdp(db, candidates=candidates))
        assert len(result["devices"]) == 1
    moved = db.query(Device).filter(Device.device_id == device_id).one()
    runtime = json.loads(
        db.query(RuntimeState)
        .filter(RuntimeState.key == runtime_state_key(device_id))
        .one()
        .value
    )["playback_keepalive"]
    db.close()

    assert moved.ip_address == new_ip
    assert moved.reachable is True
    assert moved.failure_count == 0
    assert moved.offline_reason == ""
    assert runtime["consecutive_failures"] == 0
    assert runtime["paused"] is False
    assert runtime["next_retry_at"] == ""
    assert runtime["circuit_state"] == "closed"
    assert runtime["rediscovery_failure_count"] == 0
    assert runtime["next_rediscovery_interval_seconds"] == 300
    assert runtime["rediscovered_from_ip"] == old_ip
    assert runtime["rediscovered_to_ip"] == new_ip


@pytest.mark.parametrize(("info", "matches"), [
    ('<info deviceID="a1b2c3d4e5f6"><name>Back</name></info>', True),
    ('<info deviceID="B1C2D3E4F5A6"><name>Another</name></info>', False),
    ('<info><name>Anonymous</name></info>', False),
    ('<error deviceID="A1B2C3D4E5F6"/>', False),
], ids=["verified", "address-reused", "no-id", "wrong-root"])
def test_live_refresh_only_reopens_a_verified_endpoint(info, matches):
    device_id = "A1B2C3D4E5F6"
    reads = []
    now = datetime.now(UTC)
    last_poll = (now - timedelta(seconds=30)).isoformat()
    failed = (now - timedelta(seconds=15)).isoformat()
    payload = {
        "current_source": "AUX", "playback_state": "PLAYING",
        "playback_keepalive": {
            "last_source": "AUX", "playing": True, "manual_stop": True,
            "last_heartbeat_at": last_poll, "last_failed_at": failed, "last_error": "timeout",
            "paused": True, "circuit_state": "open", "backoff_seconds": 3600,
            "next_retry_at": (now + timedelta(hours=1)).isoformat(),
            "failure_count": 48, "consecutive_failures": 48, "rediscovery_failure_count": 90,
        },
    }

    class Client:
        async def get_xml(self, endpoint):
            reads.append(endpoint)
            assert endpoint == "/info"
            return info

    with app_db.SessionLocal() as db:
        device = Device(device_id=device_id, name="Stored", ip_address="192.0.2.47",
                        info_xml="<cached/>", reachable=False, failure_count=48)
        row = RuntimeState(key=runtime_state_key(device_id), value=json.dumps(payload))
        db.add_all([device, row])
        db.commit()
        service = DeviceService(DeviceRepository(db), client_factory=lambda _ip: Client())
        result = asyncio.run(service.refresh_device(device))
        db.commit()
        db.expire_all()
        assert reads == ["/info"]
        restored = json.loads(row.value)
        if not matches:
            assert result["ok"] is False
            assert not device.reachable and not device.identity_verified
            assert device.name == "Stored" and device.info_xml == "<cached/>"
            assert restored == payload
            return
        assert result["ok"] is True and device.reachable and device.name == "Back"
        assert device.identity_verified
        policy = policy_for_device(device, db, runtime_state=restored)
        assert policy.failure_count == 0 and not policy.next_retry_at
        keepalive = restored["playback_keepalive"]
        assert not keepalive["paused"] and not keepalive["next_retry_at"]
        assert keepalive["backoff_seconds"] == keepalive["rediscovery_failure_count"] == 0
        assert keepalive["manual_stop"] and keepalive["last_heartbeat_at"] == last_poll
        assert runtime_playback_at(restored, row.updated_at, datetime.now(UTC)) is None


@pytest.mark.parametrize("setup_blocked", [False, True])
def test_stale_info_does_not_authorize_reused_address_until_matching_refresh(setup_blocked):
    from basswiesn.app.services.setup_rebuild.candidates import candidate_from_device

    identity = "A1B2C3D4E5F6"
    original = (f'<info deviceID="{identity}"><type>SoundTouch 20</type>'
                '<moduleType>sm2</moduleType><variant>spotty</variant></info>')
    replies = iter([original.replace(identity, "B1C2D3E4F5A6"), original])

    class Client:
        async def get_xml(self, endpoint):
            assert endpoint == "/info"
            return next(replies)

    with app_db.SessionLocal() as db:
        device = Device(device_id=identity, ip_address="192.0.2.47", model="SoundTouch 20",
                        firmware="27.0.6.46330.5043500 epdbuild.test", info_xml=original,
                        reachable=not setup_blocked, identity_verified=not setup_blocked,
                        discovery_method="setup_ssdp_info_failed" if setup_blocked else "manual")
        db.add(device)
        db.commit()
        service = DeviceService(DeviceRepository(db), client_factory=lambda _ip: Client())
        assert not asyncio.run(service.refresh_device(device))["ok"]
        db.commit()
        assert device.info_xml == original and not device.identity_verified
        assert not candidate_from_device(device).supports_presentation
        upsert_discovered_device(db, DiscoveryDevice(
            device_id=identity, ip_address=device.ip_address, name="Room", model=device.model,
            location="http://192.0.2.47/descriptor", method="ssdp", confidence=95,
            descriptor_validated=True, identity_verified=True,
        ))
        db.commit()
        assert device.reachable and not device.identity_verified
        assert not candidate_from_device(device).eligible
        assert asyncio.run(service.refresh_device(device))["ok"]
        db.commit()
        assert device.identity_verified is not setup_blocked
        assert candidate_from_device(device).eligible is not setup_blocked


def test_targeted_rediscovery_never_fetches_nonmatching_or_protected_bystanders(
    monkeypatch,
):
    target_id = "A1B2C3D4E5F6"
    protected_id = "CCDDEEFF0011"
    db = app_db.SessionLocal()
    db.add(Device(device_id=target_id, name="Target", ip_address="192.0.2.47"))
    db.commit()
    monkeypatch.setenv("PROTECTED_DEVICE_IDS", protected_id)
    config.get_settings.cache_clear()
    fetched: list[str] = []

    async def forbidden_fetch(candidate, *, timeout_seconds):
        fetched.append(candidate.remote_ip)
        raise AssertionError("a non-target SSDP reply must not receive unicast")

    monkeypatch.setattr(
        "basswiesn.app.services.ssdp_discovery._fetch_descriptor", forbidden_fetch
    )
    try:
        result = asyncio.run(
            rediscover_device_by_id(
                db,
                target_id,
                candidates=[
                    _candidate("B1C2D3E4F5A6", "192.0.2.112"),
                    _candidate(protected_id, "192.0.2.25"),
                ],
            )
        )
    finally:
        config.get_settings.cache_clear()
        db.close()

    assert result["status"] == "not_found"
    assert result["unicast_attempted"] is False
    assert fetched == []


def test_protected_target_is_blocked_before_multicast(monkeypatch):
    protected_id = "CCDDEEFF0011"
    db = app_db.SessionLocal()
    db.add(
        Device(
            device_id=protected_id,
            name="Protected",
            ip_address="192.0.2.25",
        )
    )
    db.commit()
    monkeypatch.setenv("PROTECTED_DEVICE_IDS", protected_id)
    config.get_settings.cache_clear()

    def forbidden_msearch(*_args, **_kwargs):
        raise AssertionError("protected target must be blocked before multicast")

    monkeypatch.setattr(
        "basswiesn.app.services.ssdp_discovery._send_msearch", forbidden_msearch
    )
    try:
        result = asyncio.run(rediscover_device_by_id(db, protected_id))
    finally:
        config.get_settings.cache_clear()
        db.close()

    assert result == {
        "status": "protected",
        "verified": False,
        "unicast_attempted": False,
    }


@pytest.mark.parametrize("starts_in_backoff", [False, True])
def test_keepalive_recovers_stale_ip_by_verified_identity(
    monkeypatch, starts_in_backoff
):
    device_id = "A1B2C3D4E5F6"
    old_ip = "192.0.2.47"
    new_ip = "192.0.2.147"
    db = app_db.SessionLocal()
    device = Device(
        device_id=device_id,
        name="Sound Big",
        model="SoundTouch 30",
        ip_address=old_ip,
        reachable=not starts_in_backoff,
        failure_count=5 if starts_in_backoff else 0,
    )
    db.add(device)
    if starts_in_backoff:
        db.add(
            RuntimeState(
                key=runtime_state_key(device_id),
                value=json.dumps(
                    {
                        "playback_keepalive": {
                            "consecutive_failures": 5,
                            "paused": True,
                            "next_retry_at": "2099-01-01T00:00:00+00:00",
                            "circuit_state": "open",
                        }
                    }
                ),
            )
        )
    db.commit()

    async def descriptor(_candidate, *, timeout_seconds):
        return True, {
            "friendlyName": "Sound Big",
            "manufacturer": "Bose",
            "modelName": "SoundTouch 30",
            "modelDescription": "",
            "UDN": f"uuid:{device_id}",
        }, "ok"

    async def rediscovery(session, requested_id):
        assert requested_id == device_id
        return await rediscover_device_by_id(
            session,
            requested_id,
            candidates=[_candidate(requested_id, new_ip)],
        )

    class Client:
        def __init__(self, ip_address, **_context):
            self.ip_address = ip_address

        async def get_xml(self, endpoint):
            if self.ip_address == old_ip:
                raise OSError("stale DHCP endpoint")
            if endpoint == "/now_playing":
                return (
                    '<nowPlaying source="STANDBY">'
                    '<playStatus>STOP_STATE</playStatus></nowPlaying>'
                )
            return "<volume><actualvolume>1</actualvolume></volume>"

    monkeypatch.setattr(
        "basswiesn.app.services.ssdp_discovery._fetch_descriptor", descriptor
    )
    result = asyncio.run(
        run_playback_keepalive_for_device(
            device,
            db,
            client_factory=Client,
            rediscovery_handler=rediscovery,
        )
    )
    db.refresh(device)
    runtime = json.loads(
        db.query(RuntimeState)
        .filter(RuntimeState.key == runtime_state_key(device_id))
        .one()
        .value
    )["playback_keepalive"]
    db.close()

    assert result["ok"] is True
    if not starts_in_backoff:
        assert result["rediscovery"]["status"] == "ip_changed"
    assert runtime["rediscovery_status"] == "ip_changed"
    assert device.ip_address == new_ip
    assert device.reachable is True
    assert device.failure_count == 0
