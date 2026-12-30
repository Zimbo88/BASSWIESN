import json
from pathlib import Path
import subprocess
import sys

import pytest

from tools.wifi_incident import analyze

ADDRESS = "02:00:00:00:00:01"
CHANGE = ("WLAN-Autokanal: Die Kanaleinstellungen (vorher Kanal 7 (Frequenz 2.442 GHz)) "
          "wurden geändert, aktiv auf Kanal 11 (Frequenz 2.462 GHz).")
DEVICE = f"WLAN-Gerät (2,4 GHz), Example-Room, IP 192.0.2.1, MAC {ADDRESS}."
SCRIPT = Path(__file__).parents[1] / "tools" / "wifi_incident.py"


def event(code: int, time: str, message: str = DEVICE, date: str = "22.12.26") -> dict[str, object]:
    return {"date": date, "time": time, "id": code, "group": "wlan", "msg": message}


SWITCH = event(785, "16:13:30", CHANGE)
LOSS = event(754, "16:14:26")


def test_reverse_order_delayed_join_and_duplicates() -> None:
    join = event(30005, "12:22:45", date="24.12.26")
    report = analyze({"data": {"log": [join, LOSS, SWITCH] * 2}}, ADDRESS.replace(":", "-"))
    assert report == {
        "window_seconds": 120,
        "evidence": "TIME_CORRELATION_ONLY",
        "incidents": [{
            "change_at": "2026-12-22T16:13:30", "from_channel": 7, "to_channel": 11,
            "disconnected_at": "2026-12-22T16:14:26", "rejoined_at": "2026-12-24T12:22:45",
            "status": "LATE_REJOIN", "gap_seconds": 158899,
        }],
    }


@pytest.mark.parametrize(("events", "status", "gap"), [
    ([event(30005, "16:14:26"), LOSS], "REJOINED_WITHIN_WINDOW", 0),
    ([LOSS, event(30005, "16:15:30")], "REJOINED_WITHIN_WINDOW", 64),
    ([LOSS, event(30005, "16:15:31")], "LATE_REJOIN", 65),
    ([event(754, "16:15:30")], "OPEN", None),
    ([event(754, "16:15:31")], "UNKNOWN", None),
    ([event(30005, "16:14:25"), LOSS], "OPEN", None),
    ([event(30005, "16:14:25")], "UNKNOWN", None),
    ([LOSS, event(754, "17:14:26"), event(30005, "17:14:27")], "UNKNOWN", None),
    ([event(754, "16:14:26", DEVICE.replace(ADDRESS, "02:00:00:00:00:02"))], "UNKNOWN", None),
    ([event(754, "16:14:26", DEVICE.replace(ADDRESS, ADDRESS + "X"))], "UNKNOWN", None),
    ([event(754, "16:14:26", DEVICE.replace("2,4", "5"))], "UNKNOWN", None),
    ([event(754, "invalid")], "UNKNOWN", None),
])
def test_link_evidence(events: list[dict[str, object]], status: str, gap: int | None) -> None:
    result = analyze({"data": {"log": [*events, SWITCH]}}, ADDRESS)
    row, = result["incidents"]
    assert row["status"] == status
    assert row["gap_seconds"] == gap


def test_ignore_unchanged_unrelated_or_ambiguous_switches() -> None:
    log = [
        event(774, "16:13:30", CHANGE), event(784, "16:13:30", CHANGE),
        event(785, "16:13:30", CHANGE.replace("2.4", "5.2")),
        event(785, "16:13:30", CHANGE.replace("Kanal 7", "Kanal 11")), LOSS,
    ]
    assert analyze({"data": {"log": log}}, ADDRESS)["incidents"] == []


def test_nearby_switches_do_not_double_count_losses() -> None:
    other = CHANGE.replace("Kanal 7", "Kanal 6")
    for when, expected in (("16:14:00", "OPEN"), ("16:13:30", "UNKNOWN")):
        log = [SWITCH, event(785, when, other), LOSS]
        first, second = analyze({"data": {"log": log}}, ADDRESS)["incidents"]
        assert first["status"] == "UNKNOWN"
        assert second["status"] == expected


def test_one_registration_cannot_confirm_two_interruptions() -> None:
    second_change = event(785, "16:14:30", CHANGE.replace("Kanal 7", "Kanal 9"))
    second_loss = event(754, "16:15:00")
    join = event(30005, "16:15:00")
    rows = analyze({"data": {"log": [join, SWITCH, second_loss, LOSS, second_change]}}, ADDRESS)["incidents"]
    assert [row["status"] for row in rows] == ["UNKNOWN", "REJOINED_WITHIN_WINDOW"]
    assert rows[0]["rejoined_at"] is None and rows[0]["gap_seconds"] is None


