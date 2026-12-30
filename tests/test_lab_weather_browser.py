"""Clock drift and resume in an offline browser; no device or weather endpoint."""
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect, sync_playwright

pytestmark = [pytest.mark.browser, pytest.mark.integration]
SOURCE = Path(__file__).parents[1] / "basswiesn/app/static/js/lab-tools/environment.mjs"


@pytest.fixture
def panel() -> Iterator[Page]:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(offline=True)
        page.set_default_timeout(4000)
        page.set_content("<article></article>")
        page.evaluate("""async source => {
          const mod = await import('data:text/javascript;charset=utf-8,' + encodeURIComponent(source));
          const clock = Date.now;
          window.gap = 0;
          Date.now = () => clock() + gap;
          window.calls = [];
          window.pauseRequest = false;
          window.current = {
            server_ms:1700000000000, timezone:"Europe/Berlin", revision:5, weather_enabled:true,
            weather:{temperature_c:10, observed_at:1700000000, expires_at:1700003600,
              condition:"rain", source:"LOCAL_OBSERVATION"},
            radio_contacted:false, external_request:false
          };
          const request = async (method,url,body) => {
            calls.push([method,url,body]);
            const data = structuredClone(current);
            if (pauseRequest) {
              pauseRequest = false;
              await new Promise(resolve => { window.finish=resolve; });
            }
            return data;
          };
          window.visible = value => {
            Object.defineProperty(document,"hidden",{configurable:true,value:!value});
            document.dispatchEvent(new Event("visibilitychange"));
          };
          window.wake = () => {visible(false); visible(true);};
          window.owner = new AbortController();
          const api = {getJson:url=>request("GET",url), postJson:(url,body)=>request("POST",url,body)};
          await mod.renderEnvironment({id:"A",rooms:[],t:(de,en)=>en,signal:owner.signal,api},
            document.querySelector("article"));
        }""", SOURCE.read_text())
        expect(page.locator("[data-weather]")).to_contain_text("10 °C")
        yield page
        browser.close()


def test_sleep_without_visibility_event_reloads_only_local_time(panel: Page) -> None:
    panel.evaluate("gap += 7200000; current.server_ms += gap; current.weather = null")
    expect(panel.locator("[data-weather]")).to_contain_text("No current observation")
    expect(panel.locator("[data-clear-weather]")).to_be_hidden()
    assert panel.evaluate("calls.map(c=>c.slice(0,2))") == [["GET", "/api/lab/weather"]] * 2
    panel.evaluate("owner.abort(); wake()")
    assert panel.evaluate("calls.length") == 2


def test_resume_cannot_rebase_a_draft_onto_another_operators_revision(panel: Page) -> None:
    panel.locator("summary").click()
    panel.locator("[name=temperature]").fill("12")
    panel.evaluate("current.revision++; current.weather.temperature_c=11; wake()")
    expect(panel.locator("[data-weather]")).to_contain_text("11 °C")
    expect(panel.locator("[name=temperature]")).to_have_value("12")
    expect(panel.locator("[data-status]")).to_contain_text("Cancel to discard")
    expect(panel.get_by_role("button", name="Save")).to_be_disabled()
    panel.evaluate("document.querySelector('form').requestSubmit()")
    assert panel.evaluate("calls.map(c=>c[0])") == ["GET", "GET"]
    panel.get_by_role("button", name="Cancel").click()
    expect(panel.locator("[name=temperature]")).to_have_value("")
    expect(panel.get_by_role("button", name="Save")).to_be_enabled()


@pytest.mark.parametrize("method", ["POST", "GET"])
def test_wake_during_request_discards_old_result_and_never_replays_write(panel: Page, method: str) -> None:
    panel.evaluate("pauseRequest=true")
    if method == "POST":
        panel.locator("summary").click()
        panel.locator("[name=temperature]").fill("9")
        panel.get_by_role("button", name="Save").click()
    else:
        panel.locator("[data-refresh-weather]").click()
    panel.evaluate("current.revision++; current.weather=null; wake()")
    expect(panel.locator("[data-clock]")).to_have_text("—")
    expect(panel.locator("[data-weather]")).to_have_text("")
    panel.evaluate("finish()")
    expect(panel.locator("[data-weather]")).to_contain_text("No current observation")
    assert panel.evaluate("calls.map(c=>c[0])") == ["GET", method, "GET"]


def test_expiry_hides_clear_even_when_the_clock_kept_ticking(panel: Page) -> None:
    panel.evaluate("current.server_ms = current.weather.expires_at * 1000 - 400; wake()")
    expect(panel.locator("[data-weather]")).to_contain_text("Observation expired.")
    expect(panel.locator("[data-clear-weather]")).to_be_hidden()
    assert panel.evaluate("calls.length") == 2

def test_cache_restore_preserves_draft_if_revision_is_unchanged(panel: Page) -> None:
    panel.locator("summary").click()
    panel.locator("[name=temperature]").fill("12")
    panel.evaluate("""dispatchEvent(new PageTransitionEvent("pagehide",{persisted:true}));
                      current.server_ms += 60000; current.timezone = 'UTC'; wake();
                      dispatchEvent(new PageTransitionEvent("pageshow",{persisted:true}))""")
    expect(panel.locator("[data-clock]")).to_contain_text("UTC")
    expect(panel.locator("[name=temperature]")).to_have_value("12")
    expect(panel.get_by_role("button", name="Save")).to_be_enabled()
    assert panel.evaluate("calls.map(c=>c[0])") == ["GET", "GET"]


def test_submit_right_after_wake_only_reloads_before_using_the_clock(panel: Page) -> None:
    panel.locator("summary").click()
    panel.locator("[name=temperature]").fill("12")
    panel.evaluate("""gap += 7200000; current.server_ms += gap; current.weather = null;
                      document.querySelector("form").requestSubmit()""")
    expect(panel.locator("[data-weather]")).to_contain_text("No current observation")
    assert panel.evaluate("calls.map(c=>c[0])") == ["GET", "GET"]
