"""An imported DLNA track must work through the actual radio-facing provider.

The only simulated peers are a ContentDirectory server and one SoundTouch.
HTTP transport remains in process. Synthetic bytes do not prove audible audio.
"""
import asyncio
import json
from pathlib import Path
from xml.etree import ElementTree as ET

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import FileResponse

from basswiesn.app import db as database, main
from basswiesn.app.models import Device, Preset, Setting, Station
from basswiesn.app.repositories.catalog import CatalogRepository
from basswiesn.app.routers import dlna, stations_presets
from basswiesn.app.services import orion, playback_keepalive
from basswiesn.app.services.device_policy import device_lock
from basswiesn.app.services.device_state import load_runtime_state, save_runtime_state
from basswiesn.app.services.dlna_library import ContentDirectory
from basswiesn.app.services.orion import ORION_STATION_PATH
from basswiesn.app.services.recovery import RecoveryStage
from basswiesn.app.services.research_runtime import ResearchRuntime
from basswiesn.app.services.stream_compat import StreamAnalysis, analyze_stream_url
from test_dlna_library_300 import BASE, MediaFixture, connect, fixture as fixture, web as web
from test_keepalive_boundaries import IDENTITY, WHEN, ReadOnly, _device
from test_maintenance_reboot_safety import BUILD, ID, info, now, volume

pytestmark = pytest.mark.integration
RADIO = "192.0.2.61"
HOST = "192.0.2.80"
CLOUD = f"http://{HOST}:1516"


class VirtualRadio:
    def __init__(self, cloud: FastAPI, fault: str) -> None:
        self.transport = httpx.ASGITransport(app=cloud, client=(RADIO, 41001))
        self.fault = fault
        self.requests: list[str] = []
        self.readback = now()
        self.audio: httpx.Response | None = None
        self.selected = ""

    def factory(self, ip: str, **kwargs: object) -> "VirtualRadio":
        assert (ip, kwargs["device_id"]) == (RADIO, ID)
        return self

    async def get_xml(self, path: str) -> str:
        self.requests.append(path)
        if path == "/now_playing" and self.selected and self.fault == "lost_readback":
            raise TimeoutError("radio no longer responding")
        return {
            "/info": info(),
            "/now_playing": self.readback,
            "/volume": volume(15),
            "/getZone": "<zone/>",
            "/presets": "<presets/>",
            "/sources": '<sources><sourceItem source="LOCAL_INTERNET_RADIO" status="READY"/></sources>',
        }[path]

    async def post_xml(self, path: str, body: str) -> str:
        self.requests.append(path)
        assert device_lock(ID).owned_by_current_task()
        assert path == "/select"
        item = ET.fromstring(body)
        self.selected = item.attrib["location"]
        assert item.attrib["source"] == "LOCAL_INTERNET_RADIO"
        assert self.selected.startswith(CLOUD + ORION_STATION_PATH + "?data=")
        async with httpx.AsyncClient(transport=self.transport) as peer:
            contract = (await peer.get(self.selected)).raise_for_status().json()
            stream = contract["audio"]["streams"][0]["streamUrl"]
            assert stream == contract["audio"]["streamUrl"]
            assert stream.startswith(CLOUD + "/dlna/audio/")
            self.audio = await peer.get(stream)

        state = "PLAY_STATE" if self.audio.is_success else "STOP_STATE"
        if self.fault == "buffering":
            state = "BUFFERING_STATE"
        if self.fault == "wrong_track":
            item.set("location", CLOUD + ORION_STATION_PATH + "?data=other")
        self.readback = (
            '<nowPlaying source="LOCAL_INTERNET_RADIO">'
            f'{ET.tostring(item, encoding="unicode")}<playStatus>{state}</playStatus></nowPlaying>'
        )
        if self.fault == "lost_ack":
            raise TimeoutError("reply lost after selection")
        return "<ok/>"


