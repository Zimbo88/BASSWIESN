"""Sparse virtual month or opt-in decade. Real keepalive polls and disposable SQL."""

import asyncio
from collections import Counter
from datetime import timedelta
import json
from pathlib import Path
from time import perf_counter

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import PlayHistory
from basswiesn.app.services.playback_keepalive import run_playback_keepalive_once
from test_keepalive_longrun import Radio, SOURCE, START

pytestmark = [pytest.mark.integration, pytest.mark.slow]


def memory_kib() -> dict[str, int]:
    """Whole pytest process, including the test fixtures. Linux reports KiB."""
    status = Path("/proc/self/status")
    if not status.is_file():
        return {}
    return {
        key: int(value.split()[0])
        for line in status.read_text().splitlines()
        for key, _, value in [line.partition(":")]
        if key in {"VmRSS", "VmHWM"}
    }


def test_fleet_month(request: pytest.FixtureRequest) -> None:
    decade = request.config.getoption("--fleet-decade")
    days = (START.replace(year=START.year + 10) - START).days if decade else 30
    started = perf_counter()
    fleet = [Radio(f"MONTH-{i:02}", f"192.0.2.{50 + i}") for i in range(20)]
    by_ip = {radio.address: radio for radio in fleet}
    for radio in fleet:
        radio.register()
    counts: Counter[str] = Counter()
    memory = {"before": memory_kib()}
    stations: dict[str, str] = {}

    def client(address: str, **kwargs: object) -> Radio:
        return by_ip[address].client(address, **kwargs)

    async def poll(day: int, minute: int) -> None:
        # One continuous reference stream. Rotate the remaining radios through
        # independent transport loss, provider outage and listener standby.
        outages: set[str] = set()
        for i, radio in enumerate(fleet):
            slot = (i - 1 - day) % 19 if i and minute == 360 else 19
            station = f"Channel {(2 * day + (minute >= 720) + i) % 6}" if i else "Reference"
            if radio.identity in stations and stations[radio.identity] != station:
                counts["station_changes"] += 1
            stations[radio.identity] = station
            radio.selection = (
                f'<stationName>{station}</stationName><ContentItem source="{SOURCE}" '
                f'location="https://stream.example.invalid/{station[-1]}.mp3">'
                f'<itemName>{station}</itemName></ContentItem>'
            )
            radio.source = SOURCE
            if slot < 4:
                radio.clear_fault_after_read = True
                outages.add(radio.identity)
            elif slot < 8:
                radio.source = "INVALID_SOURCE"
            elif slot < 12:
                radio.source = "STANDBY"

        elapsed = timedelta(days=day, minutes=minute)
        with app_db.SessionLocal() as db:
            results = await run_playback_keepalive_once(db, now=START + elapsed, client_factory=client)
        assert len(results) == len(fleet)
        for radio, result in zip(fleet, results, strict=True):
            assert result["device_id"] == radio.identity
            assert not radio.writes
            # Do not let the fixture accumulate a month's request history
            # and measure that list as apparent growth in the application.
            assert radio.reads.count("/serviceAvailability") == int(radio.source == "INVALID_SOURCE")
            radio.reads.clear()
            counts["observations"] += 1
            if radio.identity in outages:
                assert not radio.clear_fault_after_read
                assert not result["ok"] and result["failure_count"] == 1
                counts["timeouts"] += 1
                continue
            assert result["ok"] and result["invalid_source_action"] == "NONE", result
            assert result["playing"] == (radio.source == SOURCE)
            cause = "PROVIDER_UNAVAILABLE" if radio.source == "INVALID_SOURCE" else None
            assert result["invalid_source_cause"] == cause
            counts[radio.source] += 1
        assert results[0]["duration_seconds"] == elapsed.total_seconds()
        if minute == 720:
            # A fresh transaction must see the latest selection for each
            # listener, never duplicate sessions left behind by a failure.
            with app_db.SessionLocal() as db:
                rows = db.query(PlayHistory).filter(PlayHistory.ended_at.is_(None)).all()
                assert len(rows) == len(fleet)
                assert {r.device_id: r.station_name for r in rows} == stations

    async def run() -> None:
        for day in range(days):
            for minute in (0, 359, 360, 365, 720):
                await poll(day, minute)
            if day in (0, 14, days - 1) or (day + 1) % 365 == 0:
                memory[str(day + 1)] = memory_kib()
                if decade:
                    check_database(day + 1)
            if decade and (day + 1) % 31 == 0:
                # Exercise reopened connections, not an imaginary process restart.
                app_db.engine.dispose()
        await poll(days - 1, 1440)

    def check_database(day: int) -> None:
        with app_db.engine.connect() as conn:
            assert conn.exec_driver_sql("PRAGMA quick_check").scalars().all() == ["ok"]
            assert not conn.exec_driver_sql("PRAGMA foreign_key_check").first()
            assert not conn.exec_driver_sql(
                "SELECT 1 FROM play_history WHERE ended_at < started_at LIMIT 1"
            ).first()
            rows = conn.exec_driver_sql("SELECT count(*) FROM play_history").scalar_one()
        print("FLEET_CHECK", json.dumps({
            "days": day, "history_rows": rows, **counts, **memory[str(day)],
            "wall_seconds": round(perf_counter() - started, 3),
        }), flush=True)

    asyncio.run(run())
    assert counts == {
        "observations": 20 * (days * 5 + 1),
        "station_changes": 19 * (2 * days - 1), "timeouts": 4 * days,
        "INVALID_SOURCE": 4 * days, "STANDBY": 4 * days, SOURCE: 88 * days + 20,
    }
    memory["end"] = memory_kib()
    print("FLEET_DECADE" if decade else "FLEET_MONTH", json.dumps({
        "days": days, "radios": len(fleet), **counts,
        "rss_kib": memory, "wall_seconds": round(perf_counter() - started, 3),
    }))
