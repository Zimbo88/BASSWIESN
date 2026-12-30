"""Use the browser's real audio graph but render to memory, never to a speaker."""

import pytest
from playwright.sync_api import expect, sync_playwright

pytestmark = pytest.mark.browser


@pytest.fixture(params=[("chromium", "de"), ("webkit", "en")])
def panel(request):
    engine, lang = request.param
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 360, "height": 720})
        errors, requests = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route("**/*", lambda route: (requests.append(route.request.url), route.abort()))
        page.set_content('<body class="lab-mode"><details open><summary>Test</summary><section></section></details></body>')
        page.add_style_tag(path="basswiesn/app/static/app.css")
        page.add_script_tag(path="basswiesn/app/static/js/smart-stereo.js")
        page.evaluate("""lang => {
          window.sessions = [];
          window.AudioContext = class {
            constructor() {
              this.state = window.hold ? "suspended" : "running";
              this.currentTime = 0;
              this.offline = new OfflineAudioContext(2, 96000, 48000);
              this.destination = this.offline.destination;
              sessions.push(this);
            }
            async resume() { await new Promise(resolve => { window.release = resolve; }); }
            createOscillator() { return this.offline.createOscillator(); }
            createGain() { return this.offline.createGain(); }
            createChannelMerger(count) { return this.offline.createChannelMerger(count); }
            async close() { this.state = "closed"; }
          };
          window.cleanup = window.mountSmartStereo(document.querySelector("section"),
            new Proxy({}, {get() { throw new Error("no API access"); }}),
            (de, en) => lang === "de" ? de : en);
        }""", lang)
        yield page, lang, lambda key: page.locator("#smart-stereo-" + key)
        assert not errors and not requests
        browser.close()


def test_actual_stereo_then_arithmetic_mono_at_low_peak_on_gesture_only(panel):
    page, lang, field = panel
    assert page.evaluate("sessions.length") == 0
    field("play").evaluate("button => button.click()")
    assert page.evaluate("sessions.length") == 0
    field("play").click()
    expect(field("play")).to_be_disabled()
    expect(field("stop")).to_be_enabled()
    result = page.evaluate("""async () => {
      const buffer = await sessions[0].offline.startRendering();
      const left = buffer.getChannelData(0), right = buffer.getChannelData(1);
      let peak = 0, error = 0, crossings = [0,0], separation = [0,0], tail = 0;
      for (let i = 0; i < 48000; i++) {
        const mono = (left[i] + right[i]) / 2;
        const l = left[i+48000], r = right[i+48000];
        peak = Math.max(peak, Math.abs(l), Math.abs(r), Math.abs(left[i]), Math.abs(right[i]));
        error = Math.max(error, Math.abs(l - mono), Math.abs(r - mono), Math.abs(l - r));
        if (i > 0) {
          if (left[i-1] <= 0 && left[i] > 0) crossings[0]++;
          if (right[i-1] <= 0 && right[i] > 0) crossings[1]++;
        }
        if (i < 14400) separation[0] = Math.max(separation[0], Math.abs(right[i]));
        if (i > 24000) separation[1] = Math.max(separation[1], Math.abs(left[i]));
        if (i > 40000) tail = Math.max(tail, Math.abs(l), Math.abs(r));
      }
      return {peak, error, crossings, separation, tail};
    }""")
    assert 0.015 < result["peak"] <= 0.0161
    assert result["error"] < 0.0001
    assert result["separation"] == [0, 0] and result["tail"] == 0
    low, high = result["crossings"]
    assert 170 <= low <= 174 and 296 <= high <= 300
    expect(field("play")).to_be_enabled()
    expect(page.get_by_role("status")).to_have_text("Vergleich beendet." if lang == "de" else "Comparison finished.")
    assert page.evaluate("sessions[0].state === 'closed' && document.documentElement.scrollWidth <= innerWidth")


def test_muting_stopping_hiding_and_cleanup_cannot_restart_preview(panel):
    page, lang, field = panel
    field("play").click()
    field("mute").check()
    expect(field("play")).to_be_disabled()
    field("mute").uncheck()
    expect(field("play")).to_be_enabled()
    assert page.evaluate("sessions.length === 1 && sessions[0].state === 'closed'")
    field("play").click()
    field("stop").click()
    expect(field("stop")).to_be_disabled()
    field("play").click()
    page.locator("summary").click()
    page.wait_for_function("sessions.every(s => s.state === 'closed')")
    page.locator("summary").click()
    field("play").click()
    page.evaluate("document.body.classList.remove('lab-mode')")
    page.wait_for_function("sessions.every(s => s.state === 'closed')")
    field("play").click()
    assert page.evaluate("sessions.length") == 4
    page.evaluate("() => {document.body.classList.add('lab-mode'); window.hold = true;}")
    field("play").click()
    page.evaluate("() => {cleanup(); release();}")
    expect(field("play")).to_be_disabled()
    expect(page.get_by_role("status")).to_be_empty()
    assert page.evaluate("sessions.length === 5 && sessions.every(s => s.state === 'closed')")


def test_browser_without_audio_does_not_report_completion(panel):
    page, lang, field = panel
    page.evaluate("window.AudioContext = undefined")
    field("play").click()
    expect(page.get_by_role("status")).to_contain_text("nicht verfügbar" if lang == "de" else "unavailable")
    expect(field("play")).to_be_enabled()
    expect(field("stop")).to_be_disabled()
    assert page.evaluate("sessions.length") == 0
