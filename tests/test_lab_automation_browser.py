"""Exercise operator decisions against the real LAB API without a listener."""
from datetime import UTC, datetime
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.models import Setting, Station
from basswiesn.app.services.lab_routines import load_rules, store
from test_lab_routines import ID, PATH, alarm, change, lab as lab, rig as rig, screen
from test_maintenance_reboot_safety import now

pytestmark = [pytest.mark.browser, pytest.mark.integration]
JS = Path(__file__).resolve().parents[1] / "basswiesn/app/static/js"


@pytest.fixture
def automation(lab):
    def dispatch(url, method, data):
        assert url == PATH
        assert method in {"GET", "POST"}
        response = lab.web.request(method, url, json=data)
        return response.status_code, response.json()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844}, offline=True, timezone_id="UTC")
        page.set_default_timeout(4000)
        page.set_content('<section id="lab-tools"><div class="tools-pane"></div></section>')
        page.add_style_tag(content=(JS / "lab-tools/tools.css").read_text())
        page.add_script_tag(content=(JS / "api.js").read_text())
        page.expose_function("dispatch", dispatch)

        def render(language):
            page.evaluate("""async ([src, language, id]) => {
              document.documentElement.lang = language;
              const {render} = await import('data:text/javascript;charset=utf-8,' + encodeURIComponent(src));
              window.fetch = async (url,options={})=>{
                const [status,data] = await dispatch(url,options.method || 'GET',JSON.parse(options.body||'null'));
                return new Response(JSON.stringify(data),{status});
              };
              window.prompts=[];
              window.confirm = text => {prompts.push(text); return true;};
              await render({root:document.querySelector('.tools-pane'),id, rooms:[{device_id:id,name:'Office'}],
                t:(a,b)=>language==='de'?a:b, signal:new AbortController().signal, api:window.BasswiesnApi,
                esc:v=>String(v).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;')});
            }""", [(JS / "lab-tools/automation.mjs").read_text(),language,ID])
            return page

        yield render
        browser.close()


@pytest.mark.parametrize("language", ["de", "en"])
def test_alarm_approval_change_and_interrupted_dispatch(automation, lab, language):
    de = language == "de"
    zone = Setting(key="default_timezone", value="Europe/Berlin")
    lab.db.add(zone)
    lab.db.commit()
    change(lab, alarm(lab))
    page = automation(language)
    expect(page.locator("[data-next-alarm]")).to_be_visible()
    page.locator("[data-act=edit]").click()
    zone.value = "America/New_York"
    lab.db.commit()
    page.locator("form [type=submit]").click()
    expect(page.locator("form [role=alert]")).to_contain_text("Zeitzone" if de else "time zone")
    assert "Europe/Berlin" in page.evaluate("prompts.at(-1)")
    assert ID in page.evaluate("prompts.at(-1)")
    page.locator("[data-act=reload]").click()
    card = page.locator("[data-rule]")
    expect(card).to_contain_text("Europe/Berlin")
    expect(card).to_contain_text("America/New_York")
    expect(card.locator("[data-next-alarm]")).to_have_count(0)
    page.locator("[data-act=edit]").click()
    page.locator("form [type=submit]").click()
    expect(page.locator("form")).to_have_count(0)
    assert "America/New_York" in page.evaluate("prompts.at(-1)")
    assert screen(lab)["rules"][0]["approved_timezone"] == "America/New_York"

    saved, = load_rules(lab.db)
    saved.phase = "CLAIMED"
    saved.note(int(datetime(2030, 1, 1, 11, 30, tzinfo=UTC).timestamp()), "ALARM_STARTED")
    store(lab.db, saved)
    page.locator("[data-act=reload]").click()
    expect(page.locator("[data-act=alarm]")).to_be_disabled()
    expect(card.locator("[data-next-alarm]")).to_have_count(0)
    expect(page.locator("[data-act=sleep]")).to_be_disabled()
    expect(card.locator("[data-act=edit]")).to_have_count(0)
    expect(card).to_contain_text("Aktualisieren" if de else "Refresh")
    card.locator("details summary").click()
    expect(card.locator("details")).to_contain_text("06:30")
    card.locator("[data-act=disable]").click()
    expect(page.locator("[data-act=alarm]")).to_be_enabled()
    expect(card).to_contain_text("Zustand nicht bestätigt" if de else "Unverified")
    card.locator("[data-act=enable]").click()
    expect(card.locator("[data-act=disable]")).to_be_visible()
    assert not lab.constructed
    assert page.evaluate("document.body.scrollWidth <= innerWidth")


@pytest.mark.parametrize("language", ["de", "en"])
def test_unsuccessful_sleep_start_shows_failure_even_on_http_200(automation, lab, language):
    lab.raw["/now_playing"] = now()
    page = automation(language)
    page.locator("[data-act=sleep]").click()
    page.locator("form [type=submit]").click()
    feedback = page.locator("[data-feedback]")
    expect(feedback).to_contain_text("Keine laufende Wiedergabe" if language == "de" else "Not playing")
    expect(feedback).to_be_focused()
    assert not lab.posts
    assert screen(lab)["rules"][0]["phase"] == "REVIEW"


