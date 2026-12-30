"""Firmware LAB audio: XML-only fixtures. No transport, firmware or hardware."""

import asyncio

import pytest

from basswiesn.app.services.firmware_audio import inspect_audio

pytestmark = pytest.mark.unit

DSP = "audiodspcontrols"
TONE = "audioproducttonecontrols"
LEVEL = "audioproductlevelcontrols"
PRIVATE = "not-for-the-browser"
RANGE = 'value="-2" minValue="-10" maxValue="10" step="2"'
MODES = 'audiomode="AUDIO_MODE_NIGHT" supportedaudiomodes="AUDIO_MODE_DIRECT|AUDIO_MODE_NIGHT"'


class Reader:
    def __init__(self, *advertised: str) -> None:
        self.calls: list[str] = []
        caps = "".join(f'<capability name="{name}" url="/{name}"/>' for name in advertised)
        self.replies: dict[str, str | Exception] = {
            "/capabilities": f'<capabilities deviceID="A">{caps}</capabilities>',
            "/info": f'<info deviceID="A"><name>{PRIVATE}</name></info>',
            f"/{DSP}": f'<{DSP} {MODES} videosyncaudiodelay="75" note="{PRIVATE}"/>',
            f"/{TONE}": f'<{TONE} deviceID="A"><bass {RANGE}/><treble {RANGE}/></{TONE}>',
            f"/{LEVEL}": (f'<{LEVEL}><frontCenterSpeakerLevel {RANGE}/>'
                          f'<rearSurroundSpeakersLevel {RANGE}/></{LEVEL}>'),
        }

    async def get_xml(self, path: str) -> str:
        self.calls.append(path)
        reply = self.replies[path]
        if isinstance(reply, Exception):
            raise reply
        return reply


def test_exact_advertisements_read_once_then_reconfirm_identity() -> None:
    reader = Reader(LEVEL, TONE, DSP)
    report = asyncio.run(inspect_audio(reader, "A"))
    assert report.status == "OBSERVED" and PRIVATE not in report.model_dump_json()
    assert reader.calls[0] == "/capabilities" and reader.calls[-1] == "/info"
    assert sorted(reader.calls[1:-1]) == sorted([f"/{DSP}", f"/{LEVEL}", f"/{TONE}"])
    assert len(report.readings) == 5
    readings = {reading.topic: reading for reading in report.readings}
    assert all(item.state == "READ_BACK" for item in report.readings)
    assert readings[DSP].values["audiomode"] == "AUDIO_MODE_NIGHT"
    assert readings[DSP].values["videosyncaudiodelay"] == 75
    for topic in ("bass", "treble", "frontCenterSpeakerLevel", "rearSurroundSpeakersLevel"):
        fields = readings[topic].values
        assert fields == {"value": -2, "minValue": -10, "maxValue": 10, "step": 2}
        assert all(type(value) is int for value in fields.values())


def test_no_advertisement_by_name_nested_url_or_approximate_match() -> None:
    reader = Reader()
    reader.replies["/capabilities"] = (
        f'<capabilities deviceID="A"><capability name="{DSP}"/>'
        f'<capability url="https://example.invalid/{TONE}"/><capability url="/{TONE}?other=1"/>'
        f'<capability url="/{LEVEL}/"/><vendor><capability url="/{DSP}"/></vendor>'
        '<capability name="unexpected" url="/setZone"/></capabilities>'
    )
    report = asyncio.run(inspect_audio(reader, "A"))
    assert reader.calls == ["/capabilities"]
    assert {item.topic for item in report.readings} == {DSP, TONE, LEVEL}
    assert all(item.state == "NOT_ADVERTISED" and not item.values for item in report.readings)


def test_duplicate_advertisement_does_not_hide_unrelated_valid_fields() -> None:
    reader = Reader(DSP, TONE, DSP)
    report = asyncio.run(inspect_audio(reader, "A"))
    assert reader.calls == ["/capabilities", f"/{TONE}", "/info"]
    assert {item.topic: item.state for item in report.readings} == {
        DSP: "UNCONFIRMED", "bass": "READ_BACK", "treble": "READ_BACK", LEVEL: "NOT_ADVERTISED",
    }


@pytest.mark.parametrize("invalid", [
    "", '<bass value="1"/>', f'<bass {RANGE}/><bass {RANGE}/>',
    '<bass value="11" minValue="-10" maxValue="10" step="1"/>',
    '<bass value="1" minValue="0" maxValue="10" step="2"/>',
    '<bass value="0" minValue="0" maxValue="9" step="2"/>',
    '<bass value="0" minValue="0" maxValue="10" step="0"/>',
    '<bass value="loud" minValue="0" maxValue="10" step="1"/>',
])
def test_bad_range_never_becomes_a_default_or_masks_valid_sibling(invalid: str) -> None:
    reader = Reader(TONE)
    reader.replies[f"/{TONE}"] = f'<{TONE}>{invalid}<treble {RANGE}/></{TONE}>'
    report = asyncio.run(inspect_audio(reader, "A"))
    readings = {item.topic: item for item in report.readings}
    assert readings["bass"].state == "UNCONFIRMED" and not readings["bass"].values
    assert readings["treble"].state == "READ_BACK"
    assert reader.calls == ["/capabilities", f"/{TONE}", "/info"]


@pytest.mark.parametrize("reply", [
    TimeoutError(PRIVATE), "<broken>", f'<another {MODES}/>', f'<{DSP} {MODES} note="{"x" * 65536}"/>',
    f'<{DSP} audiomode="AUDIO_MODE_NIGHT" supportedaudiomodes="AUDIO_MODE_DIRECT"/>',
    f'<{DSP} audiomode="DIRECT" supportedaudiomodes="DIRECT|&lt;{PRIVATE}&gt;"/>',
])
def test_bad_control_data_never_echoes_a_value_or_error(reply: str | Exception) -> None:
    reader = Reader(DSP)
    reader.replies[f"/{DSP}"] = reply
    report = asyncio.run(inspect_audio(reader, "A"))
    dsp = next(item for item in report.readings if item.topic == DSP)
    assert dsp.state == "UNCONFIRMED" and not dsp.values
    assert PRIVATE not in report.model_dump_json()
    assert reader.calls == ["/capabilities", f"/{DSP}"]


@pytest.mark.parametrize("path,reply", [
    ("/capabilities", f'<capabilities deviceID="B"><capability url="/{DSP}"/></capabilities>'),
    (f"/{DSP}", f'<{DSP} deviceID="B" {MODES}/>'),
    ("/info", '<info deviceID="B"/>'),
])
def test_identity_change_aborts_the_report(path: str, reply: str) -> None:
    reader = Reader(DSP, TONE)
    reader.replies[path] = reply
    with pytest.raises(ValueError, match="IDENTITY_MISMATCH"):
        asyncio.run(inspect_audio(reader, "A"))
    assert reader.calls[-1] == path
    if path == f"/{DSP}":
        assert f"/{TONE}" not in reader.calls
