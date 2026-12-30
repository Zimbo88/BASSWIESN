"""Exercise real panel controls and API client against a local, fake fetch."""
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect, sync_playwright

pytestmark = [pytest.mark.browser, pytest.mark.integration]
STATIC = Path("basswiesn/app/static")


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        yield browser
        browser.close()


@pytest.fixture
def panel(browser: Browser) -> Iterator[Page]:
    page = browser.new_page(viewport={"width": 390, "height": 844})
    errors: list[str] = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.route("**/*", lambda route: route.abort())
    page.clock.install()
    page.set_content("""<html lang="de"><body class="lab-mode">
        <section id="view-multiroom" class="view is-active">
          <section id="zone-observation" class="panel lab-only"></section>
        </section></body></html>""")
    page.add_style_tag(path=STATIC / "app.css")
    page.evaluate("""() => {
        window.calls = [];
        window.devices = [{id:"A", name:"Office"}, {id:"B", name:"Kitchen"}, {id:"C", name:"<img>"},
                          {id:"D", name:"Hidden", protected:true}];
        window.snapshot = {
          topology:"CONSISTENT", master_device_id:"A", playback:"PLAYING", acoustic_sync_verified:false,
          rooms:["A","B"].map((device_id, index) => ({device_id, master_device_id:"A",
            role: index ? "MEMBER" : "MASTER", source:"AUX", play_status:"PLAY_STATE", issues:[]}))
        };
        window.fetch = async (url, options) => {
          calls.push([options.method || "GET", url, options.body ? JSON.parse(options.body) : null]);
          window.lastSignal = options.signal;
          // Deliberately allow an aborted call to return a late success.
          if (window.hold) await new Promise(resolve => window.release = resolve);
          if (window.fail) return Response.json({detail:{code:"RADIO_BUSY",message:"private data"}}, {status:409});
          return Response.json(url.endsWith("/devices") ? {devices} : snapshot);
        };
    }""")
    page.add_script_tag(path=STATIC / "js/api.js")
    page.add_script_tag(path=STATIC / "js/zone-observation.js")
    yield page
    page.close()
    assert not errors


def choose_rooms(page: Page) -> None:
    page.locator("#zone-observation-rooms").click()
    page.get_by_label("Office").check()
    page.get_by_label("Kitchen").check()


def test_observation_is_explicit_serial_bounded_and_reports_role_changes(panel: Page) -> None:
    start = panel.locator("#zone-observation-start")
    expect(start).to_be_disabled()
    assert panel.evaluate("calls") == []
    panel.locator("#zone-observation-rooms").click()
    expect(panel.get_by_role("checkbox")).to_have_count(3)
    expect(panel.locator("img")).to_have_count(0)
    expect(panel.locator("input:checked")).to_have_count(0)
    panel.get_by_label("Office").check()
    expect(start).to_be_disabled()
    panel.get_by_label("Kitchen").check()
    assert panel.evaluate("calls") == [["GET", "/api/lab/workbench/devices", None]]
    start.click()
    expect(start).to_be_disabled()
    expect(panel.locator("li")).to_contain_text("Gruppe bestätigt · Wiedergabe")
    assert len(panel.locator("li time").inner_text()) == 8
    panel.evaluate("""() => {
        snapshot.playback = "BUFFERING";
        snapshot.master_device_id = "B";
        for (const room of snapshot.rooms) {
            room.master_device_id = "B";
            room.role = room.device_id === "A" ? "MEMBER" : "MASTER";
            room.play_status = "BUFFERING_STATE";
        }
        snapshot.rooms.reverse();
    }""")
    panel.clock.fast_forward(10100)
    expect(panel.locator("li").last).to_contain_text("Rollenwechsel: Office: Hauptradio → Mitglied")
    expect(panel.locator("li").last).to_contain_text("Puffert: Office, Kitchen")
    panel.evaluate("""() => {
        snapshot.topology = "DIVERGED";
        snapshot.master_device_id = null;
        snapshot.rooms[1].issues = ["MEMBERSHIP_MISMATCH"];
    }""")
    for _ in range(4):
        panel.clock.fast_forward(10100)
    expect(panel.locator("li")).to_have_count(6)
    expect(panel.locator(".event-list")).to_contain_text("Mitglieder weichen ab")
    expect(panel.locator("#zone-observation")).to_contain_text("Ob der Ton synchron ist")
    expect(start).to_be_enabled()
    panel.clock.fast_forward(65000)
    assert panel.evaluate("calls.slice(1)") == [
        ["POST", "/api/lab/firmware/zone/observe", {"confirm": True, "device_ids": ["A", "B"]}]
    ] * 6
    assert panel.evaluate("document.documentElement.scrollWidth <= innerWidth")