@pytest.mark.parametrize("fault", ["none", "lost_ack", "wrong_track", "buffering", "lost_readback", "relay_error"])
def test_import_select_fetch_and_verify(
    fixture: MediaFixture, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fault: str,
) -> None:
    _exercise_selection(fixture, monkeypatch, tmp_path, fault, "mp3", "audio/mpeg", "mp3")
    assert fixture.calls.count(("GET", "/audio.mp3")) == 1


@pytest.mark.parametrize("artist", ["Example – Ensemble", ""])
def test_dlna_display_separates_source_and_credits_from_initial_selection(
    web: TestClient, fixture: MediaFixture, monkeypatch: pytest.MonkeyPatch, artist: str,
) -> None:
    from basswiesn.app.routers import cloud
    from basswiesn.app.services import display_options
    from basswiesn.app.services.display_evidence import DisplayEvidence

    # Punctuation is part of the tags, never a reliable artist/title delimiter.
    title = "Example – Live"
    didl = fixture.didl
    monkeypatch.setattr(fixture, "didl", lambda container=False: didl(container).replace(
        "Example Artist", artist).replace("Example Track", title))
    monkeypatch.setattr(display_options, "display_evidence", lambda *_: DisplayEvidence("patched", "receipt", True))
    endpoint = f"/api/dlna/servers/{connect(web)}/items"
    saved = web.post(endpoint, json={"object_id": "song&1", "approve": True}).raise_for_status().json()
    with database.SessionLocal() as db:
        device = Device(device_id=ID, ip_address=RADIO, model="SoundTouch 30", firmware=BUILD, info_xml=info())
        db.add(device)
        db.commit()
        display_options.save_choice(db, device, display_options.display_context(db, device), "song")
        row = db.get(Station, saved["station_id"])
        assert row is not None
        assert row.name == saved["name"] == (f"{artist} – {title}" if artist else title)
        descriptor = orion.StationDescriptor(
            row.name, row.stream_url, stream_url_resolved=row.stream_url_resolved,
            stream_format=row.stream_format, stream_mime=row.stream_mime,
        )
        location = orion.station_location(descriptor, db)
        key = orion.station_contract_key(descriptor)

    calls = fixture.calls.copy()
    app = FastAPI()
    app.include_router(cloud.router)
    with TestClient(app, base_url=CLOUD, headers={"x-basswiesn-device-id": ID}) as radio:
        station = radio.get(location).raise_for_status().json()
        assert station["name"] == "DLNA"
        assert station["audio"]["streamUrl"] == descriptor.stream_url
        links = station["_links"]
        initial = links["bmx_nowplaying"]["href"]
        assert initial == f"{CLOUD}/bmx/orion/now-playing/station/{key}"
        fields = radio.get(initial).raise_for_status().json()
        assert (fields["track"], fields["artist"], fields["album"]) == (title, artist, "Example Album")
        timed = radio.post(links["bmx_reporting"]["href"], json={"eventType": "TIMED", "timeIntoTrack": 2})
        assert timed.raise_for_status().json()["_embedded"]["bmx_nowplaying"] == fields
    assert fixture.calls == calls


def test_dlna_display_credits_require_exact_import(web: TestClient) -> None:
    from basswiesn.app.services.dlna_metadata import dlna_credits

    server = connect(web)
    saved = web.post(f"/api/dlna/servers/{server}/items",
                     json={"object_id": "song&1", "approve": True}).raise_for_status().json()
    with database.SessionLocal() as db:
        row = db.get(Station, saved["station_id"])
        assert row is not None
        name, url = row.name, row.stream_url
        assert dlna_credits(db, name, url, url) is not None
        assert dlna_credits(db, name, url, BASE + "/unrelated") is None
        assert dlna_credits(db, "Other", url, url) is None
        mapping = db.query(Setting).filter(Setting.key.startswith(dlna.ITEM_PREFIX)).one()
        record = json.loads(mapping.value)
        for override in ({"station_id": 0}, {"artist": "Different"}, {"title": None}, {"album": ["bad"]}):
            mapping.value = json.dumps(record | override)
            db.flush()
            assert dlna_credits(db, name, url, url) is None
        del record["artist"]
        mapping.value = json.dumps(record)
        db.flush()
        assert dlna_credits(db, name, url, url) is None


