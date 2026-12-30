"""The timed display describes one bounded trial; it is never a radio controller."""

import json
import os
import stat
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.adapters.soundtouch_client import SoundTouchClient
from basswiesn.app.models import Setting
from basswiesn.app.routers import airplay_bridge as api
from basswiesn.app.services.airplay_bridge import timed_status as display
from basswiesn.app.services.device_discovery_service import DeviceDiscoveryService

pytestmark = pytest.mark.integration
PATH = "/api/airplay-bridge/timed/status"
NAMES = ["AP2 Küche Test a1b2c3", "AP2 Room Test a1b2c3"]
READY = dict(status="READY_FOR_IPHONE", select_within_seconds=75, configured_trial_seconds=180)
EARLY = dict(status="TRIAL_FAILED", stage="STAGE_RUNTIME", reason="PREFLIGHT_REJECTED",
             error_code="AIRPLAY_TIMED_PREFLIGHT_NATIVE_AIRPLAY", radio_writes=0,
             audible_audio_verified=False, cleanup="VERIFIED")
CLEAN = dict(cleanup="VERIFIED", restore="VERIFIED")


@pytest.fixture
def host(tmp_path, monkeypatch):
    root = tmp_path / "host"
    root.mkdir(mode=0o755)
    state = SimpleNamespace(now=1000, file=root / "timed.json", directory_uid=0, file_uid=0)

    def inspect(fd):
        info = os.fstat(fd)
        uid = state.directory_uid if stat.S_ISDIR(info.st_mode) else state.file_uid
        return SimpleNamespace(st_uid=uid, st_mode=info.st_mode, st_nlink=info.st_nlink, st_size=info.st_size)

    def chown(fd, uid, gid):
        assert (uid, gid) == (0, 10001) and stat.S_IMODE(os.fstat(fd).st_mode) == 0o640

    # Keep real dirfd, no-follow, link count, mode, size and atomic replace
    # behavior. Only emulate ownership for the non-root test process.
    proxy = SimpleNamespace(**vars(os))
    proxy.fstat, proxy.fchown = inspect, chown
    monkeypatch.setattr(display, "os", proxy)
    monkeypatch.setattr(display, "DISPLAY", root)
    monkeypatch.setattr(display, "time", SimpleNamespace(time=lambda: state.now))
    return state


def test_only_current_verified_rooms_are_counted_and_names_expire(host):
    trial = display.TrialDisplay(NAMES)
    assert display.read_status()["state"] == "OFFLINE"
    trial.observe({"status": "PREPARE", "raw": "PRIVATE"})
    assert display.read_status()["state"] == "PREPARING"
    assert display.read_status()["names"] == []
    trial.observe(READY)
    assert display.read_status() == dict(ok=True, state="WAITING", seconds_left=75,
                                         names=NAMES, total=2, released=0, code="")
    host.now += 20
    trial.observe(READY)
    assert display.read_status()["seconds_left"] == 55
    pending = dict(stage="VERIFYING_RADIO", producer_seen=True, radio_readback_verified=False,
                   timed_output_released=False, device_id="PRIVATE")
    verified = dict(pending, stage="STREAMING", radio_readback_verified=True, timed_output_released=True)
    trial.observe(dict(status="TRIAL_PROGRESS", rooms=[pending, pending]))
    assert display.read_status()["state"] == "PREPARING" and not display.read_status()["names"]
    for other in (pending, dict(verified, stage="CLOSING"), dict(verified, radio_readback_verified=False),
                  dict(verified, timed_output_released=False), verified):
        trial.observe(dict(status="TRIAL_PROGRESS", rooms=[verified, other]))
        assert display.read_status() == dict(ok=True, state="STREAMING", seconds_left=160, names=NAMES,
                                             total=2, released=2 if other is verified else 1, code="")
    assert "PRIVATE" not in host.file.read_text()
    host.now = 1180
    assert display.read_status()["state"] == "EXPIRED" and not display.read_status()["names"]


@pytest.mark.parametrize("now", [999, 1074.5, 1075, 3000])
def test_rolled_back_clock_or_expired_selection_hides_every_label(host, now):
    display.TrialDisplay(NAMES[:1]).observe(READY)
    host.now = now
    assert display.read_status() == dict(ok=True, state="EXPIRED", seconds_left=0,
                                         names=[], total=0, released=0, code="")


@pytest.mark.parametrize("changes", [
    {"state": "FINISHED"}, {"state": "STREAMING"}, {"names": NAMES[:1]}, {"deadline": 1091},
    {"names": [NAMES[0], NAMES[0]]}, {"names": [NAMES[0], "AP2 Room Test 112233"]},
    {"names": [NAMES[0], "AP2 %h Test a1b2c3"]}, {"names": [NAMES[0], "Room"]},
    {"names": [NAMES[0], "AP2 " + "ü" * 22 + " Test a1b2c3"]},
    {"total": True}, {"released": True}, {"issued": "1000"}, {"deadline": 1181},
    {"code": "PRIVATE"}, {"token": "PRIVATE"},
])
def test_invalid_projection_never_displays_names_or_private_data(host, changes):
    display.TrialDisplay(NAMES).observe(READY)
    row = json.loads(host.file.read_text())
    host.file.write_text(json.dumps({**row, **changes}))
    assert display.read_status() == dict(ok=True, state="OFFLINE", seconds_left=0,
                                         names=[], total=0, released=0, code="")


