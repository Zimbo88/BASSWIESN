"""Synthetic DOM, offline audio nodes, no server or radio connection."""
from playwright.sync_api import expect, sync_playwright
import pytest

pytestmark = pytest.mark.browser


@pytest.fixture(params=[("chromium", "de"), ("webkit", "en")])
def panel(request):
    engine, lang = request.param
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 360, "height": 720})
        page.set_content('<body class="lab-mode"><section class="panel"></section></body>')
        page.add_style_tag(path="basswiesn/app/static/app.css")
        page.add_script_tag(path="basswiesn/app/static/js/smart-announcement.js")
        page.evaluate("""lang => {
          window.calls = [];
          window.ctxs = [];
          window.AudioContext = class {
            constructor() {
              this.state = "running"; this.currentTime = 0;
              this.offline = new OfflineAudioContext(1, 24000, 44100);
              this.destination = this.offline.destination;
              ctxs.push(this);
            }
            createOscillator() { return this.offline.createOscillator(); }
            createGain() { return this.offline.createGain(); }
            async close() { this.state = "closed"; }
          };
          window.cleanup = window.mountSmartAnnouncement(document.querySelector("section"), {
            async getJson(path) {
              calls.push([path]);
              return {devices:[{id:"D1", name:"Kitchen"}], radio_contacted:false};
            },
            async postJson(path, body) {
              calls.push([path, body]);
              if (path === "/api/lab/announcements/check")
                return {status:"CHECKED",seconds:1,volume:3,expires_in:45,revision:"a".repeat(48),playback_started:false};
              if (path === "/api/lab/announcements/play")
                return {status:"RETURN_VERIFIED",returned:true,clip_dispatched:true,volume:3};
              if (window.rejectPlan) throw new Error(body.text);
              if (window.delayPlan) await new Promise(resolve => { window.complete = resolve; });
              return {status:"preview", radio_contacted:false, planning_only:true, playback_started:false,
                text_stored:false, volume:body.volume, max_volume:body.max_volume};
            }
          }, (de, en) => lang === "de" ? de : en);
        }""", lang)
        yield page, lang, lambda key: page.locator("#smart-announce-" + key)
        browser.close()


def test_tones_render_only_on_gesture_at_bounded_gain_and_cleanup_stops_them(panel):
    page, lang, field = panel
    assert page.evaluate("ctxs.length") == 0
    field("ping").evaluate("button => button.click()")  # not a user gesture
    assert page.evaluate("ctxs.length") == 0
    for key in ["ping", "bell"]:
        field(key).click()
        expect(field("ping")).to_be_disabled()
        peaks = page.evaluate("""async () => {
          const data = (await ctxs.at(-1).offline.startRendering()).getChannelData(0);
          return [data.slice(0, 11025), data.slice(11025)].map(part => Math.max(...part.map(Math.abs)));
        }""")
        assert 0 < peaks[0] <= 0.019
        assert (0 < peaks[1] <= 0.019) if key == "bell" else peaks[1] == 0
        expect(field("ping")).to_be_enabled()
    field("bell").click()
    page.evaluate("cleanup()")
    assert page.evaluate("ctxs.every(ctx => ctx.state === 'closed')")
    assert not page.evaluate("calls")


def test_silent_restore_requires_unchanged_temporary_readback_and_no_intervention(panel):
    page, lang, field = panel
    for mode, value in [("missing", ""), ("failed", ""), ("manual", "3"), ("confirmed", ""),
                        ("confirmed", "0"), ("confirmed", "4"), ("confirmed", "3.1")]:
        field("outcome").select_option(mode)
        if value:
            field("observed").fill(value)
        field("simulate").click()
        expect(field("restore")).to_be_hidden()
    field("observed").fill("3")
    field("simulate").click()
    expect(field("restore")).to_be_visible()
    field("before").fill("0")
    expect(field("restore")).to_be_hidden()
    field("simulate").click()
    expect(page.locator("section")).to_contain_text("nicht lauter" if lang == "de" else "must not raise")
    field("before").fill("12")
    field("during").fill("0")
    field("observed").fill("0")
    field("simulate").click()
    expect(page.locator("section")).to_contain_text("12 → 0 → 0")
    field("restore").click()
    expect(page.locator("section")).to_contain_text("Endwert: 12" if lang == "de" else "final level: 12")
    expect(field("restore")).to_be_hidden()
    assert page.evaluate("!ctxs.length && !calls.length")


def test_target_preview_explicit_only_private_zero_and_stale_result_rejected(panel):
    page, lang, field = panel
    draft = page.locator("details").filter(has=field("check"))
    draft.locator("summary").click()
    field("before").fill("0")
    field("during").fill("0")
    field("message").fill("private message")
    assert page.evaluate("!ctxs.length && !calls.length")
    field("load").click()
    expect(field("check")).to_be_disabled()
    field("target").select_option(label="Kitchen")
    field("check").click()
    accepted = "Entwurf geprüft" if lang == "de" else "Draft checked"
    expect(draft).to_contain_text(accepted)
    assert page.evaluate("calls") == [
        ["/api/lab/workbench/devices"],
        ["/api/announcements/preview", {
            "device_id": "D1", "text": "private message", "language": lang, "volume": 0, "max_volume": 0,
        }],
    ]
    page.evaluate("window.rejectPlan = true")
    field("check").click()
    expect(draft).to_contain_text("nicht bestätigt" if lang == "de" else "unconfirmed")
    expect(draft).not_to_contain_text("private message")
    page.evaluate("() => {window.rejectPlan = false; window.delayPlan = true;}")
    field("check").click()
    field("message").fill("changed")
    page.evaluate("window.complete()")
    expect(draft.get_by_role("status")).to_be_empty()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.evaluate("cleanup()")
    expect(field("message")).to_have_value("")
    assert not page.evaluate("ctxs.length")


def test_clip_needs_independent_check_confirm_and_same_file(panel):
    page, lang, field = panel
    field("actual").locator("summary").click()
    assert not page.evaluate("calls")
    field("rooms").click()
    field("room").select_option(label="Kitchen")
    file = {"name": "voice.mp3", "mimeType": "audio/mpeg", "buffer": b"fixture"}
    field("audio").set_input_files(file)
    expect(field("send")).to_be_disabled()
    field("preflight").click()
    expect(field("send")).to_be_enabled()
    field("audio").set_input_files({**file, "name": "changed.mp3"})
    expect(field("send")).to_be_disabled()
    field("preflight").click()
    page.once("dialog", lambda dialog: dialog.dismiss())
    field("send").click()
    assert len(page.evaluate("calls")) == 3
    page.once("dialog", lambda dialog: dialog.accept())
    field("send").click()
    expect(field("actual")).to_contain_text("Clip übertragen" if lang == "de" else "Clip delivered")
    expect(field("send")).to_be_disabled()
    assert page.evaluate("calls.slice(-2)") == [
        ["/api/lab/announcements/check", {"device_id": "D1", "confirm": True, "clip": "Zml4dHVyZQ=="}],
        ["/api/lab/announcements/play",
         {"device_id": "D1", "revision": "a" * 48, "confirmation": "PLAY_ONCE_AND_RETURN"}],
    ]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.evaluate("cleanup()")
    expect(field("audio")).to_have_value("")