def test_native_dlna_credits_fit_byte_limit_without_broken_characters() -> None:
    from basswiesn.app.services.dlna_metadata import display_text

    assert display_text("a" * 511 + "🎶") == "a" * 511
    assert display_text("Björk\n  &    Guests") == "Björk & Guests"


@pytest.mark.parametrize("clip,codec", [
    ("mp3", "mp3"), ("aac", "aac"), ("flac", "flac"), ("wav", "pcm"), ("m4a", "aac"),
    ("alac", "alac"), ("ogg", "vorbis"), ("wma", "wma"),
])
def test_extended_format_reaches_radio_without_transcoding(
    fixture: MediaFixture, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, clip: str, codec: str,
) -> None:
    from test_dlna_media_formats import TRACKS, decorate, generate_clip

    spec = TRACKS[clip]
    media = generate_clip(tmp_path, spec)
    fixture.content = media.read_bytes()
    path = "/track" + spec.suffix
    didl = fixture.didl

    def catalogue(container: bool = False) -> str:
        return decorate(didl(container), spec, BASE + path, len(fixture.content))

    async def serve(request: httpx.Request) -> httpx.Response:
        if request.url.path != path:
            return fixture.handle(request)
        assert str(request.url) == BASE + path
        fixture.calls.append((request.method, path))
        # A real range-capable file response exercises header inspection as well as playback.
        provider = httpx.ASGITransport(app=FileResponse(media, media_type=spec.mime))
        return await provider.handle_async_request(request)

    monkeypatch.setattr(fixture, "didl", catalogue)
    monkeypatch.setattr(dlna, "client_factory", lambda: ContentDirectory(transport=httpx.MockTransport(serve)))
    mime = "audio/aac" if clip == "aac" else spec.mime.partition(";")[0]
    _exercise_selection(fixture, monkeypatch, tmp_path, "none", spec.format, mime, codec)


@pytest.mark.parametrize("play_mode", ["standard", "easy"])
def test_standard_import_and_saved_title_playback_without_lab(fixture, monkeypatch, tmp_path, play_mode):
    _exercise_selection(fixture, monkeypatch, tmp_path, "none", "mp3", "audio/mpeg", "mp3",
                        import_mode="standard", play_mode=play_mode)
    assert fixture.calls.count(("GET", "/audio.mp3")) == 1


