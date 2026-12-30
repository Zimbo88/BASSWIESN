"""Click the real audio module with isolated browser storage, fake API and silent output."""
from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright


pytestmark = [pytest.mark.browser, pytest.mark.integration]
JS = Path(__file__).resolve().parents[1] / "basswiesn/app/static/js/lab-tools"


@pytest.fixture
def panel():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844}, offline=True)
        page.set_default_timeout(3500)
        unexpected = []
        page.on("pageerror", lambda error: unexpected.append(str(error)))
        page.on("request", lambda r: None if r.url.startswith(("blob:", "data:")) else unexpected.append(r.url))
        page.set_content("""<body class="lab-mode"><div id="view-lab" class="view is-active">
          <div id="lab-tools"><div id="pane"></div></div>
          <div id="smart-lab"></div></div></body>""")
        page.add_style_tag(path=JS.parents[1] / "app.css")
        page.add_style_tag(content=(JS / "tools.css").read_text())
        page.add_script_tag(path=JS.parent / "smart-announcement.js")
        page.evaluate("""async ({audio,eq}) => {
          const src = data => 'data:text/javascript;charset=utf-8,' + encodeURIComponent(data);
          const {render} = await import(src(audio.replace('./eq-preview.mjs', src(eq))));
          window.slots = {};
          Object.defineProperty(window, 'localStorage', {value:{
            getItem:key=>slots[key]??null, setItem:(key,v)=>slots[key]=v, removeItem:key=>delete slots[key]
          }});
          window.calls = []; window.output = [];
          window.BasswiesnApi = {};
          window.BasswiesnI18n = {normalizeLanguage: lang => lang};
          window.AudioContext = class {
            state = "running";
            async resume() {}
            async close() { output.push("close"); }
            createBuffer(count,n,rate) {return {getChannelData:()=>new Float32Array(n)};}
            createBufferSource() {return {connect(){},disconnect(){},
              start(){output.push("start");},stop(){output.push("stop");}};}
          };
          window.mount = async de => {
            document.documentElement.lang = de ? "de" : "en";
            window.controller?.abort();
            window.controller = new AbortController();
            const id = "020000000030";
            const api = Object.assign(window.BasswiesnApi, {getJson:async url => {
              calls.push({url});
              if (url !== "/api/lab/workbench/devices") throw Error("Unexpected request");
              return {radio_contacted:false, devices:window.saved ?? [{id:"Other",name:"Test"},{id,name:"Test"}]};
            },postJson:async (url,body) => {
              calls.push({url,body});
              if (url.endsWith("/bass-capabilities") && window.delayRead)
                await new Promise(resolve=>{window.finishRead=resolve;});
              if (url.endsWith("/bass-capabilities")) return {
                device_id:id, dry_run:false, path:"/bassCapabilities", actual:-2,
                capabilities:{deviceID:id,bassAvailable:true,bassMin:-4,bassMax:0}
              };
              if (url.endsWith("/settings/bass") && window.delay)
                await new Promise(resolve=>{window.finish=resolve;});
              if (url.endsWith("/settings/bass")) return {
                device_id:id, dry_run:false, verified:-3, status:"VERIFIED", ok:true, applied:1,
                changed:[{setting:"bass",path:"/bass",before:-2,after:window.wrong?-2:-3,verified:true}]
              };
              if (url.endsWith("/announcements/preview")) return {
                status:"preview",planning_only:true,radio_contacted:false,text_stored:false,
                playback_started:false,volume:body.volume,max_volume:body.max_volume
              };
              if (url === window.hold) await new Promise(resolve => { window.complete = resolve; });
              if (url === "/api/lab/announcements/check") return {
                status:"CHECKED",playback_started:false,revision:"a".repeat(48),
                expires_in:45,seconds:1,volume:window.volume ?? 1
              };
              if (url === "/api/lab/announcements/play") return {
                status:"RETURN_VERIFIED",returned:true,clip_dispatched:true,volume:1
              };
              throw Error("Unexpected request");
            }});
            await render({root:document.querySelector("#pane"), id, rooms:[{device_id:id,name:"Test"}],
              t:(a,b)=>de?a:b, signal:controller.signal, api});
          };
        }""", {"audio": (JS / "audio.mjs").read_text(), "eq": (JS / "eq-preview.mjs").read_text()})
        page.add_script_tag(path=JS.parent / "smart-lab.js")
        yield page
        assert not unexpected
        browser.close()


@pytest.mark.parametrize("de", [True, False])
def test_local_preview_and_slots_are_silent_until_explicit_play(panel, de):
    p = panel
    p.evaluate("window.mount", de)
    p.locator("[data-eq-preview] summary").click()
    p.locator("[data-eq-band=mid]").press("ArrowRight")
    p.get_by_role("button", name="Speichern" if de else "Save", exact=True).click()
    assert p.evaluate("window.slots") == {"basswiesn.lab.eq.v1.1": "[0,1,0]"}
    p.get_by_role("button", name="Regler zurücksetzen" if de else "Reset sliders").click()
    p.get_by_role("button", name="Laden" if de else "Load", exact=True).click()
    expect(p.locator("[data-eq-band=mid]")).to_have_value("1")
    assert p.evaluate("window.output") == []
    assert p.evaluate("document.body.scrollWidth <= innerWidth")
    p.get_by_role("button", name="Neutral anhören" if de else "Play neutral").click()
    p.get_by_role("button", name="Mit Reglern anhören" if de else "Play adjusted").click()
    p.evaluate("controller.abort()")
    assert p.evaluate("window.output") == ["start", "stop", "close"] * 2
    assert p.evaluate("window.calls") == []


