"""A slow provider or stream response cannot take ownership of a newer selection."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, PlaybackHealthState, RecoveryOperation, Station
from basswiesn.app.services import playback_keepalive as worker
from basswiesn.app.services.device_state import load_runtime_state, save_runtime_state
from basswiesn.app.services.research_runtime import ResearchRuntime
from test_keepalive_boundaries import IDENTITY, WHEN, ReadOnly, _device

pytestmark = pytest.mark.integration
OLD = "https://old.example.invalid/a"
NEW = "https://new.example.invalid/b"


@pytest.mark.parametrize("stage", [
    "provider_selection", "provider_mapping", "provider_identity", "stream_url", "stream_format", "stable",
    "legacy", "fail_provider", "fail_stream", "fail_summary", "foreign_selection", "foreign_mapping",
])
def test_user_edits_during_automatic_recovery_remain_authoritative(
    monkeypatch: pytest.MonkeyPatch, stage: str,
) -> None:
    probes: list[str] = []
    resolutions: list[str] = []
    edited = False

    class InvalidSource(ReadOnly):
        async def get_xml(self, endpoint: str) -> str:
            nonlocal edited
            probes.append(endpoint)
            if endpoint == "/now_playing":
                if probes.count(endpoint) == 2 and stage.startswith("foreign"):
                    edited = True
                    with app_db.SessionLocal() as other:
                        if stage == "foreign_selection":
                            save_runtime_state(other, IDENTITY, {"current_preset": 6})
                        else:
                            other.query(Device).one().ip_address = "192.0.2.145"
                            other.commit()
                    return '<nowPlaying deviceID="FOREIGN" source="INVALID_SOURCE"/>'
                return f'<nowPlaying source="INVALID_SOURCE" deviceID="{IDENTITY}"/>'
            if endpoint == "/volume":
                return await super().get_xml(endpoint)
            if endpoint == "/serviceAvailability" and probes.count(endpoint) == 2 and stage.startswith("provider"):
                edited = True
                with app_db.SessionLocal() as other:
                    if stage == "provider_selection":
                        save_runtime_state(other, IDENTITY, {"playback_pending": {"station_name": "Manual"}})
                    elif stage == "provider_mapping":
                        other.query(Device).one().ip_address = "192.0.2.145"
                        other.commit()
                    elif stage == "provider_identity":
                        return '<serviceAvailability deviceID="FOREIGN"/>'
            return {"/info": "<info/>", "/sources": "<sources/>",
                    "/serviceAvailability": "<serviceAvailability/>"}[endpoint]

    async def resolve(url: str) -> SimpleNamespace:
        nonlocal edited
        resolutions.append(url)
        if stage.startswith("stream"):
            edited = True
            with app_db.SessionLocal() as other:
                row = other.query(Station).one()
                if stage == "stream_url":
                    row.stream_url = NEW
                row.stream_codec = "aac"
                other.commit()
        return SimpleNamespace(
            stream_url_resolved=OLD + "/resolved", stream_format="mp3", stream_mime="audio/mpeg",
            stream_codec="mp3", compatibility_score=100, compatibility_warning="",
            is_hls=False, is_direct_audio=True,
        )

    monkeypatch.setattr(worker, "resolve_stream_url", resolve)
    with app_db.SessionLocal() as db:
        device = _device(db)
        station = Station(name="First", stream_url=OLD)
        db.add(station)
        db.commit()
        if stage == "legacy":
            db.connection().exec_driver_sql("UPDATE stations SET created_at='2024-01-02 03:04:05.321'")
            db.commit()
        if stage.startswith("fail_"):
            target = {
                "fail_stream": "stations",
                "fail_provider": "runtime_state WHEN instr(NEW.value,'provider_state') > 0",
                "fail_summary": "runtime_state WHEN instr(NEW.value,'last_safe_recovery') > 0",
            }[stage]
            db.connection().exec_driver_sql(
                f"CREATE TRIGGER refused BEFORE UPDATE ON {target} "
                "BEGIN SELECT RAISE(FAIL,'private fixture detail'); END"
            )
            db.commit()
        snapshot = load_runtime_state(db, IDENTITY)[1]
        save_runtime_state(db, IDENTITY, snapshot | {"current_station_id": station.id})
        runtime = ResearchRuntime(lambda: app_db.SessionLocal())
        result = asyncio.run(worker.run_playback_keepalive_for_device(
            device, db, client_factory=InvalidSource, research_runtime=runtime, now=WHEN,
        ))
        assert result["ok"] and result["recovery"]["radio_write"] is False
    assert edited or stage in {"stable", "legacy"} or stage.startswith("fail_"), probes
    with app_db.SessionLocal() as db:
        state = load_runtime_state(db, IDENTITY)[1]
        station = db.query(Station).one()
        assert db.query(PlaybackHealthState).one().device_id == IDENTITY
        if stage.startswith("fail_"):
            operation = db.query(RecoveryOperation).one()
            assert "private fixture detail" not in operation.reason
            assert OLD not in operation.reason
            if stage == "fail_summary":
                assert result["recovery"]["summary_saved"] is False
                assert "last_safe_recovery" not in state["playback_keepalive"]
            else:
                assert "RECOVERY_STORE_FAILED" in operation.reason
                assert state["playback_keepalive"]["last_safe_recovery"] == result["recovery"]
            return
        if stage.startswith("foreign"):
            current = db.query(Device).one()
            assert probes.count("/now_playing") == 2
            if stage == "foreign_mapping":
                assert current.ip_address == "192.0.2.145"
                assert current.discovery_method != "live_identity_conflict"
            else:
                assert current.discovery_method == "live_identity_conflict"
                assert state == {"current_preset": 6}
            return
        if stage == "provider_selection":
            assert state == {"playback_pending": {"station_name": "Manual"}}
        if stage == "provider_mapping":
            assert db.query(Device).one().ip_address == "192.0.2.145"
            assert "last_safe_recovery" not in state["playback_keepalive"]
        if stage.startswith("provider"):
            assert probes[-1] == "/serviceAvailability"
            assert not resolutions and "providers" not in state
        else:
            assert resolutions == [OLD], (result, probes)
            if stage in {"stable", "legacy"}:
                assert station.stream_codec == "mp3"
                assert station.stream_url_resolved == OLD + "/resolved"
            else:
                assert station.stream_url == (NEW if stage == "stream_url" else OLD)
                assert station.stream_codec == "aac"
                assert not station.stream_url_resolved
