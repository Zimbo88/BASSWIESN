"""The authenticated shell is tested separately; this UI needs no network."""
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

pytestmark = [pytest.mark.browser, pytest.mark.integration]
JS = Path(__file__).resolve().parents[1] / "basswiesn/app/static/js/lab-tools"


@pytest.mark.parametrize("language", ["en", "de"])
def test_diary_scoped_archive_filters_and_safe_labels(language):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        p = browser.new_page(viewport={"width": 390, "height": 844}, offline=True)
        p.set_default_timeout(2200)
        p.set_content('<div id="lab-tools"><div id="root"></div></div>')
        p.add_style_tag(content=(JS / "tools.css").read_text())
        p.evaluate("""async ([module,language]) => {
          document.documentElement.lang = language;
          const {render} = await import('data:text/javascript;charset=utf-8,' + encodeURIComponent(module));
          window.calls = [];
          let recording = false, passive = false;
          const api = {async postJson(url, params, {signal}) {
            if (signal.aborted) throw Error();
            calls.push([url,params]);
            if (url.endsWith("/recording")) {
              passive = params.action === 'enable_passive';
              recording = passive || params.action === 'enable';
              return {recording};
            }
            return {recording, passive, room_label:"Desk · 2", consent_revision:String(calls.length).repeat(64),
              stations:["Classic","Radio"], track_limit:300, start:1, end:300,
              timezone:"Europe/Berlin", count:2, page:0, page_size:25, seconds:0,
              track_observations:1, by_artist:[{name:"Artist",count:1}],
              by_title:[{name:"Title",artist:"Artist",count:1}], entries:[
                {kind:"track", title:"Title", artist:"Artist", station:"Radio", radio:"Desk · 2",
                 first_seen:20,last_seen:29,metadata_at:29,session_started:10,session_ended:100},
                {kind:"snapshot", title:"<img src=x>", artist:"Artist", album:"Example", station:"Radio",
                 radio:"Desk · 2", metadata_at:20}], can_go_back:true};
          }};
          await render({root:document.querySelector("#root"),id:"A",api,
            rooms:[{device_id:"A",name:"Desk"},{device_id:"B",name:"Desk"}],
            t:(a,b)=>language === "de"?a:b,signal:new AbortController().signal});
        }""", [(JS / "diary.mjs").read_text(), language])
        assert p.evaluate("calls.length") == 1
        expect(p.get_by_role("heading",name="Titelarchiv" if language == "de" else "Title archive")).to_contain_text("Desk · 2")
        assert p.evaluate("calls[0][0]") == "/api/lab/diary"
        assert p.locator("article img").count() == 0
        expect(p.locator("article").last).to_contain_text("<img src=x>")
        track = p.locator("article").first
        expect(track).to_contain_text("Desk · 2")
        expect(track).to_contain_text("Zuerst erfasst" if language == "de" else "First seen")
        expect(track).to_contain_text("Zuletzt erfasst" if language == "de" else "Last seen")
        expect(track).to_contain_text("Zeitlich passende Sitzung" if language == "de" else "Matching session window")
        expect(track).to_contain_text(":00:20")
        expect(track).to_contain_text(":00:29")
        expect(p.locator(".tools-current")).to_contain_text("Nicht ermittelbar" if language == "de" else "Unknown")
        expect(p.locator("details")).to_have_count(2)
        p.locator("details summary").last.click()
        expect(p.locator("details").last.locator("dt")).to_have_text("Title – Artist")
        expect(p.locator("details").last.locator("dd")).to_have_text("1")
        enable = "Archiv einschalten" if language == "de" else "Enable archive"
        disable = "Archiv ausschalten" if language == "de" else "Disable archive"
        p.get_by_role("button", name=enable).click()
        expect(p.get_by_role("button", name=disable)).to_be_visible()
        assert p.evaluate("calls[1]") == ["/api/lab/diary/recording", {
            "device_id": "A", "action": "enable", "consent_revision": "1" * 64}]
        include = "Wiedergabeüberwachung einbeziehen" if language == "de" else "Include playback monitoring"
        manual = "Nur manuell erfassen" if language == "de" else "Switch to manual only"
        p.get_by_role("button", name=include).click()
        expect(p.get_by_role("button", name=manual)).to_be_visible()
        assert p.evaluate("calls[3]") == ["/api/lab/diary/recording", {
            "device_id": "A", "action": "enable_passive", "consent_revision": "3" * 64}]
        p.get_by_role("button", name=manual).click()
        expect(p.get_by_role("button", name=include)).to_be_visible()
        p.get_by_role("checkbox").check()
        expect(p.get_by_role("button", name=disable)).to_have_count(0)
        p.locator("select").nth(1).select_option("Classic")
        p.get_by_role("searchbox").fill("Artist")
        p.get_by_role("searchbox").press("Enter")
        assert p.evaluate("calls.at(-1)[1]") == {
            "device_id": "", "search": "Artist", "station": "Classic", "page": 0, "offset": 0, "period": "day",
        }
        assert p.evaluate("calls.filter(([url])=>url.endsWith('/recording')).length") == 3
        assert p.evaluate("document.body.scrollWidth <= innerWidth")
        browser.close()