@pytest.mark.parametrize("interrupt", ["stop", "rooms", "mode", "view", "deadline"])
def test_inflight_read_is_cancelled_and_late_result_cannot_restart(panel: Page, interrupt: str) -> None:
    choose_rooms(panel)
    panel.evaluate("window.hold = true")
    panel.locator("#zone-observation-start").click()
    panel.clock.fast_forward(25000)
    assert panel.evaluate("calls.length") == 2
    if interrupt == "stop":
        panel.locator("#zone-observation-stop").click()
    elif interrupt == "rooms":
        panel.get_by_label("Office").uncheck()
    elif interrupt == "mode":
        panel.evaluate('document.body.className = "standard-mode"')
    elif interrupt == "view":
        panel.evaluate('document.querySelector(".view").classList.remove("is-active")')
    else:
        panel.clock.fast_forward(35000)
    assert panel.evaluate("lastSignal.aborted")
    expect(panel.locator("#zone-observation-start")).to_be_disabled()
    panel.evaluate("release()")
    panel.clock.fast_forward(70000)
    assert panel.evaluate("calls.length") == 2
    expect(panel.locator("li")).to_have_count(0)


def test_keeps_duplicate_names_distinct_caps_rooms_and_forgets_choices_on_exit(panel: Page) -> None:
    panel.evaluate("""window.devices = Array.from({length:9}, (_, i) => ({id:"R"+i, name:"Office"}))""")
    panel.locator("#zone-observation-rooms").click()
    for i in range(8):
        panel.get_by_label(f"Office · R{i}").check()
    expect(panel.get_by_label("Office · R8")).to_be_disabled()
    panel.get_by_label("Office · R0").uncheck()
    expect(panel.get_by_label("Office · R8")).to_be_enabled()
    panel.evaluate('document.body.className = "standard-mode"')
    expect(panel.locator("#zone-observation")).to_be_hidden()
    panel.evaluate('document.body.className = "lab-mode"')
    expect(panel.locator("input")).to_have_count(0)
    expect(panel.locator("#zone-observation-start")).to_be_disabled()
    assert panel.evaluate("calls.length") == 1


@pytest.mark.parametrize("failure", ["wrong_room", "wrong_master", "identity", "http", "acoustic_claim"])
def test_inconsistent_reports_and_errors_stop_in_english(panel: Page, failure: str) -> None:
    panel.evaluate('document.documentElement.lang = "fr"')
    choose_rooms(panel)
    panel.evaluate({
        "wrong_room": 'snapshot.rooms[1].device_id = "C"',
        "wrong_master": 'snapshot.master_device_id = "C"',
        "identity": """() => {
            Object.assign(snapshot, {topology:"INCOMPLETE", master_device_id:null, playback:"UNKNOWN"});
            Object.assign(snapshot.rooms[1], {role:"UNKNOWN", master_device_id:null, play_status:null,
                                              source:null, issues:["IDENTITY_MISMATCH"]});
        }""",
        "http": "window.fail = true",
        "acoustic_claim": "snapshot.acoustic_sync_verified = true",
    }[failure])
    panel.get_by_role("button", name="Start observation").click()
    expect(panel.get_by_role("status")).to_contain_text("Observation stopped" if failure == "identity" else "Stopped.")
    expect(panel.locator("#zone-observation")).not_to_contain_text("private data")
    if failure == "identity":
        expect(panel.locator(".event-list")).to_contain_text("Identity mismatch")
    else:
        expect(panel.locator("li")).to_have_count(0)
    if failure == "http":
        expect(panel.get_by_role("status")).to_contain_text("already being checked")
    panel.clock.fast_forward(65000)
    assert panel.evaluate("calls.length") == 2
