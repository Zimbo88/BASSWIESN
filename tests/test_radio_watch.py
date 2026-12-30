"""Diagnostics only: fake room, HTTP and event transport; no hardware."""
import asyncio
from collections.abc import AsyncGenerator

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.models import Setting
from basswiesn.app.routers import lab_dependencies, radio_watch
from basswiesn.app.services import radio_watch as watch
from basswiesn.app.services.radio_error_catalog import AMBIGUOUS, CATALOG, lookup
from basswiesn.app.services.radio_signals import REASONS
from test_firmware_lab_api import ADDRESS, CONSENT, PRIVATE, ROOM, Radio, radio as radio, web as web

pytestmark = pytest.mark.unit
INDEX = "/api/lab/radio-watch/catalog"
SAMPLE = f"/api/lab/radio-watch/{ROOM}/sample"
DIRECTORY = (f'<supportedURLs deviceID="{ROOM}"><URL location="/language"/>'
             '<URL location="/soundTouchConfigurationStatus"/><URL location="/selectLastWiFiSource"/>'
             '<URL location="http://example.invalid/blocked"/></supportedURLs>')


@pytest.fixture(autouse=True)
def events(radio: Radio, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(radio_watch, "listen", radio.listen)
    radio.responses.update({
        "/supportedURLs": DIRECTORY,
        "/language": "<sysLanguage>2</sysLanguage>",
        "/soundTouchConfigurationStatus": '<SoundTouchConfigurationStatus status="SOUNDTOUCH_CONFIGURED"/>',
    })


def test_offline_catalog_is_complete_alias_safe_and_independent(web: TestClient, radio: Radio) -> None:
    assert str(web.app.url_path_for("watch_sample", device_id=ROOM)) == SAMPLE
    assert web.get(SAMPLE).status_code == 405
    result = web.get(INDEX)
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    assert not radio.calls
    assert len(result.json()) == len(CATALOG) == 337
    assert len({entry.name for entry in CATALOG}) == 337
    assert len({entry.number for entry in CATALOG}) == 333
    assert len(REASONS) == 45
    assert AMBIGUOUS == {"0", "1003", "1004", "3908"}
    for entry in CATALOG:
        number = str(entry.number)
        assert lookup(number) == (None if number in AMBIGUOUS else entry)
        assert lookup(number, entry.name) is entry and entry.de and entry.en
        assert lookup(number, entry.name.lower()) is None
        assert lookup(str(entry.number + 1), entry.name) is None
        assert lookup("0" + number) is None
    assert lookup("5010").name == "NETWORK_ANALYSIS_FULLY_WORKING"


@pytest.mark.parametrize("rule,value", [
    ("protected_device_ips", ADDRESS), ("protected_device_ids", ROOM.lower()), ("ui_mode", "standard"),
])
def test_gates_before_read(web: TestClient, radio: Radio, rule: str, value: str) -> None:
    with app_db.SessionLocal() as db:
        if rule == "ui_mode":
            db.query(Setting).filter_by(key=rule).one().value = value
        else:
            db.add(Setting(key=rule, value=value))
        db.commit()
    assert web.post(SAMPLE, json=CONSENT).status_code == (409 if rule == "ui_mode" else 403)
    if rule == "ui_mode":
        assert web.get(INDEX).status_code == 409
    assert not radio.calls


def test_manual_target_and_shared_busy_lock(web: TestClient, radio: Radio) -> None:
    for body in ({}, {"confirm": False}, {"confirm": 1}, {"confirm": True, "ip": ADDRESS}):
        assert web.post(SAMPLE, json=body).status_code == 422
    with lab_dependencies.reserve_rooms(ADDRESS):
        assert web.post(SAMPLE, json=CONSENT).status_code == 409
    assert not radio.calls


def test_names_and_states_are_rechecked_not_echoed(web: TestClient, radio: Radio,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    async def frames(address: str, identity: str) -> AsyncGenerator[str, None]:
        assert (address, identity) == (ADDRESS, ROOM) and radio.calls == ["client", "/info"]
        radio.responses["/info"] = f'<info deviceID="{ROOM}"><name>Test</name></info>'
        yield (f'<updates deviceID="{ROOM}"><languageUpdated>3</languageUpdated><nameUpdated/>'
               '<soundTouchConfigurationUpdated/><swUpdateStatusUpdated/><infoUpdated/>'
               '<nowPlayingUpdated/><connectionStateUpdated/><err value="2007"/>'
               '<err value="0"/><err value="1004"/><err value="1004" name="SERVER_JSON_ERROR"/>'
               f'<err value="2008" name="{PRIVATE}"/><errorUpdate><error value="3908" '
               'name="SIRIUSXM_FAVORITES_REQUEST_ERROR"/></errorUpdate></updates>')
        yield f'<updates deviceID="{ROOM}"><languageUpdated/><err value="2007"/></updates>'

    monkeypatch.setattr(radio_watch, "listen", frames)
    response = web.post(SAMPLE, json=CONSENT)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert all(secret not in response.text for secret in (PRIVATE, ADDRESS, ROOM, "Test"))
    report = response.json()
    assert report["name_changed"] and not report["name_differs_from_saved"]
    assert report["language"] == "de" and report["configuration"] == "SOUNDTOUCH_CONFIGURED"
    assert report["playback"] == "PAUSE_STATE"
    assert report["hints"] == ["language", "name", "configuration", "softwareUpdate",
                               "info", "playback", "connection", "radio_error"]
    assert report["reception"] == "CLOSED" and report["frames"] == 2
    assert report["unresolved"] and report["ambiguous"] == [0, 1004]
    assert [entry["name"] for entry in report["messages"]] == [
        "LIGHTSWITCH_PAIRING_FAILED_ERROR", "SERVER_JSON_ERROR", "SIRIUSXM_FAVORITES_REQUEST_ERROR",
    ]
    assert radio.calls == ["client", "/info", "/supportedURLs", "/language", "/soundTouchConfigurationStatus",
                           "/now_playing", "/info"]


def test_activity_counts_towards_window_but_proves_nothing(web: TestClient, radio: Radio) -> None:
    radio.frames = [f'<userActivityUpdate deviceID="{ROOM}" />'] * 24 + [RuntimeError("limit")]
    report = web.post(SAMPLE, json=CONSENT).json()
    assert report["reception"] == "LIMIT" and report["frames"] == 24
    assert not report["hints"] and not report["messages"]


def test_library_window_skips_unrelated_queries(web: TestClient, radio: Radio) -> None:
    radio.frames = [f'<updates deviceID="{ROOM}"><browseUpdated/></updates>'] * 4
    result = web.post(SAMPLE, json={**CONSENT, "purpose":"library"})
    assert result.json()["hints"] == ["catalog"]
    assert radio.calls == ["client", "/info", "listen", "close", "/info"]


def test_group_and_library_burst_reads_zone_only_once(web: TestClient, radio: Radio) -> None:
    radio.responses["/supportedURLs"] = f'<supportedURLs deviceID="{ROOM}"><URL location="/getZone"/></supportedURLs>'
    radio.responses["/getZone"] = f'<zone master="{ROOM}"><member>OTHER</member></zone>'
    radio.frames = [
        f'<updates deviceID="{ROOM}"><groupUpdated><member deviceID="OTHER"/></groupUpdated>'
        '<browseUpdated/><localMusicDiscoveryUpdated/><serviceSettingsUpdated/><servicesUpdated/>'
        '<sourceAccountSettingsUpdated/></updates>'
    ] * 4
    result = web.post(SAMPLE, json=CONSENT)
    assert result.json()["zone_role"] == "MASTER"
    assert result.json()["hints"] == ["group", "catalog", "library", "services", "accounts"]
    assert radio.calls.count("/getZone") == 1 and "OTHER" not in result.text


@pytest.mark.parametrize("event", ['<groupUpdated deviceID="OTHER"/>',
                                    '<browseUpdated><catalog deviceID="OTHER"/></browseUpdated>'])
def test_event_owner_mismatch(web: TestClient, radio: Radio, event: str) -> None:
    radio.frames = [f'<updates deviceID="{ROOM}">{event}</updates>']
    assert web.post(SAMPLE, json=CONSENT).json()["detail"]["code"] == "IDENTITY_MISMATCH"


@pytest.mark.parametrize("code", ["ERROR_AMP_FAULT", PRIVATE])
def test_critical_error_finishes_early_without_replaying_raw_details(web: TestClient, radio: Radio, code: str) -> None:
    radio.frames = [f'<updates deviceID="{ROOM}"><criticalErrorUpdate><criticalError type="{code}"/>'
                    '</criticalErrorUpdate></updates>', RuntimeError("no second event")]
    response = web.post(SAMPLE, json=CONSENT)
    assert PRIVATE not in response.text
    assert response.json()["critical_codes"] == [code if code != PRIVATE else "UNKNOWN"]
    assert radio.calls == ["client", "/info", "listen", "close", "/info"]


def test_frame_limit_and_duplicate_advertisements(web: TestClient, radio: Radio) -> None:
    radio.responses["/supportedURLs"] = (
        f'<supportedURLs deviceID="{ROOM}"><URL location="/language"/><URL location="/language"/></supportedURLs>'
    )
    radio.responses["/now_playing"] = f'<nowPlaying deviceID="{ROOM}" source="STANDBY"/>'
    frame = f'<updates deviceID="{ROOM}"><zoneUpdated><zone deviceID="MEMBER"/></zoneUpdated></updates>'
    radio.frames = [frame] * 24 + [RuntimeError("must never be consumed")]
    report = web.post(SAMPLE, json=CONSENT).json()
    assert report["reception"] == "LIMIT" and report["frames"] == 24
    assert report["language"] is report["configuration"] is None
    assert report["playback"] == "STANDBY"
    assert radio.calls == ["client", "/info", "listen", "close", "/supportedURLs", "/now_playing", "/info"]


@pytest.mark.parametrize("part", ["before", "frame", "nested", "language", "after"])
def test_any_identity_mismatch_discards_all_results(web: TestClient, radio: Radio,
                                                   monkeypatch: pytest.MonkeyPatch, part: str) -> None:
    other_info = '<info deviceID="OTHER"/>'
    if part == "before":
        radio.responses["/info"] = other_info
    if part == "language":
        radio.responses["/language"] = '<sysLanguage deviceID="OTHER">2</sysLanguage>'

    async def frames(*_: str) -> AsyncGenerator[str, None]:
        yield f'<updates deviceID="{ROOM}"><err value="2007"/></updates>'
        if part == "frame":
            yield '<updates deviceID="OTHER"/>'
        elif part == "nested":
            yield f'<updates deviceID="{ROOM}"><languageUpdated deviceID="OTHER"/></updates>'
        elif part == "after":
            radio.responses["/info"] = other_info

    monkeypatch.setattr(radio_watch, "listen", frames)
    response = web.post(SAMPLE, json=CONSENT)
    assert response.status_code == 502 and response.json()["detail"]["code"] == "IDENTITY_MISMATCH"
    assert not any(token in response.text for token in ("OTHER", "LIGHTSWITCH", ROOM, PRIVATE))
    if part == "before":
        assert radio.calls == ["client", "/info"]


def test_closed_transport_not_retried_and_quiet_window_not_confused_with_failure(
    web: TestClient, radio: Radio, monkeypatch: pytest.MonkeyPatch,
) -> None:
    radio.frames = [TimeoutError(PRIVATE)]
    response = web.post(SAMPLE, json=CONSENT)
    assert response.status_code == 504 and PRIVATE not in response.text
    assert radio.calls == ["client", "/info", "listen", "close"]
    radio.responses["/language"] = OSError(PRIVATE)
    radio.responses["/now_playing"] = OSError(PRIVATE)

    async def quiet(*_: str) -> AsyncGenerator[str, None]:
        try:
            await asyncio.sleep(10)
            yield "never"
        finally:
            radio.calls.append("cancelled")

    monkeypatch.setattr(radio_watch, "listen", quiet)
    monkeypatch.setattr(watch, "_WINDOW_SECONDS", 0.02)
    report = web.post(SAMPLE, json=CONSENT).json()
    assert "cancelled" in radio.calls
    assert report["reception"] == "WINDOW" and report["hints"] == []
    assert report["language"] is report["playback"] is None


def test_unknown_and_conflicting_states_are_not_guessed(web: TestClient, radio: Radio) -> None:
    radio.responses.update({
        "/info": f'<info deviceID="{ROOM}"><name>first</name><name>other</name></info>',
        "/language": "<sysLanguage>99</sysLanguage>",
        "/soundTouchConfigurationStatus": f'<SoundTouchConfigurationStatus status="{PRIVATE}"/>',
        "/now_playing": (f'<nowPlaying deviceID="{ROOM}" source="STANDBY">'
                         '<playStatus>PLAY_STATE</playStatus></nowPlaying>'),
    })
    radio.frames = [
        f'<updates deviceID="{ROOM}"><nameUpdated/><languageUpdated>2</languageUpdated></updates>',
    ]
    response = web.post(SAMPLE, json=CONSENT)
    assert response.status_code == 200 and PRIVATE not in response.text
    data = response.json()
    assert data["hints"] == ["name", "language"]
    assert all(data[key] is None for key in ("name_changed", "name_differs_from_saved", "language",
                                             "configuration", "playback"))


def test_disconnect_stops_before_follow_up_and_closes_stream(radio: Radio) -> None:
    async def gone() -> bool:
        return True

    radio.frames = [f'<updates deviceID="{ROOM}"><nameUpdated/></updates>']
    with pytest.raises(ValueError, match="STOPPED"):
        asyncio.run(watch.sample(radio, ROOM, None, lambda: radio.listen(ADDRESS, ROOM), gone))
    assert radio.calls == ["/info", "listen", "close"]


def test_bounded_diagnostics_and_rejected_malformed_input(web: TestClient, radio: Radio) -> None:
    body = "".join(f'<err value="{entry.number}" name="{entry.name}"/>' for entry in CATALOG[:40])
    radio.frames = [f'<updates deviceID="{ROOM}">{body}</updates>']
    data = web.post(SAMPLE, json=CONSENT).json()
    assert len(data["messages"]) == 32 and data["unresolved"]
    radio.responses["/language"] = f'<!DOCTYPE test><sysLanguage>{PRIVATE}</sysLanguage>'
    response = web.post(SAMPLE, json=CONSENT)
    assert response.status_code == 502 and PRIVATE not in response.text and "messages" not in response.text