def _exercise_selection(
    fixture: MediaFixture, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fault: str,
    stream_format: str, mime: str, codec: str, *, import_mode: str = "lab", play_mode: str = "lab",
) -> None:
    settings = main.get_settings().model_copy(update={
        "data_dir": tmp_path, "lan_host": HOST, "cloud_port": 1516, "local_base_url": CLOUD,
    })
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(dlna, "get_settings", lambda: settings)
    monkeypatch.setattr(orion, "get_settings", lambda: settings)
    radio = VirtualRadio(main.create_cloud_app(), fault)
    monkeypatch.setattr(stations_presets, "SoundTouchClient", radio.factory)
    monkeypatch.setattr(stations_presets, "SOURCE_ACCEPTANCE_ATTEMPTS", 2)
    monkeypatch.setattr(stations_presets, "SOURCE_ACCEPTANCE_INTERVAL_SECONDS", 0)
    with database.SessionLocal() as db:
        db.add(Setting(key="ui_mode", value=import_mode))
        db.add(Device(device_id=ID, ip_address=RADIO, model="SoundTouch 30", firmware=BUILD, info_xml=info()))
        db.commit()

    app = FastAPI()
    app.include_router(dlna.router)
    app.include_router(stations_presets.router)
    with TestClient(app, base_url=f"http://{HOST}:1328") as client:
        server = "/api/dlna/servers/" + connect(client)
        page = client.post(server + "/browse", json={"object_id": "music"}).raise_for_status().json()
        track = page["items"][0]
        assert track["importable"], track
        saved = client.post(server + "/items", json={
            "object_id": track["id"], "expected_revision": track["revision"], "approve": True,
        }).raise_for_status().json()
        assert not saved["playback_verified"] and not saved["radio_contacted"]
        station_id = saved["station_id"]
        with database.SessionLocal() as db:
            station = db.get(Station, station_id)
            assert station is not None
            assert (station.stream_format, station.stream_mime, station.stream_codec) == (stream_format, mime, codec)
            relay_url = station.stream_url
        endpoint = f"/api/devices/{ID}/stations/{station_id}/play"
        if play_mode != import_mode:
            with database.SessionLocal() as db:
                db.query(Setting).filter_by(key="ui_mode").one().value = play_mode
                db.commit()
        if play_mode == "easy":
            before = fixture.calls.copy()
            for path, body in (("/api/dlna/library/discover", {"approve": True}),
                               ("/api/dlna/servers", {"description_url": BASE + "/root.xml", "approve": True}),
                               (server + "/browse", {}), (server + "/items", {"object_id": track["id"], "approve": True})):
                response = client.post(path, json=body)
                assert response.status_code == 409
                assert response.json()["detail"]["code"] == "DLNA_LIBRARY_MODE_REQUIRED"
            assert client.delete(server).status_code == 409
            assert fixture.calls == before and not radio.requests
        # Import can inspect the audio header. Preview must not contact either peer.
        calls = fixture.calls.copy()
        preview = client.post(endpoint, json={"dry_run": True}).raise_for_status().json()
        assert preview["dry_run"] is True and not radio.requests and fixture.calls == calls
        location = ET.fromstring(preview["xml"]).attrib["location"]
        descriptor = orion.decode_orion_data(location.split("?data=", 1)[1])
        assert descriptor["streamFormat"] == stream_format and descriptor["streamMime"] == mime
        assert descriptor["streamUrl"] == descriptor["streamUrlResolved"] == relay_url
        assert BASE not in location and BASE not in json.dumps(descriptor)
        fixture.fail_media = fault == "relay_error"
        result = client.post(endpoint, json={"dry_run": False})

    assert radio.selected == location
    assert radio.requests.count("/select") == 1
    assert "/now_playing" in radio.requests[radio.requests.index("/select") + 1:]
    assert radio.audio is not None and str(radio.audio.url) == relay_url
    with database.SessionLocal() as db:
        assert db.query(Preset).count() == 0
    if fault == "relay_error":
        assert radio.audio.status_code == 502
    else:
        assert radio.audio.status_code == 200 and radio.audio.content == fixture.content
        assert radio.audio.headers["content-type"] == mime
    if fault in {"wrong_track", "relay_error", "lost_readback"}:
        assert result.status_code == 502, result.text
        failure = result.json()["detail"]
        assert failure["status"] == "DIVERGED" and failure["reconciliation_required"]
        assert failure["verified"] is False
    else:
        state = result.raise_for_status().json()
        assert state["selection_verified"] and not state["audible_audio_verified"]
        assert state["verified"] is (fault != "buffering")
        assert state["transport_uncertain"] is (fault == "lost_ack")
        if fault == "buffering":
            assert state["status"] == "PENDING_READBACK"


