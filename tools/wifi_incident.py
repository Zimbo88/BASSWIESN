"""Correlate FRITZ!Box WLAN events locally, without exposing device identities."""

from __future__ import annotations

import argparse
from bisect import bisect_left
from datetime import datetime
import json
from pathlib import Path
import re
import sys
from typing import NoReturn, TypedDict

WINDOW = 120
MAC = re.compile(r"(?:[a-f0-9]{2}:){5}[a-f0-9]{2}|(?:[a-f0-9]{2}-){5}[a-f0-9]{2}|[a-f0-9]{12}", re.I)
CHANNEL = re.compile(r"\b(?:Kanal|channel)\s+([0-9]{1,3})\b", re.I)
BAND = re.compile(r"\b([0-9]+(?:[.,][0-9]+)?)\s*GHz\b", re.I)


class Report(TypedDict):
    evidence: str
    window_seconds: int
    incidents: list[dict[str, object]]


def _mac(value: str) -> str:
    if not MAC.fullmatch(value):
        raise ValueError
    return value.replace(":", "").replace("-", "").lower()


def _matches(message: str, target: str) -> bool:
    # Match the labelled interface address, never a device name, IP or stable radio ID.
    fields = re.findall(r"\bMAC(?:[- ](?:Adresse|Address))?[: ]+([a-f0-9:-]+)(?![\w:-])", message, re.I)
    return len(fields) == 1 and MAC.fullmatch(fields[0]) is not None and _mac(fields[0]) == target


def analyze(payload: object, interface_mac: str) -> Report:
    target = _mac(interface_mac.strip())
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        raise ValueError
    log = payload["data"].get("log")
    if not isinstance(log, list):
        raise ValueError
    changes: set[tuple[datetime, int, int]] = set()
    downs: set[datetime] = set()
    ups: set[datetime] = set()
    for event in log:
        if not isinstance(event, dict) or event.get("group") != "wlan":
            continue
        code = str(event.get("id"))
        message = event.get("msg")
        if code not in ("785", "754", "30005") or not isinstance(message, str):
            continue
        bands = BAND.findall(message)
        if not bands or not all(re.fullmatch(r"2[.,]4[0-9]*", band) for band in bands):
            continue
        try:
            date = str(event["date"])
            fmt = "%d.%m.%Y" if len(date.rsplit(".", 1)[-1]) == 4 else "%d.%m.%y"
            at = datetime.strptime(f"{date} {event['time']}", fmt + " %H:%M:%S")
        except (ValueError, KeyError):
            continue
        if code == "785":
            channels = [int(n) for n in CHANNEL.findall(message)]
            if len(channels) == 2 and channels[0] != channels[1] and all(1 <= n <= 14 for n in channels):
                changes.add((at, channels[0], channels[1]))
        elif _matches(message, target):
            (downs if code == "754" else ups).add(at)

    # Router exports are newest first; events sharing a second can be in either order.
    losses, joins, switches = sorted(downs), sorted(ups), sorted(changes)
    incidents: list[dict[str, object]] = []
    for index, (at, old, new) in enumerate(switches):
        row: dict[str, object] = {
            "change_at": at.isoformat(), "from_channel": old, "to_channel": new,
            "status": "UNKNOWN", "disconnected_at": None, "rejoined_at": None, "gap_seconds": None,
        }
        incidents.append(row)
        i = bisect_left(losses, at)
        if i == len(losses) or (losses[i] - at).total_seconds() > WINDOW:
            continue
        loss = losses[i]
        if (index and switches[index - 1][0] == at) or (index + 1 < len(switches) and switches[index + 1][0] <= loss):
            continue  # Do not count the same loss against two switches.
        row["disconnected_at"] = loss.isoformat()
        j = bisect_left(joins, loss)
        join = joins[j] if j < len(joins) else None
        # A later loss supersedes this one even when the export ends before
        # registration. Only the last loss can still be open for this interface.
        if i + 1 < len(losses) and (join is None or losses[i + 1] <= join):
            continue
        if join is None:
            row["status"] = "OPEN"
            continue
        if index + 1 < len(switches) and switches[index + 1][0] <= join:
            continue
        row["status"] = "REJOINED_WITHIN_WINDOW" if (join - at).total_seconds() <= WINDOW else "LATE_REJOIN"
        row["rejoined_at"] = join.isoformat()
        row["gap_seconds"] = int((join - loss).total_seconds())
    return {"evidence": "TIME_CORRELATION_ONLY", "window_seconds": WINDOW, "incidents": incidents}


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # Standard argparse errors may echo a private path or a pasted hardware address.
        self.exit(2, "Invalid arguments. See --help.\n")


def _read(path: str, limit: int) -> bytes:
    if path == "-":
        data = sys.stdin.buffer.read(limit + 1)
    else:
        with Path(path).open("rb") as source:
            data = source.read(limit + 1)
    if len(data) > limit:
        raise ValueError
    return data


def main(argv: list[str] | None = None) -> int:
    parser = Parser(
        prog="wifi_incident.py", allow_abbrev=False,
        description="Offline FRITZ!Box 2.4 GHz event correlation. No network access or changes.",
        epilog="A disconnect within 120 s of a switch is a time correlation, not proof of cause. "
               "OPEN: last disconnect with no later join in this log. UNKNOWN: missing or ambiguous evidence. "
               "Gaps are differences between router-local timestamps, not verified outage times.",
    )
    parser.add_argument("log", help="Local sanitized data.lua JSON with data.log events, or - for stdin.")
    parser.add_argument("--mac-file", default="-", help="Plain-text file with one Wi-Fi interface MAC "
                        "(not the radio ID). Default: read from stdin. Never put the address in arguments.")
    args = parser.parse_args(argv)
    try:
        if args.log == args.mac_file == "-":
            raise ValueError
        payload = json.loads(_read(args.log, 8 * 1024 * 1024))
        report = analyze(payload, _read(args.mac_file, 128).decode("ascii"))
    except (OSError, ValueError, RecursionError):
        print("Invalid input. Check the local JSON and interface address file. See --help.", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
