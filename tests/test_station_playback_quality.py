"""Device-free characterization of the station transaction's dispatch boundaries."""
import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from sqlalchemy.orm import Session

from basswiesn.app.models import Device, DeviceActionJournal
from basswiesn.app.services import station_playback as playback
from basswiesn.app.services.action_journal import record_action
from basswiesn.app.services.playback_safety_gate import load_playback_safety_gate
from test_maintenance_reboot_safety import ID, volume as fixture_volume
from test_station_playback_safety import rig as rig, run as fixture_run

pytestmark = pytest.mark.integration
run: Callable[..., dict[str, Any]] = fixture_run
volume: Callable[..., str] = fixture_volume


def test_member_guard_runs_before_any_transport(rig: Any) -> None:
    member = Device(device_id="BB22CC33DD44", ip_address="192.0.2.43")
    checked: list[str] = []

    def guard(db: Session, device: Device) -> None:
        checked.append(device.device_id)
        if device is member:
            raise PermissionError("test member denied")

    with pytest.raises(PermissionError, match="member denied"):
        asyncio.run(playback.play_station(
            rig.db, rig.device, rig.station, "", guard=guard, client_factory=rig.factory,
            participants=[rig.device, member],
        ))
    assert checked == [ID, member.device_id]
    assert rig.constructed == 0


@pytest.mark.parametrize("change", ["volume", "presets", "mute"])
def test_manual_change_at_intent_commit_blocks_dispatch(
    rig: Any, monkeypatch: pytest.MonkeyPatch, change: str,
) -> None:
    def change_during_intent(db: Session, **kwargs: Any) -> DeviceActionJournal:
        if kwargs["phase"] == "STATION_WRITE_INTENT":
            if change == "presets":
                rig.raw["/presets"] = '<presets><preset id="3"/></presets>'
            else:
                rig.raw["/volume"] = volume(16) if change == "volume" else volume(15, "true")
        return record_action(db, **kwargs)

    monkeypatch.setattr(playback, "record_action", change_during_intent)
    detail = run(rig)["detail"]
    assert detail["status"] == "BLOCKED"
    assert not detail["reconciliation_required"]
    assert not rig.posts
    intent = rig.db.query(DeviceActionJournal).filter_by(phase="STATION_WRITE_INTENT").one()
    assert intent.backup_ref == detail["backup_ref"] and intent.backup_ref
    assert not intent.verified


def test_lost_guarded_select_reply_does_not_authorize_shutdown_or_unmute(rig: Any) -> None:
    def lose_reply() -> None:
        if rig.posts[-1][0] == "/select":
            rig.error = TimeoutError("simulated lost response")

    rig.after_write = lose_reply
    detail = run(rig, safe_volume=1)["detail"]
    assert detail["transport_uncertain"] and detail["reconciliation_required"]
    assert detail["status"] == "DIVERGED"
    assert [path for path, _ in rig.posts] == ["/volume", "/key", "/key", "/select"]
    assert rig.raw["/volume"] == volume(1, "true")
    assert load_playback_safety_gate(rig.db, ID)["state"] == "FAILED"


@pytest.mark.parametrize("rejected", ["/volume", "/select"])
def test_only_explicit_select_rejection_authorizes_guarded_shutdown(rig: Any, rejected: str) -> None:
    def reject_once() -> None:
        if rig.posts[-1][0] == rejected:
            request = httpx.Request("POST", f"http://example.invalid{rejected}")
            httpx.Response(409, request=request).raise_for_status()

    rig.after_write = reject_once
    detail = run(rig, safe_volume=1)["detail"]
    assert not detail["transport_uncertain"]
    assert detail["status"] == "DIVERGED"
    if rejected == "/volume":
        assert [path for path, _ in rig.posts] == ["/volume"]
    else:
        assert [path for path, _ in rig.posts] == [
            "/volume", "/key", "/key", "/select", "/key", "/key", "/standby",
        ]
        assert detail["audio_safety"]["stopped_and_standby"] is True
    assert load_playback_safety_gate(rig.db, ID)["state"] == "FAILED"
