"""An explicitly selected folder on a simulated radio; never a network or audio test."""
import asyncio
from xml.etree import ElementTree as ET

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import ConfigBackup, Device, DeviceActionJournal, RuntimeState, Setting
from basswiesn.app.routers.shared import enforce_ip_write_guard
from basswiesn.app.services import native_album
from basswiesn.app.services.playback_safety_gate import arm_playback_safety_gate
from test_native_browse import ACCOUNT, ADDRESS, DEVICE_ID, ROUTES, SOURCE, call, page, radio as radio

pytestmark = pytest.mark.integration
ALBUM = f"/api/lab/native-media/{DEVICE_ID}/album"
DIR = (f'<item Playable="1"><name>Example</name><type>dir</type>'
       f'<ContentItem {SOURCE} location="4:cont2:15:0:0:" isPresetable="true"/></item>')


def track(title, index):
    return (f'<item Playable="1"><name>{title}</name><type>track</type><mediaItemContainer offset="{index}">'
            f'<ContentItem {SOURCE} location="4:cont2:15:0:0:"/></mediaItemContainer>'
            f'<ContentItem {SOURCE} location="5:audio5:part13:{index}:5 TRACK"/></item>')


TRACKS = track("Alpha", 0) + track("Bravo", 1)


def install_album(radio):
    radio.gets.update({
        "/getZone": "<zone/>",
        "/presets": f'<presets deviceID="{DEVICE_ID}"/>',
        "/volume": (f'<volume deviceID="{DEVICE_ID}"><actualvolume>3</actualvolume>'
                    '<targetvolume>3</targetvolume><muteenabled>false</muteenabled></volume>'),
        "/supportedURLs": ROUTES.replace("</supportedURLs>", '<URL location="/select"/><URL location="/key"/></supportedURLs>'),
        "/now_playing": (f'<nowPlaying source="LOCAL_INTERNET_RADIO" deviceID="{DEVICE_ID}">'
                         '<ContentItem source="LOCAL_INTERNET_RADIO" location="original"/>'
                         '<playStatus>PLAY_STATE</playStatus></nowPlaying>'),
    })
    radio.directory, radio.tracks = DIR, TRACKS
    radio.writes, radio.lost, radio.fault = [], False, lambda s: s

    async def dispatch(path, xml):
        node = ET.fromstring(xml)
        if path in {"/search", "/navigate"}:
            radio.posts.append((path, node))
            return page(radio.directory) if node.find("item") is None else page(radio.tracks, 2)
        with app_db.SessionLocal() as db:
            assert db.query(ConfigBackup).count()
            assert db.query(DeviceActionJournal).filter_by(phase="INTENT").count()
        radio.writes.append((path, node))
        if path == "/select":
            assert node.tag == "ContentItem" and node.attrib == {
                "location": "4:cont2:15:0:0:", "type": "dir", "source": "STORED_MUSIC", "sourceAccount": ACCOUNT,
            }
            radio.gets["/now_playing"] = radio.fault(
                f'<nowPlaying deviceID="{DEVICE_ID}" {SOURCE}>{xml}'
                '<playStatus>PLAY_STATE</playStatus><track>Alpha</track></nowPlaying>')
            if radio.lost:
                raise TimeoutError("sensitive text")
        else:
            assert path == "/key" and node.text == "STOP"
            radio.gets["/now_playing"] = radio.gets["/now_playing"].replace("PLAY_STATE", "STOP_STATE")
        return "<ok/>"

    radio.post_xml = dispatch
    return radio


@pytest.fixture
def ready(radio):
    install_album(radio)
    root = call(radio).json()
    path = [{"start": 1, "key": root["items"][0]["folder_key"]}]
    resolved = call(radio, path=path, resolve_album=True).json()
    assert resolved["album"]["native_playback_available"] and resolved["album_key"]
    radio.payload = {"confirm": True, "path": path, "library_key": resolved["library_key"],
                     "album_key": resolved["album_key"]}
    return radio


