"""Exercise scheduler ownership and persisted alarms without hardware or a system clock change."""
import asyncio
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from basswiesn.app.config import get_settings
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Setting
from basswiesn.app.services import lab_routine_runner as runner
from basswiesn.app.services.lab_routines import load_rules
from basswiesn.app.services.task_registry import owned_task_status
from test_lab_routines import alarm, change, lab as lab, monday, now, rig as rig, volume

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(("title", "background", "validation", "expected"), [
    ("basswiesn WebGUI", True, False, 1),
    ("basswiesn HTTPS WebGUI", False, False, 0),
    ("basswiesn WebGUI", False, False, 0),
    ("basswiesn WebGUI", True, True, 0),
])
def test_one_worker_only_on_live_primary_web_listener(monkeypatch, tmp_path, title, background, validation, expected):
    settings = get_settings()
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "update_validation_mode", validation)
    app = create_web_app(title=title, background_tasks=background)
    with TestClient(app):
        workers = [row for row in owned_task_status() if row["name"] == "lab_routines"]
        assert len(workers) == expected
        assert not any(row["done"] for row in workers)
    assert not any(row["name"] == "lab_routines" for row in owned_task_status())


@pytest.mark.parametrize("mode", ["easy", "standard", "lab"])
def test_worker_uses_stored_alarm_without_browser_and_no_replay_after_restart(lab, monkeypatch, mode):
    change(lab, alarm(lab))
    lab.raw["/now_playing"] = now()
    lab.db.query(Setting).filter_by(key="ui_mode").update({"value": mode})
    lab.db.commit()
    start = monday(lab)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=UTC):
            return cls.fromtimestamp(ts, tz)

    class Tick(asyncio.Event):
        def __init__(self):
            super().__init__()
            self.polled = False

        async def wait(self):
            if self.polled:
                self.set()
                return True
            self.polled = True
            raise TimeoutError

    monkeypatch.setattr(runner, "datetime", Clock)
    for offset in (0, 0, 15, 30, 45, 60):
        ts = start + offset
        asyncio.run(runner.routine_loop(Tick()))
    lab.db.rollback()
    saved, = load_rules(lab.db)
    assert saved.phase == "WAIT"
    if mode == "lab":
        assert [path for path, _ in lab.posts].count("/select") == 1
        assert lab.raw["/volume"] == volume(6)
        assert [code for _, code in saved.journal] == ["RAMP_FINISHED", "ALARM_STARTED"]
    else:
        assert not lab.constructed and not lab.posts and not saved.journal
