import asyncio
import json
from types import SimpleNamespace
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET

from fastapi import HTTPException, Request
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import RuntimeState, Setting, Station
from basswiesn.app.routers import cloud, stations_presets
from basswiesn.app.services import orion, station_reserve as reserve
from basswiesn.app.services.playback_safety_gate import fail_playback_safety_gate
from test_station_playback_safety import rig, run  # noqa: F401

pytestmark = pytest.mark.integration
VALID = {"status": "VALID", "reachable": True, "http_status": 200, "mime": "audio/mpeg"}
MISSING = {"status": "BROKEN", "reachable": False, "http_status": 404}


@pytest.fixture
def pair(rig, monkeypatch):
    rig.station.is_direct_audio = 1
    rig.alt = Station(name="Example", stream_url="https://other.invalid/example.mp3", is_direct_audio=1)
    rig.db.add_all([rig.alt, Setting(key="ui_mode", value="lab")])
    rig.db.commit()
    rig.payload = dict(trigger="webui", trigger_type="station", reserve={
        "id": rig.alt.id, "primary_revision": reserve.catalog_revision(rig.station),
        "reserve_revision": reserve.catalog_revision(rig.alt),
    })
    rig.probes = []
    rig.proofs = [MISSING, VALID]

    async def probe(url, *, timeout, public_only):
        assert public_only and timeout <= 3
        rig.probes.append(url)
        return rig.proofs.pop(0)

    monkeypatch.setattr(reserve, "probe_stream_reachability", probe)
    return rig


@pytest.mark.parametrize("status", [200, 404, 410])
def test_choose_once_before_select_and_readback(pair, status):
    pair.proofs[0] = VALID if status == 200 else dict(MISSING, http_status=status)
    result = run(pair, **pair.payload)
    assert result["verified"] and not result["audible_audio_verified"]
    assert result["station_id"] == (pair.station.id if status == 200 else pair.alt.id)
    assert pair.probes == [pair.station.stream_url] + ([] if status == 200 else [pair.alt.stream_url])
    assert [path for path, _ in pair.posts].count("/select") == 1
    assert "/presets" not in [path for path, _ in pair.posts]


@pytest.mark.parametrize("case", ["timeout", "503", "blocked", "unavailable", "wrong_type", "stale",
                                   "same", "offline", "internal", "preview", "standard"])
def test_uncertain_or_disallowed_never_constructs_radio(pair, case):
    if case == "timeout":
        pair.proofs[0] = {"status": "BROKEN", "reachable": False}
    elif case == "503":
        pair.proofs[0] = dict(MISSING, http_status=503)
    elif case == "blocked":
        pair.proofs[0] = dict(MISSING, protected=True)
    elif case == "unavailable":
        pair.proofs[1] = MISSING
    elif case == "wrong_type":
        pair.proofs[1] = dict(VALID, mime="text/html")
    elif case == "stale":
        pair.alt.stream_url_resolved = "https://new.invalid/changed.mp3"
    elif case == "same":
        pair.payload["reserve"]["id"] = pair.station.id
    elif case == "offline":
        pair.db.add(Setting(key="offline_mode", value="strict"))
    elif case == "internal":
        pair.payload["internal_event"] = True
    elif case == "preview":
        pair.payload["dry_run"] = True
    else:
        pair.db.query(Setting).filter_by(key="ui_mode").one().value = "standard"
    pair.db.commit()
    result = run(pair, **pair.payload)
    assert result.get("dry_run") if case == "preview" else result["status_code"] == 409
    assert not pair.constructed and not pair.posts
    assert len(pair.probes) == (2 if case in {"unavailable", "wrong_type"} else
                                1 if case in {"timeout", "503", "blocked"} else 0)


def test_changed_resolved_target_during_probe_stops_before_transport(pair, monkeypatch):
    async def change(url, **kwargs):
        pair.station.stream_url_resolved = "https://other.invalid/new.mp3"
        pair.db.commit()
        return VALID

    monkeypatch.setattr(reserve, "probe_stream_reachability", change)
    assert run(pair, **pair.payload)["status_code"] == 409
    assert not pair.constructed


