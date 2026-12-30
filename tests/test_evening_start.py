"""A ceiling is not a request to turn the room up. No real radios."""
import pytest

from basswiesn.app.models import ConfigBackup, Setting
from basswiesn.app.services import key_actions
from basswiesn.app.services.playback_safety_gate import load_playback_safety_gate
from basswiesn.app.services.setup_rebuild.audio_safety import load_audio_safety
from test_key_action_safety import ITEM, keys as keys, run as key
from test_maintenance_reboot_safety import ID, now, volume
from test_station_playback_safety import rig as rig, run as station

pytestmark = [pytest.mark.integration, pytest.mark.release]


def lab(radio):
    radio.db.add(Setting(key="ui_mode", value="lab"))
    radio.db.commit()


@pytest.mark.parametrize("initial", [volume(1), volume(17), volume(1, "true")])
def test_standby_wake_blocked_before_evening_limit_or_provider_hold(keys, initial):
    keys.device.safe_mode = "always"
    lab(keys)
    keys.raw["/now_playing"] = now()
    keys.raw["/volume"] = initial
    result = key(keys, "PRESET_1", safe_volume={"ceiling": 1})
    assert result["detail"]["status"] == "BLOCKED"
    assert not keys.writes and keys.raw["/volume"] == initial
    assert not load_playback_safety_gate(keys.db, ID)


@pytest.mark.parametrize("initial,maximum", [(0, 3), (2, 5), (5, 5), (12, 3), (8, 0)])
def test_station_limit_uses_locked_start_not_browser_volume(rig, initial, maximum):
    lab(rig)
    rig.raw["/now_playing"] = now("AUX", "STOP_STATE")
    rig.raw["/volume"] = volume(initial)
    result = station(rig, safe_volume={"ceiling": maximum})
    assert result.get("verified") is True
    assert result["volume_ceiling"] == maximum
    assert result["confirmed_volume"] == min(initial, maximum)
    expected = [f"<volume>{maximum}</volume>"] if initial > maximum else []
    assert [body for path, body in rig.posts if path == "/volume"] == expected
    assert sum(path == "/select" for path, _ in rig.posts) == 1


@pytest.mark.parametrize("initial,maximum", [(volume(1, "true"), 1), (volume(17), 5), (volume(0), 0)])
def test_standby_selection_cannot_guarantee_a_ceiling_even_when_muted(rig, initial, maximum):
    lab(rig)
    rig.raw["/volume"] = initial
    result = station(rig, safe_volume={"ceiling": maximum})
    assert result["status_code"] == 409
    fault = result["detail"]
    assert fault["code"] == "STATION_CEILING_WAKE_UNSAFE"
    assert fault["status"] == "BLOCKED" and not fault["reconciliation_required"]
    assert fault["confirmed_volume"] is None and fault["volume_ceiling"] == maximum
    assert rig.raw["/volume"] == initial and not rig.posts
    assert not rig.db.query(ConfigBackup).count()
    assert not load_playback_safety_gate(rig.db, ID)
    assert not load_audio_safety(rig.db, ID).locked


@pytest.mark.parametrize("maximum,observed", [(1, 10), (5, 2)])
def test_unmuted_activation_cannot_be_certified_by_later_reduction(rig, maximum, observed):
    lab(rig)
    rig.raw["/now_playing"] = now("AUX", "STOP_STATE")
    rig.raw["/volume"] = volume(1, "true")

    def restore_level():
        if rig.posts[-1][0] == "/select":
            rig.raw["/volume"] = volume(observed)

    rig.after_write = restore_level
    result = station(rig, safe_volume={"ceiling": maximum})
    assert result["status_code"] == 502
    fault = result["detail"]
    assert fault["code"] == "STATION_CEILING_EXCEEDED"
    assert fault["status"] == "DIVERGED" and fault["reconciliation_required"]
    assert not fault["verified"] and not fault["automatic_retry"]
    assert fault["confirmed_volume"] is None and fault["effective_ceiling"] == 1
    assert fault["unmuted_volume_observed"] == observed
    assert [path for path, _ in rig.posts] == ["/select", "/volume", "/key", "/key"]
    assert rig.raw["/volume"] == volume(1, "true")
    assert load_playback_safety_gate(rig.db, ID)["state"] == "FAILED"
    assert load_audio_safety(rig.db, ID).locked