def command(radio, preview=None, **changes):
    body = {"operation": "preview"} if preview is None else {
        "operation": preview["operation"], "approval": preview["approval"],
    }
    result = radio.web.post(ALBUM, json={**radio.payload, **body, **changes})
    for private in (ACCOUNT, ADDRESS, DEVICE_ID, "4:cont", "sensitive text", "Alpha", "sourceAccount"):
        assert private not in result.text
    return result


@pytest.mark.parametrize("lost", [True, False])
def test_one_native_select_and_targeted_stop(ready, lost):
    ready.lost = lost
    preview = command(ready).json()
    assert preview["status"] == "PREVIEW" and preview["operation"] == "play" and preview["volume"] == 3
    assert not ready.writes
    result = command(ready, preview)
    assert result.status_code == 200 and result.json()["status"] == "PLAYING", result.text
    assert result.json()["track_number"] == 1 and not result.json()["audible_verified"]
    assert command(ready, preview).status_code == 409
    ready.gets["/now_playing"] = ready.gets["/now_playing"].replace("<track>Alpha", "<track>Bravo")
    stop = command(ready).json()
    assert stop["operation"] == "stop"
    result = command(ready, stop)
    assert result.json()["status"] == "STOPPED", result.text
    assert [path for path, _ in ready.writes] == ["/select", "/key", "/key"]
    assert [item.get("state") for _, item in ready.writes[1:]] == ["press", "release"]


@pytest.mark.parametrize("reason", ["gate", "1", "invalid", "101", "missing_target"])
def test_native_album_never_bypasses_the_start_policy(ready, reason):
    preview = command(ready).json()
    if reason == "missing_target":
        ready.gets["/volume"] = ready.gets["/volume"].replace("<targetvolume>3</targetvolume>", "")
    else:
        with app_db.SessionLocal() as db:
            if reason == "gate":
                arm_playback_safety_gate(db, DEVICE_ID, safe_volume=1, station_id=11)
            else:
                db.add(Setting(key="safe_startup_volume", value=reason))
            db.commit()
    assert command(ready, preview).status_code == 409
    assert command(ready).status_code == 409
    assert not ready.writes


def test_lower_ceiling_does_not_prevent_targeted_stop(ready):
    assert command(ready, command(ready).json()).json()["status"] == "PLAYING"
    with app_db.SessionLocal() as db:
        db.add(Setting(key="safe_startup_volume", value="1"))
        db.commit()
    assert command(ready, command(ready).json()).json()["status"] == "STOPPED"


@pytest.mark.parametrize("change", ["target", "gate", "ceiling"])
def test_native_album_rechecks_policy_at_last_read_before_select(ready, monkeypatch, change):
    preview = command(ready).json()
    original = ready.get_xml
    triggered = False

    async def intervene(path):
        nonlocal triggered
        xml = await original(path)
        if path == "/volume":
            with app_db.SessionLocal() as db:
                if db.query(DeviceActionJournal).filter_by(phase="INTENT").count():
                    triggered = True
                    if change == "target":
                        return xml.replace("<targetvolume>3</targetvolume>", "")
                    if change == "gate":
                        arm_playback_safety_gate(db, DEVICE_ID, safe_volume=1, station_id=11)
                    else:
                        db.add(Setting(key="safe_startup_volume", value="1"))
                    db.commit()
        return xml

    monkeypatch.setattr(ready, "get_xml", intervene)
    assert command(ready, preview).status_code == 409
    assert triggered and not ready.writes


@pytest.mark.parametrize("reason", ["volume", "zone", "current", "library", "renamed", "permission", "gate",
                                     "expired", "mode", "protected", "approve", "token", "order", "unavailable"])