def test_lost_reply_to_primary_cannot_trigger_a_second_selection(pair):
    pair.proofs = [VALID]
    pair.error = TimeoutError()
    result = run(pair, **pair.payload)
    assert result["transport_uncertain"] is True
    assert result["verified"] is True and result["station_id"] == pair.station.id
    assert pair.probes == [pair.station.stream_url]
    assert [path for path, _ in pair.posts].count("/select") == 1


def test_locked_start_stops_before_stream_probe(pair):
    from basswiesn.app.services.setup_rebuild.audio_safety import lock_audio_safety

    lock_audio_safety(pair.db, pair.device.device_id, "fixture")
    pair.db.commit()
    result = run(pair, **pair.payload)
    assert result["detail"]["code"] == "audio_safety_locked"
    assert not pair.probes and not pair.constructed


@pytest.fixture
def dual(pair, monkeypatch):
    pair.payload["offer_both"] = True
    pair.proofs = [
        dict(VALID, resolved_url=url, has_payload=True)
        for url in (pair.station.stream_url, pair.alt.stream_url)
    ]
    monkeypatch.setattr(stations_presets, "_station_location_or_409", lambda descriptor, *_:
                        orion.station_location(descriptor, request_host="192.0.2.80"))
    return pair


def _callback(location, peer="192.0.2.42", headers=()):
    url = urlsplit(location)
    request = Request({
        "type": "http", "method": "GET", "scheme": "http", "path": url.path,
        "query_string": url.query.encode(), "client": (peer, 3020), "headers": [
            (b"host", url.netloc.encode()), *headers,
        ], "app": SimpleNamespace(state=SimpleNamespace()),
    })
    # Independent sessions, as used by the cloud and WebUI listeners.
    with app_db.SessionLocal() as db:
        return json.loads(asyncio.run(cloud.orion_station(request, db)).body)["audio"]


def _start(dual):
    result = run(dual, **dual.payload)
    assert result["verified"] and result["stream_candidates_checked"] == 2
    assert not result["audible_audio_verified"] and result["station_id"] == dual.station.id
    assert [path for path, _ in dual.posts] == ["/select"]
    location = ET.fromstring(dual.posts[0][1]).get("location")
    assert urlsplit(location).path == orion.ORION_STATION_PATH
    return location


def test_one_exact_callback_can_receive_both_bmx_candidates(dual):
    location = _start(dual)
    assert len(_callback(location, peer="192.0.2.41")["streams"]) == 1
    assert len(_callback(location, headers=[(b"x-bose-device-id", b"OTHER")])["streams"]) == 1
    assert len(_callback(location + "&extra=1")["streams"]) == 1
    # A different descriptor with the same offer handle does not own it.
    nonce = orion.decode_orion_data(urlsplit(location).query.split("=", 1)[1])["streamOffer"]
    other = orion.StationDescriptor("Other", dual.station.stream_url, stream_offer=nonce)
    assert len(_callback(orion.station_location(other, request_host="192.0.2.80"))["streams"]) == 1
    audio = _callback(location)
    assert audio["streamUrl"] == dual.station.stream_url
    first, second = audio["streams"]
    assert first["streamUrl"] == dual.station.stream_url
    assert second == {**first, "streamUrl": dual.alt.stream_url}
    assert len(_callback(location)["streams"]) == 1
    assert sorted(dual.probes) == sorted([dual.station.stream_url, dual.alt.stream_url])
    assert len(dual.posts) == 1


@pytest.mark.parametrize("timing,metadata,limits", [
    ("short", "default", (10, 15)), ("patient", "REPLACE", (20, 35)), ("default", "IGNORE", (20, 30))
])
def test_stream_options_are_single_use_not_a_provider_default(dual, timing, metadata, limits):
    settings = dict(revision=reserve.catalog_revision(dual.station), timing=timing, metadata=metadata)
    options = dict(trigger="webui", trigger_type="station", stream_tuning=settings)
    preview = run(dual, dry_run=True, **options)
    assert preview["stream_fields"]["connectingTimeout"] == limits[0]
    assert not dual.constructed and not dual.probes
    result = run(dual, **options)
    assert result["verified"] and not result["firmware_effect_verified"]
    assert result["stream_candidates_checked"] == 1 and len(dual.posts) == 1
    location = ET.fromstring(dual.posts[0][1]).get("location")
    default = _callback(location, peer="192.0.2.41")["streams"][0]
    assert default["bufferingTimeout"] == 30 and "useMetadata" not in default
    tuned, = _callback(location)["streams"]
    assert (tuned["connectingTimeout"], tuned["bufferingTimeout"]) == limits
    assert tuned.get("useMetadata", "default") == metadata
    assert _callback(location)["streams"] == [default]


