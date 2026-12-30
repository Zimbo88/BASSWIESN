"""Use the real private BMX ingress and SQLite, with zero network sockets."""

import asyncio
import xml.etree.ElementTree as ET
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, MetadataState, ReportingState, RuntimeState, Setting, Station
from basswiesn.app.routers import cloud
from basswiesn.app.services.airplay_bridge import pilot_provider
from basswiesn.app.services.airplay_bridge.display_session import DisplayPublisher
from basswiesn.app.services.airplay_bridge.runtime_contract import derive_receiver_runtime_identity
from basswiesn.app.services.airplay_bridge.timed_lab_station import (
    TimedPilotProvider,
    new_timed_lab_station,
)
from basswiesn.app.services.airplay_bridge.timed_provider_plan import TimedProviderTargetPlan
from basswiesn.app.services.clock_metadata import save_clock_metadata_preference
from basswiesn.app.services.device_policy import device_lock
from basswiesn.app.services.device_transactions import device_fingerprint, device_transaction
from basswiesn.app.services.maintenance_reboot import RebootSnapshot
from basswiesn.app.services.orion import ORION_STATION_PATH, decode_orion_data
from basswiesn.app.services.playback_safety_gate import (
    arm_playback_safety_gate,
    clear_playback_safety_gate,
    verify_playback_safety_gate,
)
from test_maintenance_reboot_safety import now, volume

pytestmark = pytest.mark.integration
RADIO_ID = "AABBCCDDEEFF"
RADIO_PEER = "10.77.0.41"
RECEIVER_HOST = "10.77.0.10"
BMX_HOST = "10.77.0.80"
BMX_BASE = f"http://{BMX_HOST}:1517"
PCM_URL = f"stream://{RECEIVER_HOST}:18091?no_delay&nonblocking&id=airplay2audio"
NONCE = "a" * 32


@pytest.fixture
def target():
    identity = derive_receiver_runtime_identity(bytes(32))
    with app_db.SessionLocal() as db:
        device = Device(
            device_id=RADIO_ID, ip_address=RADIO_PEER, name="Example",
            model="Example model", firmware="example firmware", info_xml="<info/>",
        )
        db.add(device)
        db.commit()
        return TimedProviderTargetPlan(
            RADIO_ID, device_fingerprint(device), RADIO_PEER, identity.backend_instance,
            identity.nqptp_shared_memory_interface, identity.airplay_device_id, identity.identity_key_id,
            Path("/tmp/mock-receiver.sock"), Path("/tmp/mock-receiver.fifo"),
            RECEIVER_HOST, 18091, PCM_URL,
        )


@pytest.fixture
def provider(target, monkeypatch):
    # Keep denied synthetic requests short, without changing production timeout.
    monkeypatch.setattr(pilot_provider, "PROVIDER_WAIT_SECONDS", 0.3)
    with app_db.SessionLocal() as db:
        station = new_timed_lab_station(target, base_url=BMX_BASE, run_nonce=NONCE)
        db.add(station)
        db.commit()
        return TimedPilotProvider(
            app_db.SessionLocal, station=station, target=target, base_url=BMX_BASE, guard=lambda: None,
        )


def _client(provider, peer=RADIO_PEER):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=provider, client=(peer, 5678)),
        base_url=BMX_BASE,
    )


@asynccontextmanager
async def _progress():
    # Restricted build sandboxes may block the self-pipe write used to wake
    # asyncio when an AnyIO worker finishes. The periodic loop wake leaves
    # the real threaded validation and timeout paths intact.
    async def wake():
        while True:
            await asyncio.sleep(.01)

    task = asyncio.create_task(wake())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def _arm(provider, *, volume=1, station_id=None, verify=True):
    with app_db.SessionLocal() as db:
        scoped = {"timed_station_key": provider.timed_station_key}
        arm_playback_safety_gate(db, RADIO_ID, safe_volume=volume, station_id=station_id or provider.station_id, **scoped)
        if verify:
            verify_playback_safety_gate(db, RADIO_ID, volume=volume, muted=True, **scoped)


