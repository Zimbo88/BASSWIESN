"""Use the web router and a stateful fake radio, including cross-request races."""
import httpx
import pytest
from fastapi.testclient import TestClient

from basswiesn.app.main import create_web_app
from basswiesn.app.models import Setting
from basswiesn.app.routers import smart_lab
from test_maintenance_reboot_safety import ID, now, volume
from test_station_playback_safety import rig as rig

pytestmark = pytest.mark.integration
BASE = "/api/lab/smart/"
PROFILE = BASE + ID + "/profile"
RECALL = BASE + ID + "/recall"
CONSENT = {"confirm": True}


@pytest.fixture
def radio(rig, monkeypatch):
    rig.db.add(Setting(key="ui_mode", value="lab"))
    rig.db.commit()
    routes = ["selectLastSource", "selectLastSoundTouchSource", "selectLastWiFiSource",
              "soundTouchConfigurationStatus", "clockDisplay", "DSPMonoStereo", "recents", "powerManagement"]
    rig.raw.update({
        "/supportedURLs": f'<supportedURLs deviceID="{ID}">' +
                          "".join(f'<URL location="/{url}"/>' for url in routes) + '</supportedURLs>',
        "/capabilities": f'<capabilities deviceID="{ID}"><clockDisplay>true</clockDisplay>'
                         '<dspCapabilities><dspMonoStereo available="false"/></dspCapabilities></capabilities>',
        "/clockDisplay": '<clockDisplay><clockConfig userEnable="true" brightnessLevel="0"/></clockDisplay>',
        "/soundTouchConfigurationStatus": '<SoundTouchConfigurationStatus status="SOUNDTOUCH_CONFIGURED"/>',
        "/recents": f'<recents><recent deviceID="{ID}" utcTime="12345"><contentItem source="LOCAL_INTERNET_RADIO" '
                    f'location="{rig.station.stream_url}"><itemName>Example</itemName></contentItem></recent></recents>',
    })
    monkeypatch.setattr(smart_lab, "SoundTouchClient", rig.factory)
    with TestClient(create_web_app(background_tasks=False)) as web:
        rig.web = web
        yield rig


def _read(radio):
    response = radio.web.post(PROFILE, json=CONSENT)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert "location" not in response.text and ID not in response.text
    return response.json()


def test_profile_reads_supported_values_no_unguarded_actions(radio):
    data = _read(radio)
    assert data["clock_enabled"] and data["brightness"] == 0
    assert data["configuration"] == "SOUNDTOUCH_CONFIGURED" and data["mono"] == "NOT_AVAILABLE"
    assert data["advertised_returns"] == ["wifi", "soundtouch", "general"]
    assert data["recall"]["name"] == "Example"
    assert radio.reads == ["/info", "/supportedURLs", "/capabilities", "/soundTouchConfigurationStatus",
                           "/clockDisplay", "/recents", "/info"]
    assert not radio.posts


@pytest.mark.parametrize("value,expected", [("true", "MONO"), ("false", "STEREO"), ("1", "UNKNOWN")])
def test_explicit_mono_support_required(radio, value, expected):
    radio.raw["/capabilities"] = radio.raw["/capabilities"].replace("false", "true")
    radio.raw["/DSPMonoStereo"] = f'<DSPMonoStereo deviceID="{ID}"><mono enable="{value}"/></DSPMonoStereo>'
    assert _read(radio)["mono"] == expected
    assert not radio.posts


@pytest.mark.parametrize("stamp,offer", [("12344", True), ("12345", False), ("12346", False), ("", False)])
def test_latest_selection_cannot_skip_a_newer_unknown_source(radio, stamp, offer):
    row = f'<recent deviceID="{ID}" utcTime="{stamp}"><contentItem source="AUX"/></recent>'
    radio.raw["/recents"] = radio.raw["/recents"].replace("</recents>", row + "</recents>")
    assert bool(_read(radio)["recall"]) is offer
    assert not radio.posts


@pytest.mark.parametrize("change", ["device", "room", "mode", "invalid", "consent"])
def test_invalid_requests_do_not_authorize_radio(radio, change):
    body = CONSENT
    if change == "mode":
        radio.db.query(Setting).filter_by(key="ui_mode").update({"value": "easy"})
        radio.db.commit()
    elif change == "device":
        radio.raw["/clockDisplay"] = '<clockDisplay deviceID="OTHER"/>'
    elif change == "room":
        radio.raw["/recents"] = radio.raw["/recents"].replace(ID, "OTHER")
    else:
        body = {"confirm": False if change == "consent" else "yes"}
    assert radio.web.post(PROFILE, json=body).status_code in {409, 422}
    if change not in {"device", "room"}:
        assert not radio.constructed
    assert not radio.posts


