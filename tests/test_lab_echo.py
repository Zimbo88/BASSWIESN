"""Isolated optional echo path: XML doubles and a process double; no subprocess or LAN."""
from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from basswiesn.app.models import Setting
from basswiesn.app.services import lab_echo

if TYPE_CHECKING:
    from tests.test_maintenance_reboot_safety import ID
else:
    from test_maintenance_reboot_safety import ID
    from test_lab_observations import lab as lab
    from test_station_playback_safety import rig as rig

pytestmark = pytest.mark.integration
OBSERVE = f"/api/lab/tools/{ID}/observe"
CONSENT = {"confirm": True, "diagnostics": True, "echo": True}
SUMMARY = (b"3 packets transmitted, 2 received, 33.3333% packet loss, time 2002ms\n"
           b"rtt min/avg/max/mdev = 1.020/2.500/3.980/1.480 ms\n")


@pytest.fixture(autouse=True)
def spawn(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    child = MagicMock(returncode=0, communicate=AsyncMock(return_value=(SUMMARY, None)), wait=AsyncMock())
    fake = AsyncMock(return_value=child)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake)
    return fake


@pytest.fixture
def radio(lab: Any, spawn: AsyncMock) -> Any:
    # The existing documentation-address fixture must not pass the default
    # ICMP subnet check. Only give the double an in-range address after the
    # process creation boundary has been replaced.
    assert asyncio.create_subprocess_exec is spawn
    lab.device.ip_address = str(lab_echo._LAN[1].network_address + 42)
    lab.db.commit()
    lab.raw["/netStats"] = OSError("no endpoint")
    return lab


def test_echo_summaries_do_not_conflate_missing_replies_with_missing_measurements() -> None:
    assert lab_echo.parse_echo(SUMMARY) == {"sent": 3, "received": 2, "missing_pct": 33.3, "mean_ms": 2.5}
    busybox = b"3 packets transmitted, 3 packets received, 0% packet loss\nround-trip min/avg/max = 0.1/1.2/2.3 ms"
    assert lab_echo.parse_echo(busybox) == {"sent": 3, "received": 3, "missing_pct": 0.0, "mean_ms": 1.2}
    assert lab_echo.parse_echo(b"3 packets transmitted, 0 received, 100% packet loss\n") == {
        "sent": 3, "received": 0, "missing_pct": 100.0, "mean_ms": None,
    }
    for malformed in (b"", b"permission denied", SUMMARY + SUMMARY, SUMMARY.replace(b"2 received", b"4 received"),
                      SUMMARY.replace(b"3 packets", b"1 packets"), SUMMARY.replace(b"2.500", b"6000.0")):
        assert lab_echo.parse_echo(malformed) is None


def test_requires_lab_explicit_diagnostics_and_identified_radio(radio: Any, spawn: AsyncMock) -> None:
    for bad in ({"echo": True}, CONSENT | {"confirm": False}, CONSENT | {"diagnostics": False},
                CONSENT | {"echo": "true"}, CONSENT | {"address": "example.invalid"}):
        assert radio.web.post(OBSERVE, json=bad).status_code == 422
    assert not radio.constructed
    for payload in ({"confirm": True}, {"confirm": True, "diagnostics": True}, CONSENT | {"echo": False}):
        result = radio.web.post(OBSERVE, json=payload)
        assert result.status_code == 200 and result.json().get("echo") is None
    radio.raw["/info"] = radio.raw["/info"].replace(ID, "BB22CC33DD44")
    assert radio.web.post(OBSERVE, json=CONSENT).status_code == 409
    radio.db.query(Setting).filter_by(key="ui_mode").update({"value": "standard"})
    radio.db.commit()
    assert radio.web.post(OBSERVE, json=CONSENT).status_code == 409
    spawn.assert_not_awaited()
    assert not radio.posts


def test_sample_only_after_matching_xml_and_no_process_details_disclosed(radio: Any, spawn: AsyncMock) -> None:
    def verified_before_start(*args: str, **kwargs: Any) -> Any:
        assert radio.reads == ["/info", "/now_playing"]
        return spawn.return_value

    spawn.side_effect = verified_before_start
    response = radio.web.post(OBSERVE, json=CONSENT)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json()["echo"] == {"sent": 3, "received": 2, "missing_pct": 33.3, "mean_ms": 2.5}
    spawn.assert_awaited_once_with(
        "/bin/ping", "-n", "-c", "3", "-W", "1", radio.device.ip_address,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, env={"LC_ALL": "C"},
    )
    assert radio.reads[-1] == "/info" and not radio.posts
    assert "packet loss" not in response.text and radio.device.ip_address not in response.text


def test_no_echo_on_ineligible_or_protected_targets(lab: Any, spawn: AsyncMock) -> None:
    lab.raw["/netStats"] = OSError("no endpoint")
    result = lab.web.post(OBSERVE, json=CONSENT)
    assert result.status_code == 200 and result.json()["echo"] is None
    for address in ("127.0.0.1", "169.254.1.1", "203.0.113.1", "example.invalid", "::1", "224.0.0.251"):
        # Keep the catalogue binding consistent so this isolates the LAN gate.
        lab.device.ip_address = address
        lab.db.commit()
        assert asyncio.run(lab_echo.sample(lab.device)) is None
    lab.device.ip_address = str(lab_echo._LAN[1].network_address + 45)
    lab.db.add(Setting(key="protected_device_ips", value=lab.device.ip_address))
    lab.db.commit()
    with pytest.raises(HTTPException) as error:
        asyncio.run(lab_echo.sample(lab.device))
    assert error.value.status_code == 403
    spawn.assert_not_awaited()


@pytest.mark.parametrize("failure", [PermissionError, FileNotFoundError, OSError])
def test_missing_permissions_or_binary_do_not_hide_readback(
    radio: Any, spawn: AsyncMock, failure: type[OSError],
) -> None:
    spawn.side_effect = failure("private diagnostic detail")
    reply = radio.web.post(OBSERVE, json=CONSENT)
    assert reply.status_code == 200 and reply.json()["echo"] is None and reply.json()["playing"]
    assert "private diagnostic detail" not in reply.text
    spawn.assert_awaited_once()


def test_process_exit_and_timeout_cleanup(radio: Any, spawn: AsyncMock) -> None:
    child = spawn.return_value
    child.returncode = 1
    child.communicate.return_value = (b"3 packets transmitted, 0 received, 100% packet loss", None)
    assert radio.web.post(OBSERVE, json=CONSENT).json()["echo"]["missing_pct"] == 100
    child.returncode = 2
    assert radio.web.post(OBSERVE, json=CONSENT).json()["echo"] is None
    child.kill.assert_not_called()
    child.returncode = None
    child.communicate.side_effect = TimeoutError()
    assert radio.web.post(OBSERVE, json=CONSENT).json()["echo"] is None
    child.kill.assert_called_once()
    child.wait.assert_awaited_once()
    child.communicate.side_effect = OSError()
    child.kill.side_effect = ProcessLookupError()
    assert radio.web.post(OBSERVE, json=CONSENT).json()["echo"] is None
    assert child.wait.await_count == 2 and not radio.posts


def test_cancellation_reaps_the_subprocess_double(radio: Any, spawn: AsyncMock) -> None:
    child = spawn.return_value
    child.returncode = None
    child.communicate.side_effect = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(lab_echo.sample(radio.device))
    child.kill.assert_called_once()
    child.wait.assert_awaited_once()