def test_current_stage_is_one_use_and_cannot_rely_on_a_prior_or_arbitrary_level(provider):
    bind = provider.reserve_current_volume()
    snapshot = RebootSnapshot.parse({
        "/now_playing": now(), "/volume": volume(4), "/getZone": "<zone/>", "/presets": "<presets/>",
    }, RADIO_ID)

    async def run():
        with app_db.SessionLocal() as db:
            device = db.query(Device).filter_by(device_id=RADIO_ID).one()
            with pytest.raises(ValueError, match="VOLUME_SCOPE_CHANGED"):
                bind(device, snapshot)
            with pytest.raises(ValueError, match="ALREADY_BOUND"):
                provider.reserve_current_volume()
            _arm(provider)
            async with _client(provider) as http, asyncio.timeout(3), _progress():
                unavailable = await http.get(provider.location)
                assert unavailable.status_code == 503 and PCM_URL not in unavailable.text
                async with device_transaction([RADIO_ID]):
                    assert bind(device, snapshot) == 4
                    with pytest.raises(ValueError, match="VOLUME_SCOPE_CHANGED"):
                        bind(device, replace(snapshot, volume=(2, False)))
                assert provider.safe_volume == 4
                wrong = await http.get(provider.location)
                assert wrong.status_code == 503 and PCM_URL not in wrong.text
                clear_playback_safety_gate(db, RADIO_ID, timed_station_key=provider.timed_station_key)
                _arm(provider, volume=4, verify=False)
                unverified = await http.get(provider.location)
                assert unverified.status_code == 503 and PCM_URL not in unverified.text
                verify_playback_safety_gate(db, RADIO_ID, volume=4, muted=True,
                                            timed_station_key=provider.timed_station_key)
                released = await http.get(provider.location)
                assert released.status_code == 200 and released.json()["audio"]["streamUrl"] == PCM_URL

    asyncio.run(run())


def test_nonrealtime_comparison_changes_only_private_is_realtime_after_gate(provider):
    with app_db.SessionLocal() as db:
        station = db.get(Station, provider.station_id)
        comparison = TimedPilotProvider(
            app_db.SessionLocal, station=station, target=provider.target, base_url=BMX_BASE,
            guard=lambda: None, trial_nonrealtime=True,
        )
    assert comparison.content_item_xml() == provider.content_item_xml()

    async def run():
        async with _client(comparison) as http, _progress():
            denied = await http.get(comparison.location)
            assert denied.status_code == 503 and PCM_URL not in denied.text
            _arm(comparison)
            response = await http.get(comparison.location)
            assert response.status_code == 200
            payload = response.json()
            audio = payload["audio"]
            assert audio["isRealtime"] is audio["streams"][0]["isRealtime"] is False
            audio["isRealtime"] = audio["streams"][0]["isRealtime"] = True
            assert payload == provider.station_payload

    asyncio.run(run())


@pytest.mark.parametrize("station_id", [7, 19, 123])
def test_timed_location_has_one_exact_unescaped_reference(target, station_id):
    base = "http://192.168.123.222:16522"
    station = new_timed_lab_station(target, base_url=base, run_nonce=NONCE)
    station.id = station_id
    provider = TimedPilotProvider(
        app_db.SessionLocal, station=station, target=target, base_url=base, guard=lambda: None,
    )
    location = ET.fromstring(provider.content_item_xml()).attrib["location"]
    assert location == f"{base}{ORION_STATION_PATH}?data={provider.encoded}"
    assert len(location) < 400 and "%" not in location and "=" not in provider.encoded
    assert decode_orion_data(provider.encoded) == {
        "name": station.name, "imageUrl": "", "tuneinId": str(station_id),
        "streamUrl": f"{base}/airplay-timed-reference/airplay-timed-{target.instance_id}-{NONCE}",
    }


