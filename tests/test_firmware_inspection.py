"""On-demand diagnostics: use only the mock radio and never expose device XML."""
import pytest

from test_firmware_lab_api import BASE, CONSENT, PRIVATE, ROOM, radio as radio, web as web

pytestmark = pytest.mark.unit


def test_audio_uses_only_exact_advertisement_and_brackets_identity(web, radio):
    radio.responses["/capabilities"] = (
        f'<capabilities deviceID="{ROOM}"><capability url="/audioproducttonecontrols"/>'
        '<capability url="https://example.invalid/audiodspcontrols"/></capabilities>'
    )
    radio.responses["/audioproducttonecontrols"] = (
        '<audioproducttonecontrols><bass value="2" minValue="-6" maxValue="6" step="2"/>'
        '<treble value="1" minValue="-6" maxValue="6" step="2"/></audioproducttonecontrols>'
    )
    data = web.post(BASE+"/audio", json=CONSENT).json()
    assert [r["state"] for r in data["readings"]] == [
        "NOT_ADVERTISED", "READ_BACK", "UNCONFIRMED", "NOT_ADVERTISED",
    ]
    assert radio.calls == ["client", "/info", "/capabilities", "/audioproducttonecontrols", "/info"]


@pytest.mark.parametrize("value, count", [("0", 0), ("12", 12), ("2147483648", None),
                                         ("-1", None), ("", None), ("2</NumberOfPairedDevices><NumberOfPairedDevices>1", None)])
def test_bluetooth_count_not_connection(web, radio, value, count):
    radio.responses["/bluetoothInfo"] = (
        f'<bluetoothInfo deviceID="{ROOM}"><BluetoothMACAddress>{PRIVATE}</BluetoothMACAddress>'
        f'<NumberOfPairedDevices>{value}</NumberOfPairedDevices></bluetoothInfo>'
    )
    response = web.post(BASE+"/bluetooth", json=CONSENT)
    assert PRIVATE not in response.text
    entry = response.json()["readings"][0]
    assert entry["values"] == ({} if count is None else {"count": count})
    assert entry["state"] == ("UNCONFIRMED" if count is None else "READ_BACK")
    assert radio.calls == ["client", "/info", "/bluetoothInfo"]


@pytest.mark.parametrize("flags, expected", [
    (["true"], True), (["false"], False), ([], None), (["true", "false"], None), (["1"], None),
])
def test_stereo_reports_eligibility_not_pairing(web, radio, flags, expected):
    xml = "".join(f"<lrStereoCapable>{flag}</lrStereoCapable>" for flag in flags)
    radio.responses["/capabilities"] = f'<capabilities deviceID="{ROOM}">{xml}<dspMonoStereo available="true"/></capabilities>'
    entry = web.post(BASE+"/stereo", json=CONSENT).json()["readings"][0]
    assert entry["values"] == ({} if expected is None else {"supported": expected})
    assert radio.calls == ["client", "/info", "/capabilities"]