def test_selection_revalidated_before_any_write(ready, reason, monkeypatch):
    preview = command(ready).json()
    ready.calls.clear()
    if reason == "volume":
        ready.gets["/volume"] = ready.gets["/volume"].replace(">3<", ">4<")
    elif reason == "zone":
        ready.gets["/getZone"] = '<zone master="OTHER"/>'
    elif reason == "current":
        ready.gets["/now_playing"] = ready.gets["/now_playing"].replace("original", "manual")
    elif reason == "library":
        ready.gets["/sources"] = ready.gets["/sources"].replace(ACCOUNT, "other/0")
    elif reason == "unavailable":
        ready.gets["/sources"] = ready.gets["/sources"].replace("READY", "UNAVAILABLE")
    elif reason == "renamed":
        ready.directory = DIR.replace("Example", "Changed")
    elif reason == "permission":
        ready.tracks = TRACKS.replace('Playable="1"', 'Playable="0"')
    elif reason == "expired":
        now = native_album.monotonic()
        monkeypatch.setattr(native_album, "monotonic", lambda: now + 61)
    elif reason == "approve":
        preview["operation"] = "stop"
    elif reason == "token":
        ready.tracks = TRACKS.replace("5:audio5", "5:audio6")
    elif reason == "order":
        ready.tracks = TRACKS.replace('offset="1"', 'offset="0"')
    else:
        with app_db.SessionLocal() as db:
            if reason == "mode":
                db.query(Setting).filter_by(key="ui_mode").one().value = "easy"
            elif reason == "gate":
                db.add(RuntimeState(key=f"device:{DEVICE_ID}:audio_safety", value='{"locked":true}'))
            elif reason == "protected":
                db.add(Setting(key="protected_device_ids", value=DEVICE_ID))
            db.commit()
    assert command(ready, preview).status_code in {403, 409}
    assert not ready.writes
    if reason in {"protected", "mode"}:
        assert not ready.calls


@pytest.mark.parametrize("form", [
    {"operation": "play"}, {"approval": ""}, {"confirm": False}, {"confirm": 1},
    {"sourceAccount": ACCOUNT}, {"path": []}, {"album_key": "4:cont"}, {"xml": "sensitive text"},
])
def test_bad_input_never_probes(ready, form):
    ready.calls.clear()
    before = len(ready.posts)
    result = command(ready, **form)
    assert result.status_code == 422
    assert result.json() == {"detail": {"code": "INVALID_ALBUM_REQUEST"}}
    assert not ready.calls and len(ready.posts) == before and not ready.writes


@pytest.mark.parametrize("fault", ["wrong_track", "wrong_account", "wrong_id", "mute", "lost", "timeout"])
def test_post_write_uncertainty_never_retries(ready, fault, monkeypatch):
    async def no_wait(_seconds):
        return None

    monkeypatch.setattr(native_album.asyncio, "sleep", no_wait)

    def simulate(state):
        if fault == "wrong_track":
            return state.replace("Alpha", "Foreign")
        if fault == "wrong_account":
            return state.replace(ACCOUNT, "other/0")
        if fault == "wrong_id":
            return state.replace(DEVICE_ID, "OTHER")
        if fault == "mute":
            ready.gets["/volume"] = ready.gets["/volume"].replace("false", "true")
            return state
        if fault == "timeout":
            raise TimeoutError("sensitive text")
        return ready.gets["/now_playing"]

    ready.fault = simulate
    preview = command(ready).json()
    assert command(ready, preview).json()["status"] == "DIVERGED"
    assert command(ready, preview).status_code in {409, 502}
    assert len(ready.writes) == 1
    with app_db.SessionLocal() as db:
        row = db.query(DeviceActionJournal).filter_by(phase="DIVERGED").one()
        assert not row.verified and row.backup_ref and row.rollback_ref


def test_source_first_is_not_a_retry_or_success(ready, monkeypatch):
    original = ready.get_xml
    ready.gets["/now_playing"] = (f'<nowPlaying deviceID="{DEVICE_ID}" {SOURCE}>'
                                 f'<ContentItem {SOURCE} location="previous"/><playStatus>PLAY_STATE</playStatus>'
                                 '<track>Previous</track></nowPlaying>')
    pending = [ready.gets["/now_playing"], f'<nowPlaying deviceID="{DEVICE_ID}" source="STORED_MUSIC"/>',
               f'<nowPlaying deviceID="{DEVICE_ID}" {SOURCE}><ContentItem {SOURCE}/></nowPlaying>']

    async def delayed(path):
        if path == "/now_playing" and ready.writes and pending:
            return pending.pop(0)
        return await original(path)

    monkeypatch.setattr(ready, "get_xml", delayed)
    result = command(ready, command(ready).json())
    assert result.json()["status"] == "PLAYING" and not pending and len(ready.writes) == 1


