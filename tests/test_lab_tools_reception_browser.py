"""Use real forms with the in-process catalogue, no listener, radio, or browser traffic."""
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app import db as app_db
from basswiesn.app.models import Station
from basswiesn.app.services import lab_reception as reception

pytestmark = [pytest.mark.browser, pytest.mark.integration]
JS = Path(__file__).parents[1] / "basswiesn/app/static/js/lab-tools"


@pytest.mark.parametrize("de", [True, False])
def test_register_analogue_and_digital_programmes(de):
    endpoint = "/api/lab/reception"
    commands = {"tuner": reception.Tuner, "programme": reception.Programme, "remove": reception.Remove}

    def request(url, data=None):
        with app_db.SessionLocal() as db:
            if data is not None:
                assert url.startswith(endpoint + "/")
                kind = url.rsplit("/", 1)[1]
                revision = data.pop("revision")
                reception.change(db, revision, commands[kind].model_validate(data))
            else:
                assert url == endpoint
            return reception.describe(db)

    with app_db.SessionLocal() as db:
        db.add_all(Station(name="Coast", stream_url=f"http://10.22.33.44/{part}.mp3",
                           stream_codec="mp3", is_direct_audio=1) for part in ("east", "west"))
        db.commit()
        east, west = [f"Coast · #{s['id']}" for s in reception.describe(db)["stations"]]

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        p = browser.new_page(viewport={"width":390, "height":844}, offline=True)
        p.set_default_timeout(4000)
        p.set_content('<section id="lab-tools"></section>')
        p.add_style_tag(content=(JS / "tools.css").read_text())
        p.expose_function("catalogue", request)
        p.evaluate("""async ({de, source}) => {
          const mod = await import('data:text/javascript;charset=utf-8,' + encodeURIComponent(source));
          await mod.render({t:(a,b)=>de?a:b, root:document.querySelector("#lab-tools"),
            signal:new AbortController().signal,
            api:{getJson:url=>catalogue(url),postJson:(url,data)=>catalogue(url,data)}});
        }""", {"de":de, "source":(JS / "reception.mjs").read_text()})
        p.get_by_label("Tunername" if de else "Tuner name").fill("Empfang")
        p.get_by_label("Vorgesehener Decoder" if de else "Planned decoder").select_option("external")
        p.get_by_role("button", name="Tuner speichern" if de else "Save tuner").click()
        name = p.get_by_label("Sendername" if de else "Station name")
        save = p.get_by_role("button", name="Sender speichern" if de else "Save programme")
        name.fill("FM 1")
        local = p.get_by_label("Lokaler Sender (optional)" if de else "Local station (optional)")
        expect(local.locator("option")).to_have_text(["Ohne Stream" if de else "No stream", east, west])
        local.select_option(label=west)
        p.get_by_label("Frequenz (MHz)" if de else "Frequency (MHz)").fill("97,1" if de else "97.1")
        save.click()
        expect(p.get_by_text("FM 1", exact=True)).to_be_visible()
        expect(p.locator("section.tools-card")).to_contain_text(west)
        expect(p.get_by_role("status")).to_contain_text(west)
        name.fill("DAB 1")
        p.get_by_label("Empfangsart" if de else "Mode", exact=True).select_option("dab")
        expect(p.get_by_label("Modulation")).to_be_hidden()
        p.get_by_label("Programm-ID (Hex)" if de else "Service ID (hex)").fill("af01")
        save.click()
        expect(p.get_by_text("DAB+ 5C / AF01", exact=False)).to_be_visible()
        name.fill("Private 1")
        p.get_by_label("Empfangsart" if de else "Mode", exact=True).select_option("custom")
        p.get_by_label("Modulation").select_option("nfm")
        p.get_by_label("Frequenz (MHz)" if de else "Frequency (MHz)").fill("147.001234")
        save.click()
        expect(p.get_by_text("NFM · 147.001234 MHz", exact=True)).to_be_visible()
        assert p.evaluate("document.body.scrollWidth <= innerWidth")
        prompts = []
        p.once("dialog", lambda dialog: (prompts.append(dialog.message), dialog.accept()))
        p.get_by_role("button", name="Entfernen" if de else "Remove").first.click()
        assert len(prompts) == 1 and west in prompts[0] and east not in prompts[0]
        expect(p.get_by_text("FM 1", exact=True)).to_have_count(0)
        rows = request(endpoint)["programmes"]
        assert [row["name"] for row in rows] == ["DAB 1", "Private 1"]
        assert rows[-1]["signal"] == {"mode":"custom", "modulation":"nfm", "hz":147_001_234}
        browser.close()


def test_stale_forms_and_unverified_station_readback_never_appear_saved():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        p = browser.new_page(viewport={"width":390, "height":844}, offline=True)
        p.set_default_timeout(4000)
        p.set_content('<section id="lab-tools"></section>')
        p.evaluate("""async source => {
          const mod = await import('data:text/javascript;charset=utf-8,' + encodeURIComponent(source));
          const station = {id: 9, name:'Test', fingerprint:'d'.repeat(64)};
          let current = {revision:1, hardware_access:false, receiver_active:false, radio_contacted:false,
            tuners:[{slot:1, decoder:'rtl_fm', name:'FM'}], programmes:[], stations:[station]};
          window.submits = [];
          await mod.render({t:(_,en)=>en, root:document.querySelector("#lab-tools"),
            signal:new AbortController().signal,
            api:{getJson:async()=>({...current, revision:current.revision++}),
              postJson:async(url,body)=>{
                submits.push(body);
                return {...current, revision:body.revision+1, programmes:[{...body, id:body.revision+1,
                  mapping:'CHANGED', mode:'wbfm', hz:body.signal.hz, station_name:null}]};
              }}});
          window.oldForm = document.querySelectorAll('form')[1];
        }""", (JS / "reception.mjs").read_text())
        p.get_by_label("Station name").fill("Stale")
        p.get_by_label("Frequency (MHz)").fill("101.0")
        p.get_by_role("button", name="Reload reception plan").click()
        expect(p.get_by_label("Station name")).to_have_value("")
        p.evaluate("oldForm.onsubmit(new Event('submit',{cancelable:true}))")
        assert p.evaluate("submits") == []
        p.get_by_label("Station name").fill("New")
        p.get_by_label("Frequency (MHz)").fill("102.0")
        p.get_by_label("Local station (optional)").select_option("9")
        p.get_by_role("button", name="Save programme").click()
        expect(p.get_by_role("status")).to_contain_text("Audio source changed")
        assert p.evaluate("submits.map(body=>body.revision)") == [2]
        browser.close()
