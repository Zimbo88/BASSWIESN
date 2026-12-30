"""Both command adapters must keep exactly the same per-radio context."""
from types import SimpleNamespace

import pytest

from basswiesn.app.routers import stations_presets
from basswiesn.app.services import radio_client_factory

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("module", [radio_client_factory, stations_presets])
@pytest.mark.parametrize("broken", [False, True])
def test_context_is_built_once_and_never_downgraded(module, broken, monkeypatch):
    calls = []

    def factory(address, **kwargs):
        calls.append((address, kwargs))
        if broken and kwargs:
            raise TypeError("client initialization failed")
        return "constructed"

    device = SimpleNamespace(device_id="LOCAL-TEST", ip_address="192.0.2.77")
    policy = SimpleNamespace(to_dict=lambda: {"safe_mode_active": True})
    if module is stations_presets:
        monkeypatch.setattr(module, "SoundTouchClient", factory)

    def build():
        if module is radio_client_factory:
            return module.radio_client_for(device, purpose="preset_sync", trigger="webui",
                                           policy=policy, factory=factory)
        return module._soundtouch_client_for(device, purpose="preset_sync", trigger="webui", policy=policy)

    if broken:
        with pytest.raises(TypeError, match="client initialization failed"):
            build()
    else:
        assert build() == "constructed"
    assert calls == [(device.ip_address, dict(device_id=device.device_id, request_purpose="preset_sync",
                                             trigger="webui", policy_context=policy.to_dict()))]
