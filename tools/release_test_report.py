"""Private pytest controller report and deterministic public release summary."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--release-report", type=Path)


def pytest_configure(config: pytest.Config) -> None:
    path = config.getoption("release_report")
    # xdist forwards reports and the selected item count to the controller.
    # Workers must never race it to write the same file.
    if path is None or hasattr(config, "workerinput"):
        return
    filters = ("keyword", "lf", "stepwise", "ignore", "ignore_glob", "deselect", "noconftest")
    selection_keys = {"python_files", "python_functions", "python_classes", "testpaths", "norecursedirs"}
    if (
        config.option.markexpr != "not hardware"
        or config.args_source == pytest.Config.ArgsSource.ARGS
        or config.args != ["tests"]
        or any(item.partition("=")[0].strip() in selection_keys for item in (config.option.override_ini or ()))
        or any(config.getoption(name, default=False) for name in filters)
    ):
        raise pytest.UsageError("Release requires the complete non-hardware software suite")
    config.pluginmanager.register(ReleaseReport(path))


class ReleaseReport:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.results: list[dict[str, str]] = []
        self.collection_ok = True

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        # A skipped module hides an unknown number of tests.
        if not report.passed:
            self.collection_ok = False

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.when != "call" and report.passed:
            return
        # Pytest 9 forwards each unittest.subTest/pytest subtest with its
        # parent's nodeid, but only the parent is a collected item. Ignore
        # successful child reports only; never hide a failure or a skip.
        if report.passed and isinstance(report, getattr(pytest, "SubtestReport", ())):
            return
        outcome: str = report.outcome
        reason = ""
        if not report.failed and hasattr(report, "wasxfail"):
            outcome = "xfailed" if report.skipped else "xpassed"
        elif report.skipped:
            detail = report.longrepr
            reason = str(detail[2] if isinstance(detail, tuple) else detail).removeprefix("Skipped: ")
            reason = reason.strip() or "No reason provided"
        self.results.append({"nodeid": report.nodeid, "outcome": outcome, "reason": reason})

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        report = {
            "format": 1,
            "exitstatus": int(exitstatus),
            "collection_ok": self.collection_ok,
            "collected": session.testscollected,
            "results": self.results,
        }
        with self.path.open("x", encoding="utf-8") as stream:
            json.dump(report, stream)


def summarize(report: object) -> tuple[dict[str, object], list[dict[str, str]]]:
    if (
        not isinstance(report, dict)
        or set(report) != {"format", "exitstatus", "collection_ok", "collected", "results"}
        or type(report["format"]) is not int or report["format"] != 1
        or type(report["exitstatus"]) is not int or report["exitstatus"] != 0
        or report["collection_ok"] is not True
        or type(report["collected"]) is not int
        or not isinstance(report["results"], list)
        or report["collected"] != len(report["results"])
    ):
        raise ValueError("Incomplete or unsuccessful pytest run")
    counts = dict.fromkeys(("passed", "failed", "skipped", "xfailed", "xpassed"), 0)
    seen = set()
    skips = []
    for result in report["results"]:
        if not isinstance(result, dict) or set(result) != {"nodeid", "outcome", "reason"}:
            raise ValueError("Malformed pytest result")
        nodeid, outcome, reason = result["nodeid"], result["outcome"], result["reason"]
        if (
            not isinstance(nodeid, str) or not nodeid.strip() or nodeid in seen
            or not isinstance(outcome, str) or outcome not in counts
            or not isinstance(reason, str) or bool(reason.strip()) != (outcome == "skipped")
        ):
            raise ValueError("Invalid or duplicate pytest result")
        seen.add(nodeid)
        counts[outcome] += 1
        if outcome == "skipped":
            skips.append({"nodeid": nodeid, "reason": reason})
    if not counts["passed"] or counts["failed"]:
        raise ValueError("No passing tests or at least one failure")
    # Never copy untrusted text, paths, durations or environment into the archive.
    summary = {**counts, "software_only": True, "command": "python -m pytest -m 'not hardware' -q"}
    return summary, sorted(skips, key=lambda skip: skip["nodeid"])


def unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate field in pytest report")
    return fields


def main(report_path: Path, summary_path: Path, skips_path: Path) -> None:
    try:
        raw = json.loads(report_path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
        summary, skips = summarize(raw)
    except (OSError, ValueError):
        raise SystemExit("Missing, invalid or unsuccessful pytest release report") from None
    for path, data in ((skips_path, skips), (summary_path, summary)):
        with path.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(data, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
