"""Private packaging and backup receipt: no real device access."""
import json
from pathlib import Path
from typing import Any

import pytest

from basswiesn.app.services.radio_patch_policy import APP_STOCK, FIRMWARE
from tools.build_wifi_trial import ROOTS, Trial, digest, verify


def policy(folder: Path, **replacements: Any) -> Trial:
    options = dict(
        model="SoundTouch 30", platform="scm", variant="mojo", firmware=FIRMWARE,
        app_sha256=APP_STOCK, device_id="AA11BB22CC33", ip="192.0.2.42",
        protected_device_ids=["CC33BB22AA11"], protected_device_ips=["192.0.2.25"],
    )
    path = folder / "test.json"
    path.write_text(json.dumps({**options, **replacements}))
    return Trial.load(path)


@pytest.mark.parametrize("changes", [
    {"ip": "192.0.2.25"}, {"device_id": "cc33bb22aa11"},
    {"platform": "sm2"}, {"variant": "spotty"}, {"model": "SoundTouch Portable"},
    {"firmware": FIRMWARE + "1"}, {"app_sha256": "0"*64},
    {"protected_device_ips": []}, {"protected_device_ids": []},
    {"ip": "not-an-address"}, {"device_id": "UNKNOWN"},
])
def test_unqualified_binding_rejected(tmp_path: Path, changes: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        policy(tmp_path, **changes)


def snapshot(folder: Path, **replacements: str) -> bytes:
    entries = []
    xml = {
        "info": '<info deviceID="AA11BB22CC33"><type>SoundTouch 30</type></info>',
        "now_playing": '<nowPlaying source="STANDBY"/>',
        **replacements,
    }
    for key, root in ROOTS.items():
        raw = xml.get(key, f"<{root}/>").encode()
        (folder / f"{key}.xml").write_bytes(raw)
        entries.append(f"{digest(raw)}  {key}.xml\n")
    data = "".join(entries).encode()
    (folder / "SHA256SUMS").write_bytes(data)
    return data


def test_bind_and_verify(tmp_path: Path) -> None:
    trial = policy(tmp_path)
    controller = trial.controller(b"synthetic-agent")
    assert b"@AGENT@" not in controller and b"@APP@" not in controller
    assert digest(b"synthetic-agent").encode() in controller
    assert trial.device_id.encode() in controller and trial.address.encode() in controller
    assert all(v.encode() in controller for v in trial.denied_ips + trial.denied_ids)
    manifest = snapshot(tmp_path)
    assert verify(trial, tmp_path) == digest(manifest)
    (tmp_path / "volume.xml").write_bytes(b"<volume>1</volume>")
    with pytest.raises(ValueError):
        verify(trial, tmp_path)


@pytest.mark.parametrize("changes", [
    {"getZone": "<zone><member/></zone>"},
    {"now_playing": '<nowPlaying source="OTHER"/>'},
    {"info": '<info deviceID="CC33BB22AA11"><type>SoundTouch 30</type></info>'},
    {"presets": "<!DOCTYPE test><presets/>"},
])
def test_even_consistent_hashes_do_not_prove_safe_state(
    tmp_path: Path, changes: dict[str, str],
) -> None:
    snapshot(tmp_path, **changes)
    with pytest.raises(ValueError):
        verify(policy(tmp_path), tmp_path)
