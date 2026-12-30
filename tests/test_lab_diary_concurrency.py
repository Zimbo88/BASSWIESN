"""Elapsed playback in the LAB diary, using only the isolated fixture database."""
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, MetadataState, PlayHistory, Setting
from basswiesn.app.services import lab_diary as diary

NOW = datetime(2026, 10, 25, 16, tzinfo=UTC)


@pytest.fixture
def library():
    with app_db.SessionLocal() as db:
        db.add_all([
            Device(device_id="A", name="Desk", ip_address="192.0.2.41"),
            Device(device_id="B", name="Desk", ip_address="192.0.2.42"),
            Device(device_id="C", name="Kitchen", ip_address="192.0.2.43"),
            Device(device_id="P", name="Private", ip_address="192.0.2.25"),
            Setting(key="protected_device_ips", value="192.0.2.25"),
            Setting(key="default_timezone", value="Europe/Berlin"),
        ])
        db.commit()
        yield db


def session(identity, start, end, station="Wave", **kwargs):
    return PlayHistory(device_id=identity, station_name=station,
                       started_at=NOW + timedelta(seconds=start),
                       ended_at=NOW + timedelta(seconds=end), **kwargs)


@pytest.mark.unit
def test_concurrency_uses_distinct_allowed_radios_and_both_autumn_hours(library):
    # Berlin 02:00 happens twice. The second session on A supersedes the first.
    library.add_all([
        session("A", -16*3600, -14*3600),
        session("A", -15*3600, -14*3600, "Other"),
        session("B", -15*3600-1800, -15*3600+1800, "Other"),
        session("C", -15*3600, -15*3600+900),
        session("P", -16*3600, 0),
        session("B", -200, -100, is_confirmed=False),
    ])
    library.commit()
    view = diary.report(library, now=NOW)
    assert view["seconds"] == sum(row["seconds"] for row in view["timeline"]) == 11700
    assert view["concurrency"] == {"unique_seconds": 7200, "overlap_seconds": 3600, "peak_radios": 3}
    # Touching endpoints count neither as an overlap nor as a transient peak.
    wave = diary.report(library, now=NOW, station="Wave")
    assert wave["concurrency"] == {"unique_seconds": 4500, "overlap_seconds": 0, "peak_radios": 1}
    desk = diary.report(library, now=NOW, search="DESK")
    assert desk["concurrency"] == {"unique_seconds": 7200, "overlap_seconds": 3600, "peak_radios": 2}
    assert "concurrency" not in diary.report(library, now=NOW, device_id="A")


@pytest.mark.unit
def test_concurrency_clips_both_edges_skips_gaps_and_precedes_paging(library):
    midnight = -18 * 3600
    library.add_all([
        session("A", midnight-60, midnight+30),
        session("B", midnight-30, midnight+15),
        session("C", -10, 90),
    ])
    library.add_all(session("A", -i*60, -i*60+20) for i in range(1, 26))
    library.commit()
    for page in (0, 1):
        view = diary.report(library, now=NOW, page=page)
        assert view["page"] == page and view["seconds"] == 555
        assert view["concurrency"] == {"unique_seconds": 540, "overlap_seconds": 15, "peak_radios": 2}
    earlier = diary.report(library, now=NOW, offset=1)
    assert earlier["concurrency"] == {"unique_seconds": 60, "overlap_seconds": 30, "peak_radios": 2}


@pytest.mark.unit
def test_missing_sessions_and_track_snapshots_cannot_establish_concurrency(library):
    assert "concurrency" not in diary.report(library, now=NOW)
    for identity in ("A", "B"):
        library.add(MetadataState(device_id=identity, track="Sample", source="RADIO",
                                  provenance="RADIO", updated_at=NOW, stale=False))
    library.commit()
    view = diary.report(library, now=NOW)
    assert view["count"] == 2 and view["seconds"] == 0 and "concurrency" not in view


@pytest.mark.browser
@pytest.mark.integration
def test_diary_only_shows_elapsed_times_for_all_radios(library):
    from playwright.sync_api import expect, sync_playwright

    library.add_all([session("A", -100, -10), session("B", -70, 0)])
    library.commit()
    reports = {key: diary.report(library, now=NOW, device_id=key) for key in ("A", "")}
    js = Path(__file__).resolve().parents[1] / "basswiesn/app/static/js/lab-tools"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 360, "height": 800}, offline=True)
        page.set_default_timeout(2200)
        page.set_content('<div id="lab-tools"></div>')
        page.add_style_tag(content=(js / "tools.css").read_text())
        page.evaluate("""async ([module, reports]) => {
          const {render} = await import('data:text/javascript;charset=utf-8,' + encodeURIComponent(module));
          await render({root:document.querySelector("#lab-tools"), id:"A", rooms:[{},{}],
            t:(de,en)=>en, signal:new AbortController().signal,
            api:{postJson:async (url,params)=>reports[params.device_id]}});
        }""", [(js / "diary.mjs").read_text(), reports])
        toggle = page.get_by_role("checkbox", name="All radios")
        times = page.locator(".tools-pane > section > dl")
        expect(times).to_have_count(0)
        toggle.check()
        expect(times.locator("dt")).to_have_text([
            "Total radio time", "Time with at least one radio", "Time with multiple radios",
            "Peak simultaneous radios",
        ])
        expect(times.locator("dd")).to_have_text(["00:02:40", "00:01:40", "00:01:00", "2"])
        expect(page.get_by_text("Overlap does not prove synchronized playback.")).to_be_visible()
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
        toggle.uncheck()
        expect(times).to_have_count(0)
        browser.close()
