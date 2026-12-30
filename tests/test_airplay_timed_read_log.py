"""Only diagnostic reads may share a disk sync in the timed owner."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from basswiesn.app.core import masterlog
from basswiesn.app.services.airplay_bridge.timed_lab_source import TimedRadioVolumePolicy
from test_airplay_timed_lab_source_500 import _scope
from test_station_playback_safety import rig  # noqa: F401 (fixture)


@pytest.fixture
def capture(tmp_path, monkeypatch):
    settings = SimpleNamespace(data_dir=tmp_path, masterlog_enabled=True)
    monkeypatch.setattr(masterlog, "get_settings", lambda: settings)
    path = tmp_path / "logs/master.log"
    syncs = []

    def sync(fd):
        syncs.append(len(path.read_text().splitlines()))

    monkeypatch.setattr(masterlog.os, "fsync", sync)
    return path, syncs


def read(endpoint="/info", **fields):
    masterlog.write_masterlog("device_interaction", request_purpose="airplay_pilot",
        trigger="explicit_airplay_test", endpoint=endpoint, method="GET", result="ok",
        status_code=200, **fields)


def test_timed_snapshot_diagnostics_share_sync_and_remain_redacted(capture):
    path, syncs = capture
    with masterlog.timed_read_log_batch():
        for route in ["/info", "/now_playing", "/volume", "/getZone", "/presets", "/sources"]:
            read(route, token="hidden-canary")
        assert syncs == [6]
        read()
        read("/standby")  # GET but a real device action
        assert syncs == [6, 8]
        read()
        masterlog.write_masterlog("device_interaction", method="POST", endpoint="/select")
        assert syncs == [6, 8, 10]
    assert "hidden-canary" not in path.read_text()
    assert [json.loads(row)["endpoint"] for row in path.read_text().splitlines()][-4:] == [
        "/info", "/standby", "/info", "/select"]


def test_timed_log_does_not_change_default_or_hide_a_failed_read(capture):
    path, syncs = capture
    read()
    assert syncs == [1]
    with pytest.raises(RuntimeError, match="abort"):
        with masterlog.timed_read_log_batch():
            read()
            masterlog.write_masterlog("device_interaction", request_purpose="airplay_pilot",
                trigger="explicit_airplay_test", endpoint="/info", method="GET", result="error", status_code=500)
            assert syncs == [1, 3]
            read()
            raise RuntimeError("abort")
    read()
    assert syncs == [1, 3, 4, 5]
    assert len(path.read_text().splitlines()) == 5


@pytest.mark.integration
def test_listening_level_and_output_checks_batch_only_their_diagnostics(rig, monkeypatch):
    # The simulated transport has no request logger. Emit its successful
    # exchanges through the real masterlog policy and observe the disk boundary.
    batches = []
    sent = []
    handoff = []
    snapshot = ["/info", "/now_playing", "/volume", "/getZone", "/presets"]

    def append(lines):
        routes = [event["endpoint"] for line in lines.splitlines()
                  if (event := json.loads(line)).get("event") == "device_interaction"]
        if routes:
            batches.append(routes)

    def log_read(path):
        sent.append(path)
        read(path)

    post = rig.post_xml

    async def log_post(path, xml):
        response = await post(path, xml)
        sent.append(path)
        masterlog.write_masterlog("device_interaction", method="POST", endpoint=path)
        if xml == "<volume>15</volume>":
            handoff.append((sent.copy(), batches.copy()))
            batches.clear()
            sent.clear()
        return response

    monkeypatch.setattr(masterlog, "_append_lines", append)
    monkeypatch.setattr(rig, "after_read", log_read)
    monkeypatch.setattr(rig, "post_xml", log_post)

    async def run():
        async with _scope(rig, policy=TimedRadioVolumePolicy.PRESERVE_CURRENT) as owner:
            # The listening-level fence reads all five paths before dispatch.
            # The POST itself must flush immediately, never wait for readback.
            (before, flushed), = handoff
            assert before[-6:] == [*snapshot, "/volume"]
            assert [route for batch in flushed for route in batch] == before
            assert len(flushed[-1]) > 1 or len(flushed[-2]) > 1
            assert sent == ["/info", "/volume", *snapshot]
            assert [route for batch in batches for route in batch] == sent
            assert len(batches) < len(sent)
            batches.clear()
            assert (await owner.observe_output()).volume == (15, False)
            assert batches == [snapshot]
        assert owner.restore_result == "CAPTURED_STATE_RESTORED"

    asyncio.run(run())