def test_native_album_rejects_source_change_after_track_detection(ready, monkeypatch):
    preview = command(ready).json()
    initial = ready.gets["/now_playing"]
    original = ready.get_xml
    reads = 0

    async def switched(path):
        nonlocal reads
        if ready.writes and path == "/now_playing":
            reads += 1
            if reads == 2:
                # The poll saw the right track, but the final snapshot no longer does.
                return initial
        return await original(path)

    monkeypatch.setattr(ready, "get_xml", switched)
    assert command(ready, preview).json()["status"] == "DIVERGED"
    assert reads == 2 and [path for path, _ in ready.writes] == ["/select"]
    with app_db.SessionLocal() as db:
        assert not db.query(DeviceActionJournal).filter_by(verified=True).count()


def test_native_album_pending_selection_only_allows_bounded_reads(ready, monkeypatch):
    waits = []

    async def wait(seconds):
        waits.append(seconds)

    monkeypatch.setattr(native_album.asyncio, "sleep", wait)
    ready.fault = lambda state: f'<nowPlaying deviceID="{DEVICE_ID}" {SOURCE}/>'
    assert command(ready, command(ready).json()).json()["status"] == "DIVERGED"
    assert waits == [0.5] * 23
    assert [path for path, _ in ready.writes] == ["/select"]


def test_native_album_cancellation_after_dispatch_is_journaled_and_propagates(ready):
    preview = command(ready).json()
    request = native_album.AlbumRequest(**ready.payload, approval=preview["approval"], operation="play")

    def cancelled(_state):
        raise asyncio.CancelledError

    ready.fault = cancelled
    with app_db.SessionLocal() as db:
        device = db.query(Device).filter_by(device_id=DEVICE_ID).one()
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(native_album.album_action(
                db, device, request, factory=ready.factory, guard=enforce_ip_write_guard,
            ))
        row = db.query(DeviceActionJournal).filter_by(phase="DIVERGED").one()
        assert not row.verified and row.backup_ref and row.backup_ref == row.rollback_ref
    assert [path for path, _ in ready.writes] == ["/select"]


def test_native_album_checks_stored_backup_again_before_dispatch(ready, monkeypatch):
    preview = command(ready).json()
    original = ready.get_xml

    async def changed_backup(path):
        data = await original(path)
        if path == "/volume":
            with app_db.SessionLocal() as db:
                if db.query(DeviceActionJournal).filter_by(phase="INTENT").count():
                    db.query(ConfigBackup).one().content = "{}"
                    db.commit()
        return data

    monkeypatch.setattr(ready, "get_xml", changed_backup)
    assert command(ready, preview).status_code == 409
    assert not ready.writes
    with app_db.SessionLocal() as db:
        assert db.query(DeviceActionJournal).filter_by(phase="BLOCKED").count() == 1


def test_stopping_does_not_target_a_manual_station_after_the_preview(ready):
    previous = ready.gets["/now_playing"]
    assert command(ready, command(ready).json()).json()["status"] == "PLAYING"
    preview = command(ready).json()
    assert preview["operation"] == "stop"
    ready.gets["/now_playing"] = previous
    assert command(ready, preview).status_code == 409
    assert [path for path, _ in ready.writes] == ["/select"]


@pytest.mark.parametrize("expired", ["before_press", "after_press"])
def test_stop_checks_deadline_before_press_but_does_not_strand_the_key(ready, monkeypatch, expired):
    assert command(ready, command(ready).json()).json()["status"] == "PLAYING"
    preview = command(ready).json()
    execute = native_album.execute_key
    clock = native_album.monotonic

    async def delayed(*args, **kwargs):
        def now():
            return clock() + (61 if expired == "before_press" or len(ready.writes) > 1 else 0)
        monkeypatch.setattr(native_album, "monotonic", now)
        return await execute(*args, **kwargs)

    monkeypatch.setattr(native_album, "execute_key", delayed)
    response = command(ready, preview)
    if expired == "before_press":
        assert response.status_code == 409
        assert len(ready.writes) == 1
    else:
        assert response.json()["status"] == "STOPPED"
        assert [node.get("state") for _, node in ready.writes[1:]] == ["press", "release"]
