"""A failing test interpreter must never produce a qualified release archive."""
from hashlib import sha256
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tools import release_test_report

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("runner", ["test_release.sh", "package_release.sh", "package_private_rpi.sh", "paired"])
def test_first_failure_is_reported_and_packaging_stops(tmp_path: Path, runner: str) -> None:
    calls = tmp_path / "calls.jsonl"
    interpreter = tmp_path / "fake-python"
    interpreter.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"with open({str(calls)!r}, 'a') as log: log.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "if '-m' in sys.argv and 'pytest' in sys.argv:\n"
        "    print('SYNTHETIC FIRST TEST FAILURE')\n"
        "    sys.exit(23)\n"
        "if sys.argv[1:] == ['-']: print('3.0.2')\n"
    )
    interpreter.chmod(0o700)
    output = tmp_path / "release-output"
    command = ["bash", str(ROOT / "tools" / ("package_release.sh" if runner == "paired" else runner))]
    if runner != "test_release.sh":
        command += ["--output-dir", str(output)]
    if runner == "paired":
        command += ["--repro-output-dir", str(tmp_path / "second")]
    result = subprocess.run(
        command, cwd=ROOT,
        env={**os.environ, "BASSWIESN_PYTHON": str(interpreter), "TMPDIR": str(tmp_path)},
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode != 0
    assert "SYNTHETIC FIRST TEST FAILURE" in result.stdout
    invocations = [json.loads(line) for line in calls.read_text().splitlines()]
    tests = [args for args in invocations if "pytest" in args]
    assert len(tests) == 1
    assert "--maxfail=1" in tests[0] and "--tb=short" in tests[0]
    assert "not hardware" in tests[0]
    assert not list(output.glob("*.tar.gz"))
    assert not (output / "manifest.json").exists()
    assert not list((tmp_path / "second").glob("*.tar.gz"))
    if runner != "test_release.sh":
        args = tests[0]
        base = Path(args[args.index("--basetemp") + 1])
        assert base.name == "t" and base.parent != output
        assert not base.parent.exists(), "the disposable staging tree must be gone even on failure"
        saved = output / "failed-software-gate.log"
        assert "SYNTHETIC FIRST TEST FAILURE" in saved.read_text()
        assert saved.stat().st_mode & 0o777 == 0o600


@pytest.fixture
def sample_suite(tmp_path: Path) -> Path:
    suite = tmp_path / "synthetic-project"
    tests = suite / "tests"
    tests.mkdir(parents=True)
    (suite / "pytest.ini").write_text(
        "[pytest]\ntestpaths = tests\npython_files = test_*.py\nmarkers =\n    hardware: must never run\n"
    )
    (tests / "test_one.py").write_text(
        "import pytest\n"
        "import unittest\n"
        "class Cases(unittest.TestCase):\n"
        "    def test_success(self):\n"
        "        for value in (1, 2):\n"
        "            with self.subTest(value=value): self.assertGreater(value, 0)\n"
        "@pytest.mark.hardware\n"
        "def test_hardware(): assert False\n"
        "@pytest.mark.skip(reason='private setup detail')\n"
        "def test_setup_skip(): assert False\n"
        "def test_runtime_skip(): pytest.skip('private /tmp/operator/example detail')\n"
    )
    (tests / "test_two.py").write_text(
        "import pytest\n"
        "@pytest.mark.xfail\n"
        "def test_known_failure(): assert False\n"
        "@pytest.mark.xfail\n"
        "def test_unexpected_success(): pass\n"
    )
    return suite


EXPECTED_SUMMARY = {
    "command": "python -m pytest -m 'not hardware' -q",
    "software_only": True, "passed": 1, "failed": 0, "skipped": 2, "xfailed": 1, "xpassed": 1,
}


@pytest.mark.parametrize("parallel", [False, True])
@pytest.mark.parametrize("failed_subtest", [False, True])
def test_release_controller_counts_once_without_terminal_summary(
    tmp_path: Path, sample_suite: Path, parallel: bool, failed_subtest: bool,
) -> None:
    if parallel and not importlib.util.find_spec("xdist"):
        pytest.skip("pytest-xdist is required for the parallel controller probe")
    report, summary, skips = (tmp_path / name for name in ("raw.json", "summary.json", "skips.json"))
    if failed_subtest:
        (sample_suite / "tests/test_failure.py").write_text(
            "import unittest\n"
            "class Cases(unittest.TestCase):\n"
            "    def test_failure(self):\n"
            "        with self.subTest(value=0): self.assertGreater(0, 0)\n"
        )
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
        "PYTEST_ADDOPTS": "-n 2 --dist=loadfile" if parallel else "",
    }
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-m", "not hardware", "-qq", "--no-summary",
         "-p", "no:cacheprovider", "-p", "tools.release_test_report", "--release-report", str(report)],
        cwd=sample_suite, env=env, capture_output=True, text=True, timeout=30,
    )
    if failed_subtest:
        assert result.returncode == pytest.ExitCode.TESTS_FAILED, result.stdout + result.stderr
        raw = json.loads(report.read_bytes())
        assert any(row["outcome"] == "failed" for row in raw["results"])
        # A parent call may pass despite a failing child; even a mistaken
        # successful exit status must not qualify this report.
        with pytest.raises(ValueError):
            release_test_report.summarize({**raw, "exitstatus": 0})
        return
    assert result.returncode == 0, result.stdout + result.stderr
    release_test_report.main(report, summary, skips)
    assert json.loads(summary.read_bytes()) == EXPECTED_SUMMARY
    assert json.loads(skips.read_bytes()) == [
        {"nodeid": "tests/test_one.py::test_runtime_skip", "reason": "private /tmp/operator/example detail"},
        {"nodeid": "tests/test_one.py::test_setup_skip", "reason": "private setup detail"},
    ]


