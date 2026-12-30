"""Production LAB entry points, instrumented fake radio, per-test SQLite."""
import pytest
from fastapi.testclient import TestClient

from basswiesn.app.main import create_web_app
from basswiesn.app.models import Setting
from basswiesn.app.routers import lab_tools
from test_maintenance_reboot_safety import ID, info
from test_station_playback_safety import rig as rig

pytestmark = pytest.mark.integration
PATH = "/api/lab/tools/" + ID


@pytest.fixture
def lab(rig, monkeypatch):
    rig.db.add(Setting(key="ui_mode", value="lab"))
    rig.db.commit()
    rig.raw["/now_playing"] = (
        f'<nowPlaying deviceID="{ID}" source="LOCAL_INTERNET_RADIO">'
        '<ContentItem source="LOCAL_INTERNET_RADIO" location="http://example.invalid/live.mp3">'
        '<itemName>Example</itemName></ContentItem><playStatus>PLAY_STATE</playStatus>'
        '<track>Test</track><artist>Band</artist><album>Live</album><time total="90">12</time>'
        '<art>https://example.invalid/token/private</art><codec>MP3</codec></nowPlaying>')
    monkeypatch.setattr(lab_tools, "_client", rig.factory)
    with TestClient(create_web_app(background_tasks=False)) as web:
        rig.web = web
        yield rig


def test_catalogue_and_history_do_not_probe(lab):
    assert lab.web.get(PATH + "/network").json()["sample_count"] == 0
    assert lab.web.post(PATH + "/observe", json={"confirm":False}).status_code == 422
    assert not lab.constructed
    response = lab.web.post(PATH + "/observe", json={"confirm":True})
    assert response.status_code == 200 and "private" not in response.text
    result = response.json()
    assert result["playing"] and result["title"] == "Test" and result["elapsed_seconds"] == 12
    assert result["art"] is None and result["bitrate_kbps"] is None and result["total_seconds"] == 90
    assert result["origin"] == "http://example.invalid"
    assert lab.reads == ["/info", "/now_playing", "/info"] and not lab.posts


def test_standby_and_invalid_source_do_not_reuse_previous_stream_labels(lab):
    for source, status in [("STANDBY", "STOP_STATE"), ("INVALID_SOURCE", "INVALID_SOURCE")]:
        lab.raw["/now_playing"] = (
            f'<nowPlaying source="{source}" deviceID="{ID}"><ContentItem source="{source}"/>'
            f'<playStatus>{status}</playStatus><time total="120">15</time><track>Old</track>'
            '<stationName>Old station</stationName><artist>Old artist</artist><album>Old album</album>'
            '<codec>MP3</codec><sampleRateHz>48000</sampleRateHz><bitrateKbps>128</bitrateKbps></nowPlaying>')
        result = lab.web.post(PATH + "/observe", json={"confirm": True}).json()
        assert result["source"] == source and result["status"] == status and not result["playing"]
        for key in ("elapsed_seconds", "total_seconds", "station", "album", "artist", "title", "codec",
                    "catalog_codec", "sample_rate_hz", "bitrate_kbps", "art", "origin"):
            assert result[key] is None, (source, key)


@pytest.mark.parametrize("state", ["INVALID_PLAY_STATUS", "INVALID_SOURCE", "UNCONFIRMED_STATE"])
def test_invalid_play_status_never_reuses_a_valid_source_track_or_catalogue(lab, state):
    lab.raw["/now_playing"] = lab.raw["/now_playing"].replace("PLAY_STATE", state)
    result = lab.web.post(PATH + "/observe", json={"confirm":True}).json()
    assert result["status"] == state and result["playing"] is False
    for key in ("title", "station", "artist", "elapsed_seconds", "codec", "catalog_codec", "origin"):
        assert result[key] is None


def test_invalid_source_with_stale_play_state_never_shows_playing(lab):
    lab.raw["/now_playing"] = lab.raw["/now_playing"].replace("LOCAL_INTERNET_RADIO", "INVALID_SOURCE")
    result = lab.web.post(PATH + "/observe", json={"confirm":True}).json()
    assert result["status"] == "INVALID_SOURCE" and result["playing"] is False