@pytest.mark.parametrize("strict", [False, True])
def test_muted_overshoot_or_exact_start_still_normalizes(rig, strict):
    lab(rig)
    if strict:
        rig.raw["/now_playing"] = now("AUX", "STOP_STATE")

    def restore_level():
        if rig.posts[-1][0] == "/select":
            rig.raw["/volume"] = volume(10, "true" if strict else "false")

    rig.after_write = restore_level
    result = station(rig, safe_volume={"ceiling": 1} if strict else 1)
    assert result["verified"] and result["confirmed_volume"] == 1
    assert result["smart_volume"]["activation"] == 10
    assert result["smart_volume"]["activation_muted"] is strict
    assert rig.raw["/volume"] == volume(1)


@pytest.mark.parametrize("initial", [1, 25])
def test_preset_keeps_quiet_level_or_reduces_before_start(keys, initial):
    lab(keys)
    keys.raw["/volume"] = volume(initial)
    result = key(keys, "PRESET_1", safe_volume={"ceiling": 5 if initial == 1 else 1})
    assert result.get("verified") is True
    assert result["confirmed_volume"] == 1
    assert result["readback"]["volume"] == 1 and result["readback"]["muted"] is False
    assert [x for x in keys.writes if x[0] == "/volume"] == (
        [] if initial == 1 else [("/volume", "<volume>1</volume>")])
    assert all(keys.durable) and all(keys.owned)


@pytest.mark.parametrize("maximum", [0, 1, 5])
def test_preset_ceiling_does_not_wake_even_with_a_ready_source(keys, maximum):
    lab(keys)
    keys.raw["/now_playing"] = now()
    fault = key(keys, "PRESET_1", safe_volume={"ceiling": maximum})
    assert fault["status_code"] == 409
    assert fault["detail"]["code"] == "KEY_CEILING_WAKE_UNSAFE"
    assert not fault["detail"]["reconciliation_required"]
    assert not keys.writes and not load_playback_safety_gate(keys.db, ID)
    assert not keys.db.query(ConfigBackup).count()


@pytest.mark.parametrize("jump", [2, 10, 30])
def test_preset_ceiling_records_unmuted_jump_even_if_corrected(keys, jump):
    lab(keys)

    def normalized(path):
        if path == "/key" and ">PRESET_1<" in keys.writes[-1][1]:
            keys.raw["/volume"] = volume(jump, "false")

    keys.after_write = normalized
    # A ceiling of 5 must also preserve a quieter initial level of 1.
    result = key(keys, "PRESET_1", safe_volume={"ceiling": 5})
    assert result["status_code"] == 502
    fault = result["detail"]
    assert fault["code"] == "KEY_CEILING_EXCEEDED"
    assert fault["unmuted_volume_observed"] == jump and fault["effective_ceiling"] == 1
    assert not fault["verified"] and fault["reconciliation_required"]
    assert load_playback_safety_gate(keys.db, ID)["state"] == "FAILED"
    assert keys.raw["/volume"] == volume(1, "true")
    assert sum(">PRESET_1<" in body for _, body in keys.writes) == 2


@pytest.mark.parametrize("value", [{"ceiling": -1}, {"ceiling": 6}, {"ceiling": True}, {"ceiling": "2"},
                                   {"ceiling": 2, "value": 2}, {}])
def test_bad_limit_stops_before_transport(rig, value):
    lab(rig)
    assert station(rig, safe_volume=value)["status_code"] == 400
    assert rig.constructed == 0


def test_ceiling_requires_lab_and_unambiguous_operation(keys):
    assert key(keys, "PRESET_1", safe_volume={"ceiling": 1})["status_code"] == 409
    lab(keys)
    assert key(keys, "VOLUME_UP", safe_volume={"ceiling": 1})["status_code"] == 400
    assert keys.constructed == 0


def test_no_raise_after_selection_if_firmware_or_user_chose_lower(rig):
    lab(rig)
    rig.raw["/now_playing"] = now("AUX", "STOP_STATE")
    def lower():
        if rig.posts[-1][0] == "/select":
            rig.raw["/volume"] = volume(1, "true")
    rig.after_write = lower
    failed = station(rig, safe_volume={"ceiling": 4})
    assert failed["detail"]["status"] == "DIVERGED"
    assert failed["detail"]["automatic_retry"] is False
    assert [body for path, body in rig.posts if path == "/volume"] == ["<volume>4</volume>"]
    assert rig.raw["/volume"] == volume(1, "true")