@pytest.mark.parametrize("change", ["valid", "quiet", "busy", "revision", "radio", "volume", "cancel", "account"])
def test_recall_requires_matching_prior_choice_and_standby(radio, change):
    recall = _read(radio)["recall"]
    body = {"confirm": change != "cancel", "station_id": recall["station_id"],
            "revision": recall["revision"], "ceiling": 1}
    if change == "quiet":
        radio.raw["/volume"] = volume(0)
    if change == "volume":
        body["ceiling"] = 2
    if change == "busy":
        radio.raw["/now_playing"] = now("AIRPLAY", "PLAY_STATE")
    if change == "account":
        radio.raw["/recents"] = radio.raw["/recents"].replace("<contentItem ", '<contentItem sourceAccount="other" ')
    if change == "radio":
        radio.raw["/recents"] = radio.raw["/recents"].replace("12345", "12346")
    if change == "revision":
        radio.station.stream_url = "https://example.invalid/replaced.mp3"
        radio.db.commit()
    result = radio.web.post(RECALL, json=body)
    assert result.status_code in {409, 422} and not radio.posts
    if change in {"valid", "quiet"}:
        fault = result.json()["detail"]
        assert fault["code"] == "STATION_CEILING_WAKE_UNSAFE"
        assert fault["effective_ceiling"] == (0 if change == "quiet" else 1)
        assert fault["status"] == "BLOCKED" and not fault["verified"]
        assert radio.reads.count("/recents") >= 2


@pytest.fixture
def simulated_muted_wake(monkeypatch):
    # Keep exercising post-dispatch faults on a simulated receiver that
    # preserves mute across wake. No shipping profile offers this guarantee.
    from basswiesn.app.services import station_playback
    monkeypatch.setattr(station_playback, "unsafe_ceiling_wake", lambda source, ceiling: False)


@pytest.mark.parametrize("when", ["after_level", "before_select", "after_select"])
def test_failed_recall_read_never_authorizes_more_writes(radio, when, simulated_muted_wake):
    preview = _read(radio)["recall"]
    sent = []

    def observe(path):
        if not radio.posts or sent:
            return
        last, command = radio.posts[-1]
        if ((when == "after_level" and last == "/volume" and path == "/recents")
                or (when == "before_select" and last == "/key" and 'state="release"' in command
                    and path == "/recents")
                or (when == "after_select" and last == "/select" and path == "/info")):
            sent.extend(radio.posts)
            raise httpx.HTTPStatusError("read failed", request=httpx.Request("GET", "http://example.invalid"+path),
                                        response=httpx.Response(404))

    radio.after_read = observe
    response = radio.web.post(RECALL, json={"confirm": True, "station_id": preview["station_id"],
                                            "revision": preview["revision"], "ceiling": 1})
    assert sent and response.status_code == 502
    assert response.json()["detail"]["reconciliation_required"] is True
    assert radio.posts == sent
    if when == "after_level":
        assert [p for p, _ in sent] == ["/volume"]


def test_rejected_recall_does_not_stop_a_new_phone_session(radio, simulated_muted_wake):
    preview = _read(radio)["recall"]

    def reject_selection():
        if radio.posts[-1][0] == "/select":
            radio.raw["/now_playing"] = now("AIRPLAY", "PLAY_STATE")
            httpx.Response(500, request=httpx.Request("POST", "http://example.invalid/select")).raise_for_status()

    radio.after_write = reject_selection
    result = radio.web.post(RECALL, json={"confirm": True, "station_id": preview["station_id"],
                                          "revision": preview["revision"], "ceiling": 1})
    assert result.status_code == 502 and result.json()["detail"]["status"] == "DIVERGED"
    assert radio.posts[-1][0] == "/select"
    assert radio.raw["/now_playing"] == now("AIRPLAY", "PLAY_STATE")


def test_private_import_routes_never_contact_radio_or_echo_raw_input(radio):
    battery = radio.web.post(BASE+"diagnostics", json={"xml":
        '<criticalErrorUpdate><criticalError type="ERROR_AMP_FAULT" desc="secret"/></criticalErrorUpdate>'})
    assert battery.json()["codes"] == ["ERROR_AMP_FAULT"] and "secret" not in battery.text
    timeline = radio.web.post(BASE+"timeline", json={"text": '<connectionStateUpdated state="NETWORK_WIFI_CONNECTED"/>'})
    assert timeline.status_code == 200 and not timeline.json()["group_sync_verified"]
    for path in ["timeline", "diagnostics"]:
        response = radio.web.post(BASE+path, json={"private": "secret"})
        assert response.status_code == 422 and "secret" not in response.text
    assert not radio.constructed