@pytest.mark.parametrize("wrong", [False, True])
def test_bass_requires_readback_from_the_selected_room(panel, wrong):
    p = panel
    p.evaluate("window.mount", False)
    p.evaluate("value=>window.wrong=value", wrong)
    button = p.locator("[data-set-bass]")
    expect(button).to_be_disabled()
    p.locator("[data-read-bass]").click()
    expect(p.locator("[data-bass-select] option")).to_have_count(5)
    expect(button).to_be_disabled()
    p.locator("[data-bass-select]").select_option("-3")
    p.once("dialog", lambda dialog: dialog.dismiss())
    button.click()
    assert len(p.evaluate("calls")) == 1
    p.once("dialog", lambda dialog: dialog.accept())
    button.click()
    expect(button).to_be_disabled()
    expect(p.locator("[data-bass-result]")).to_contain_text("not confirmed" if wrong else "verified")
    calls = p.evaluate("calls")
    assert len(calls) == 2 and calls[1] == {
        "url": "/api/devices/020000000030/settings/bass",
        "body": {"value": -3, "expected_previous": {"bass": -2}, "dry_run": False},
    }


def test_hidden_tab_requires_fresh_bass_even_if_read_resolves_after_return(panel):
    p = panel
    p.evaluate("window.mount", False)
    p.evaluate("window.delayRead=true")
    read = p.locator("[data-read-bass]")
    read.click()
    p.evaluate("""() => {
        for (const hidden of [true,false]) {
            Object.defineProperty(document,"hidden",{configurable:true,value:hidden});
            document.dispatchEvent(new Event("visibilitychange"));
        }
        window.delayRead=false;
        window.finishRead();
    }""")
    expect(read).to_be_enabled()
    expect(p.locator("[data-bass-select] option")).to_have_count(0)
    expect(p.locator("[data-bass-result]")).to_have_text("Please read again.")
    expect(p.locator("[data-set-bass]")).to_be_disabled()
    read.click()
    expect(p.locator("[data-bass-select]")).to_have_value("-2")
    assert len(p.evaluate("calls")) == 2


def test_hidden_tab_does_not_drop_or_replay_write_receipt(panel):
    p = panel
    p.evaluate("window.mount", False)
    p.evaluate("window.delay=true")
    p.locator("[data-read-bass]").click()
    p.locator("[data-bass-select]").select_option("-3")
    p.once("dialog", lambda dialog: dialog.accept())
    p.locator("[data-set-bass]").click()
    p.evaluate("""() => {
        Object.defineProperty(document,"hidden",{configurable:true,value:true});
        document.dispatchEvent(new Event("visibilitychange"));
        window.finish();
    }""")
    expect(p.locator("[data-bass-result]")).to_contain_text("verified")
    assert len(p.evaluate("calls")) == 2
    expect(p.locator("[data-set-bass]")).to_be_disabled()


def test_event_draft_and_mp3_link_do_not_trigger_playback(panel):
    p = panel
    p.evaluate("window.mount", False)
    p.locator("[data-event]").select_option(label="Timer")
    p.locator("[data-check]").click()
    expect(p.locator("[data-result]")).to_contain_text("No playback")
    p.locator("[data-clip]").click()
    expect(p.locator("#smart-announce-actual summary")).to_be_focused()
    calls = p.evaluate("calls")
    assert [row["url"] for row in calls] == ["/api/announcements/preview"]
    assert calls[0]["body"]["text"] == "Time is up."
    assert not p.evaluate("window.slots")