@pytest.mark.parametrize("change,code", [
    ("disabled", "DLNA_DISABLED"), ("forgotten", "DLNA_REIMPORT_REQUIRED"),
    ("bad_record", "DLNA_REIMPORT_REQUIRED"), ("moved", "DLNA_REIMPORT_REQUIRED"),
    ("wrong_station", "DLNA_REIMPORT_REQUIRED"), ("invalid_mode", "DLNA_MODE_REQUIRED"),
    ("changed_credits", "DLNA_REIMPORT_REQUIRED"),
])
def test_unavailable_dlna_station_stops_before_preview_or_radio_contact(
    web: TestClient, fixture: MediaFixture, monkeypatch: pytest.MonkeyPatch, change: str, code: str,
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("No radio transport should be constructed for a locally unavailable DLNA track")

    monkeypatch.setattr(stations_presets, "SoundTouchClient", forbidden)
    web.app.include_router(stations_presets.router)
    server = "/api/dlna/servers/" + connect(web)
    saved = web.post(server + "/items", json={"object_id": "song&1", "approve": True}).raise_for_status().json()
    play = f"/api/devices/{ID}/stations/{saved['station_id']}/play"
    with database.SessionLocal() as db:
        db.add(Device(device_id=ID, ip_address=RADIO, model="SoundTouch 30", firmware=BUILD, info_xml=info()))
        db.commit()
    assert web.post(play, json={"dry_run": True}).raise_for_status().json()["dry_run"]
    fixture.calls.clear()
    if change == "disabled":
        web.post("/api/dlna/settings", json={"enabled": False}).raise_for_status()
    elif change == "forgotten":
        web.delete(server).raise_for_status()
    else:
        with database.SessionLocal() as db:
            if change == "invalid_mode":
                db.query(Setting).filter_by(key="ui_mode").one().value = "invalid"
            elif change == "moved":
                db.query(Setting).filter_by(key="lan_host").one().value = "192.0.2.89"
            else:
                row = db.query(Setting).filter(Setting.key.startswith(dlna.ITEM_PREFIX)).one()
                record = json.loads(row.value)
                override = {"artist": "Different"} if change == "changed_credits" else {"station_id": 999}
                row.value = "{" if change == "bad_record" else json.dumps(record | override)
            db.commit()
    for preview in (True, False):
        response = web.post(play, json={"dry_run": preview, "safe_volume": 5})
        assert response.status_code == 409, response.text
        assert response.json()["detail"] == {
            "code": code, "device_id": ID, "station_id": saved["station_id"], "status": "BLOCKED",
            "reconciliation_required": False, "radio_contacted": False,
        }
    assert fixture.calls == []


@pytest.mark.parametrize("fmt,rate,bits,model,firmware,blocked", [
    ("flac", 44100, 24, "SoundTouch 30", BUILD, True),
    ("flac", 48000, 24, "SoundTouch 30", BUILD + " epdbuild.example", True),
    ("flac", 88200, 24, "SoundTouch 30", BUILD, True),
    ("wav", 44100, 24, "SoundTouch 30", BUILD, True),
    ("wav", 48000, 24, "SoundTouch 30", BUILD, True),
    ("flac", 44100, 16, "SoundTouch 30", BUILD, False),
    ("wav", 48000, 16, "SoundTouch 30", BUILD, False),
    ("flac", 48000, 24, "SoundTouch 20", BUILD, False),
    ("flac", 48000, 24, "SoundTouch 30", BUILD + "1", False),
    ("flac", 48000, 24, "SoundTouch 300", BUILD, False),
    ("flac", 32000, 24, "SoundTouch 30", BUILD, False),
    ("wav", 88200, 24, "SoundTouch 30", BUILD, False),
])
def test_dlna_unavailable_profile_uses_target_and_inspected_file_only(
    web: TestClient, fixture: MediaFixture, monkeypatch: pytest.MonkeyPatch,
    fmt: str, rate: int, bits: int, model: str, firmware: str, blocked: bool,
) -> None:
    import io
    import wave

    from test_dlna_format_policy import _flac

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("A blocked format must not construct a radio client")

    monkeypatch.setattr(stations_presets, "SoundTouchClient", forbidden)
    web.app.include_router(stations_presets.router)
    server = "/api/dlna/servers/" + connect(web)
    fixture.mime = f"audio/{fmt}"
    fixture.resource = BASE + "/track"
    original = fixture.handle
    if fmt == "wav":
        stream = io.BytesIO()
        with wave.open(stream, "wb") as silent:
            silent.setparams((2, bits // 8, rate, 0, "NONE", ""))
            silent.writeframes(bytes(32 * 2 * (bits // 8)))
        data, codec = stream.getvalue(), "pcm"
    else:
        data, codec = _flac(rate=rate, bits=bits), "flac"

    def serve(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/track":
            return original(request)
        fixture.calls.append((request.method, request.url.path))
        return httpx.Response(200, content=data, headers={"content-type": fixture.mime})

    monkeypatch.setattr(fixture, "handle", serve)
    saved = web.post(server + "/items", json={"object_id": "song&1", "approve": True}).raise_for_status().json()
    play = f"/api/devices/{ID}/stations/{saved['station_id']}/play"
    with database.SessionLocal() as db:
        db.add(Device(device_id=ID, ip_address=RADIO, model=model, firmware=firmware))
        db.commit()
        mapping = db.query(Setting).filter(Setting.key.startswith(dlna.ITEM_PREFIX)).one()
        assert json.loads(mapping.value)["profile"] == f"{codec}:{rate}:2:{bits}"
    fixture.calls.clear()
    for preview in ((True, False) if blocked else (True,)):
        response = web.post(play, json={"dry_run": preview, "safe_volume": 5})
        if blocked:
            assert response.status_code == 409
            assert response.json()["detail"] == {
                "code": "DLNA_AUDIO_PROFILE_UNAVAILABLE", "device_id": ID,
                "station_id": saved["station_id"], "status": "BLOCKED",
                "reconciliation_required": False, "radio_contacted": False,
            }
        else:
            assert response.raise_for_status().json()["dry_run"]
    assert fixture.calls == []


@pytest.mark.parametrize("kind", ["import", "legacy", "ordinary", "same_path_other_station", "custom_port"])
def test_stream_recovery_cannot_reclassify_an_imported_file_as_unknown(
    web: TestClient, monkeypatch: pytest.MonkeyPatch, kind: str,
) -> None:
    class FailedSource(ReadOnly):
        async def get_xml(self, endpoint: str) -> str:
            if endpoint == "/now_playing":
                return f'<nowPlaying source="INVALID_SOURCE" deviceID="{IDENTITY}"/>'
            if endpoint == "/volume":
                return await super().get_xml(endpoint)
            return {"/info": "<info/>", "/sources": "<sources/>",
                    "/serviceAvailability": "<serviceAvailability/>"}[endpoint]

    probes: list[str] = []

    async def unavailable(url: str) -> StreamAnalysis:
        probes.append(url)
        # A temporarily offline server has no content-type or redirect to report.
        return analyze_stream_url(url)

    monkeypatch.setattr(playback_keepalive, "resolve_stream_url", unavailable)
    if kind == "custom_port":
        settings = main.get_settings().model_copy(update={"cloud_port": 18516})
        monkeypatch.setattr(orion, "get_settings", lambda: settings)
    endpoint = f"/api/dlna/servers/{connect(web)}/items"
    payload = {"object_id": "song&1", "approve": True}
    imported = web.post(endpoint, json=payload).raise_for_status().json()["station_id"]
    managed = kind in {"import", "legacy", "custom_port"}
    with database.SessionLocal() as db:
        device = _device(db)
        row = db.query(Station).one()
        if kind == "custom_port":
            assert ":18516/dlna/audio/" in row.stream_url
        if kind == "legacy":
            setting = db.query(Setting).filter(Setting.key.startswith(dlna.ITEM_PREFIX)).one()
            setting.value = json.dumps({"object_id": "song&1", "format": "mp3"})
        if not managed:
            url = row.stream_url.replace(HOST, "192.0.2.88") if kind != "ordinary" else BASE + "/live"
            row = Station(name="Other", stream_url=url, stream_url_resolved=url, stream_format="mp3",
                          stream_codec="mp3", stream_mime="audio/mpeg", is_direct_audio=1)
            db.add(row)
        db.commit()
        station_id, selected_url = row.id, row.stream_url
        snapshot = load_runtime_state(db, IDENTITY)[1]
        save_runtime_state(db, IDENTITY, snapshot | {"current_station_id": station_id})
        result = asyncio.run(playback_keepalive.run_playback_keepalive_for_device(
            device, db, client_factory=FailedSource,
            research_runtime=ResearchRuntime(lambda: database.SessionLocal()), now=WHEN,
        ))
        recovery = result["recovery"]
        assert recovery["stage"] == RecoveryStage.STREAM_RERESOLVE
        assert recovery["status"] == "FAILED" and recovery["radio_write"] is False
    with database.SessionLocal() as db:
        row = db.get(Station, station_id)
        assert probes == ([] if managed else [selected_url])
        assert row.stream_format == ("mp3" if managed else "unknown")
        assert bool(row.is_direct_audio) is managed
    if managed:
        assert web.post(endpoint, json=payload).raise_for_status().json()["station_id"] == imported


def test_custom_listener_identity_and_legacy_import_policy(web: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from basswiesn.app.services.dlna_metadata import dlna_start_problem

    settings = main.get_settings().model_copy(update={"cloud_port": 18516})
    monkeypatch.setattr(orion, "get_settings", lambda: settings)
    endpoint = f"/api/dlna/servers/{connect(web)}/items"
    saved = web.post(endpoint, json={"object_id": "song&1", "approve": True}).raise_for_status().json()
    with database.SessionLocal() as db:
        station = db.get(Station, saved["station_id"])
        device = Device(device_id=ID, ip_address=RADIO, model="SoundTouch 30", firmware=BUILD)
        assert station and dlna_start_problem(db, station, device) is None
        # A listener move does not make the old ticket an ordinary internet station.
        original = settings
        settings = settings.model_copy(update={"cloud_port": 18517})
        assert dlna_start_problem(db, station, device) == "DLNA_REIMPORT_REQUIRED"
        settings = original
        record = db.query(Setting).filter(Setting.key.startswith(dlna.ITEM_PREFIX)).one()
        record.value = json.dumps({"object_id": "song&1", "format": "mp3"})
        db.flush()
        assert dlna_start_problem(db, station, device) is None
        db.query(Setting).filter_by(key="ui_mode").one().value = "standard"
        db.flush()
        unrelated = station.stream_url.replace(":18516/", ":8099/")
        assert dlna_start_problem(db, Station(name="Other", stream_url=unrelated), device) is None


@pytest.mark.parametrize("configured,saved,expected", [
    ("", "", None),
    ("", "127.0.0.1", None),
    ("http://[", "", None),
    ("", HOST, CLOUD),
    (CLOUD, "192.0.2.88", CLOUD),
])
def test_import_requires_radio_facing_origin(
    web: TestClient, monkeypatch: pytest.MonkeyPatch, configured: str, saved: str, expected: str | None,
) -> None:
    settings = main.get_settings().model_copy(update={
        "lan_host": "", "lan_host_configured": False, "local_base_url": configured,
        "local_base_url_configured": bool(configured), "cloud_port": 1516,
    })
    monkeypatch.setattr(dlna, "get_settings", lambda: settings)
    monkeypatch.setattr(orion, "get_settings", lambda: settings)
    with database.SessionLocal() as db:
        db.query(Setting).filter_by(key="lan_host").one().value = saved
        db.commit()
    identity = connect(web)
    result = web.post(
        f"/api/dlna/servers/{identity}/items", json={"object_id": "song&1", "approve": True},
        headers={"host": "192.0.2.99:1328"},
    )
    with database.SessionLocal() as db:
        if expected is None:
            assert result.status_code == 409
            assert result.json()["detail"]["code"] == "HOST_NOT_CONFIGURED"
            assert db.query(Station).count() == 0
            assert not any(row.key.startswith(dlna.ITEM_PREFIX) for row in db.query(Setting))
        else:
            result.raise_for_status()
            station = db.query(Station).one()
            assert station.stream_url == station.stream_url_resolved
            assert station.stream_url.startswith(expected + "/dlna/audio/" + identity + "/")


@pytest.mark.parametrize("old_origin,mode", [
    ("", "legacy"), ("http://192.0.2.77:1516", "legacy"),
    ("http://192.0.2.77:1516", "tracked"), ("", "ambiguous"),
])
def test_reimport_after_host_change_preserves_station_and_presets(
    web: TestClient, monkeypatch: pytest.MonkeyPatch, old_origin: str, mode: str,
) -> None:
    settings = main.get_settings().model_copy(update={
        "lan_host": HOST, "lan_host_configured": True, "cloud_port": 1516,
    })
    monkeypatch.setattr(orion, "get_settings", lambda: settings)
    server = connect(web)
    endpoint = f"/api/dlna/servers/{server}/items"
    payload = {"object_id": "song&1", "approve": True}
    station_id = web.post(endpoint, json=payload).raise_for_status().json()["station_id"]
    with database.SessionLocal() as db:
        station = db.query(Station).one()
        current = station.stream_url
        path = current.removeprefix(CLOUD)
        station.stream_url = station.stream_url_resolved = old_origin + path
        mapping = db.query(Setting).filter(Setting.key.startswith(dlna.ITEM_PREFIX)).one()
        if mode != "tracked":
            mapping.value = json.dumps({"object_id": payload["object_id"], "format": "mp3"})
        before = mapping.value
        db.add(Preset(device_id=ID, button=2, station_id=station_id, location="keep"))
        origins = ["http://192.0.2.88:8200", "http://192.0.2.80:1516/other"]
        if mode != "legacy":
            origins.append("http://192.0.2.87:1516")
        for origin in origins:
            db.add(Station(
                name="Other", stream_url=origin + path, stream_url_resolved=origin + path,
                stream_format="mp3", stream_codec="mp3", stream_mime="audio/mpeg", is_direct_audio=1,
            ))
        db.commit()
    result = web.post(endpoint, json=payload)
    with database.SessionLocal() as db:
        station = db.query(Station).filter_by(id=station_id).one()
        mapping = db.query(Setting).filter(Setting.key.startswith(dlna.ITEM_PREFIX)).one()
        if mode == "ambiguous":
            assert result.status_code == 409 and result.json()["detail"]["code"] == "ITEM_CHANGED"
            assert station.stream_url == old_origin + path
            assert mapping.value == before
        else:
            assert result.raise_for_status().json()["station_id"] == station_id
            assert station.stream_url == station.stream_url_resolved == current
            assert json.loads(mapping.value)["station_id"] == station_id
        others = db.query(Station).filter(Station.id != station_id).all()
        assert sorted(row.stream_url for row in others) == sorted(origin + path for origin in origins)
        preset = db.query(Preset).one()
        assert preset.station_id == station_id and preset.location == "keep"


def test_concurrent_first_import_cannot_leave_an_orphan_station(
    web: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = connect(web)
    endpoint = f"/api/dlna/servers/{server}/items"
    payload = {"object_id": "song&1", "approve": True}
    original = CatalogRepository.dlna_import_target
    winner = None

    def race(
        repo: CatalogRepository, origin: str, path: str, *, prior_format: str | None, station_id: int | None,
    ) -> Station | None:
        nonlocal winner
        observed = original(repo, origin, path, prior_format=prior_format, station_id=station_id)
        # A second request committed after this request observed no mapping.
        with database.SessionLocal() as db:
            row = Station(name="First import", stream_url=origin + path, stream_url_resolved=origin + path,
                          stream_format="mp3", stream_codec="mp3", stream_mime="audio/mpeg", is_direct_audio=1)
            db.add(row)
            db.flush()
            winner = row.id
            db.add(Setting(key=dlna.ITEM_PREFIX + server + ":" + path.rsplit("/", 1)[1],
                           value=json.dumps({"station_id": winner, "format": "mp3", "object_id": "song&1"})))
            db.commit()
        return observed

    with monkeypatch.context() as patch:
        patch.setattr(CatalogRepository, "dlna_import_target", race)
        result = web.post(endpoint, json=payload)
    assert result.status_code == 409 and result.json()["detail"]["code"] == "ITEM_CHANGED"
    with database.SessionLocal() as db:
        assert db.query(Station).one().id == winner
        record = db.query(Setting).filter(Setting.key.startswith(dlna.ITEM_PREFIX)).one()
        assert json.loads(record.value)["station_id"] == winner
    assert web.post(endpoint, json=payload).raise_for_status().json()["station_id"] == winner