@pytest.mark.parametrize("defect", ["wrong_directory", "wrong_file", "writable_directory", "writable_file",
                                    "hardlink", "symlink", "empty", "bad_json", "large"])
def test_unsafe_or_broken_status_file_stays_offline(host, defect):
    display.TrialDisplay(NAMES).observe(READY)
    shadow = host.file.with_name("other.json")
    if defect == "wrong_directory":
        host.directory_uid = 10001
    elif defect == "wrong_file":
        host.file_uid = 10001
    elif defect == "writable_directory":
        host.file.parent.chmod(0o775)
    elif defect == "writable_file":
        host.file.chmod(0o660)
    elif defect == "hardlink":
        shadow.hardlink_to(host.file)
    elif defect == "symlink":
        host.file.rename(shadow)
        host.file.symlink_to(shadow)
    elif defect == "empty":
        host.file.write_bytes(b"")
    elif defect == "bad_json":
        host.file.write_bytes(b'{"token": "PRIVATE"')
    else:
        host.file.write_bytes(host.file.read_bytes() + b" " * 1024)
    assert display.read_status()["state"] == "OFFLINE"


@pytest.mark.parametrize(("exit_code", "row", "state", "code"), [
    (0, dict(CLEAN, status="TRIAL_FINISHED"), "FINISHED", ""),
    (1, dict(CLEAN, status="TRIAL_NO_AUDIO_RELEASE"), "REJECTED", "NO_AUDIO"),
    (1, dict(CLEAN, status="TRIAL_PARTIAL"), "REJECTED", "PARTIAL"),
    (1, EARLY, "REJECTED", EARLY["error_code"]),
    (True, EARLY, "REVIEW", "TRIAL_FAILED"),
    (False, dict(CLEAN, status="TRIAL_FINISHED"), "REVIEW", "TRIAL_FAILED"),
    (1, dict(EARLY, error_code="AIRPLAY_PRIVATE"), "REVIEW", "TRIAL_FAILED"),
    (1, dict(EARLY, stage="WAITING_FOR_APPLE"), "REVIEW", "TRIAL_FAILED"),
    (1, dict(EARLY, radio_writes=False), "REVIEW", "TRIAL_FAILED"),
    (1, dict(EARLY, cleanup="MANUAL_REQUIRED"), "REVIEW", "TRIAL_FAILED"),
    (1, dict(EARLY, restore="VERIFIED"), "REVIEW", "TRIAL_FAILED"),
    (1, dict(EARLY, rooms=[]), "REVIEW", "TRIAL_FAILED"),
    (1, dict(EARLY, other="PRIVATE"), "REVIEW", "TRIAL_FAILED"),
    (1, dict(CLEAN, status="TRIAL_FAILED"), "REVIEW", "TRIAL_FAILED"),
    (0, dict(CLEAN, status="TRIAL_FINISHED", restore="MANUAL_REQUIRED"), "REVIEW", "TRIAL_FAILED"),
    (1, dict(CLEAN, status="TRIAL_FINISHED"), "REVIEW", "TRIAL_FAILED"),
])
def test_terminal_state_is_not_a_renewed_selection_window(host, exit_code, row, state, code):
    trial = display.TrialDisplay(NAMES)
    trial.observe({"status": "PREPARE"})
    assert trial.finish(row, exit_code) == state
    trial.observe(READY)
    assert display.read_status() == dict(ok=True, state=state, seconds_left=0, names=[],
                                         total=2, released=0, code=code)
    host.now += 180
    assert display.read_status()["state"] == "EXPIRED"


@pytest.mark.parametrize("mode", [None, "easy", "standard", "lab"])
def test_timed_status_requires_lab_and_never_uses_controller_or_radio(host, monkeypatch, mode):
    def forbidden(*_args, **_kwargs):
        pytest.fail("A status read cannot start a service, scan the network or connect to a radio")

    app = FastAPI()
    app.include_router(api.router)
    if mode:
        with app_db.SessionLocal() as db:
            db.add(Setting(key="ui_mode", value=mode))
            db.commit()
    monkeypatch.setattr(SoundTouchClient, "__init__", forbidden)
    monkeypatch.setattr(DeviceDiscoveryService, "discover", forbidden)
    monkeypatch.setattr(api.service_control, "exchange", forbidden)
    trial = display.TrialDisplay(NAMES[:1])
    trial.observe(dict(READY, token="PRIVATE", device_id="PRIVATE"))
    if mode != "lab":
        monkeypatch.setattr(display, "read_status", forbidden)
    with TestClient(app) as http:
        result = http.get(PATH)
        if mode != "lab":
            assert result.status_code == 409 and result.json()["detail"]["code"] == "LAB_MODE_REQUIRED"
            return
        assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
        assert result.json() == dict(ok=True, state="WAITING", seconds_left=75, names=NAMES[:1],
                                     total=1, released=0, code="")
        assert http.post(PATH).status_code == 405
        host.now += 75
        assert http.get(PATH).json()["state"] == "EXPIRED"
        host.file.write_bytes(b'{"token":"PRIVATE"}')
        result = http.get(PATH)
        assert result.json()["state"] == "OFFLINE" and "PRIVATE" not in result.text