@pytest.mark.parametrize(("de", "category"), [(True, "Systemmeldung"), (False, "Important warning")])
def test_event_review_checks_the_same_room_and_level_before_separate_consent(panel, de, category):
    p = panel
    p.evaluate("window.mount", de)
    review = p.locator("[data-clip]")
    expect(review).to_be_disabled()
    p.locator("[data-event]").select_option(label=category)
    p.locator("[data-message]").fill("private message")
    p.locator("[data-check]").click()
    review.click()
    clip = p.locator("#smart-announce-actual")
    expect(clip).to_contain_text(category)
    expect(clip).not_to_contain_text("private message")
    assert p.evaluate("calls.length") == 1
    assert not p.evaluate("window.slots")
    room, check, send = (p.locator("#smart-announce-" + key) for key in ("room", "preflight", "send"))
    p.locator("#smart-announce-rooms").click()
    expect(room).to_have_value("")
    expect(room.locator("option")).to_have_count(2)
    p.locator("#smart-announce-audio").set_input_files(
        {"name": "notice.mp3", "mimeType": "audio/mpeg", "buffer": b"fixture"}
    )
    expect(check).to_be_disabled()
    room.select_option("020000000030")
    p.evaluate("window.volume = 2")
    check.click()
    expect(clip).to_contain_text("weicht" if de else "differs")
    expect(send).to_be_disabled()
    p.evaluate("window.volume = 1")
    check.click()
    expect(send).to_be_enabled()
    prompts = []
    p.once("dialog", lambda dialog: (prompts.append(dialog.message), dialog.dismiss()))
    send.click()
    assert category in prompts[0] and "020000000030" in prompts[0] and "private message" not in prompts[0]
    assert p.evaluate("calls.length") == 4
    p.once("dialog", lambda dialog: dialog.accept())
    send.click()
    expect(send).to_be_disabled()
    checked = {"url": "/api/lab/announcements/check",
               "body": {"device_id": "020000000030", "confirm": True, "clip": "Zml4dHVyZQ=="}}
    assert p.evaluate("calls.slice(1)") == [
        {"url": "/api/lab/workbench/devices"}, checked, checked,
        {"url": "/api/lab/announcements/play",
         "body": {"device_id": "020000000030", "revision": "a" * 48, "confirmation": "PLAY_ONCE_AND_RETURN"}},
    ]
    assert not p.evaluate("window.slots")


def test_event_review_rejects_missing_or_ambiguous_room_and_forgets_stale_grant(panel):
    p = panel
    p.evaluate("window.mount", False)
    p.locator("[data-check]").click()
    p.locator("[data-clip]").click()
    rooms, room, send = (p.locator("#smart-announce-" + key) for key in ("rooms", "room", "send"))
    target = {"id": "020000000030", "name": "Test"}
    for saved in [[{"id": "Other", "name": "Test"}], [target, target]]:
        p.evaluate("rows => window.saved = rows", saved)
        rooms.click()
        expect(room.locator("option")).to_have_count(1)
    p.evaluate("target => window.saved = [target]", target)
    rooms.click()
    room.select_option(target["id"])
    audio = p.locator("#smart-announce-audio")
    audio.set_input_files({"name": "clip.mp3", "mimeType": "audio/mpeg", "buffer": b"fixture"})
    p.locator("#smart-announce-preflight").click()
    expect(send).to_be_enabled()
    p.locator("[data-event]").select_option(label="Timer")
    expect(send).to_be_disabled()
    expect(audio).to_have_value("")
    expect(room).to_have_value("")
    expect(p.locator("[data-clip]")).to_be_disabled()
    assert not p.evaluate("calls.some(row => row.url.endsWith('/play'))")


def test_handoff_cannot_reuse_standalone_mp3_selection_or_grant(panel):
    p = panel
    p.evaluate("window.mount", False)
    p.locator("#smart-messages > summary").click()
    p.locator("#smart-announce-actual > summary").click()
    p.locator("#smart-announce-rooms").click()
    room, audio, send = (p.locator("#smart-announce-" + key) for key in ("room", "audio", "send"))
    room.select_option("Other")
    audio.set_input_files({"name": "clip.mp3", "mimeType": "audio/mpeg", "buffer": b"fixture"})
    p.locator("#smart-announce-preflight").click()
    expect(send).to_be_enabled()
    p.locator("[data-check]").click()
    p.locator("[data-clip]").click()
    expect(send).to_be_disabled()
    expect(room).to_have_value("")
    expect(audio).to_have_value("")
    assert [row["url"] for row in p.evaluate("calls")] == [
        "/api/lab/workbench/devices", "/api/lab/announcements/check", "/api/announcements/preview"
    ]


@pytest.mark.parametrize("operation", ["check", "play"])
def test_changed_draft_discards_inflight_check_but_preserves_confirmed_play_receipt(panel, operation):
    p = panel
    p.evaluate("window.mount", False)
    p.evaluate("kind => window.hold = '/api/lab/announcements/' + kind", operation)
    p.locator("[data-check]").click()
    p.locator("[data-clip]").click()
    p.locator("#smart-announce-rooms").click()
    p.locator("#smart-announce-room").select_option("020000000030")
    p.locator("#smart-announce-audio").set_input_files(
        {"name": "clip.mp3", "mimeType": "audio/mpeg", "buffer": b"fixture"}
    )
    send = p.locator("#smart-announce-send")
    p.locator("#smart-announce-preflight").click()
    if operation == "play":
        p.once("dialog", lambda dialog: dialog.accept())
        send.click()
    p.wait_for_function("() => !!window.complete")
    p.locator("[data-level]").fill("3")
    p.evaluate("window.complete()")
    expect(p.locator("#smart-announce-rooms")).to_be_enabled()
    expect(send).to_be_disabled()
    if operation == "play":
        expect(p.locator("#smart-announce-actual")).to_contain_text("Clip delivered")
    else:
        expect(send).to_be_hidden()
    assert p.evaluate("calls.filter(row => row.url.endsWith('/play')).length") == int(operation == "play")