def test_new_stream_under_same_name_invalidates_alarm_preview(automation, lab):
    change(lab, alarm(lab))
    page = automation("en")
    expect(page.locator("[data-next-alarm]")).to_be_visible()
    lab.station.stream_url = "https://example.invalid/replacement.mp3"
    lab.db.commit()
    page.locator("[data-act=reload]").click()
    expect(page.locator("[data-rule]")).to_contain_text("Approval required")
    expect(page.locator("[data-next-alarm]")).to_have_count(0)
    record, = screen(lab)["rules"]
    assert record["approval_current"] is False and record["next_alarm"] is None
    assert not lab.constructed


def test_overlap_keeps_draft_and_successful_retry_uses_the_new_slot(automation, lab):
    change(lab, alarm(lab))
    page = automation("en")
    page.locator("[data-act=alarm]").click()
    form = page.locator("form")
    form.locator("select[name=station]").select_option(str(lab.station.id))
    form.locator("input[name=at]").fill("06:30")
    form.locator("[type=submit]").click()
    expect(form.locator("[role=alert]")).to_contain_text("Time conflict")
    expect(form.locator("select[name=station]")).to_have_value(str(lab.station.id))
    assert len(screen(lab)["rules"]) == 1
    form.locator("input[name=at]").fill("08:00")
    form.locator("[type=submit]").click()
    expect(page.locator("[data-rule]")).to_have_count(2)
    assert not lab.constructed


def test_removed_station_disables_reactivation_but_does_not_hide_delete(automation, lab):
    rule, = change(lab, alarm(lab))
    change(lab, action="disable", uid=rule["uid"])
    lab.db.delete(lab.station)
    lab.db.commit()
    page = automation("en")
    expect(page.locator("[data-rule]")).to_contain_text("Station missing")
    expect(page.locator("[data-act=enable]")).to_be_disabled()
    expect(page.locator("[data-act=alarm]")).to_be_disabled()
    expect(page.locator("[data-act=fallback]")).to_be_disabled()
    page.locator("[data-act=delete]").click()
    expect(page.locator("[data-rule]")).to_have_count(0)
    assert not lab.constructed


def test_duplicate_station_ids_survive_alarm_and_fallback_approval(automation, lab):
    reserve = Station(name=lab.station.name, stream_url="http://example.invalid/backup", is_direct_audio=1)
    lab.db.add(reserve)
    lab.db.commit()
    primary = f"{lab.station.name} · #{lab.station.id}"
    backup = f"{reserve.name} · #{reserve.id}"
    page = automation("en")
    page.locator("[data-act=alarm]").click()
    station = page.locator("select[name=station]")
    expect(station.locator("option")).to_have_text(["—", primary, backup])
    station.select_option(label=backup)
    page.locator("form [type=submit]").click()
    expect(page.locator("[data-rule]")).to_contain_text(backup)
    assert backup in page.evaluate("prompts.at(-1)")
    assert screen(lab)["rules"][0]["plan"]["station"] == reserve.id
    page.locator("[data-act=fallback]").click()
    station.select_option(label=primary)
    page.locator("select[name=r1]").select_option(label=backup)
    page.evaluate("window.confirm = text => {prompts.push(text); return false;}")
    page.locator("form [type=submit]").click()
    assert f"{primary} → {backup}" in page.evaluate("prompts.at(-1)")
    assert len(screen(lab)["rules"]) == 1 and not lab.constructed
    reserve.name = "Solo"
    lab.db.commit()
    page.locator("[data-act=reload]").click()
    expect(page.locator("[data-rule]")).to_contain_text("Solo")
    page.locator("[data-act=edit]").click()
    expect(station.locator("option")).to_have_text(["—", lab.station.name, "Solo"])
    expect(station).to_have_value(str(reserve.id))


@pytest.mark.parametrize("language", ["de", "en"])
def test_fallback_requires_distinct_streams_and_preserves_choice_for_retry(automation, lab, language):
    duplicate = Station(name="Alias", stream_url="http://example.invalid/alias",
                        stream_url_resolved=lab.station.stream_url, is_direct_audio=1)
    lab.db.add(duplicate)
    lab.db.commit()
    page = automation(language)
    start = page.locator("[data-act=fallback]")
    expect(start).to_be_disabled()
    reserve = Station(name="Backup", stream_url="http://example.invalid/other", is_direct_audio=1)
    lab.db.add(reserve)
    lab.db.commit()
    page.locator("[data-act=reload]").click()
    start.click()
    form = page.locator("form")
    primary = form.locator("select[name=station]")
    backup = form.locator("select[name=r1]")
    primary.select_option(str(lab.station.id))
    backup.select_option(str(duplicate.id))
    form.locator("[type=submit]").click()
    expect(form.locator("[role=alert]")).to_contain_text(f"{lab.station.name} = Alias")
    expect(primary).to_have_value(str(lab.station.id))
    assert not page.evaluate("prompts") and not lab.constructed and not screen(lab)["rules"]
    backup.select_option(str(reserve.id))
    form.locator("[type=submit]").click()
    expect(page.locator("[data-feedback]")).to_contain_text(
        "Überwachung aktiv" if language == "de" else "Monitoring"
    )
    saved, = screen(lab)["rules"]
    assert saved["plan"]["reserves"] == [reserve.id] and saved["phase"] == "WATCH"
    assert not lab.posts