@pytest.mark.parametrize("final_join", [False, True], ids=["truncated", "rejoined"])
def test_rapid_switches_keep_only_the_last_unresolved_loss_open(final_join: bool) -> None:
    log = [
        SWITCH, event(754, "16:13:31"), event(30005, "16:13:34"),
        event(785, "16:13:36", "2,4 GHz: Kanal 11 auf Kanal 1"), event(754, "16:13:37"),
        event(785, "16:13:42", "2,4 GHz: Kanal 1 auf Kanal 6"), event(754, "16:13:43"),
    ]
    if final_join:
        log.append(event(30005, "16:13:48"))
    first, middle, last = analyze({"data": {"log": log[::-1] * 2}}, ADDRESS)["incidents"]
    assert (first["status"], first["gap_seconds"]) == ("REJOINED_WITHIN_WINDOW", 3)
    assert middle["status"] == "UNKNOWN"
    assert middle["disconnected_at"] == "2026-12-22T16:13:37"
    assert middle["rejoined_at"] is None and middle["gap_seconds"] is None
    assert last["disconnected_at"] == "2026-12-22T16:13:43"
    if final_join:
        assert last["status"] == "REJOINED_WITHIN_WINDOW"
        assert last["rejoined_at"] == "2026-12-22T16:13:48" and last["gap_seconds"] == 5
    else:
        assert last["status"] == "OPEN"
        assert last["rejoined_at"] is None and last["gap_seconds"] is None


def test_repeated_loss_without_registration_cannot_confirm_one_continuous_outage() -> None:
    log = [SWITCH, LOSS, event(754, "16:14:29")]
    row, = analyze({"data": {"log": log}}, ADDRESS)["incidents"]
    assert row["status"] == "UNKNOWN"
    assert row["disconnected_at"] == "2026-12-22T16:14:26"
    assert row["rejoined_at"] is None and row["gap_seconds"] is None


def test_unrelated_reconnect_attempt_does_not_supersede_the_open_loss() -> None:
    other = DEVICE.replace(ADDRESS, "02:00:00:00:00:02")
    log = [
        SWITCH, LOSS, LOSS,
        event(754, "16:14:27", other), event(30005, "16:14:28", other),
        event(754, "16:14:29", DEVICE.replace("2,4", "5")),
        event(30005, "16:14:30", DEVICE.replace("2,4", "5")),
    ]
    assert analyze({"data": {"log": log}}, ADDRESS) == analyze({"data": {"log": [SWITCH, LOSS]}}, ADDRESS)


def test_another_switch_while_offline_makes_recovery_attribution_uncertain() -> None:
    following = event(785, "16:14:45", CHANGE.replace("Kanal 7", "Kanal 9"))
    rows = analyze({"data": {"log": [SWITCH, LOSS, following, event(30005, "16:14:46")]}}, ADDRESS)["incidents"]
    assert [row["status"] for row in rows] == ["UNKNOWN", "UNKNOWN"]
    assert rows[0]["disconnected_at"] and rows[0]["rejoined_at"] is None


def test_mixed_date_formats_across_midnight() -> None:
    log = [
        event(785, "23:59:31", CHANGE, date="31.12.2026"),
        event(754, "23:59:58", date="31.12.26"),
        event(30005, "00:00:06", date="01.01.2027"),
    ]
    row, = analyze({"data": {"log": log}}, ADDRESS)["incidents"]
    assert (row["status"], row["gap_seconds"]) == ("REJOINED_WITHIN_WINDOW", 8)


def test_cli_hides_private_inputs_in_results_and_errors(tmp_path: Path) -> None:
    log = tmp_path / "private-room.json"
    log.write_text(json.dumps({"data": {"log": [SWITCH, LOSS]}}))
    command = [sys.executable, str(SCRIPT), str(log)]
    ok = subprocess.run(command, input=ADDRESS + "\n", text=True, capture_output=True)
    assert ok.returncode == 0
    assert json.loads(ok.stdout)["incidents"][0]["status"] == "OPEN"
    mac = tmp_path / "address.txt"
    mac.write_text(ADDRESS)
    from_file = subprocess.run([*command, "--mac-file", str(mac)], text=True, capture_output=True)
    assert from_file.stdout == ok.stdout
    log.write_text("invalid Example-Room")
    bad = subprocess.run(command, input=ADDRESS, text=True, capture_output=True)
    wrong_arg = subprocess.run([*command, "--mac", ADDRESS], text=True, capture_output=True)
    assert bad.returncode == wrong_arg.returncode == 2
    for run in (ok, from_file, bad, wrong_arg):
        for value in (ADDRESS, "Example-Room", "192.0.2.1", str(log), CHANGE, "Traceback"):
            assert value not in run.stdout + run.stderr
