import json
from pathlib import Path
import subprocess
import sys

import pytest

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("data,expected", [
    (b"VmRSS: 980 kB\nVmHWM:\t 1544 kB\n", (1544, "proc_self_status_VmHWM")),
    (b"VmRSS: 980 kB\n", (None, "UNAVAILABLE")),
    (b"VmHWM: 1544 B\n", (None, "UNAVAILABLE")),
    (b"VmHWM: -1 kB\n", (None, "UNAVAILABLE")),
    (None, (None, "UNAVAILABLE")),
])
def test_linux_peak_uses_current_image_not_launcher(monkeypatch, data, expected):
    from tools import benchmark_offline as benchmark

    def status(path):
        assert path == Path("/proc/self/status")
        if data is None:
            raise PermissionError
        return data

    with monkeypatch.context() as linux:
        linux.setattr(benchmark.sys, "platform", "linux")
        linux.setattr(Path, "read_bytes", status)
        linux.setattr(benchmark.resource, "getrusage", lambda *_: pytest.fail("inherited peak"))
        assert benchmark.peak_rss() == expected


def test_benchmark_is_isolated_and_does_not_claim_pi_or_hardware_performance(tmp_path):
    script = Path("tools/benchmark_offline.py").resolve()
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    result = subprocess.run([sys.executable, str(script), "--samples", "10", "--history-rows", "100"],
                            cwd=tmp_path, capture_output=True, text=True, timeout=45)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["hardware_validation"] == "NOT_RUN"
    assert report["network_access"] == "BLOCKED"
    assert report["pi_performance"] == "NOT_MEASURED"
    assert set(report["metrics"]) == {"presets_cache_6", "history_100", "station_catalog_100", "schema_inspection"}
    assert all(item["p95_ms"] >= item["median_ms"] > 0 for item in report["metrics"].values())
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()} == before


def test_radio_hub_benchmark_checks_totals_and_response_size(tmp_path):
    tmp_path = tmp_path / "empty-caller"
    tmp_path.mkdir()
    script = Path("tools/benchmark_offline.py").resolve()
    cmd = [sys.executable, str(script), "--radio-hub", "--stats", "--samples", "10", "--history-rows"]
    result = subprocess.run([*cmd, "100"], cwd=tmp_path, capture_output=True, text=True, timeout=45)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["hardware_validation"] == "NOT_RUN" and report["network_access"] == "BLOCKED"
    hub = report["radio_hub"]
    assert report["metrics"]["playback_statistics"]["median_ms"] > 0
    assert hub["diary_sessions"] == 100 and hub["diary_seconds"] == 6000
    assert hub["http_samples"] == 2000 and hub["failures"] == 200
    assert set(hub["metrics"]) == {"diary", "network_detail", "network_summary"}
    assert 0 < hub["response_bytes"]["summary"] < hub["response_bytes"]["detail"]
    assert not list(tmp_path.iterdir())
    large = subprocess.run([*cmd, "20001"], cwd=tmp_path, capture_output=True, text=True, timeout=10)
    assert large.returncode == 2 and "20000" in large.stderr


@pytest.mark.slow
def test_fleet_keeps_each_rooms_history_separate(tmp_path):
    tmp_path = tmp_path / "empty-fleet-caller"
    tmp_path.mkdir()
    script = Path("tools/benchmark_offline.py").resolve()
    result = subprocess.run(
        [sys.executable, str(script), "--samples", "10", "--history-rows", "100", "--fleet"],
        cwd=tmp_path, capture_output=True, text=True, timeout=180,
    )
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)["fleet"]
    assert [row["rooms"] for row in data] == [4, 10, 25, 50]
    for row in data:
        assert row["events"] == row["rooms"] * 2400
        assert row["sessions"] == row["rooms"] * 100
        assert row["network_comparison"]["median_ms"] > 0
    assert not list(tmp_path.iterdir())