def test_stream_only_in_verified_private_bmx_contract(provider):
    item = ET.fromstring(provider.content_item_xml())
    assert item.tag == "ContentItem"
    assert item.attrib == {"source": "LOCAL_INTERNET_RADIO", "type": "stationurl", "location": provider.location}
    location = urlsplit(item.attrib["location"])
    assert location.scheme == "http" and location.path == ORION_STATION_PATH
    fields = decode_orion_data(parse_qs(location.query)["data"][0])
    assert "streamUrlResolved" not in fields
    assert fields["streamUrl"].startswith(BMX_BASE + "/airplay-timed-reference/")
    assert "streamFormat" not in fields and "streamMime" not in fields
    assert PCM_URL not in str(fields)
    _arm(provider)

    async def run():
        async with _client(provider) as http, asyncio.timeout(3), _progress():
            assert (await http.get(provider.location + "%3D")).status_code == 403
            response = await http.get(provider.location)
            assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
            body = response.json()
            audio = body["audio"]
            assert audio["streamUrl"] == audio["streams"][0]["streamUrl"] == PCM_URL
            assert audio["isRealtime"] is True and audio["hasPlaylist"] is False
            assert len(audio["streams"]) == 1
            candidate = audio["streams"][0]
            assert candidate["startAtLivePoint"] and candidate["autoSelect"]
            assert candidate["connectingTimeout"] == 20 and candidate["bufferingTimeout"] == 30
            assert body["restrictions"] == {"inactivityTimeout": 0}
            assert body["_links"]["bmx_nowplaying"]["href"] == BMX_BASE + provider.now_path
            assert body["_links"]["bmx_reporting"]["href"] == BMX_BASE + provider.report_path
            assert (await http.get(fields["streamUrl"])).status_code == 403
            with app_db.SessionLocal() as db:
                clear_playback_safety_gate(db, RADIO_ID, timed_station_key=provider.timed_station_key)
            replay = await http.get(provider.location)
            assert replay.status_code == 503 and PCM_URL not in replay.text

    asyncio.run(run())


def test_private_metadata_is_not_shadowed_by_numeric_public_provider_id(provider):
    with app_db.SessionLocal() as db:
        db.add(Station(
            name="Unrelated station", provider_station_id=str(provider.station_id),
            stream_url="https://example.invalid/unrelated.mp3", image_url="https://example.invalid/unrelated.jpg",
        ))
        db.commit()
        save_clock_metadata_preference(db, RADIO_ID, enabled=False, mode="APPEND")
        known = db.query(Device).filter_by(device_id=RADIO_ID).one()
        # Public requests still use provider IDs first, even if they look like row IDs.
        public = cloud._orion_now_playing_payload(db, known, str(provider.station_id))
        assert public["track"] == "Unrelated station"
        assert public["imageUrl"] == "https://example.invalid/unrelated.jpg"
    _arm(provider)

    async def run():
        async with device_transaction([RADIO_ID]), _client(provider) as http, asyncio.timeout(3), _progress():
            with app_db.SessionLocal() as db:
                publisher = DisplayPublisher.begin(db, RADIO_ID, provider.station_id, device_lock(RADIO_ID))
                publisher.publish(db, {"track": "Owned title", "artist": "Owned artist"})
            try:
                station = (await http.get(provider.location)).json()
                now = await http.get(station["_links"]["bmx_nowplaying"]["href"])
                report = await http.post(station["_links"]["bmx_reporting"]["href"], json={"eventType": "TIMED"})
                assert now.status_code == report.status_code == 200
                assert now.json() == report.json()["_embedded"]["bmx_nowplaying"]
                assert now.json()["track"] == "Owned title"
                assert now.json()["artist"] == "Owned artist"
                assert now.json()["imageUrl"] == ""
            finally:
                with app_db.SessionLocal() as db:
                    publisher.end(db)
            fallback = (await http.get(provider.now_path)).json()
            assert fallback["track"] == station["name"]
            assert fallback["artist"] == fallback["imageUrl"] == ""

    asyncio.run(run())