@pytest.mark.parametrize("problem", ["stale", "field", "mode", "metadata", "reserve", "probe", "no_change"])
def test_untrusted_or_unavailable_tuning_never_starts(dual, problem):
    settings = dict(revision=reserve.catalog_revision(dual.station), timing="short", metadata="default")
    options = dict(trigger="webui", trigger_type="station", stream_tuning=settings)
    if problem == "stale":
        settings["revision"] = "0"*64
    if problem == "field":
        settings["streamUrl"] = "https://example.invalid/x"
    if problem == "metadata":
        settings["metadata"] = "UNKNOWN"
    if problem == "no_change":
        settings["timing"] = "default"
    if problem == "reserve":
        options.update(dual.payload)
    if problem == "mode":
        dual.db.query(Setting).filter_by(key="ui_mode").update({"value": "easy"})
        dual.db.commit()
    if problem == "probe":
        dual.proofs[0]["has_payload"] = False
    assert run(dual, **options)["rejected"]
    assert not dual.posts and not dual.constructed


@pytest.mark.parametrize("case", ["changed", "profile", "expired", "safety", "mode", "corrupt"])
def test_second_address_not_available_after_changed_preconditions(dual, case, monkeypatch):
    location = _start(dual)
    if case == "changed":
        dual.alt.stream_url = "https://other.invalid/new.mp3"
    elif case == "profile":
        dual.device.firmware = "unknown"
    elif case == "expired":
        monkeypatch.setattr(reserve, "_TTL_SECONDS", 0)
    elif case == "mode":
        dual.db.add(Setting(key="offline_mode", value="strict"))
    elif case == "corrupt":
        dual.db.query(RuntimeState).filter_by(key=reserve._key(dual.device)).one().value = "bad"
    else:
        fail_playback_safety_gate(dual.db, dual.device.device_id, "fixture")
        with pytest.raises(HTTPException) as exc:
            _callback(location)
        assert exc.value.status_code == 503
        return
    dual.db.commit()
    assert len(_callback(location)["streams"]) == 1


@pytest.mark.parametrize("case", ["preview", "different", "same_final", "no_audio", "missing", "bogus",
                                   "private", "injected", "protected", "no_reserve"])
def test_dual_mode_requires_two_distinct_verified_public_candidates(dual, case):
    if case == "preview":
        dual.payload["dry_run"] = True
    elif case == "different":
        dual.alt.name = "Example North"
    elif case == "same_final":
        dual.proofs[1]["resolved_url"] = dual.proofs[0]["resolved_url"] + "?temporary=1"
    elif case == "no_audio":
        dual.proofs[1]["has_payload"] = False
    elif case == "missing":
        dual.proofs[0] = MISSING
    elif case == "bogus":
        dual.payload["offer_both"] = 1
    elif case == "private":
        dual.alt.stream_url = "https://other.invalid/airplay-timed-reference/private.mp3"
    elif case == "injected":
        dual.payload["reserve"]["url"] = "https://other.invalid/new.mp3"
    elif case == "protected":
        dual.proofs[1]["protected"] = True
    elif case == "no_reserve":
        del dual.payload["reserve"]
    dual.db.commit()
    if "reserve" in dual.payload:
        dual.payload["reserve"]["reserve_revision"] = reserve.catalog_revision(dual.alt)
    result = run(dual, **dual.payload)
    assert result.get("dry_run") if case == "preview" else result["status_code"] == 409
    assert len(dual.probes) == (2 if case in {"same_final", "no_audio", "missing", "protected"} else 0)
    assert not dual.constructed and not dual.posts
    assert dual.db.query(RuntimeState).filter_by(key=reserve._key(dual.device)).first() is None