def test_current_stream_fields_never_emit_external_or_failed_cover_urls(lab):
    from datetime import UTC, datetime, timedelta
    from hashlib import sha256
    from basswiesn.app.models import ArtworkCacheEntry

    cached = ArtworkCacheEntry(
        cache_key="1" * 64, source_url_hash=sha256(b"https://example.invalid/token/private").hexdigest(),
        cached_path="fixture.png", mime_type="image/png", expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    lab.db.add(cached)
    lab.db.commit()
    lab.raw["/now_playing"] = lab.raw["/now_playing"].replace(
        "<codec>MP3</codec>", "<streamCodec>AAC</streamCodec><sampleRateHz>44100</sampleRateHz><bitrateKbps>96</bitrateKbps>")
    result = lab.web.post(PATH + "/observe", json={"confirm": True})
    assert "private" not in result.text
    data = result.json()
    assert data["art"] == "/api/artwork-cache/" + "1" * 64
    assert (data["codec"], data["sample_rate_hz"], data["bitrate_kbps"]) == ("AAC", 44100, 96)
    cached.failure_status = "INVALID_IMAGE"
    lab.db.commit()
    assert lab.web.post(PATH + "/observe", json={"confirm": True}).json()["art"] is None
    assert not lab.posts


def test_changed_identity_after_read_is_not_published(lab):
    def swapped(path):
        if path == "/now_playing":
            lab.raw["/info"] = info("BB22CC33DD44")
    lab.after_read = swapped
    result = lab.web.post(PATH + "/observe", json={"confirm":True})
    assert result.status_code == 409 and "Live" not in result.text
    assert not lab.posts


def test_telnet_transactions_are_not_http_failures_in_detail_or_comparison(lab):
    from datetime import UTC, datetime, timedelta
    from basswiesn.app.models import DeviceInteraction

    end = datetime.now(UTC) - timedelta(seconds=2)
    for i, method in enumerate(["TELNET", "TELNET", "TELNET", "POST", "GET"]):
        lab.db.add(DeviceInteraction(event_id=str(i), device_id=ID, started_at=end, ended_at=end,
                                     method=method, status_code=0 if method == "TELNET" else 200,
                                     result="error" if i == 2 else "ok"))
    lab.db.commit()
    detail = lab.web.get(PATH + "/network").json()
    summary = lab.web.get(PATH + "/network?summary=true").json()
    assert detail["sample_count"] == summary["sample_count"] == 2
    assert detail["failures"] == summary["failures"] == 0
    assert detail["patterns"]["longest_no_http_run"] == 0


def test_link_bursts_exclude_idle_time_and_different_request_types(lab):
    from datetime import UTC, datetime, timedelta
    from basswiesn.app.models import DeviceInteraction
    end = datetime.now(UTC) - timedelta(seconds=2)

    def push(seconds, endpoint, code, ms):
        ts = end - timedelta(seconds=seconds)
        lab.db.add(DeviceInteraction(event_id=str(seconds), device_id=ID, started_at=ts, endpoint=endpoint,
                                     ended_at=ts + timedelta(milliseconds=ms), status_code=code,
                                     duration_ms=ms, result="ok" if code == 200 else "error"))

    for i in [1800, 900, 600, 570, 540]:
        push(i, "/info", 0, 1500)
    push(530, "/info", 503, 10)
    for i in range(15):
        push(100-i, "/now_playing", 200, 300 if i>=10 else 40)
        push(60-i, "/info", 200, 1000)
    lab.db.commit()
    data = lab.web.get(PATH+"/network").json()
    findings = data["patterns"]
    assert data["errors"] == {"HTTP":1,"TRANSPORT":5}
    assert findings["longest_no_http_run"] == 3 and findings["http_returns_after_burst"] == 1
    assert findings["player_recent_ms"] == 300 and findings["player_previous_ms"] == 40
    assert findings["player_slowdown"] and not lab.constructed


@pytest.mark.parametrize("size", [0, 7, 2000, 2001])
def test_comparison_summary_matches_capped_detail_without_history(lab, size):
    from datetime import UTC, datetime, timedelta
    from sqlalchemy import insert
    from basswiesn.app.models import DeviceInteraction

    now = datetime.now(UTC)
    if size:
        # All have the same timestamp: the id tie-breaker decides which
        # readings survive the cap. Oldest is an outlier and a failure.
        lab.db.execute(insert(DeviceInteraction), [
            dict(device_id=ID, event_id=f"summary-{i}", started_at=now - timedelta(seconds=2),
                 ended_at=now, status_code=503 if i % 4 == 0 else 200,
                 result="ok" if i % 5 else "error", duration_ms=(i % 9) - 1)
            for i in range(size)
        ])
        lab.db.commit()
    detail = lab.web.get(PATH + "/network").json()
    overview = lab.web.get(PATH + "/network?summary=true")
    assert overview.status_code == 200 and "no-store" in overview.headers["cache-control"]
    assert overview.json() == {
        **{k: detail[k] for k in ("device_id", "source", "hours", "sample_count",
                                 "mean_ms", "failures", "limited", "radio_contacted")},
        "latest_at": detail["timeline"][-1]["at"] if size else None,
    }
    assert len(overview.content) < 400 and not lab.constructed


def test_compare_incident_distinguishes_silence_http_error_and_idle(lab):
    from datetime import UTC, datetime, timedelta
    from basswiesn.app.models import DeviceInteraction

    now = datetime.now(UTC)
    anchor = now.replace(microsecond=0) - timedelta(minutes=10)
    for i, (offset, status) in enumerate([
        (-90.001, 200), (-90, 500), (0, 0), (90.999, 200), (91, 0),
        (1, 200), (2, 200), (3, 200), (4, 200), (5, 200), (6, 200),
    ]):
        start = anchor + timedelta(seconds=offset)
        lab.db.add(DeviceInteraction(event_id=f"around-{i}", device_id="other" if i == 5 else ID,
                   started_at=start, ended_at=None if i == 6 else now + timedelta(days=1) if i == 7 else start,
                   cache_hit=i == 8, skipped=i == 9, method="TELNET" if i == 10 else "GET",
                   status_code=status, result="ok" if status == 200 else "error", endpoint="/private"))
    lab.db.commit()
    url = PATH + "/network?hours=1&summary=true&around="
    at = int(anchor.timestamp())
    response = lab.web.get(url + str(at))
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    row = response.json()
    assert row["around"] == at and not row["partial"] and row["latest_at"] == at + 90
    assert (row["sample_count"], row["replies"], row["failures"]) == (3, 2, 2)
    assert "/private" not in response.text and "timeline" not in row
    idle = lab.web.get(url + str(int(now.timestamp()))).json()
    assert idle["sample_count"] == idle["replies"] == 0 and idle["partial"]
    assert not lab.constructed


def test_incident_looks_past_later_traffic_but_caps_its_own_matches(lab):
    from datetime import UTC, datetime, timedelta
    from sqlalchemy import insert
    from basswiesn.app.models import DeviceInteraction

    busy = datetime.now(UTC) - timedelta(minutes=5)
    earlier = busy - timedelta(minutes=10)
    lab.db.add(DeviceInteraction(event_id="earlier", device_id=ID, started_at=earlier,
                                 ended_at=earlier, status_code=500, result="error"))
    lab.db.execute(insert(DeviceInteraction), [
        dict(device_id=ID, event_id=f"busy-{i}", started_at=busy, ended_at=busy, status_code=200, result="ok")
        for i in range(2001)
    ])
    lab.db.commit()
    url = PATH + "/network?summary=true&around="
    first = lab.web.get(url + str(int(earlier.timestamp()))).json()
    assert first["sample_count"] == first["replies"] == first["failures"] == 1
    assert not first["partial"]
    later = lab.web.get(url + str(int(busy.timestamp()))).json()
    assert later["sample_count"] == later["replies"] == 2000 and later["partial"] and later["limited"]
    assert not lab.constructed


def test_incident_is_summary_only_and_respects_protection(lab):
    url = PATH + "/network?around="
    assert lab.web.get(url + "123").status_code == 422
    for value in ("0", "9999999999999999", "bad"):
        assert lab.web.get(url + value + "&summary=true").status_code == 422
    lab.db.add(Setting(key="protected_device_ids", value=ID))
    lab.db.commit()
    assert lab.web.get(url + "123&summary=true").status_code == 403
    assert not lab.constructed


def test_link_trace_is_optional_bounded_and_revision_checked(lab):
    from basswiesn.app.models import RuntimeState
    from basswiesn.app.services import lab_link_trace

    lab.raw["/netStats"] = OSError()
    url = PATH + "/network"
    body = {"confirm": True, "diagnostics": True}
    assert lab.web.post(PATH + "/observe", json={**body, "diagnostics": False, "save_reading": True}).status_code == 422
    assert not lab.constructed
    assert "reading_saved" not in lab.web.post(PATH + "/observe", json=body).json()
    assert lab.web.get(url).json()["trace"]["revision"] is None
    saved = {**body, "save_reading": True}
    observed = lab.web.post(PATH + "/observe", json=saved).json()
    assert observed["reading_saved"] is True
    first = lab.web.get(url).json()["trace"]
    point, = first["points"]
    assert point == {"at": observed["observed_at"], "ms": observed["observed_ms"], "signal": None,
                     "channel": None, "replies": None, "ping_ms": None, "buffering": False}
    raw = lab.db.query(RuntimeState).filter_by(key=lab_link_trace.key(ID)).one().value
    assert "Example" not in raw and ID not in raw and lab.device.ip_address not in raw
    assert lab.web.post(PATH + "/observe", json=saved).json()["reading_saved"] is True
    reads = lab.reads.copy()
    assert lab.web.post(url + "/clear", json={"confirm":True, "revision":first["revision"]}).status_code == 409
    second = lab.web.get(url).json()["trace"]
    assert len(second["points"]) == 2
    assert lab.web.post(url + "/clear", json={"confirm":True, "revision":second["revision"]}).json()["cleared"]
    assert lab.web.get(url).json()["trace"]["revision"] is None and lab.reads == reads


def test_clear_cancels_pending_trace_and_further_watch_calls(lab):
    """Another tab may clear after preflight but before the final /info response."""
    from basswiesn.app.services import lab_link_trace

    lab.raw["/netStats"] = OSError()
    body = {"confirm": True, "diagnostics": True, "save_reading": True}
    first = lab.web.post(PATH + "/observe", json=body).json()
    revision = lab.web.get(PATH + "/network").json()["trace"]["revision"]

    def clear_during_read(path):
        if path == "/now_playing":
            assert lab_link_trace.clear(lab.db, ID, revision)
            lab.db.commit()

    lab.after_read = clear_during_read
    result = lab.web.post(PATH + "/observe", json=body).json()
    assert result["reading_saved"] is False
    assert "trace_revision" not in result and first["trace_revision"] == revision
    assert lab.web.get(PATH + "/network").json()["trace"]["revision"] is None
    calls = lab.constructed
    stale = lab.web.post(PATH + "/observe", json={**body, "trace_revision": revision})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "TRACE_CHANGED"
    invalid = lab.web.post(PATH + "/observe", json={**body, "trace_revision": revision, "save_reading": False})
    assert invalid.status_code == 422 and lab.constructed == calls


def test_trace_revision_names_its_room_even_with_identical_measurements(rig):
    from basswiesn.app.models import Device
    from basswiesn.app.services import lab_link_trace

    rig.db.add_all([Device(device_id="SECOND"), Setting(key="ui_mode", value="lab")])
    rig.db.flush()
    reading = {"observed_at": 100, "observed_ms": 50, "status": "PLAY_STATE"}
    for room in (ID, "SECOND"):
        assert lab_link_trace.append(rig.db, room, reading)
    rig.db.commit()
    revision = lab_link_trace.report(rig.db, ID, 100, 1)["revision"]
    assert not lab_link_trace.clear(rig.db, "SECOND", revision)
    assert len(lab_link_trace.report(rig.db, "SECOND", 100, 1)["points"]) == 1
    assert lab_link_trace.clear(rig.db, ID, revision)
    rig.db.commit()
    assert not rig.constructed


def test_link_trace_bounds_and_invalid_points_never_replace_valid_samples(rig):
    from basswiesn.app.models import RuntimeState
    from basswiesn.app.services import lab_link_trace as trace

    point = trace.Point(at=0, ms=50, signal=None, channel=None, replies=None, ping_ms=None, buffering=False)
    samples = [point.model_copy(update={"at": at}) for at in range(trace.LIMIT)]
    raw = trace.Trace(points=samples).model_dump_json()
    rig.db.add(Setting(key="ui_mode", value="lab"))
    rig.db.add(RuntimeState(key=trace.key(ID), value=raw))
    rig.db.commit()
    reading = {"observed_at": trace.LIMIT, "observed_ms": 90, "status": "BUFFERING_STATE",
               "wifi": {"wireless_interface_running": False, "wireless_signal_label": "Good"}}
    assert not trace.append(rig.db, ID, {**reading, "observed_at": 1})
    assert not trace.append(rig.db, ID, {**reading, "observed_ms": -1})
    assert trace.append(rig.db, ID, reading)
    rig.db.commit()
    report = trace.report(rig.db, ID, trace.LIMIT, 1)
    points = report["points"]
    assert len(points) == trace.LIMIT and points[0]["at"] == 1
    assert points[-1]["buffering"] and points[-1]["signal"] is None
    assert len(trace.report(rig.db, ID, trace.LIMIT + trace.WINDOW, 744)["points"]) == 1
    assert not trace.report(rig.db, ID, trace.LIMIT + trace.WINDOW + 1, 745)["points"]


@pytest.mark.parametrize("damage", ["order", "size", "extra"])
def test_invalid_link_archive_is_not_disclosed_or_overwritten_but_remains_clearable(rig, damage):
    from basswiesn.app.models import RuntimeState
    from basswiesn.app.services import lab_link_trace as trace

    point = trace.Point(at=8, ms=50, signal=None, channel=None, replies=None, ping_ms=None, buffering=False)
    raw = {
        "order": trace.Trace(points=[point, point.model_copy(update={"at": 3})]).model_dump_json(),
        "size": "x" * 128_001,
        "extra": '{"points":[],"ssid":"private-name"}',
    }[damage]
    rig.db.add(RuntimeState(key=trace.key(ID), value=raw))
    rig.db.commit()
    record = trace.report(rig.db, ID, 10, 1)
    assert record["unreadable"] and not record["points"] and "private-name" not in str(record)
    assert not trace.append(rig.db, ID, {"observed_at": 12, "observed_ms": 50, "status": "PLAY_STATE"})
    assert trace.clear(rig.db, ID, record["revision"])
    rig.db.commit()
    assert trace.revision(rig.db, ID) is None


def test_status_display_requires_independent_evidence_for_inbound(lab):
    from datetime import UTC, datetime
    from basswiesn.app.models import DiagnosticEvent
    lab.raw["/netStats"] = OSError()
    body = {"confirm": True, "diagnostics": True}
    assert lab.web.post(PATH+"/observe", json=body).json()["display"]["last_inbound_report"] is None
    now = datetime.now(UTC)
    lab.db.add(DiagnosticEvent(device_id=ID, event_id="report", occurred_at=now, code="REPORT_OK",
                                domain="REPORTING", message="must-not-leak"))
    lab.db.commit()
    result = lab.web.post(PATH+"/observe", json=body)
    assert result.json()["display"]["last_inbound_report"] == int(now.timestamp())
    assert "must-not-leak" not in result.text
    assert not lab.posts


@pytest.mark.parametrize("failure,expected", [
    (TimeoutError(), "TIMEOUT"), (ConnectionResetError(), "RADIO_CONNECTION_LOST"),
    ('<nowPlaying deviceID="OTHER"/>', "UNCONFIRMED"),
])
def test_watchdog_only_distinguishes_known_link_failures(lab,failure,expected):
    lab.raw["/now_playing"] = failure
    response = lab.web.post(PATH+"/observe", json={"confirm":True,"diagnostics":True})
    assert response.status_code in {502,504} and response.json()["detail"]["code"] == expected
    assert lab.reads == ["/info", "/now_playing"] and not lab.posts


@pytest.mark.parametrize("source", ["STORED_MUSIC", "BLUETOOTH", "AIRPLAY", "SPOTIFY", "DLNA"])
def test_non_station_selection_label_never_hides_a_track_in_the_player_or_diary(lab, source):
    from datetime import UTC, datetime

    from basswiesn.app.services import lab_diary

    lab_diary.recording(lab.db, ID, "enable", datetime.now(UTC))
    lab.db.commit()
    lab.raw["/now_playing"] = (
        f'<nowPlaying source="{source}" deviceID="{ID}"><ContentItem source="{source}" location="item">'
        '<itemName>Example</itemName></ContentItem><playStatus>PLAY_STATE</playStatus>'
        '<track>Example</track><album>Evening</album></nowPlaying>')
    result = lab.web.post(PATH + "/observe", json={"confirm":True}).json()
    assert result["station"] is None and result["title"] == "Example" and result["album"] == "Evening"
    tracks = lab_diary._read(lab.db, ID)[1].tracks
    assert len(tracks) == 1 and not tracks[0].station and tracks[0].title == "Example"
    assert not lab.posts


def test_advertisement_requires_a_firmware_marker_and_suppresses_stale_song(lab):
    xml = lab.raw["/now_playing"]
    lab.raw["/now_playing"] = xml.replace("<track>", "<isAdvertisement/><track>")
    ad = lab.web.post(PATH + "/observe", json={"confirm":True}).json()
    assert ad["is_advertisement"] is True and ad["station"] == "Example" and ad["playing"]
    assert all(ad[key] is None for key in ("title", "album", "artist", "art", "elapsed_seconds", "total_seconds"))
    lab.raw["/now_playing"] = xml.replace("<track>", "<isAdvertisement>false</isAdvertisement><track>")
    song = lab.web.post(PATH + "/observe", json={"confirm":True}).json()
    assert song["is_advertisement"] is None and song["title"] == "Test"


@pytest.mark.parametrize(("total", "expected"), [(2, None), (0, 12)])
def test_contradictory_position_is_not_a_live_stream_with_unknown_duration(lab, total, expected):
    lab.raw["/now_playing"] = lab.raw["/now_playing"].replace('total="90"', f'total="{total}"')
    data = lab.web.post(PATH + "/observe", json={"confirm":True}).json()
    assert data["total_seconds"] is None and data["elapsed_seconds"] == expected
