"""Use the real setup adapter with a scripted, read-only SoundTouch client."""
from __future__ import annotations

import asyncio
from hashlib import sha256
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

from basswiesn.app.services.preset_observation import PresetObservation
from basswiesn.app.services.setup_rebuild import radio_adapter

pytestmark = pytest.mark.integration
ID = "AA11BB22CC33"
ITEM = ('<ContentItem source="LOCAL_INTERNET_RADIO" location="station:abc">'
        '<itemName>News &amp; Radio</itemName><futureField>retained</futureField></ContentItem>')
SLOT = f'<preset id="3" createdOn="123">{ITEM}</preset>'


@pytest.fixture
def radio(monkeypatch, tmp_path):
    row = SimpleNamespace(device_id=ID, ip_address="192.0.2.42", expected_model="SoundTouch 20")
    adapter = radio_adapter.RadioSetupAdapter()
    responses: list[str] = []
    reads: list[str] = []

    class Client:
        async def get_xml(self, path: str) -> str:
            reads.append(path)
            if path == "/presets":
                if not responses:
                    pytest.fail("unexpected preset retry")
                return responses.pop(0)
            tag = path[1:]
            return f'<{tag} deviceID="{ID}"/>'

    monkeypatch.setattr(adapter, "_client", lambda _: Client())
    monkeypatch.setattr(radio_adapter, "_baseline_for", lambda *_: tmp_path)
    return adapter, row, responses, reads


@pytest.mark.parametrize(("xml", "count"), [
    ("<presets/>", 0),
    (f'<presets deviceID="{ID.lower()}">\n{SLOT}\n</presets>', 1),
    ("<presets>" + "".join(f'<preset id="{n}">{ITEM}</preset>' for n in range(1, 7)) + "</presets>", 6),
])
def test_readback_requires_actual_slots_but_allows_empty_list(radio, tmp_path, xml, count):
    adapter, row, responses, reads = radio
    responses.append(xml)
    result = asyncio.run(adapter.read_presets(row))
    assert result == {"presets_readable": True, "presets_validated": True, "count": count,
                      "sha256": sha256(xml.encode()).hexdigest()}
    assert (tmp_path / "presets-after.xml").read_text() == xml
    assert reads == ["/presets"]


@pytest.mark.parametrize("xml", [
    "<errors><error>NOT_READY</error></errors>", "<ok/>", "<presets",
    "<presets>NOT_READY</presets>", "<presets><error>NOT_READY</error></presets>",
    '<presets deviceID="OTHER"/>', '<presets deviceID=""/>',
    "<!DOCTYPE presets><presets/>",
    f"<presets>{SLOT}NOT_READY</presets>",
    f"<presets>{SLOT}{SLOT}</presets>",
    f'<presets><preset id="0">{ITEM}</preset></presets>',
    f'<presets><preset id="7">{ITEM}</preset></presets>',
    f'<presets><preset id="3" button="4">{ITEM}</preset></presets>',
    f'<presets><preset id="3">{ITEM}{ITEM}</preset></presets>',
    f'<presets><preset id="3">{ITEM}<error/></preset></presets>',
    f'<presets><preset id="3">{ITEM}{SLOT}</preset></presets>',
    '<presets><preset id="1"/></presets>',
    '<presets><preset id="3"><ContentItem source="TUNEIN" location=" "/></preset></presets>',
])
def test_invalid_readback_never_produces_a_preset_artifact(radio, tmp_path, xml):
    adapter, row, responses, reads = radio
    responses.append(xml)
    with pytest.raises((ValueError, ET.ParseError)):
        asyncio.run(adapter.read_presets(row))
    assert reads == ["/presets"]
    assert not (tmp_path / "presets-after.xml").exists()


def test_invalid_preset_backup_aborts_before_later_steps(radio, tmp_path):
    adapter, row, responses, reads = radio
    responses.append("<errors><error>NOT_READY</error></errors>")
    with pytest.raises(ValueError):
        asyncio.run(adapter.backup(row))
    assert reads[-1] == "/presets"
    assert not (tmp_path / "presets.xml").exists()
    assert not (tmp_path / "backup-manifest.json").exists()


def test_readiness_waits_for_a_valid_slot_list_without_writes(radio, monkeypatch):
    adapter, row, responses, reads = radio
    responses.extend(["<presets><error>NOT_READY</error></presets>", "<presets/>"])

    async def identify(_row):
        return {"verified": True, "device_id": ID}

    async def no_wait(_seconds):
        return None

    monkeypatch.setattr(adapter, "identify", identify)
    monkeypatch.setattr(asyncio, "sleep", no_wait)
    result = asyncio.run(adapter._wait_for_setup_control_readiness(row))
    assert result["control_plane_ready"] and result["readiness_attempts"] == 2
    assert reads == ["/sources", "/presets", "/sources", "/presets", "/volume"]


def test_existing_preset_observation_keeps_unknown_fields_and_slot_identity():
    raw = f'<presets deviceID="{ID}">{SLOT}</presets>'
    observed = PresetObservation.parse(raw, ID)
    assert observed.raw == raw and list(observed.slots) == [3]
    assert observed.rows[0]["button"] == 3
    assert "futureField" in observed.rows[0]["content_item_xml"]
    assert observed.without(3) == {}
    with pytest.raises(ValueError):
        PresetObservation.parse(raw, "OTHER")
