"""A travelling browser still shows the local times of the selected radio."""
from datetime import datetime

import pytest
from playwright.sync_api import expect

from basswiesn.app.models import ScheduledAction
from test_lab_alarm_agenda import BERLIN, freeze
from test_lab_automation_browser import automation as automation
from test_lab_routines import ID, alarm, change, lab as lab, rig as rig

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("language", ["en", "de"])
def test_agenda_shows_server_clock_and_warning_until_approval_changes(automation, lab, monkeypatch, language):
    freeze(lab, monkeypatch, datetime(2030, 3, 4, 6, tzinfo=BERLIN))
    change(lab, {**alarm(lab), "days": [0, 1]})
    lab.db.add(ScheduledAction(start_time="06:31", days="monday", device_ids=ID, dry_run=0))
    lab.db.commit()
    page = automation(language)
    agenda = page.locator("[data-alarm-agenda]")
    summary = agenda.locator("summary")
    expect(summary).to_contain_text("Möglicher Konflikt" if language == "de" else "Possible conflict")
    summary.click()
    rows = agenda.locator("li")
    expect(rows).to_have_count(2)
    expect(rows.first).to_contain_text("06:30")
    expect(rows.first).to_contain_text(lab.station.name)
    expect(rows.first.locator(".tools-error")).to_contain_text("06:31")
    expect(rows.last.locator(".tools-error")).to_have_count(0)
    assert page.evaluate("document.body.scrollWidth <= innerWidth")
    lab.station.stream_url = "https://example.invalid/replacement.mp3"
    lab.db.commit()
    page.locator("[data-act=reload]").click()
    expect(agenda).to_have_count(0)
    assert not lab.constructed
