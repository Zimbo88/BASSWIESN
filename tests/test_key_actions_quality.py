"""Transactions at the boundary between a durable intent and a radio command."""

from typing import Any

import pytest

from basswiesn.app.models import DeviceActionJournal
from basswiesn.app.services.playback_safety_gate import load_playback_safety_gate
from test_key_action_safety import ID, keys as keys, run, volume

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("unavailable", [False, True])
def test_lost_release_never_replays_even_when_stop_is_visible(keys: Any, unavailable: bool) -> None:
    def lose_release(path: str) -> None:
        if 'state="release"' in keys.writes[-1][1]:
            if unavailable:
                keys.fail_read = "/info"
            raise TimeoutError("release acknowledgement lost")

    keys.after_write = lose_release
    failure = run(keys, "STOP")["detail"]
    assert failure["status"] == "DIVERGED"
    assert failure["code"] == "KEY_OUTCOME_UNKNOWN"
    assert failure["reconciliation_required"] and not failure["verified"]
    if unavailable:
        assert failure["readback_unavailable"] and "last_observation" not in failure
    else:
        assert failure["last_observation"]["play_status"] == "STOP_STATE"
    assert len(keys.writes) == 2
    assert not keys.db.query(DeviceActionJournal).filter_by(phase="KEY_COMPLETED").count()


@pytest.mark.parametrize("key,safe_volume", [("STOP", None), ("POWER", None), ("PRESET_1", 1)])
def test_manual_change_after_intent_blocks_key_standby_and_volume(
    keys: Any,
    monkeypatch: pytest.MonkeyPatch,
    key: str,
    safe_volume: int | None,
) -> None:
    keys.raw["/volume"] = volume(4)
    persist = keys.db.commit

    def change_after_intent() -> None:
        persist()
        if keys.db.query(DeviceActionJournal).filter_by(phase="KEY_WRITE_INTENT").count():
            keys.raw["/volume"] = volume(3)

    monkeypatch.setattr(keys.db, "commit", change_after_intent)
    failure = run(keys, key, safe_volume=safe_volume)["detail"]
    assert failure["status"] == "BLOCKED"
    assert failure["code"] == "WRITE_PRECONDITION_FAILED"
    assert not failure["reconciliation_required"]
    assert not keys.writes
    assert keys.raw["/volume"] == volume(3)


def test_changed_station_during_final_unmute_never_commits_or_reselects(keys: Any) -> None:
    def switch_source(path: str) -> None:
        if path == "/key" and ">MUTE<" in keys.writes[-1][1] and len(keys.writes) == 6:
            keys.raw["/now_playing"] = keys.raw["/now_playing"].replace("live.mp3", "other.mp3")

    keys.after_write = switch_source
    failure = run(keys, "PRESET_1", safe_volume=1)["detail"]
    assert failure["status"] == "DIVERGED" and failure["reconciliation_required"]
    assert not failure["select_fallback"]["used"]
    assert len(keys.writes) == 6
    assert load_playback_safety_gate(keys.db, ID)["state"] == "FAILED"
    assert not keys.db.query(DeviceActionJournal).filter_by(phase="KEY_COMPLETED").count()
