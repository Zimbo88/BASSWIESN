"""Use real Chromium gestures; no household devices or HTTP API."""
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
import pytest

pytestmark = [pytest.mark.browser, pytest.mark.integration]
JS = Path(__file__).resolve().parents[1] / "basswiesn/app/static/js/lab-tools"


def test_hold_and_chord_require_preview_and_separate_confirmation():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        p = browser.new_page(viewport={"width": 390, "height": 844}, offline=True, has_touch=True)
        p.set_default_timeout(2200)
        p.set_content('<body class="lab-mode"><div id="lab-tools"><div id="root"></div></div></body>')
        p.add_style_tag(content=(JS / "tools.css").read_text())
        p.evaluate("""async module => {
          const {render} = await import('data:text/javascript;charset=utf-8,' + encodeURIComponent(module));
          window.calls = [];
          const api = {async postJson(url, params) {
            calls.push([url,params]);
            if (url.endsWith("/apply")) return {device_id:"A",action:"night",volume:7,verified:true};
            return {device_id:"A", revision:"a".repeat(64), choices:[
              {ref:"b",action:"night"},{ref:"c",action:"scene",id:2,label:"Party",scene_revision:"v2"}],
              assignments:{"1":{choice:"b",enabled:true},"2+3":{choice:"c",enabled:true}}};
          }};
          await render({root:document.querySelector("#root"),id:"A",api,
            rooms:[{device_id:"A",name:"Desk"}], openScene:view=>window.opened=view,
            t:(a,b)=>b,signal:new AbortController().signal});
        }""", (JS / "buttons.mjs").read_text())
        pad = p.get_by_role("button", name="Preset 1", exact=True)
        pad.click()
        run = p.get_by_role("button", name="Run", exact=True)
        expect(run).to_have_count(0)
        pad.hover()
        p.mouse.down()
        p.wait_for_timeout(1550)
        p.mouse.up()
        expect(run).to_be_visible()
        p.once("dialog", lambda dialog: dialog.dismiss())
        run.click()
        assert p.evaluate("calls.length") == 1
        p.once("dialog", lambda dialog: dialog.accept())
        run.click()
        expect(p.get_by_role("status")).to_contain_text("Verified volume: 7%")
        assert p.evaluate("calls[1]") == ["/api/lab/buttons/apply", {
            "device_id": "A", "gesture": "1", "confirm": True, "revision": "a"*64,
        }]
        cdp = p.context.new_cdp_session(p)
        points = []
        for key in (2, 3):
            box = p.get_by_role("button", name=f"Preset {key}", exact=True).bounding_box()
            points.append({"x": box["x"]+10, "y": box["y"]+10, "id": key})
        cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": points})
        p.wait_for_timeout(200)
        cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
        p.get_by_role("button", name="Open scene").click()
        assert p.evaluate("window.opened") == {"id": 2, "revision": "v2"}
        assert p.evaluate("calls.filter(([url]) => url.endsWith('/apply')).length") == 1
        browser.close()


@pytest.mark.parametrize("reply", ["confirmed", "wrong_station"])
def test_duplicate_labels_and_independent_playback_receipt(reply: str) -> None:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844}, offline=True)
        page.set_content('<body class="lab-mode"><div id="root"></div></body>')
        page.evaluate("""async ([source, outcome]) => {
          const {render} = await import('data:text/javascript;charset=utf-8,' + encodeURIComponent(source));
          const path = "/api/lab/buttons";
          window.calls = [];
          const api = {async postJson(url, params) {
            calls.push(url);
            if (url === path + "/apply") return {device_id:"A", action:"station", verified:true,
              station_id:outcome==="confirmed" ? 9 : 8};
            if (url !== path || calls.length === 3) throw Error("Catalogue unavailable");
            return {device_id:"A", revision:"a".repeat(64), choices:[
              {ref:"b", action:"station", id:8, label:"Coast"},
              {ref:"c", action:"station", id:9, label:"Coast"},
              {ref:"d", action:"station", id:10, label:"Hill"}],
              assignments:{"1":{choice:"c",enabled:true}}};
          }};
          await render({root:document.querySelector("#root"),id:"A",api,
            rooms:[{device_id:"A",name:"Desk"}],t:(de,en)=>en,signal:new AbortController().signal});
        }""", [(JS / "buttons.mjs").read_text(), reply])
        page.get_by_role("button", name="Preview").click()
        prompts = []
        page.once("dialog", lambda dialog: (prompts.append(dialog.message), dialog.accept()))
        page.get_by_role("button", name="Run").click()
        status = page.get_by_role("status")
        if reply == "confirmed":
            expect(status).to_contain_text("Radio reports playback.")
            expect(status).to_contain_text("Reload shortcuts")
        else:
            expect(status).to_contain_text("Not confirmed")
            expect(status).not_to_contain_text("Radio reports playback.")
        expect(page.get_by_role("button", name="Preview")).to_be_disabled()
        expect(page.get_by_label("Action").locator("option")).to_have_text(
            ["Station: Coast · #8", "Station: Coast · #9", "Station: Hill"]
        )
        assert len(prompts) == 1 and "Station: Coast · #9" in prompts[0]
        if reply == "confirmed":
            page.get_by_role("button", name="Reload").click()
            expect(page.get_by_role("button", name="Preview")).to_be_enabled()
        assert page.evaluate("calls.filter(url => url.endsWith('/apply')).length") == 1
        browser.close()
