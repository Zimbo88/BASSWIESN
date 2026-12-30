"""Manual diary reads and real keepalive control flow, with synthetic radio XML only."""
from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, PlaybackHealthState, RuntimeState, Setting
from basswiesn.app.routers.lab_diary import router
from basswiesn.app.services import lab_diary as diary
from basswiesn.app.services.clock_metadata import remember_clock_projection
from basswiesn.app.services.metadata_engine import MetadataProvenance, MetadataSnapshot
from basswiesn.app.services.playback_keepalive import run_playback_keepalive_for_device
from basswiesn.app.services.research_runtime import ResearchRuntime

if not TYPE_CHECKING:
    from test_lab_observations import lab as lab
    from test_station_playback_safety import rig as rig

pytestmark = pytest.mark.integration
KEY = "ROOM"
XML = ('<nowPlaying deviceID="ROOM" source="LOCAL_INTERNET_RADIO">'
       '<playStatus>PLAY_STATE</playStatus><stationName>Station</stationName>'
       '<track>First song</track><artist>First artist</artist><album>Album A</album>'
       '<ContentItem source="LOCAL_INTERNET_RADIO" '
       'location="https://example.invalid/now-playing/station/abc?secret=private"/>'
       '</nowPlaying>')


@pytest.fixture
def library() -> Iterator[Session]:
    with app_db.SessionLocal() as db:
        db.add_all([Device(device_id=KEY, name="Desk", ip_address="192.0.2.212"),
                    Setting(key="ui_mode", value="lab")])
        db.commit()
        yield db


def _enable(db: Session, mode: diary.RecordingAction = "enable_passive") -> None:
    if mode == "enable_passive":
        diary.recording(db, KEY, "enable", datetime.now(UTC) - timedelta(minutes=4))
        db.commit()
    diary.recording(db, KEY, mode, datetime.now(UTC) - timedelta(minutes=3))
    db.commit()


def _run(db: Session) -> None:
    reads = []

    class Client:
        def __init__(self, _ip: str, **_context: object) -> None:
            pass

        async def get_xml(self, endpoint: str) -> str:
            reads.append(endpoint)
            if endpoint == "/now_playing":
                return XML
            assert endpoint == "/volume"
            return '<volume deviceID="ROOM"><actualvolume>1</actualvolume></volume>'

    device = db.query(Device).filter_by(device_id=KEY).one()
    runtime = ResearchRuntime(app_db.SessionLocal, metadata_coalesce_seconds=0)
    result = asyncio.run(run_playback_keepalive_for_device(device, db, client_factory=Client, research_runtime=runtime))
    assert reads == ["/now_playing", "/volume"]
    assert result["ok"] and result["playing"] and result["metadata_ingested"]
    assert db.query(PlaybackHealthState).filter_by(device_id=KEY).one().state == "PLAYING"
    assert device.failure_count == 0


def test_manual_read_displays_but_does_not_archive_ads_ambiguity_or_clock_echoes(lab: Any) -> None:
    identity = lab.device.device_id
    diary.recording(lab.db, identity, "enable", datetime.now(UTC) - timedelta(minutes=1))
    remember_clock_projection(lab.db, identity, "abc", "Test 12:34")
    lab.db.commit()
    xml = lab.raw["/now_playing"].replace("/live.mp3", "/now-playing/station/abc")
    path = f"/api/lab/tools/{identity}/observe"
    for sample in (
        xml.replace("<track>", "<isAdvertisement/><track>"),
        xml.replace("<track>", "<title>Conflicting</title><track>"),
        xml.replace("<artist>", "<artist>Duplicate</artist><artist>"),
        xml.replace(">Test<", ">Test 12:35<"),
    ):
        lab.raw["/now_playing"] = sample
        response = lab.web.post(path, json={"confirm": True})
        assert response.status_code == 200 and response.json()["playing"]
        assert not diary._read(lab.db, identity)[1].tracks

    # The same suffix on another station can be a real title. Preserve it.
    lab.raw["/now_playing"] = xml.replace("/abc", "/xyz").replace(">Test<", ">Test 12:35<")
    assert lab.web.post(path, json={"confirm": True}).status_code == 200
    track, = diary._read(lab.db, identity)[1].tracks
    assert (track.title, track.station, track.artist) == ("Test 12:35", "Example", "Band")
    assert lab.reads == ["/info", "/now_playing", "/info"] * 5 and not lab.posts


