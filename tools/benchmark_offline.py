#!/usr/bin/env python3
"""Synthetic in-process API/SQLite baseline. No sockets, server or real data.

This measures router handlers and serialization, not network throughput, a Pi's
idle memory, or audible playback. Run from the locked development environment.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Awaitable, Callable
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
import json
import math
import os
from pathlib import Path
import platform
import resource
import socket
import statistics
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def denied(*args: object, **kwargs: object) -> None:
    raise RuntimeError("OFFLINE_BENCHMARK_NETWORK_FORBIDDEN")


def peak_rss() -> tuple[int | None, str]:
    # A launcher can leave a much larger high-water mark in getrusage
    # across exec. On Linux read the current image's peak instead.
    if sys.platform == "linux":
        try:
            for line in Path("/proc/self/status").read_bytes().splitlines():
                fields = line.split()
                if (len(fields) == 3 and fields[0] == b"VmHWM:" and fields[2] == b"kB"
                        and fields[1].isdigit() and 0 < int(fields[1])):
                    return int(fields[1]), "proc_self_status_VmHWM"
        except (OSError, ValueError):
            pass
        return None, "UNAVAILABLE"
    if sys.platform == "darwin":
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024, "getrusage_darwin_bytes"
    return None, "UNAVAILABLE"


async def measure(action: Callable[[], Awaitable[object]], samples: int) -> dict[str, float]:
    for _ in range(5):
        json.dumps(await action(), default=str)
    timings = []
    for _ in range(samples):
        start = time.perf_counter_ns()
        json.dumps(await action(), default=str)
        timings.append((time.perf_counter_ns() - start) / 1_000_000)
    timings.sort()
    return {"median_ms": statistics.median(timings), "p95_ms": timings[math.ceil(samples * .95) - 1]}


async def measure_hub(samples: int, rows: int, as_of: datetime) -> dict[str, object]:
    """Fail if a faster path silently omits history or misreports the detailed view."""
    from sqlalchemy import insert

    from basswiesn.app import db
    from basswiesn.app.models import Device, DeviceInteraction
    from basswiesn.app.services import lab_diary, lab_observations

    with db.SessionLocal() as session:
        room = session.query(Device).filter_by(device_id="AA11BB22CC33").one()
        session.execute(insert(DeviceInteraction), [
            {"device_id": room.device_id, "event_id": f"bench-{i}", "method": "GET",
             "started_at": as_of - timedelta(seconds=i * 10 + 1), "ended_at": as_of - timedelta(seconds=i * 10),
             "endpoint": "/now_playing", "duration_ms": i % 80, "cache_hit": i % 8 == 0,
             "status_code": 0 if i % 17 == 0 else 503 if i % 23 == 0 else 200,
             "result": "error" if i % 17 == 0 or i % 23 == 0 else "ok"} for i in range(3000)])
        session.commit()

        async def diary() -> dict[str, object]:
            return lab_diary.report(session, now=as_of, device_id=room.device_id, period="all")

        async def details() -> dict[str, object]:
            return lab_observations.network(session, room, as_of, 24)

        async def summary() -> dict[str, object]:
            return lab_observations.network_summary(session, room, as_of, 24)

        sessions = await diary()
        if sessions["count"] != rows or sessions["seconds"] != rows * 60:
            raise RuntimeError("offline diary lost synthetic history")
        detail, compact = await details(), await summary()
        keys = ("mean_ms", "failures", "sample_count", "limited")
        if detail["sample_count"] != 2000 or any(detail[k] != compact[k] for k in keys):
            raise RuntimeError("room comparison disagrees with detailed history")
        return {
            "metrics": {name: await measure(action, samples) for name, action in (
                ("diary", diary), ("network_detail", details), ("network_summary", summary))},
            "diary_sessions": sessions["count"], "diary_seconds": sessions["seconds"],
            "http_samples": compact["sample_count"], "failures": compact["failures"],
            "response_bytes": {k: len(json.dumps(v, separators=(",", ":")).encode())
                               for k, v in (("summary", compact), ("detail", detail))},
        }


async def measure_fleet(samples: int, as_of: datetime) -> list[dict[str, object]]:
    """Compare fleets in a single growing, disposable database with fixed per-room traffic."""
    from sqlalchemy import insert

    from basswiesn.app import db
    from basswiesn.app.models import Device, DeviceInteraction, PlayHistory
    from basswiesn.app.services import lab_diary, lab_observations

    results: list[dict[str, object]] = []
    models = ("SoundTouch 10", "SoundTouch 20", "SoundTouch 30", "SoundTouch Portable")
    with db.SessionLocal() as session:
        # Keep the original benchmark outside this period so all-radio totals
        # can expose duplicated sessions or dropped rooms.
        when = (as_of + timedelta(days=4)).replace(hour=12, minute=0, second=0)
        rooms: list[Device] = []
        for size in (4, 10, 25, 50):
            for idx in range(len(rooms), size):
                identity = f"02000000{idx:04X}"
                room = Device(device_id=identity, name=f"Room {idx:02d}", model=models[idx % 4],
                              ip_address=f"192.0.2.{idx + 80}")
                session.add(room)
                rooms.append(room)
                session.execute(insert(PlayHistory), [
                    {"device_id": identity, "station_name": "Test station", "is_confirmed": True,
                     "started_at": when - timedelta(minutes=i + 1),
                     "ended_at": when - timedelta(minutes=i)} for i in range(100)])
                session.execute(insert(DeviceInteraction), [
                    {"device_id": identity, "event_id": f"fleet-{idx}-{i}", "method": "GET",
                     "started_at": when - timedelta(seconds=10 * i + 1),
                     "ended_at": when - timedelta(seconds=10 * i),
                     "endpoint": "/now_playing", "duration_ms": idx + 1,
                     "status_code": 0 if i % 20 == 0 else 200,
                     "result": "error" if i % 20 == 0 else "ok"} for i in range(2400)])
                session.commit()

            async def compare() -> list[dict[str, object]]:
                return [lab_observations.network_summary(session, d, when, 24) for d in rooms]

            async def diary() -> dict[str, object]:
                return lab_diary.report(session, now=when, period="day")

            summaries = await compare()
            if any(row["mean_ms"] != idx + 1 or row["sample_count"] != 2000
                   or row["failures"] != 100 or not row["limited"]
                   for idx, row in enumerate(summaries)):
                raise RuntimeError("offline room comparison mixed measurements")
            sessions = await diary()
            if sessions["count"] != size * 100 or sessions["seconds"] != size * 6000:
                raise RuntimeError("offline fleet diary lost synthetic history")
            results.append({"rooms": size, "sessions": sessions["count"], "events": size * 2400,
                            "network_comparison": await measure(compare, samples),
                            "all_room_diary": await measure(diary, samples)})
    return results


async def workload(samples: int, rows: int, *, radio_hub: bool = False, fleet: bool = False,
                   stats: bool = False) -> dict[str, object]:
    from sqlalchemy import insert
    from basswiesn.app import db
    from basswiesn.app.db.migrations import inspect_schema
    from basswiesn.app.models import Device, PlayHistory, Preset, Station
    from basswiesn.app.routers.api import play_history, playback_stats
    from basswiesn.app.routers.stations_presets import get_presets, stations

    start = time.perf_counter_ns()
    db.init_db()
    migration_ms = (time.perf_counter_ns() - start) / 1_000_000
    with db.SessionLocal() as session:
        session.add(Device(device_id="AA11BB22CC33", name="Example Radio", ip_address="192.0.2.42"))
        session.add_all([Station(name=f"Example {number}", stream_url=f"https://example.invalid/{number}.mp3")
                         for number in range(100)])
        session.add_all([Preset(device_id="AA11BB22CC33", button=slot, location=f"example:{slot}")
                         for slot in range(1, 7)])
        base = datetime(2020, 1, 1, tzinfo=UTC)
        # A giant fixture allocation would mask the peak of the actual read.
        for offset in range(0, rows, 500):
            session.execute(insert(PlayHistory), [
                {"device_id": "AA11BB22CC33", "station_name": "Example station", "station_display_name": "Example station",
                 "stream_url": "https://example.invalid/radio.mp3", "source": "LOCAL_INTERNET_RADIO",
                 "started_at": base + timedelta(minutes=number), "ended_at": base + timedelta(minutes=number + 1),
                 "is_confirmed": True} for number in range(offset, min(rows, offset + 500))])
        session.commit()

        async def preset_read() -> object:
            return await get_presets("AA11BB22CC33", db=session)

        async def history_read() -> object:
            return await play_history(limit=100, include_internal=False, db=session)

        async def station_read() -> object:
            return await stations(include_internal=False, db=session)

        async def schema_read() -> object:
            status = inspect_schema(db.engine)
            return {"ready": status.ready, "tables": status.existing_tables}

        metrics = {name: await measure(action, samples) for name, action in (
            ("presets_cache_6", preset_read), ("history_100", history_read),
            ("station_catalog_100", station_read), ("schema_inspection", schema_read))}
        if stats:
            async def statistics_read() -> object:
                report = await playback_stats(db=session, timezone="UTC")
                totals = report["lifetime"]
                if totals["total_plays"] != rows or totals["total_seconds"] != rows * 60:
                    raise RuntimeError("offline statistics lost confirmed playback")
                return report

            metrics["playback_statistics"] = await measure(statistics_read, samples)
    hub = await measure_hub(samples, rows, base + timedelta(minutes=rows)) if radio_hub else None
    scaling = await measure_fleet(samples, base + timedelta(minutes=rows)) if fleet else None
    db.engine.dispose()
    peak, origin = peak_rss()
    return {**({"radio_hub": hub} if hub else {}), **({"fleet": scaling} if scaling else {}),
            "fixture_schema": 1, "history_rows": rows, "samples": samples, "metrics": metrics,
            "empty_migration_ms_single_sample": migration_ms,
            "peak_process_rss_kib": peak, "peak_process_rss_source": origin,
            "scope": "in-process handlers plus JSON serialization; no HTTP listener",
            "hardware_validation": "NOT_RUN", "network_access": "BLOCKED",
            "pi_performance": "NOT_MEASURED", "python": platform.python_version(),
            "architecture": platform.machine(), "platform": platform.system()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=100)
    parser.add_argument("--history-rows", type=int, default=10000)
    parser.add_argument("--radio-hub", action="store_true", help="Also measure LAB diary and network views")
    parser.add_argument("--fleet", action="store_true", help="Compare 4, 10, 25 and 50 simulated rooms")
    parser.add_argument("--stats", action="store_true", help="Measure the full playback report and verify its totals")
    args = parser.parse_args(argv)
    if args.radio_hub and args.history_rows > 20_000:
        parser.error("The LAB diary accepts up to 20000 sessions per report")
    if not 10 <= args.samples <= 1000 or not 100 <= args.history_rows <= 100000:
        parser.error("Use 10..1000 samples and 100..100000 synthetic history rows")
    original = Path.cwd()
    try:
        with tempfile.TemporaryDirectory(prefix="basswiesn-offline-benchmark-") as temporary, ExitStack() as stack:
            os.chdir(temporary)
            Path("data").mkdir(mode=0o700)
            stack.enter_context(patch.dict(os.environ, {"BASSWIESN_LAN_HOST": "192.0.2.42"}))
            for method in ("connect", "connect_ex", "sendto"):
                stack.enter_context(patch.object(socket.socket, method, denied))
            stack.enter_context(patch.object(socket, "getaddrinfo", denied))
            result = asyncio.run(workload(args.samples, args.history_rows, radio_hub=args.radio_hub,
                                          fleet=args.fleet, stats=args.stats))
    finally:
        os.chdir(original)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