@pytest.mark.parametrize("lookup", ["id", "provider_id"])
def test_ordinary_orion_cannot_project_private_timed_display_even_for_its_radio(provider, lookup):
    public = FastAPI()
    public.include_router(cloud.router)
    key = str(provider.station_id) if lookup == "id" else provider.timed_station_key
    with app_db.SessionLocal() as db:
        db.add(MetadataState(device_id=RADIO_ID, station_id=key, track="Old echo",
                             display_projection="Prior projection"))
        db.commit()
        save_clock_metadata_preference(db, RADIO_ID, enabled=True, mode="APPEND")
    _arm(provider)

    async def run():
        async with device_transaction([RADIO_ID]), asyncio.timeout(3), _progress():
            with app_db.SessionLocal() as db:
                publisher = DisplayPublisher.begin(db, RADIO_ID, provider.station_id, device_lock(RADIO_ID))
                publisher.publish(db, {"track": "Private title", "artist": "Private artist"})
            try:
                async with _client(public) as ordinary, _client(provider) as private:
                    for response in (
                        await ordinary.get(f"/bmx/orion/now-playing/station/{key}"),
                        await ordinary.post(f"/bmx/orion/reporting/station/{key}", json={"eventType": "TIMED"}),
                    ):
                        assert response.status_code == 403
                        assert all(value not in response.text for value in (
                            "Private title", "Private artist", "Old echo", NONCE, PCM_URL,
                        ))
                    now = await private.get(provider.now_path)
                    report = await private.post(provider.report_path, json={"eventType": "TIMED"})
                    assert now.status_code == report.status_code == 200
                    assert now.json() == report.json()["_embedded"]["bmx_nowplaying"]
                    assert now.json()["track"].startswith("Private title")
                    assert now.json()["artist"] == "Private artist"
                with app_db.SessionLocal() as db:
                    assert db.query(ReportingState).filter_by(device_id=RADIO_ID).first() is None
                    assert db.query(RuntimeState).filter_by(key=f"device:{RADIO_ID}:clock_projection").first() is None
                    prior = db.query(MetadataState).filter_by(device_id=RADIO_ID).one()
                    assert prior.display_projection == "Prior projection"
            finally:
                with app_db.SessionLocal() as db:
                    publisher.end(db)

    asyncio.run(run())


@pytest.mark.parametrize("change", ["delete", "replace"])
def test_private_metadata_never_falls_back_to_public_on_catalog_change(provider, change):
    with app_db.SessionLocal() as db:
        db.add(Station(name="Unrelated station", provider_station_id=str(provider.station_id),
                       stream_url="https://example.invalid/unrelated.mp3"))
        row = db.get(Station, provider.station_id)
        if change == "delete":
            db.delete(row)
        else:
            row.provider_station_id = "another-session"
        db.commit()

    async def run():
        async with _client(provider) as http, asyncio.timeout(3), _progress():
            now = await http.get(provider.now_path)
            report = await http.post(provider.report_path, json={"eventType": "TIMED"})
            for response in (now, report):
                assert response.status_code == 503
                assert "Unrelated station" not in response.text and PCM_URL not in response.text

    asyncio.run(run())


def test_private_metadata_override_is_read_only_and_session_bound(provider):
    from basswiesn.app.services import orion_reporting

    with app_db.SessionLocal() as db:
        known = db.query(Device).filter_by(device_id=RADIO_ID).one()
        owned = db.get(Station, provider.station_id)
        with pytest.raises(ValueError, match="AIRPLAY_PRIVATE_STATION_MISMATCH"):
            orion_reporting.now_playing_payload(
                db, known, str(owned.id), private_station=None, persist_projection=False,
            )
        other = Station(name="Other", stream_url="https://example.invalid/other.mp3")
        db.add(other)
        db.flush()
        for device, station_id, row, persist in (
            (None, owned.id, owned, False),
            (known, other.id, owned, False),
            (known, other.id, other, False),
            (known, owned.id, owned, True),
        ):
            with pytest.raises(ValueError, match="AIRPLAY_PRIVATE_STATION_MISMATCH"):
                cloud._orion_now_playing_payload(
                    db, device, str(station_id), private_station=row, persist_projection=persist,
                )
        db.expunge(owned)
        with pytest.raises(ValueError, match="AIRPLAY_PRIVATE_STATION_MISMATCH"):
            cloud._orion_now_playing_payload(
                db, known, str(owned.id), private_station=owned, persist_projection=False,
            )


