"""Only simulated host records: never ask a radio about the server's IP."""
from types import SimpleNamespace

import pytest
from basswiesn.app.core.rejections import InvalidInput

from basswiesn.app import config
from basswiesn.app.services import legacy_setup_preview as preview, setup_planning as planning
from basswiesn.app.services.setup_rebuild import server_target


@pytest.fixture
def interfaces(monkeypatch):
    rows = ["3: podman0 inet 192.0.2.7/24", "4: veth12@if4 inet 192.0.2.8/24",
            "x: bad bogus 192.0.2.90/24", "x: broken", "5: wlan0 inet6 fe80::1/64"]

    def output(args, **kwargs):
        assert args[:3] == ["ip", "-o", "-4"]
        return SimpleNamespace(stdout="src 192.0.2.7" if args[3] == "route" else "\n".join(rows))

    monkeypatch.setattr(config.subprocess, "run", output)
    monkeypatch.setattr(config.socket, "gethostbyname_ex", lambda _: ("pi", [], ["192.0.2.7", "192.0.2.8"]))
    monkeypatch.setattr(server_target, "get_settings", lambda: config.Settings(lan_host="192.0.2.7"))
    return rows


def test_known_bridge_cannot_return_as_browser_hostname_or_route(interfaces):
    assert not config._default_lan_host()
    assert not planning._outbound_lan_ip()
    hint = preview.host_hint(config.Settings(lan_host=""), "", "192.0.2.7")
    assert not hint["host_safe"] and not hint["ip_candidates"]
    assert not server_target.server_target_candidates()


def test_physical_172_network_is_not_a_bridge(interfaces):
    interfaces.extend(["6: wlan0 inet 172.21.7.3/24", "6: wlan0 inet 172.21.7.3/24"])
    assert config._default_lan_host() == "172.21.7.3"
    assert planning._outbound_lan_ip() == "172.21.7.3"
    hint = preview.host_hint(config.Settings(lan_host=""), "", "192.0.2.7")
    assert hint["recommended_host"] == "172.21.7.3"
    assert [row["ip"] for row in hint["ip_candidates"]] == ["172.21.7.3"]
    assert [row.host for row in server_target.server_target_candidates()] == ["172.21.7.3"]


def test_virtual_only_target_cannot_reenter_via_fallback_or_explicit_input(interfaces):
    with pytest.raises(InvalidInput) as blocked:
        planning._validated_setup_host("192.0.2.7")
    assert blocked.value.code == "INVALID_INPUT"
    for payload in ({}, {"host": "192.0.2.8"}, {"server_host": "http://192.0.2.7:1516"}):
        with pytest.raises(ValueError, match="server target"):
            server_target.resolve_server_target(payload)


@pytest.mark.parametrize("physical_first", [False, True])
def test_physical_owner_wins_for_shared_address_in_both_setup_generations(interfaces, physical_first):
    interfaces.insert(0 if physical_first else len(interfaces), "6: eth0 inet 192.0.2.7/24")
    assert config._default_lan_host() == "192.0.2.7"
    assert planning._outbound_lan_ip() == "192.0.2.7"
    assert planning._validated_setup_host("192.0.2.7") == "192.0.2.7"
    assert server_target.resolve_server_target().host == "192.0.2.7"
    assert [(c.host, c.interface) for c in server_target.server_target_candidates()] == [("192.0.2.7", "eth0")]


def test_explicit_external_docker_host_needs_no_interface_in_this_namespace(interfaces):
    interfaces.clear()
    assert server_target.resolve_server_target().host == "192.0.2.7"
    assert planning._validated_setup_host("172.21.7.3") == "172.21.7.3"
    assert server_target.resolve_server_target({"server_host": "172.21.7.3"}).host == "172.21.7.3"
