"""A job's own verified progress supersedes the retired browser countdown."""
from pathlib import Path
import subprocess

import pytest

pytestmark = pytest.mark.unit


def test_progress_does_not_infer_completion_or_time_remaining():
    script = """
import assert from "node:assert/strict";
import { setupStage, setupProgress } from "./basswiesn/app/static/js/setup-completion.mjs";
for (const value of [-1, 101, undefined, null, NaN, "100", false]) {
    assert.equal(setupProgress(value), "—");
}
assert.equal(setupProgress(0), "0%");
assert.equal(setupProgress(100), "100%");
assert.equal(setupStage("FAILED", false), null);
assert.equal(setupStage("VERIFIED", false), "verify");
assert.equal(setupStage("VERIFIED", true), "done");
"""
    subprocess.run(["node", "--input-type=module", "-e", script], check=True, timeout=15)
    app = Path("basswiesn/app/static/app.js").read_text(encoding="utf-8")
    view = Path("basswiesn/app/static/js/setup-job-view.mjs").read_text(encoding="utf-8")
    controller = Path("basswiesn/app/static/js/setup-controller.mjs").read_text(encoding="utf-8")
    assert 'import("./js/setup-controller.mjs")' in app
    assert 'from "./setup-job-view.mjs"' in controller
    assert "setupProgress(job.progress)" in view
    assert "setupCountdown" not in view
    assert "setupCountdown" not in app + controller
    for path in ("/api/setup/cloud-route/", "/api/setup/jobs/", "/api/setup/wizard/apply"):
        assert path not in app + controller