@pytest.mark.parametrize(
    "mismatch", ["missing", "armed", "volume", "station", "peer", "body", "identity", "profile", "protected", "owner"],
)
def test_missing_or_changed_binding_never_reveals_transport(provider, mismatch):
    path = provider.location
    headers = {}
    peer = RADIO_PEER
    if mismatch not in {"missing", "armed", "volume", "station"}:
        _arm(provider)
    if mismatch == "armed":
        _arm(provider, verify=False)
    if mismatch == "volume":
        _arm(provider, volume=2)
    if mismatch == "station":
        with app_db.SessionLocal() as db:
            other = new_timed_lab_station(provider.target, base_url=BMX_BASE, run_nonce="b" * 32)
            db.add(other)
            db.flush()
            arm_playback_safety_gate(db, RADIO_ID, safe_volume=1, station_id=other.id,
                                    timed_station_key=other.provider_station_id)
            verify_playback_safety_gate(db, RADIO_ID, volume=1, muted=True,
                                       timed_station_key=other.provider_station_id)
    if mismatch == "peer":
        peer = "10.77.0.42"
    if mismatch == "body":
        path = urlsplit(path).path + "?data=e30%3D"
    if mismatch == "identity":
        headers = {"x-bose-device-id": "112233445566"}
    if mismatch == "profile":
        with app_db.SessionLocal() as db:
            db.query(Device).filter_by(device_id=RADIO_ID).one().firmware = "different profile"
            db.commit()
    if mismatch == "protected":
        with app_db.SessionLocal() as db:
            db.add(Setting(key="protected_device_ids", value=RADIO_ID))
            db.commit()
    if mismatch == "owner":
        def ended():
            raise RuntimeError("owner stopped")
        provider.guard = ended

    async def run():
        async with _client(provider, peer) as http, asyncio.timeout(3), _progress():
            response = await http.get(path, headers=headers)
            assert response.status_code in {403, 503}
            assert PCM_URL not in response.text and "streamUrl" not in response.text

    asyncio.run(run())


def test_normal_gate_cannot_unlock_private_timed_callback(provider):
    with app_db.SessionLocal() as db:
        arm_playback_safety_gate(db, RADIO_ID, safe_volume=1, station_id=provider.station_id)
        verify_playback_safety_gate(db, RADIO_ID, volume=1, muted=True)

    async def run():
        async with _client(provider) as http, asyncio.timeout(3), _progress():
            response = await http.get(provider.location)
            assert response.status_code == 503 and PCM_URL not in response.text

    asyncio.run(run())


def test_planned_endpoint_is_not_an_arbitrary_station_input(target):
    for changed in (
        replace(target, stream_url=PCM_URL + "&unexpected=1"),
        replace(target, provider_host=BMX_HOST, provider_port=1517,
                stream_url=PCM_URL.replace(RECEIVER_HOST, BMX_HOST).replace(":18091", ":1517")),
        replace(target, provider_host="127.0.0.1", stream_url=PCM_URL.replace(RECEIVER_HOST, "127.0.0.1")),
    ):
        with pytest.raises(ValueError):
            new_timed_lab_station(changed, base_url=BMX_BASE, run_nonce=NONCE)
    for wrong_base in (f"http://{RADIO_PEER}:1517", "http://example.invalid:1517",
                       BMX_BASE + "/", BMX_BASE + "?query"):
        with pytest.raises(ValueError):
            new_timed_lab_station(target, base_url=wrong_base, run_nonce=NONCE)

    with app_db.SessionLocal() as db:
        station = new_timed_lab_station(target, base_url=BMX_BASE, run_nonce=NONCE)
        station.stream_url = PCM_URL  # Generic catalog never supplies the real audio transport.
        db.add(station)
        db.commit()
        with pytest.raises(ValueError, match="AIRPLAY_TIMED_PROVIDER_STATION_INVALID"):
            TimedPilotProvider(app_db.SessionLocal, station=station, target=target, base_url=BMX_BASE, guard=lambda: None)
