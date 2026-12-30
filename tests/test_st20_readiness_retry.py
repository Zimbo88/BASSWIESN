"""The active setup engine retries read-only readiness, never stale writes."""
import asyncio
from types import SimpleNamespace

import pytest

from basswiesn.app.services.setup_rebuild.radio_adapter import RadioSetupAdapter

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("model", ["SoundTouch 20", "SoundTouch 30", "SoundTouch Portable", "SoundTouch 10"])
@pytest.mark.parametrize("problem", ["timeout", "wrong envelope", "foreign identity", "listener not ready"])
def test_setup_readiness_restarts_from_identity_without_repeating_writes(monkeypatch, model, problem):
    adapter = RadioSetupAdapter(reboot_timeout=30)
    row = SimpleNamespace(device_id="AA11BB22CC33", ip_address="192.0.2.40", expected_model=model)
    calls = []

    async def identify(_row):
        calls.append("/info")
        return {"verified": problem != "listener not ready" or len(calls) > 1}

    async def pause(_delay):
        assert calls.count("/info") == 1, "unexpected retry after matching evidence"

    class Radio:
        async def get_xml(self, endpoint):
            calls.append(endpoint)
            if calls.count("/info") == 1:
                if problem == "timeout":
                    raise TimeoutError()
                if problem == "wrong envelope":
                    return "<error/>"
                return '<sources deviceID="FOREIGN"/>'
            return f'<{endpoint[1:]} deviceID="{row.device_id}"/>'

        async def post_xml(self, *args, **kwargs):
            pytest.fail("post-reboot readiness must not change the radio")

    monkeypatch.setattr(adapter, "_client", lambda _: Radio())
    monkeypatch.setattr(adapter, "identify", identify)
    monkeypatch.setattr(asyncio, "sleep", pause)
    result = asyncio.run(adapter._wait_for_setup_control_readiness(row))
    assert result["control_plane_ready"] and result["readiness_attempts"] == 2
    assert calls[-4:] == ["/info", "/sources", "/presets", "/volume"]
    # /now_playing can legitimately fail on a fresh radio before first use.
    assert "/now_playing" not in calls