def test_real_heartbeat_archives_confirmed_track_without_another_request(library: Session) -> None:
    _enable(library)
    _run(library)
    with app_db.SessionLocal() as read:
        archive = read.query(RuntimeState).filter_by(key=diary._key(KEY)).one()
        assert "private" not in archive.value
        tracks = json.loads(archive.value)["tracks"]
        assert len(tracks) == 1
        assert (tracks[0]["title"], tracks[0]["artist"], tracks[0]["album"]) == ("First song", "First artist", "Album A")
        view = diary.report(read, now=datetime.now(UTC), device_id=KEY)
        assert view["passive"] and view["recording"]


def test_optional_hook_failure_never_breaks_keepalive(library: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    _enable(library)
    calls = []
    real_hook = diary.record_heartbeat

    def blocked(*args: Any, **kwargs: Any) -> None:
        with app_db.SessionLocal() as busy:
            busy.connection().exec_driver_sql("BEGIN IMMEDIATE")
            try:
                real_hook(*args, **kwargs)
            except OperationalError:
                calls.append(True)
                raise

    monkeypatch.setattr(diary, "record_heartbeat", blocked)
    _run(library)
    assert calls == [True]
    assert not diary._read(library, KEY)[1].tracks


def test_stale_activation_cannot_reenable_cleared_archive(library: Session) -> None:
    _enable(library, "enable")
    _enable(library, "clear")
    with pytest.raises(ValueError, match="DIARY_NOT_ENABLED"):
        diary.recording(library, KEY, "enable_passive", datetime.now(UTC))
    assert diary._read(library, KEY)[0] is None


def test_consent_api_requires_lab_and_previously_enabled_archive(library: Session) -> None:
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        target = {"device_id": KEY}
        url = "/api/lab/diary/recording"
        request = {**target, "action": "enable_passive"}
        assert client.post(url, json=request).status_code == 409
        assert client.post(url, json={**target, "action": "enable"}).json()["recording"]
        assert not client.post("/api/lab/diary", json=target).json()["passive"]
        assert client.post(url, json=request).json()["recording"]
        assert client.post("/api/lab/diary", json=target).json()["passive"]
        library.query(Setting).filter_by(key="ui_mode").update({"value": "easy"})
        library.commit()
        assert client.post(url, json=request).status_code == 409


@pytest.mark.parametrize("mode", ["standard", "easy", "manual", "legacy", "switched_off", "disabled"])
def test_only_separate_consent_and_lab_allow_passive_records(library: Session, mode: str) -> None:
    if mode == "legacy":
        library.add(RuntimeState(key=diary._key(KEY), value='{"since":1,"tracks":[]}'))
    else:
        _enable(library, "enable" if mode == "manual" else "enable_passive")
    if mode in {"standard", "easy"}:
        library.query(Setting).filter_by(key="ui_mode").update({"value": mode})
    if mode in {"switched_off", "disabled"}:
        _enable(library, "enable" if mode == "switched_off" else "disable")
    library.commit()
    _run(library)
    assert not diary._read(library, KEY)[1].tracks


def test_identity_freshness_transaction_and_ambiguity(library: Session) -> None:
    _enable(library)
    instant = datetime.now(UTC)
    snapshot = MetadataSnapshot(station_id="abc", source="LOCAL_INTERNET_RADIO", station_name="Station",
                                track="First song", artist="First artist", album="Album A", updated_at=instant,
                                stale=False, provenance=MetadataProvenance.RADIO)
    health = PlaybackHealthState(device_id=KEY, observed_at=instant, source_valid=True, state="STALLED")
    library.add(health)
    library.commit()

    def sample(xml: str = XML, at: datetime = instant, **changes: Any) -> None:
        diary.record_heartbeat(library, KEY, xml=xml, station_id="abc", observed_at=at,
                               snapshot=replace(snapshot, **changes))

    sample()
    health.state = "PLAYING"
    library.commit()
    sample(stale=True)
    sample(station_id="another")
    sample(track="Another song")
    sample(source="SPOTIFY")
    sample(artist="Previous artist")
    sample(provenance=MetadataProvenance.PROVIDER)
    sample(updated_at=instant-timedelta(seconds=1))
    old = instant - timedelta(seconds=90)
    sample(at=old, updated_at=old)
    sample(XML.replace("<album>", "<title>Duplicate</title><album>"))
    sample(XML.replace("<album>", "<isAdvertisement/><album>"))
    sample(XML.replace("PLAY_STATE", "PAUSE_STATE"))
    for xml in (XML.replace('deviceID="ROOM"', ''), XML.replace('"ROOM"', '"OTHER"')):
        with pytest.raises(ValueError):
            sample(xml)
    assert not diary._read(library, KEY)[1].tracks
    library.add(Setting(key="not_part_of_diary", value="must not commit"))
    sample()
    library.rollback()
    assert library.query(Setting).filter_by(key="not_part_of_diary").first() is None
    assert len(diary._read(library, KEY)[1].tracks) == 1