def test_no_raise_after_preset_if_level_drops(keys):
    lab(keys)
    def lower(path):
        if path == "/key" and ">PRESET_1<" in keys.writes[-1][1]:
            keys.raw["/volume"] = volume(0, "true")
    keys.after_write = lower
    failed = key(keys, "PRESET_1", safe_volume={"ceiling": 5})
    assert failed["detail"]["status"] == "DIVERGED"
    assert not any(path == "/volume" for path, _ in keys.writes)
    assert keys.raw["/volume"] == volume(0, "true")


def test_legacy_exact_request_is_still_exact(rig):
    rig.raw["/volume"] = volume(1)
    result = station(rig, safe_volume=4)
    assert result["verified"] and result["confirmed_volume"] == 4
    assert rig.posts[0] == ("/volume", "<volume>4</volume>")


@pytest.mark.parametrize("operation", ["preset", "station"])
@pytest.mark.parametrize("change", ["volume", "zone", "pending"])
def test_last_source_read_cannot_hide_a_quieter_room_or_a_join(request, operation, change):
    radio = request.getfixturevalue("keys" if operation == "preset" else "rig")
    lab(radio)
    if operation == "station":
        radio.raw["/now_playing"] = now("AUX", "STOP_STATE")
    radio.raw["/volume"] = volume(20)
    reads = 0

    def change_at_dispatch(path):
        nonlocal reads
        if path != "/sources":
            return
        reads += 1
        if reads == 4:  # START, backed-up state, pre-intent, then dispatch after the journal commit
            if change == "zone":
                radio.raw["/getZone"] = '<zone master="ANOTHER"><member>OTHER</member></zone>'
            elif change == "volume":
                radio.raw["/volume"] = volume(0)
            else:
                radio.raw["/volume"] = volume(20).replace("<volume>", "<volume><targetvolume>0</targetvolume>")

    radio.after_read = change_at_dispatch
    result = (key(radio, "PRESET_1", safe_volume={"ceiling": 4}) if operation == "preset"
              else station(radio, safe_volume={"ceiling": 4}))
    assert reads >= 4
    assert not (radio.writes if operation == "preset" else radio.posts)
    assert result["detail"]["status"] == "BLOCKED"


@pytest.mark.parametrize("target", ["16", "4.0", "0", "?", "", "4</targetvolume><targetvolume>4"])
def test_pending_volume_or_unclear_target_cannot_authorize_audio(rig, target):
    lab(rig)
    rig.raw["/volume"] = volume(4).replace("<volume>", f"<volume><targetvolume>{target}</targetvolume>")
    result = station(rig, safe_volume={"ceiling": 4})
    assert not rig.posts
    assert result["detail"]["status"] == "BLOCKED"


@pytest.mark.parametrize("item", [
    "", ITEM + ITEM, ITEM.replace(' location="http://example.invalid/live.mp3"', ""),
    ITEM.replace('sourceAccount=""', 'sourceAccount="another"'),
    ITEM.replace('source="LOCAL_INTERNET_RADIO"', 'source="AUX"'),
])
def test_limit_requires_one_identifiable_local_station_before_any_writes(keys, item):
    lab(keys)
    keys.raw["/volume"] = volume(12)
    keys.raw["/presets"] = f'<presets><preset id="1">{item}</preset></presets>'
    fault = key(keys, "PRESET_1", safe_volume={"ceiling": 1})["detail"]
    assert fault["status"] == "BLOCKED" and not keys.writes
    assert not load_playback_safety_gate(keys.db, ID)


@pytest.mark.parametrize("initial,read_number", [(12, 3), (1, 3), (1, 4)])
def test_new_lower_level_cancels_both_reduction_and_mute_before_dispatch(keys, initial, read_number):
    lab(keys)
    keys.raw["/volume"] = volume(initial)
    reads = 0

    def quieter(path):
        nonlocal reads
        if path == "/sources":
            reads += 1
            if reads == read_number:  # After backup or after the write intent
                keys.raw["/volume"] = volume(0)

    keys.after_read = quieter
    fault = key(keys, "PRESET_1", safe_volume={"ceiling": 1})["detail"]
    assert fault["status"] == "BLOCKED" and not fault["reconciliation_required"]
    assert fault["backup_ref"] and keys.raw["/volume"] == volume(0)
    assert not keys.writes


