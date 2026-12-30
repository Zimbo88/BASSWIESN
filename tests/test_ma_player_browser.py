"""The preview must not follow the user to a different room."""

from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.integration, pytest.mark.browser]


@pytest.fixture(params=[("chromium", "de"), ("webkit", "en")])
def player(request):
    engine, language = request.param
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844}, offline=True)
        page.set_default_timeout(3000)
        errors, traffic = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda r: traffic.append(r.url))
        page.set_content(f'<html lang="{language}"><body class="lab-mode"><main id="view-lab" class="is-active">'
                         '<section id="ma-player"></section></main></body></html>')
        page.evaluate("""() => {
            window.actions = [];
            window.preview = {status:"PREVIEW", approval:"a".repeat(48), volume:3, title:"Example"};
            window.result = {status:"PLAYING", title:"Example", volume:3, queue_verified:true, radio_verified:true};
            window.BasswiesnApi = {
                getJson: async () => ({devices:[{id:"ONE", name:"Office"}, {id:"TWO", name:"Attic"}]}),
                postJson: async (path, body) => {
                    if (path.endsWith("/tracks")) {
                        if (window.unavailable) throw {code:"PROVIDER_UNAVAILABLE"};
                        return {items:[{name:"Example", artists:[], item_id:"library://track/1"}]};
                    }
                    actions.push([body.operation, body.device_id, body.item_id]);
                    if (window.hold) return new Promise(resolve => window.resume = resolve);
                    return body.operation === "check" ? preview : result;
                }
            };
        }""")
        page.add_script_tag(path=Path("basswiesn/app/static/js/ma-player.mjs"), type="module")
        panel = page.locator("#ma-player")
        panel.locator("summary").click()
        page.locator("#ma-query").fill("Example")
        panel.locator("button").first.click()
        page.locator("#ma-room").select_option("ONE")
        page.locator("#ma-track").select_option("library://track/1")
        yield page, language
        assert not errors and not traffic
        browser.close()


@pytest.mark.parametrize("change", [{"title": "Replacement"}, {"volume": 21}, {"volume": True}])
def test_changed_library_or_invalid_level_never_offers_playback(player, change):
    page, _ = player
    page.evaluate("change => Object.assign(preview, change)", change)
    check = page.locator("#ma-player button").nth(1)
    check.click()
    expect(check).to_be_enabled()
    expect(page.locator("#ma-consent")).to_be_hidden(timeout=1000)
    assert page.evaluate("actions") == [["check", "ONE", "library://track/1"]]


def test_hidden_check_cannot_authorize_another_room_or_an_unavailable_server(player):
    page, language = player
    panel = page.locator("#ma-player")
    search, check, play = [panel.locator("button").nth(i) for i in range(3)]
    page.evaluate("window.hold = true")
    check.click()
    expect(check).to_be_disabled()
    panel.locator("summary").click()
    expect(page.locator("#ma-query")).to_have_value("")
    panel.locator("summary").click()
    page.locator("#ma-query").fill("Example")
    search.click()
    page.locator("#ma-room").select_option("TWO")
    page.locator("#ma-track").select_option("library://track/1")
    page.evaluate("() => {window.hold = false; resume(preview);}")
    expect(play).to_be_hidden()
    check.click()
    page.locator("#ma-consent").check()
    expect(play).to_be_enabled()
    page.evaluate("window.unavailable = true")
    search.click()
    expect(page.locator("#ma-room")).to_be_hidden()
    expect(play).to_be_hidden()
    expect(panel.get_by_role("status")).to_contain_text(
        "nicht erreichbar" if language == "de" else "unavailable", timeout=1000)
    assert page.evaluate("actions") == [
        ["check", "ONE", "library://track/1"], ["check", "TWO", "library://track/1"],
    ]


@pytest.mark.parametrize("change", [{"radio_verified": "false"}, {"title": "Changed"}, {"volume": 4}, {}])
def test_only_the_expected_item_level_and_both_readbacks_allow_an_audio_check(player, change):
    page, language = player
    panel = page.locator("#ma-player")
    check, play = [panel.locator("button").nth(i) for i in (1, 2)]
    check.click()
    page.locator("#ma-consent").check()
    page.evaluate("change => Object.assign(result, change)", change)
    play.click()
    expect(check).to_be_enabled()
    expect(play).to_be_hidden()
    if change:
        expected = "Kein neuer Versuch" if language == "de" else "No retry"
    else:
        expected = "Ton bitte selbst prüfen" if language == "de" else "Check audible output yourself"
    expect(panel.get_by_role("status")).to_contain_text(expected, timeout=1000)
    assert page.evaluate("actions") == [
        ["check", "ONE", "library://track/1"], ["play", "ONE", "library://track/1"],
    ]


@pytest.mark.parametrize("engine,language,width", [("chromium", "de", 390), ("webkit", "en", 430)])
def test_ma_approval(engine, language, width):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(
            server.url + "/api/system/settings",
            json={
                "ui_mode": "lab",
                "web_language": language,
                "first_run_warning_required": "false",
                "show_startup_warning": "false",
            },
        ).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=True, has_touch=True)
        page.set_default_timeout(7000)
        operations, errors = [], []

        def intercept(route):
            request = route.request
            if not request.url.startswith(server.url + "/"):
                return route.abort()
            path = request.url.removeprefix(server.url).split("?", 1)[0]
            if path == "/api/lab/workbench/devices":
                return route.fulfill(
                    json={"devices": [{"id": "ONE", "name": "Office"}, {"id": "TWO", "name": "Attic"}]}
                )
            if path == "/api/lab/music-assistant/tracks":
                assert request.post_data_json == {"query": "Example"}
                return route.fulfill(
                    json={"items": [{"name": "<b>Books</b>", "artists": [], "item_id": "library://track/1"}]}
                )
            if path == "/api/lab/music-assistant/audition":
                data = request.post_data_json
                operations.append((data["device_id"], data["operation"]))
                if data["operation"] == "check":
                    return route.fulfill(
                        json={
                            "status": "PREVIEW",
                            "approval": data["device_id"],
                            "title": "<b>Books</b>",
                            "volume": 2,
                        }
                    )
                assert data["approval"] == data["device_id"] == "TWO"
                return route.fulfill(json={"status": "DIVERGED"})
            return route.continue_()

        page.route("**/*", intercept)
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(server.url, wait_until="domcontentloaded")
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        page.locator("#mobile-pages").select_option("lab")
        lab = page.locator("#ma-player")
        lab.locator("summary").click()
        page.locator("#ma-query").fill("Example")
        search, check, start = [lab.locator("button").nth(i) for i in range(3)]
        search.click()
        page.locator("#ma-room").select_option("ONE")
        page.locator("#ma-track").select_option("library://track/1")
        assert not operations
        check.click()
        expect(start).to_be_disabled()
        expect(lab.get_by_role("status")).to_contain_text("<b>Books</b>")
        page.locator("#ma-consent").check()
        expect(start).to_be_enabled()
        page.locator("#ma-room").select_option("TWO")
        expect(start).to_be_hidden()
        check.click()
        page.locator("#ma-consent").check()
        start.click()
        expect(lab.get_by_role("status")).to_contain_text(
            "Kein neuer Versuch" if language == "de" else "No retry"
        )
        assert operations == [("ONE", "check"), ("TWO", "check"), ("TWO", "play")]
        assert not errors
        browser.close()
