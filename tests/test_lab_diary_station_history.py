"""Station excerpts and offline closures in the local LAB music diary."""
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, MetadataState, PlayHistory, Setting
from basswiesn.app.services import lab_diary, lab_listening

NOW = datetime(2026, 12, 15, 12, tzinfo=UTC)


@pytest.fixture
def library():
    with app_db.SessionLocal() as db:
        db.add_all([
            Device(device_id="A", name="Desk", ip_address="192.0.2.41"),
            Device(device_id="B", name="Office", ip_address="192.0.2.42"),
            Device(device_id="P", name="Private", ip_address="192.0.2.25"),
            Setting(key="protected_device_ips", value="192.0.2.25"),
            Setting(key="default_timezone", value="UTC"),
        ])
        db.commit()
        yield db


def session(start, end, reason="offline", name="Wave", device="A", **kwargs):
    return PlayHistory(
        device_id=device, station_name=name, started_at=NOW + timedelta(seconds=start),
        ended_at=NOW + timedelta(seconds=end) if end is not None else None, end_reason=reason, **kwargs,
    )


@pytest.mark.unit
def test_station_history_uses_filtered_radio_excerpts_from_all_pages(library):
    library.add_all(session(-i*60, -i*60+20, "offline" if i == 26 else "manual_stop", source="TUNEIN")
                    for i in range(1, 27))
    library.add_all([
        session(-200, -129, "station_changed", device="B", station_display_name="  wave  ", source="RADIO_BROWSER"),
        session(-110, -80, device="B", source="AIRPLAY"),
        session(-70, -50, device="B", name="Unknown"),
        session(-40, -30, device="B", internal_event=True),
        session(-30, -20, device="B", success=0),
        session(-20, -10, device="B", is_confirmed=False),
        session(-2000, -1, device="P"),
        MetadataState(device_id="A", track="Snapshot", station_name="Wave", source="LOCAL_INTERNET_RADIO",
                      provenance="RADIO", updated_at=NOW, stale=False),
    ])
    library.commit()
    desk = {"name": "Wave", "sessions": 26, "seconds": 520, "longest_seconds": 20, "offline_ends": 1}
    for query in ({"device_id": "A"}, {"search": "Desk"}, {"station": "Wave"}):
        assert lab_diary.report(library, now=NOW, **query)["station_history"] == [desk]
    for page in (0, 1):
        report = lab_diary.report(library, now=NOW, page=page)
        assert report["page"] == page
        assert report["station_history"] == [dict(desk, sessions=27, seconds=591, longest_seconds=71)]
    for query in ("Snapshot", "AIRPLAY", "missing"):
        assert not lab_diary.report(library, now=NOW, search=query)["station_history"]


@pytest.mark.unit
def test_offline_must_be_a_real_visible_end_before_rounding_or_filtering(library):
    midnight = -12*3600
    library.add_all([
        session(midnight-40, midnight+20),
        session(-500, -120),  # superseded by the other station, even under the Wave filter
        session(-360, -260, "manual_pause", "Other"),
        session(-200, 120),  # end in the future
        session(-200, -120.2, device="B"),
        session(-120.4, -70, "source_changed", "Other", device="B"),
        session(-60, None, device="B", last_confirmed_playing_at=NOW - timedelta(seconds=10)),
    ])
    library.commit()
    before = lab_diary.report(library, now=NOW, offset=1)
    assert before["station_history"] == [{
        "name": "Wave", "sessions": 1, "seconds": 40, "longest_seconds": 40, "offline_ends": 0,
    }]
    today = lab_diary.report(library, now=NOW, station="Wave")
    assert today["station_history"] == [{
        "name": "Wave", "sessions": 5, "seconds": 20 + 140 + 200 + 79 + 60,
        "longest_seconds": 200, "offline_ends": 1,
    }]
    # Existing CSV callers still receive the stored end reason on a clipped row.
    rows = lab_listening.intervals(library, "A", start=before["start"], end=before["end"], now=NOW, limit=10)
    assert next(rows).end_reason == "offline"


@pytest.mark.unit
def test_station_history_prioritises_offline_closures_over_airtime(library):
    library.add_all(session(-i*60, -i*60+30, "timer_stop", f"Other {i}") for i in range(1, 14))
    library.add(session(-10, -9, source="INTERNET_RADIO"))
    library.commit()
    report = lab_diary.report(library, now=NOW)
    assert not any(row["name"] == "Wave" for row in report["by_station"])
    rows = report["station_history"]
    assert len(rows) == 12 and rows[0]["name"] == "Wave" and rows[0]["offline_ends"] == 1
    assert all(row["offline_ends"] == 0 for row in rows[1:])


@pytest.mark.browser
@pytest.mark.integration
def test_station_history_displays_evidence_and_respects_search(library):
    from playwright.sync_api import expect, sync_playwright

    library.add_all([
        session(-170, -100, name="Wave <img>"),
        session(-40, -10, "manual_stop", name="Wave <img>"),
        session(-60, -10, device="B", source="SPOTIFY"),
    ])
    library.commit()
    reports = {key: lab_diary.report(library, now=NOW, search=key) for key in ("", "SPOTIFY")}
    js = Path(__file__).resolve().parents[1] / "basswiesn/app/static/js/lab-tools"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 360, "height": 800}, offline=True)
        page.set_default_timeout(2200)
        page.set_content('<div id="lab-tools"></div>')
        page.add_style_tag(content=(js / "tools.css").read_text())
        page.evaluate("""async ([module, reports]) => {
          const {render} = await import('data:text/javascript;charset=utf-8,' + encodeURIComponent(module));
          await render({root:document.querySelector("#lab-tools"), id:"", rooms:[],
            t:(de,en)=>en, signal:new AbortController().signal,
            api:{postJson:async (url,params)=>reports[params.search]}});
        }""", [(js / "diary.mjs").read_text(), reports])
        history = page.locator("details").filter(has_text="Station history")
        history.locator("summary").click()
        expect(history.locator("strong")).to_have_text("Wave <img>")
        expect(history.locator("img")).to_have_count(0)
        expect(history.locator("small")).to_contain_text("not that the station failed")
        expect(history.locator("dt")).to_have_text([
            "Session excerpts", "Total radio time", "Longest excerpt", "Ended when radio went offline",
        ])
        expect(history.locator("dd")).to_have_text(["2", "00:01:40", "00:01:10", "1"])
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
        search = page.get_by_role("searchbox")
        search.fill("SPOTIFY")
        search.press("Enter")
        expect(history).to_have_count(0)
        expect(page.locator("article")).to_have_count(1)
        browser.close()
