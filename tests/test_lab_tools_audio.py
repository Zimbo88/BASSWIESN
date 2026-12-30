"""Transport-free tests of the existing bass route's identity and range contract."""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from basswiesn.app.routers import api

ID = "020000000030"
CAPS = (f'<bassCapabilities deviceID="{ID}"><bassAvailable>true</bassAvailable>'
        '<bassMin>-4</bassMin><bassMax>0</bassMax></bassCapabilities>')


@pytest.fixture
def radio(monkeypatch):
    observed = SimpleNamespace(
        calls=[], device_id=ID, ip_address="192.0.2.41",
        xml={"/info": f'<info deviceID="{ID}"/>', "/bassCapabilities": CAPS,
             "/bass": '<bass><actualbass>-2</actualbass></bass>'},
    )

    async def get_xml(path):
        observed.calls.append(path)
        return observed.xml[path]

    def factory(address, *, device_id, **kwargs):
        assert address == observed.ip_address and device_id == ID
        assert observed.calls[-1] == "guard"
        observed.calls.append("client")
        return SimpleNamespace(get_xml=get_xml)

    monkeypatch.setattr(api, "_device_or_404", lambda db, key: observed)
    monkeypatch.setattr(api, "require_unprotected_device", lambda *a, **k: observed.calls.append("guard"))
    monkeypatch.setattr(api, "verify_settings_identity", lambda *a: observed.calls.append("identity"))
    monkeypatch.setattr(api, "enforce_ip_write_guard", lambda *a: observed.calls.append("write guard"))
    monkeypatch.setattr(api, "SoundTouchClient", factory)
    monkeypatch.setattr(api, "_apply_settings_transaction", lambda *a: pytest.fail("No transaction expected"))
    return observed


def read():
    return asyncio.run(api.bass_capabilities_probe(ID, {"dry_run": False, "include_actual": True}, None))


def write(value):
    return asyncio.run(api.set_device_setting(ID, "bass", {"dry_run": False, "value": value}, None))


def test_preview_is_silent_and_live_probe_targets_one_room(radio):
    assert asyncio.run(api.bass_capabilities_probe(ID, {}, None))["dry_run"]
    with pytest.raises(HTTPException):
        asyncio.run(api.bass_capabilities_probe(ID, {"dry_run": 0}, None))
    assert not radio.calls
    result = read()
    assert result["actual"] == -2 and result["capabilities"]["bassDefault"] is None
    assert radio.calls == ["guard", "client", "/info", "/bassCapabilities", "identity", "/bass", "/info", "identity"]


def test_protected_room_stops_before_client(radio, monkeypatch):
    def deny(*args, **kwargs):
        raise HTTPException(403)

    monkeypatch.setattr(api, "require_unprotected_device", deny)
    monkeypatch.setattr(api, "enforce_ip_write_guard", deny)
    with pytest.raises(HTTPException):
        read()
    with pytest.raises(HTTPException):
        write(-4)
    assert not radio.calls


@pytest.mark.parametrize(("path", "xml"), [
    ("/info", '<info deviceID="other"/>'),
    ("/bassCapabilities", CAPS.replace(ID, "other")),
    ("/bassCapabilities", CAPS.replace(f' deviceID="{ID}"', "")),
    ("/bassCapabilities", CAPS.replace("true", "missing")),
    ("/bassCapabilities", CAPS.replace("-4", "-4.0")),
    ("/bassCapabilities", CAPS.replace("<bassMin>", '<bassMin deviceID="OTHER">')),
    ("/bassCapabilities", CAPS.replace("<bassMin>", "<bassMin>0</bassMin><bassMin>")),
    ("/bassCapabilities", CAPS.replace("-4", "1")),
    ("/bassCapabilities", "<!DOCTYPE x>" + CAPS),
    ("/bass", '<bass deviceID="other"><actualbass>-2</actualbass></bass>'),
    ("/bass", '<bass deviceId="other"><actualbass>-2</actualbass></bass>'),
    ("/bass", '<bass><actualbass deviceID="OTHER">-2</actualbass></bass>'),
    ("/bass", '<bass><actualbass>-2</actualbass><actualbass>-3</actualbass></bass>'),
    ("/bass", '<bass><actualbass>-9</actualbass></bass>'),
])
def test_wrong_or_ambiguous_evidence_is_not_actionable(radio, path, xml):
    radio.xml[path] = xml
    with pytest.raises(HTTPException) as exc:
        write(-3)
    assert exc.value.status_code == 409
    if path == "/info":
        assert "/bassCapabilities" not in radio.calls


@pytest.mark.parametrize("caps", [CAPS.replace("true", "false"), CAPS.replace("<bassMin>-4</bassMin>", "")])
def test_no_guessed_range_or_write(radio, caps):
    radio.xml["/bassCapabilities"] = caps
    assert read()["actual"] is None and "/bass" not in radio.calls
    with pytest.raises(HTTPException):
        write(-3)


def test_narrow_range_and_previous_value_are_respected(radio, monkeypatch):
    with pytest.raises(HTTPException):
        write(-5)

    async def transaction(db, device, plans, payload):
        assert device is radio and payload["expected_previous"] == {"bass": -2}
        assert len(plans) == 1 and plans[0].expected == -3
        return {"changed": [{"after": -3}]}

    monkeypatch.setattr(api, "_apply_settings_transaction", transaction)
    assert write(-3)["verified"] == -3