@pytest.mark.parametrize("read_fails", [False, True])
def test_lost_reduction_reply_never_retries_or_goes_on_to_preset(keys, read_fails):
    lab(keys)
    keys.raw["/volume"] = volume(12)
    keys.fail_write = "/volume"
    if read_fails:
        keys.after_write = lambda path: setattr(keys, "fail_read", "/volume")
    fault = key(keys, "PRESET_1", safe_volume={"ceiling": 1})["detail"]
    assert fault["status"] == "DIVERGED" and fault["reconciliation_required"]
    assert not fault["automatic_retry"] and "do-not-copy" not in str(fault)
    assert keys.writes == [("/volume", "<volume>1</volume>")]
    assert keys.raw["/volume"] == volume(1) and all(keys.durable)
    if read_fails:
        assert fault["readback_unavailable"] and "last_observation" not in fault
    else:
        assert fault["last_observation"]["volume"] == 1


@pytest.mark.parametrize("mutation", ["no_mute", "quieter", "changed_slot", "unmute_drift"])
def test_mute_ack_does_not_authorize_wrong_volume_or_changed_preset(keys, mutation):
    lab(keys)
    toggles = 0

    def firmware(path):
        nonlocal toggles
        body = keys.writes[-1][1]
        if path != "/key" or 'state="press"' not in body or ">MUTE<" not in body:
            return
        toggles += 1
        if mutation == "changed_slot":
            keys.raw["/presets"] = keys.raw["/presets"].replace("live.mp3", "other.mp3")
        elif mutation == "no_mute":
            keys.raw["/volume"] = volume(1)
        elif mutation == "quieter":
            keys.raw["/volume"] = volume(0, "true")
        elif toggles == 2:
            keys.raw["/volume"] = volume(7)

    keys.after_write = firmware
    fault = key(keys, "PRESET_1", safe_volume={"ceiling": 3})["detail"]
    assert fault["status"] == "DIVERGED" and not fault["verified"]
    assert load_playback_safety_gate(keys.db, ID)["state"] == "FAILED"
    assert all(path == "/key" for path, _ in keys.writes)
    assert toggles == (2 if mutation == "unmute_drift" else 1)
    presets = [body for _, body in keys.writes if ">PRESET_1<" in body]
    assert len(presets) == (2 if mutation == "unmute_drift" else 0)


@pytest.mark.parametrize("transition", ["quieter", "unmuted", "invalid_source"])
def test_limit_change_during_buffering_blocks_unmute_and_fallback(keys, monkeypatch, transition):
    lab(keys)
    monkeypatch.setattr(key_actions, "SOURCE_RESULT_ATTEMPTS", 2)
    status = "INVALID_SOURCE" if transition == "invalid_source" else "BUFFERING_STATE"

    def started(path):
        if path == "/key" and ">PRESET_1<" in keys.writes[-1][1]:
            keys.raw["/now_playing"] = now("LOCAL_INTERNET_RADIO", status)

    def changed_after_read(path):
        # The receiver changes after returning its safe, muted sample. The
        # observation loop must catch this before either fallback or release.
        if path == "/volume" and keys.writes and ">PRESET_1<" in keys.writes[-1][1]:
            keys.raw["/volume"] = volume(1) if transition == "unmuted" else volume(0, "true")
            if transition != "invalid_source":
                keys.raw["/now_playing"] = now("LOCAL_INTERNET_RADIO", "PLAY_STATE")

    keys.after_write, keys.after_read = started, changed_after_read
    fault = key(keys, "PRESET_1", safe_volume={"ceiling": 3})["detail"]
    assert fault["status"] == "DIVERGED" and not fault["select_fallback"]["used"]
    assert not fault["automatic_retry"] and fault["reconciliation_required"]
    assert load_playback_safety_gate(keys.db, ID)["state"] == "FAILED"
    assert len(keys.writes) == 4  # One mute pair and one preset pair only.
    assert all(path == "/key" for path, _ in keys.writes)
