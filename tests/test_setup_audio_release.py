"""Exercise the real setup adapter against a radio that changes during select."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import RuntimeState, Station
from basswiesn.app.services.setup_rebuild.audio_safety import clear_audio_safety, load_audio_safety
from basswiesn.app.services.setup_rebuild.radio_adapter import RadioSetupAdapter
from test_setup_rebuild_160 import example_server_target

pytestmark = pytest.mark.integration
ID = "AA11BB22CC33"
INFO = (f'<info deviceID="{ID}"><type>SoundTouch 20</type><moduleType>sm2</moduleType>'
        '<variant>spotty</variant><softwareVersion>27.0.6.46330.5043500 epdbuild.test</softwareVersion></info>')


class SetupRadio:
    ip_address, device_id, trigger = "192.0.2.42", ID, "synthetic"
    fault = ""
    volume = 1
    muted = False
    selected = ""
    settled = False
    standby = False
    reads = 0

    def __init__(self) -> None:
        self.writes: list[str] = []

    async def get_xml(self, path: str) -> str:
        fault = self.fault if self.settled else ""
        if path == "/info":
            return INFO.replace(ID, "OTHER") if fault == "identity" else INFO
        if path == "/getZone":
            if self.fault == "group_before" or fault == "group":
                return '<zone master="OTHER"><member>OTHER</member></zone>'
            return "<zone/>"
        if path == "/standby":
            self.writes.append("standby")
            self.standby = fault != "ignored_standby"
            if fault == "late_jump":
                self.volume = 42
            return "<ok/>"
        if path == "/volume":
            if self.fault == "target_only":
                return '<volume><targetvolume>1</targetvolume><muteenabled>true</muteenabled></volume>'
            actual = f"<actualvolume>{self.volume}</actualvolume>"
            mute = f"<muteenabled>{str(self.muted).lower()}</muteenabled>"
            if fault == "missing_mute":
                mute = ""
            if fault == "wrong_volume_id":
                return f'<volume deviceID="OTHER">{actual}{mute}</volume>'
            if fault == "target_changed" or (self.fault == "late_target" and self.standby):
                actual += "<targetvolume>42</targetvolume>"
            return f'<volume deviceID="{ID}">{actual}{mute}</volume>'
        assert path == "/now_playing"
        if self.standby:
            return '<nowPlaying source="STANDBY"><ContentItem source="STANDBY"/></nowPlaying>'
        self.reads += 1
        if fault == "aux":
            return '<nowPlaying source="AUX"><playStatus>STOP_STATE</playStatus></nowPlaying>'
        status = "STOP_STATE" if fault == "stopped" else "PLAY_STATE"
        if self.reads == 1 and fault in {"buffer", "buffer_jump"}:
            status = "BUFFERING_STATE"
        item = self.selected.replace("location=", 'location="wrong" original=') if fault == "station" else self.selected
        return (f'<nowPlaying deviceID="{ID}" source="LOCAL_INTERNET_RADIO">'
                f'{item}<playStatus>{status}</playStatus></nowPlaying>')

    async def post_xml(self, path: str, body: str) -> str:
        if path == "/select":
            self.selected = body
            self.writes.append("select")
            if self.fault == "immediate_jump":
                self.volume = 42
        elif path == "/volume":
            assert body == "<volume>1</volume>"
            self.volume = 1
            self.writes.append("level")
        else:
            assert path == "/key"
            if 'state="press"' in body:
                if ">MUTE</key>" in body:
                    self.writes.append("release" if self.muted else "mute")
                    self.muted = not self.muted
                    if not self.muted and self.fault == "lost_ack":
                        raise TimeoutError("response lost")
                else:
                    assert ">STOP</key>" in body
                    self.writes.append("stop")
        return "<ok/>"

    async def advance(self, seconds: float) -> None:
        if self.selected and not self.settled:
            self.settled = True
            if self.fault == "jump":
                self.volume = 42
            elif self.fault == "mute_lost":
                self.muted = False
        elif self.fault == "buffer_jump":
            self.volume = 42


@pytest.fixture
def setup_audio(monkeypatch, tmp_path):
    adapter = RadioSetupAdapter()
    radio = SetupRadio()
    row = SimpleNamespace(device_id=ID, ip_address=radio.ip_address, expected_model="SoundTouch 20",
                          evidence_json="{}", backup_path=str(tmp_path))
    monkeypatch.setattr(adapter, "_client", lambda _: radio)
    monkeypatch.setattr(asyncio, "sleep", radio.advance)
    with app_db.SessionLocal() as db:
        clear_audio_safety(db, ID, "verified during a previous job")
    return adapter, radio, row


def test_setup_select_uses_one_station_even_if_a_lab_entry_has_the_same_name(setup_audio):
    adapter, radio, row = setup_audio
    with app_db.SessionLocal() as db:
        db.add_all([
            Station(name="Shared", stream_url="https://lab.invalid/live", lab_only=True,
                    image_url="https://lab.invalid/cover"),
            Station(name="Shared", stream_url="https://public.invalid/live",
                    image_url="https://public.invalid/cover"),
        ])
        db.commit()
    result = asyncio.run(adapter.playback_test(row, example_server_target()))
    assert result["station"] == "Shared"
    assert "https://public.invalid/cover" in radio.selected
    assert "lab.invalid" not in radio.selected


def test_two_setup_audio_checks_do_not_duplicate_the_private_probe_station(setup_audio):
    adapter, radio, row = setup_audio
    for _ in range(2):
        radio.standby = False
        result = asyncio.run(adapter.playback_test(row, example_server_target()))
        assert result["playback_ready"] is True
    with app_db.SessionLocal() as db:
        assert db.query(Station).filter_by(lab_only=True, internal=True, purpose="setup_playback").count() == 1


@pytest.mark.parametrize("fault", [
    "jump", "immediate_jump", "target_only", "target_changed", "missing_mute", "mute_lost",
    "identity", "wrong_volume_id", "group", "group_before", "aux", "station", "stopped", "buffer_jump",
])
def test_audio_drift_never_releases_and_overrides_a_previous_clearance(setup_audio, fault):
    adapter, radio, row = setup_audio
    radio.fault = fault
    with pytest.raises(RuntimeError, match="VOLUME_SAFETY_LOCK"):
        asyncio.run(adapter.playback_test(row, example_server_target()))
    assert "release" not in radio.writes
    if fault in {"target_only", "group_before"}:
        assert not radio.writes
    if fault in {"identity", "group"}:
        assert radio.writes == ["mute", "select"]
    if fault in {"jump", "immediate_jump"}:
        assert radio.standby and radio.volume == 1
    assert json.loads(row.evidence_json)["audio_test_locked"]
    with app_db.SessionLocal() as db:
        assert load_audio_safety(db, ID).locked
    before = list(radio.writes)
    row.evidence_json = "{}"
    with pytest.raises(RuntimeError, match="VOLUME_SAFETY_LOCK"):
        asyncio.run(adapter.playback_test(row, example_server_target()))
    assert radio.writes == before


@pytest.mark.parametrize("fault", ["lost_ack", "ignored_standby", "late_jump", "late_target"])
def test_audio_after_release_uncertain_results_never_repeat_the_toggle(setup_audio, fault):
    adapter, radio, row = setup_audio
    radio.fault = fault
    with pytest.raises(RuntimeError, match="VOLUME_SAFETY_LOCK"):
        asyncio.run(adapter.playback_test(row, example_server_target()))
    assert radio.writes.count("release") == 1
    assert radio.writes.count("standby") == 1
    assert radio.volume == 1
    with app_db.SessionLocal() as db:
        assert load_audio_safety(db, ID).locked


@pytest.mark.parametrize("muted", [True, False])
def test_audio_release_requires_matching_playback_and_preserves_existing_mute(setup_audio, muted):
    adapter, radio, row = setup_audio
    radio.muted = muted
    radio.volume = 20
    radio.fault = "buffer"
    result = asyncio.run(adapter.playback_test(row, example_server_target()))
    assert result["volume_verified"] == 1 and result["playback_ready"]
    assert result["audible_at_volume_one"] is None
    assert result["unmuted_at_volume_one"] is not muted
    assert radio.reads >= 2 and radio.writes.count("select") == 1
    assert radio.muted == muted and radio.standby and radio.volume == 1
    assert radio.writes.count("release") == (0 if muted else 1)
    with app_db.SessionLocal() as db:
        assert not load_audio_safety(db, ID).locked


def test_coordinator_lock_replaces_a_previous_clearance_even_if_adapter_stops_early(setup_sessions):
    from test_setup_rebuild_160 import RecordingAdapter, _device

    from basswiesn.app.services.setup_rebuild.coordinator import SetupCoordinator

    class AbortedAdapter(RecordingAdapter):
        async def playback_test(self, row, target):
            raise RuntimeError("VOLUME_SAFETY_LOCK: late volume change")

    coordinator = SetupCoordinator(adapter=AbortedAdapter(), session_factory=setup_sessions)
    with setup_sessions() as db:
        db.add(_device(device_id=ID))
        clear_audio_safety(db, ID, "verified during a previous job")
        started = coordinator.start(
            db, device_ids=[ID], target=example_server_target(),
            options={"ssh_required": False, "pair_account": False,
                     "playback_test": True, "presentation_mode": "normal"},
        )
    result = asyncio.run(coordinator.execute(started["job_id"]))
    assert result["status"] == "failed"
    assert result["devices"][0]["evidence"]["audio_test_locked"]
    with setup_sessions() as db:
        assert load_audio_safety(db, ID).locked


@pytest.mark.parametrize("broken", [
    '{}', '{"locked":null}', '{"locked":0}', '{"locked":""}', '{"locked":[]}',
    '{"locked":false}', '{"locked":true,"locked":false}',
])
def test_malformed_clearance_requires_explicit_verified_recovery(setup_audio, broken):
    adapter, radio, row = setup_audio
    with app_db.SessionLocal() as db:
        db.query(RuntimeState).filter_by(key=f"device:{ID}:audio_safety").one().value = broken
        db.commit()
        assert load_audio_safety(db, ID).locked
    with pytest.raises(RuntimeError, match="VOLUME_SAFETY_LOCK"):
        asyncio.run(adapter.playback_test(row, example_server_target()))
    assert not radio.writes
    radio.fault = "late_target"
    radio.muted = True
    with pytest.raises(RuntimeError, match="VOLUME_SAFETY_LOCK"):
        asyncio.run(adapter.verify_audio_safety(row))
    assert "release" not in radio.writes
    with app_db.SessionLocal() as db:
        assert load_audio_safety(db, ID).locked
    radio.fault = ""
    result = asyncio.run(adapter.verify_audio_safety(row))
    assert result["audio_safety"]["locked"] is False
    with app_db.SessionLocal() as db:
        assert not load_audio_safety(db, ID).locked
