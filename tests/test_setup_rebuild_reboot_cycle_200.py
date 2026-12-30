from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from basswiesn.app.services.setup_rebuild.radio_adapter import RadioSetupAdapter


@pytest.mark.parametrize("settles", [True, False])
def test_mute_recovery_observes_delayed_readback_without_repeating_toggle(monkeypatch, settles):
    class Client:
        device_id = "AA11BB22CC33"
        reads = 0
        writes = []
        async def get_xml(self, path):
            assert path == "/volume"
            self.reads += 1
            muted = "false" if settles and self.reads >= 4 else "true"
            return f'<volume><actualvolume>1</actualvolume><muteenabled>{muted}</muteenabled></volume>'
        async def post_xml(self, path, body):
            assert path == "/key"
            self.writes.append(body)
            return '<status>OK</status>'
    async def no_sleep(_):
        pass
    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    client = Client()
    operation = RadioSetupAdapter()._set_mute(client, False)
    if settles:
        assert asyncio.run(operation) == (1, False)
    else:
        with pytest.raises(RuntimeError, match="VOLUME_SAFETY_LOCK"):
            asyncio.run(operation)
    assert len(client.writes) == 2
    assert 'state="press"' in client.writes[0]
    assert 'state="release"' in client.writes[1]
    assert client.reads <= 21


def test_reboot_readback_ignores_pre_shutdown_http_success(monkeypatch):
    adapter = RadioSetupAdapter(reboot_timeout=30)
    observations: list[str] = []
    outcomes: list[object] = [
        {"verified": True, "marker": "pre-reboot"},
        ConnectionRefusedError("radio offline"),
        {"verified": True, "marker": "post-reboot"},
    ]

    async def identify(_row):
        outcome = outcomes.pop(0)
        if isinstance(outcome, BaseException):
            observations.append("offline")
            raise outcome
        observations.append(str(outcome["marker"]))
        return outcome

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(adapter, "identify", identify)
    monkeypatch.setattr(
        "basswiesn.app.services.setup_rebuild.radio_adapter.asyncio.sleep",
        no_sleep,
    )

    result = asyncio.run(adapter._wait_for_reboot_identity(object()))

    assert result["marker"] == "post-reboot"
    assert observations == ["pre-reboot", "offline", "post-reboot"]


@pytest.mark.parametrize("event", ["http", "xml", "read_timeout", "identity"])
def test_reboot_needs_connection_loss_not_an_unusable_answer(monkeypatch, event):
    from xml.etree import ElementTree as ET

    adapter = RadioSetupAdapter()
    request = httpx.Request("GET", "http://192.0.2.42:8090/info")
    events = {
        "http": httpx.HTTPStatusError("not ready", request=request, response=httpx.Response(500)),
        "xml": ET.ParseError("partial answer"),
        "read_timeout": httpx.ReadTimeout("slow handler"),
        "identity": RuntimeError("radio identity changed during setup"),
    }
    sequence = [events[event], {"verified": True, "old": True}, httpx.ConnectError("offline"),
                {"verified": True, "old": False}]

    async def identify(_row):
        response = sequence.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    async def no_sleep(_seconds):
        pass

    monkeypatch.setattr(adapter, "identify", identify)
    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    if event == "identity":
        with pytest.raises(RuntimeError, match="identity changed"):
            asyncio.run(adapter._wait_for_reboot_identity(object()))
        assert len(sequence) == 3
    else:
        assert not asyncio.run(adapter._wait_for_reboot_identity(object()))["old"]


@pytest.mark.parametrize("wait_method", ["_wait_for_identity", "_wait_for_setup_control_readiness"])
def test_profile_refusal_is_not_a_transient_reconnect_failure(monkeypatch, wait_method):
    adapter = RadioSetupAdapter()
    row = SimpleNamespace(device_id="AA11BB22CC33", ip_address="192.0.2.42", expected_model="SoundTouch 20")

    async def identify(_row):
        raise RuntimeError("radio identity changed during setup")

    async def forbidden_sleep(_seconds):
        pytest.fail("do not wait for another target to become acceptable")

    monkeypatch.setattr(adapter, "_client", lambda _: object())
    monkeypatch.setattr(adapter, "identify", identify)
    monkeypatch.setattr(asyncio, "sleep", forbidden_sleep)
    with pytest.raises(RuntimeError, match="identity changed"):
        asyncio.run(getattr(adapter, wait_method)(row))


def test_setup_readiness_waits_for_handlers_after_info_without_writing(monkeypatch):
    adapter = RadioSetupAdapter(reboot_timeout=30)
    row = SimpleNamespace(
        device_id="A1B2C3D4E5F6",
        ip_address="192.0.2.42",
        expected_model="SoundTouch 20",
    )

    class Client:
        def __init__(self):
            self.sources_failures = 2
            self.reads: list[str] = []
            self.writes: list[tuple[str, str]] = []

        async def get_xml(self, path):
            self.reads.append(path)
            if path == "/sources" and self.sources_failures:
                self.sources_failures -= 1
                request = httpx.Request("GET", "http://192.0.2.42:8090/sources")
                response = httpx.Response(503, request=request, text="Error 2016")
                raise httpx.HTTPStatusError("handler not ready", request=request, response=response)
            return {
                "/sources": '<sources deviceID="A1B2C3D4E5F6" />',
                "/presets": '<presets deviceID="A1B2C3D4E5F6" />',
                "/volume": '<volume deviceID="A1B2C3D4E5F6" />',
            }[path]

        async def post_xml(self, path, body):
            self.writes.append((path, body))
            raise AssertionError("readiness observation must not write")

    client = Client()

    async def identify(_row):
        return {"verified": True, "device_id": row.device_id}

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(adapter, "identify", identify)
    monkeypatch.setattr(adapter, "_client", lambda _row: client)
    monkeypatch.setattr(
        "basswiesn.app.services.setup_rebuild.radio_adapter.assert_transport_allowed",
        lambda value, **_kwargs: value,
    )
    monkeypatch.setattr(
        "basswiesn.app.services.setup_rebuild.radio_adapter.asyncio.sleep",
        no_sleep,
    )

    result = asyncio.run(adapter._wait_for_setup_control_readiness(row))

    assert result == {
        "listener_identity_verified": True,
        "control_plane_ready": True,
        "readiness_attempts": 3,
        "readiness_endpoints": ["/presets", "/sources", "/volume"],
    }
    assert client.reads == ["/sources", "/sources", "/sources", "/presets", "/volume"]
    assert client.writes == []


def test_reconnect_requires_identity_transition_then_control_readiness(monkeypatch):
    adapter = RadioSetupAdapter()
    order: list[str] = []

    async def reboot_identity(_row):
        order.append("identity-transition")
        return {"verified": True}

    async def control_readiness(_row):
        order.append("control-readiness")
        return {
            "listener_identity_verified": True,
            "control_plane_ready": True,
            "readiness_attempts": 2,
        }

    monkeypatch.setattr(adapter, "_wait_for_reboot_identity", reboot_identity)
    monkeypatch.setattr(adapter, "_wait_for_setup_control_readiness", control_readiness)

    result = asyncio.run(adapter.reconnect(object()))

    assert order == ["identity-transition", "control-readiness"]
    assert result["reachable"] is True
    assert result["listener_identity_verified"] is True
    assert result["control_plane_ready"] is True
    assert result["readiness_attempts"] == 2