@pytest.mark.parametrize("filter_option", [
    "-k success", "--lf", "--ignore=tests/test_two.py", "tests/test_one.py", "-o python_functions=test_success",
])
def test_release_rejects_inherited_partial_suite_options(tmp_path: Path, sample_suite: Path, filter_option: str) -> None:
    report = tmp_path / "raw.json"
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-m", "not hardware", "-p", "tools.release_test_report",
         "--release-report", str(report)],
        cwd=sample_suite,
        env={**os.environ, "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
             "PYTEST_ADDOPTS": filter_option},
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode != 0 and "complete non-hardware software suite" in result.stderr
    assert not report.exists()


@pytest.mark.parametrize("raw", [None, "{", "{}"])
def test_success_text_cannot_replace_the_structured_release_report(tmp_path: Path, raw: str | None) -> None:
    interpreter = tmp_path / "gate-probe"
    interpreter.write_text(
        "#!/usr/bin/env python3\n"
        "import os, sys\n"
        "if sys.argv[1:3] == ['-m', 'pytest']:\n"
        "    print('999 passed in 1.0s')\n"
        f"    raw = {raw!r}\n"
        "    if raw is not None:\n"
        "        with open(sys.argv[sys.argv.index('--release-report') + 1], 'w') as f: f.write(raw)\n"
        "elif sys.argv[1] == 'tools/release_test_report.py':\n"
        f"    os.execv({sys.executable!r}, [{sys.executable!r}, *sys.argv[1:]])\n"
        "elif sys.argv[1:] == ['-']: print('3.0.2')\n"
    )
    interpreter.chmod(0o700)
    output = tmp_path / "release-output"
    result = subprocess.run(
        ["bash", "tools/package_release.sh", "--output-dir", str(output)], cwd=ROOT,
        env={**os.environ, "BASSWIESN_PYTHON": str(interpreter), "TMPDIR": str(tmp_path)},
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode != 0
    assert "pytest release report" in (output / "failed-software-gate.log").read_text()
    assert not list(output.glob("*.tar.gz"))
    assert not (output / "release-test-summary.json").exists()


def test_untrustworthy_release_reports_are_rejected() -> None:
    passed = {"nodeid": "case", "outcome": "passed", "reason": ""}
    valid = {"format": 1, "exitstatus": 0, "collected": 1, "collection_ok": True, "results": [passed]}
    for invalid in (
        {"format": True}, {"collected": True}, {"exitstatus": False}, {"exitstatus": 1},
        {"collection_ok": False}, {"collected": 0, "results": []}, {"collected": 2},
        {"collected": 2, "results": [passed, passed]}, {"results": [{"outcome": "passed"}]},
        {"results": [{**passed, "outcome": "skipped", "reason": "not available"}]},
        {"collected": 2, "results": [passed, {**passed, "nodeid": "second", "outcome": "failed"}]},
        {"collected": 2, "results": [passed, {**passed, "nodeid": "second", "outcome": "unknown"}]},
    ):
        with pytest.raises(ValueError):
            release_test_report.summarize({**valid, **invalid})


def test_paired_staging_runs_one_mandatory_gate_and_builds_two_real_archives(tmp_path: Path, sample_suite: Path) -> None:
    calls = tmp_path / "gate-calls"
    interpreter = tmp_path / "gate-probe"
    # Run real pytest on a tiny suite to avoid recursive packaging. Real version,
    # lock, syntax, language, privacy, manifest and archive validators still execute.
    interpreter.write_text(
        "#!/usr/bin/env python3\n"
        "import os, sys\n"
        "if sys.argv[1:3] == ['-m', 'pytest']:\n"
        f"    with open({str(calls)!r}, 'a') as log: log.write('gate\\n')\n"
        "    print('999 passed in 0.01s', flush=True)\n"
        "    os.environ['PYTEST_ADDOPTS'] = '-rs'\n"
        "    os.environ['PYTHONPATH'] = os.getcwd() + os.pathsep + os.environ.get('PYTHONPATH', '')\n"
        f"    os.chdir({str(sample_suite)!r})\n"
        f"os.execv({sys.executable!r}, [{sys.executable!r}, *sys.argv[1:]])\n"
    )
    interpreter.chmod(0o700)
    first, second = tmp_path / "first", tmp_path / "second"
    result = subprocess.run(
        ["bash", str(ROOT / "tools/package_private_rpi.sh"), "--output-dir", str(first),
         "--repro-output-dir", str(second)], cwd=ROOT,
        # Compile checks in the packaging subprocess must not modify the source checkout.
        env={**os.environ, "BASSWIESN_PYTHON": str(interpreter), "SOURCE_DATE_EPOCH": "0",
             "PYTHONPYCACHEPREFIX": str(tmp_path / "pycache"),
             # Two full builds include syntax checks in separate processes for
             # every JS module. Bound hangs without benchmarking shared runners.
             "TMPDIR": str(tmp_path)}, capture_output=True, text=True, timeout=180,
    )
    assert result.returncode == 0, result.stdout[-2500:] + result.stderr[-1500:]
    assert "private /tmp/operator/example detail" not in result.stdout + result.stderr
    assert "999 passed" not in result.stdout + result.stderr
    assert calls.read_text().splitlines() == ["gate"]
    for output in (first, second):
        assert json.loads((output / "release-test-summary.json").read_bytes()) == EXPECTED_SUMMARY
        assert b"private-release-skips" not in (output / "SHA256SUMS.txt").read_bytes()
    private = first / "private-release-skips.json"
    assert private.stat().st_mode & 0o777 == 0o600
    assert "private /tmp/operator/example detail" in private.read_text()
    assert not (second / private.name).exists()
    assert (first / "basswiesn-docker-release.tar.gz").read_bytes() == (second / "basswiesn-docker-release.tar.gz").read_bytes()
    assert (first / "manifest.json").read_bytes() == (second / "manifest.json").read_bytes()
    files = json.loads((first / "manifest.json").read_bytes())["files"]
    # Splitting a service or a panel must not leave the package pointing to
    # stale code. Cover new modules automatically, in addition to the required
    # entry points below (which must exist even if removed from the checkout).
    packaged = {entry["path"]: entry["sha256"] for entry in files}
    for path in (ROOT / "basswiesn").rglob("*"):
        if path.suffix not in {".py", ".mjs", ".js", ".css", ".html", ".in", ".svg", ".png"}:
            continue
        relative = path.relative_to(ROOT).as_posix()
        assert path.is_file() and not path.is_symlink(), relative
        assert packaged.get(relative) == sha256(path.read_bytes()).hexdigest(), relative
    catalogues = {entry["path"] for entry in files if entry["path"].startswith("basswiesn/app/static/js/lab-tools/locales/")}
    assert len(catalogues) == 26 and all(path.endswith(".mjs") for path in catalogues)
    assert private.name not in {entry["path"] for entry in files}
    assert {
        "Dockerfile", "docker-compose.yml", "requirements.txt", "requirements.lock",
        "basswiesn/app/core/rejections.py",
        "docs/ARCHITECTURE.md", "basswiesn/app/static/js/overview-reader.mjs",
        *("basswiesn/app/static/js/" + name + ".mjs" for name in (
            "setup-job-view", "setup-job-monitor", "device-targets", "device-directory", "factory-reset",
            "setup-controller", "setup-selection", "schedule-panel",
            "station-start", "station-catalogue", "preset-panel", "preset-actions",
            "multiroom-controller", "multiroom-view", "multiroom-plan",
            "dashboard-health", "dashboard-health-view", "main-remote", "battery-patch-view",
            "listening-view", "radio-health-panel", "radio-health-view", "radio-discovery",
        )),
        *("basswiesn/app/services/" + name + ".py" for name in (
            "zone_start", "zone_request", "playback_projection", "playback_heartbeat", "playback_incidents",
            "playback_statistics", "history_read", "bmx_catalog",
            "preset_bindings", "preset_checks", "preset_status", "setup_inspection",
            "system_settings", "preset_writer",
            "setup_planning", "legacy_setup_jobs", "legacy_setup_preview", "display_preview",
            "radio_snapshot", "setup_rebuild/job_runner",
            "setup_rebuild/audio_station", "setup_rebuild/rollback_outcome",
            "cloud_presets", "cloud_accounts", "station_artwork",
            "airplay_projection", "report_delivery", "recovery_execution",
            "research_runtime", "live_radio_ledger", "live_radio_reports",
            "live_radio_reconnect", "setup_rebuild/http_baseline", "setup_rebuild/reconnect",
            "setup_rebuild/radio_adapter",
        )),
        "basswiesn/app/routers/provider_access.py", "basswiesn/app/routers/station_requests.py",
        "basswiesn/app/core/room_ids.py", "basswiesn/app/core/web_views.py",
        "basswiesn/app/core/lan_interfaces.py",
        "basswiesn/app/services/playback_session.py",
        "basswiesn/app/services/airplay_bridge/timed_runtime_linux.py",
        *(p.relative_to(ROOT).as_posix() for p in (ROOT / "basswiesn/app/views").rglob("*.html")),
        "FEATURES.md", "RELEASE_CHECKLIST.md", "tools/build_ssh_client.py",
        "tools/openssh-source.json", "basswiesn/app/services/lab_media_guard.py",
        "docs/firmware-lab.md", "basswiesn/app/static/js/firmware-lab.js",
        "basswiesn/app/static/js/input-labels.js", "basswiesn/app/routers/firmware_lab.py",
        "basswiesn/app/adapters/radio_notifications.py",
        "docs/media-lab.md", "docs/nas-compare.md", "docs/provider-observation.md",
        "basswiesn/app/static/js/ma-player.mjs", "basswiesn/app/routers/ma_player.py",
        "basswiesn/app/static/js/qplay-lab.mjs", "basswiesn/app/static/js/bmx-lab.mjs",
        "docs/LAB_RADIO_TOOLS.md", "docs/LAB_AUDIO.md", "docs/LAB_SDR.md",
        "basswiesn/app/routers/lab_tools.py", "basswiesn/app/services/lab_routine_runner.py",
        "basswiesn/app/services/lab_diary.py", "basswiesn/app/services/lab_listening.py",
        "basswiesn/app/services/lab_sdr_output.py", "basswiesn/app/services/lab_sdr_live.py",
        *("basswiesn/app/static/js/lab-tools/" + module for module in (
            "tools.mjs", "navigation.mjs", "dictionary.mjs", "tools.css", "player.mjs", "observe.mjs",
            "automation.mjs", "network.mjs", "link-trace.mjs", "diary.mjs", "reception.mjs",
            "scenes.mjs", "audio.mjs", "buttons.mjs", "environment.mjs", "stream-header.mjs", "eq-preview.mjs",
        )),
    }.issubset({entry["path"] for entry in files})
    assert [entry["path"] for entry in files if entry["path"].startswith("tools/") and "wifi" in entry["path"]] == [
        "tools/wifi_incident.py"
    ]
    assert [entry["path"] for entry in files if entry["path"].startswith("modules/radio-patches/")] == [
        "modules/radio-patches/wifi/README.md"
    ]
