"""Use the real LAB parser, a loopback web server and a simulated inspector."""

import io
import wave

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app import db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device, MediaItem, MediaRoot
from basswiesn.app.routers import native_media
from browser_dashboard import open_dashboard
from test_mobile_release import _LiveServer
from test_native_browse import ACCOUNT, ADDRESS, ALBUM, DEVICE_ID, MARKER, MULTIPLE, SECOND, TRACK, Library
from test_native_browse import page as catalog
from test_settings_write_safety import BUILD, info

pytestmark = [pytest.mark.integration, pytest.mark.browser]


@pytest.mark.parametrize("engine,language,width", [("chromium", "de", 390), ("webkit", "fr", 430)])
def test_native_catalog_and_inspector(engine, language, width, monkeypatch):
    monkeypatch.setenv("BASSWIESN_MEDIA_ENABLED", "true")
    with db.SessionLocal() as session:
        session.add_all([MediaRoot(id=1, path="unused", enabled=True),
                         MediaItem(id=17, root_id=1, title="Example", relative_path="private-path")])
        session.commit()
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", trust_env=False, json={
            "ui_mode": "lab", "web_language": language, "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=True, has_touch=True)
        requests, errors = [], []
        partial = False

        def intercept(route):
            request = route.request
            if not request.url.startswith(server.url + "/"):
                return route.abort()
            path = request.url.removeprefix(server.url).split("?", 1)[0]
            if path == "/api/lab/workbench/devices":
                return route.fulfill(json={"devices": [{"id": "A"}, {"id": "B"}]})
            if path.startswith(("/api/lab/native-media/", "/api/lab/firmware/")):
                requests.append(path)
            if path == "/api/lab/firmware/A/media":
                if partial:
                    return route.fulfill(json={"status": "OBSERVED", "readings": [
                        {"topic": "UPNP", "state": "READ_BACK", "values": {"ready": 1, "listed": 2}},
                        {"topic": "selection", "state": "UNAVAILABLE", "values": {}},
                    ]})
                return route.fulfill(json={"status": "OBSERVED", "readings": [
                    {"topic": "UPNP", "state": "READ_BACK", "values": {"ready": 1, "listed": 2}},
                    {"topic": "selection", "state": "READ_BACK", "values": {"track": "Example"}},
                    {"topic": "rating", "state": "READ_BACK", "values": {"rating": "UP"}},
                ]})
            return route.continue_()

        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("dialog", lambda dialog: dialog.accept())
        page.route("**/*", intercept)
        open_dashboard(page, server.url, mode="lab")
        page.locator("#mobile-pages").select_option("lab")
        panel = page.locator("#native-media-lab")
        expect(panel).to_be_visible()
        expect(panel).to_have_attribute("lang", "de" if language == "de" else "en")
        inspect = panel.locator("#nm-inspect")
        expect(inspect).to_be_disabled()
        page.locator("#fw-open").click()
        page.locator("#fw-target").select_option("A")
        assert not requests
        inspect.click()
        expect(panel.locator("#nm-live")).to_contain_text("1/2")
        expect(panel.locator("#nm-live")).to_contain_text("Positiv bewertet" if language == "de" else "Thumbs up")
        # A settings refresh may re-apply the same language, theme and saved
        # target between rendering the match button and tapping it on WebKit.
        assert panel.locator("#nm-match").evaluate("""async button => {
            document.documentElement.lang = document.documentElement.lang;
            document.body.classList.toggle("test-theme");
            const select = document.getElementById("fw-target");
            const selected = select.value;
            select.replaceChildren(...Array.from(select.options, o => new Option(o.text, o.value)));
            select.value = selected;
            await new Promise(resolve => requestAnimationFrame(resolve));
            return button.isConnected && select.value === selected;
        }""")
        panel.locator("#nm-match").click()
        local = panel.locator("#nm-library")
        expect(local.locator("li")).to_contain_text("Example")
        assert "private-path" not in local.inner_html()
        local.locator("li button").click()
        expect(local.locator("li button")).to_have_text("Favorit entfernen" if language == "de" else "Remove favorite")
        local.locator("#nm-starred").check()
        local.locator("#nm-lookup").click()
        expect(local.locator("li")).to_have_count(1)
        local.locator("li button").click()
        expect(local.locator("li")).to_have_count(0)
        assert requests == ["/api/lab/firmware/A/media"] + [
            "/api/lab/native-media/library", "/api/lab/native-media/library/17/favorite"
        ] * 2
        requests.clear()
        # A→B→A looks like the same room at completion but is a new selection.
        page.evaluate("""async () => {
            const api = window.BasswiesnApi, original = api.postJson;
            let release;
            api.postJson = () => new Promise(resolve => { release = resolve; });
            document.getElementById("nm-inspect").click();
            api.postJson = original;
            const select = document.getElementById("fw-target");
            for (const id of ["B", "A"]) {
                select.value = id;
                select.dispatchEvent(new Event("change", {bubbles:true}));
            }
            release({status:"OBSERVED", readings:[{topic:"selection",values:{track:"Stale title"}}]});
            await new Promise(resolve => requestAnimationFrame(resolve));
        }""")
        expect(panel.locator("#nm-live")).to_be_empty()
        expect(inspect).to_be_enabled()
        partial = True
        inspect.click()
        expect(panel.locator("#nm-live")).to_contain_text("nicht verfügbar" if language == "de" else "unavailable")
        expect(panel.locator("#nm-live")).to_contain_text("UPNP: 1/2")
        expect(panel.locator("#nm-match")).to_have_count(0)
        requests.clear()
        page.locator("#fw-target").select_option("B")
        expect(panel.locator("#nm-live")).to_be_empty()
        panel.locator("#nm-catalog summary").click()
        xml = (
            '<searchResponse source="UPNP"><totalItems>5</totalItems><items>'
            '<item><type>track</type><name>Test</name><artistName>Sänger</artistName></item>'
            '<item><type>album</type><name>&lt;img src=x&gt;</name></item></items></searchResponse>'
        )
        panel.locator("#nm-file").set_input_files({
            "name": "response.xml", "mimeType": "application/xml", "buffer": xml.encode(),
        })
        assert not requests
        panel.locator("#nm-load").click()
        rows = panel.locator("#nm-results li")
        expect(rows).to_have_count(2)
        expect(rows.last).to_contain_text("<img src=x>")
        expect(panel.locator("img")).to_have_count(0)
        panel.locator("#nm-search").fill("SÄNGER")
        expect(rows).to_have_count(1)
        rows.locator("button").click()
        panel.locator("#nm-search").fill("")
        panel.locator("#nm-catalog input[type=checkbox]").check()
        page.evaluate("document.documentElement.lang = document.documentElement.lang")
        expect(rows).to_have_count(1)
        expect(rows).to_contain_text("Test")
        panel.locator("#nm-clear").click()
        expect(panel.locator("#nm-results")).to_be_empty()
        assert requests == ["/api/lab/native-media/catalog"]
        assert not errors
        browser.close()


@pytest.mark.parametrize("engine,language,width", [("chromium", "de", 390), ("webkit", "fr", 430)])
def test_live_catalog_clicks_only_and_stale_target(engine, language, width):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", trust_env=False, json={
            "ui_mode": "lab", "web_language": language, "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, is_mobile=True, has_touch=True)
        calls, errors, failures = [], [], []
        samples = [
            {"reception":"WINDOW", "hints":["group"]},
            {"reception":"WINDOW", "hints":["library", "catalog", "library"]},
            {"reception":"WINDOW", "hints":["critical", "catalog"]},
        ]
        endpoint = "/api/lab/native-media/A/browse"
        root = {"confirm": True, "path": [], "start": 1, "filter": None, "query": ""}
        key = "a" * 64

        def intercept(route):
            request = route.request
            if not request.url.startswith(server.url + "/"):
                return route.abort()
            path = request.url.removeprefix(server.url).split("?", 1)[0]
            if path == "/api/lab/workbench/devices":
                return route.fulfill(json={"devices": [{"id": "A"}, {"id": "B"}]})
            if path == "/api/lab/radio-watch/A/sample":
                assert request.post_data_json == {"confirm":True,"purpose":"library"}
                sample = samples.pop(0)
                return route.fulfill(json=sample) if sample else route.fulfill(status=504, json={})
            if not path.startswith("/api/lab/native-media/"):
                return route.continue_()
            body = request.post_data_json
            calls.append((request.method, path, body))
            if failures:
                status, code = failures.pop(0)
                return route.fulfill(status=status, json={"detail": {"code": code, "message": "PRIVATE"}})
            depth = len(body["path"])
            first = body["start"] == 1
            search = body["filter"] is not None
            folder = {"name": "Room <img src=x>", "kind": "dir", "artist": "", "album": "",
                      "availability": "OK", "folder_key": key if depth < 4 else None}
            song = dict(folder, name="Song", kind="track", artist="Example", folder_key=None)
            if search:
                items = [dict(song, name="Match" if first else "Next match")]
            elif depth == 0 and first:
                items = [song, dict(folder, availability="GEO_RESTRICTION")]
            else:
                items = [folder]
            more = first and (depth == 0 or search)
            return route.fulfill(json={
                "kind": "search" if search else "navigate",
                "total": body["start"] - 1 + len(items) + int(more),
                "items": items, "next_start": 1 + len(items) if more else None,
                "search_supported": depth < 2,
            })

        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("dialog", lambda dialog: dialog.accept())
        page.route("**/*", intercept)
        open_dashboard(page, server.url, mode="lab")
        page.locator("#mobile-pages").select_option("lab")
        panel = page.locator("#nm-radio")
        load, items = panel.locator("#nm-root"), panel.locator("li")
        panel.locator("summary").click()
        expect(load).to_be_disabled()
        page.locator("#fw-open").click()
        select = page.locator("#fw-target")
        select.select_option("A")
        expect(load).to_be_enabled()
        assert not calls
        load.evaluate("button => { button.click(); button.click(); }")
        expect(items).to_have_count(2)
        expect(items.locator("button")).to_have_count(0)
        expect(panel.locator("#nm-term")).to_have_count(0)
        assert calls == [("POST", endpoint, root)]
        panel.locator("#nm-next").click()
        expect(items).to_have_count(1)
        expect(panel.locator("img")).to_have_count(0)
        assert calls[-1] == ("POST", endpoint, dict(root, start=3))
        items.locator("button").click()
        expect(panel.locator("#nm-term")).to_be_visible()
        folder = dict(root, path=[{"key": key, "start": 3}])
        assert calls[-1] == ("POST", endpoint, folder)
        panel.locator("#nm-filter").select_option("artist")
        panel.locator("#nm-term").fill("   ")
        expect(panel.locator("#nm-submit")).to_be_disabled()
        panel.locator("#nm-term").fill(" Sänger ")
        assert len(calls) == 3
        panel.locator("#nm-submit").click()
        expect(items).to_contain_text("Match")
        search = dict(folder, filter="artist", query="Sänger")
        assert calls[-1] == ("POST", endpoint, search)
        panel.locator("#nm-next").click()
        expect(items).to_contain_text("Next match")
        assert calls[-1] == ("POST", endpoint, dict(search, start=2))
        panel.locator("#nm-prev").click()
        expect(items).to_contain_text("Match")
        assert calls[-1] == ("POST", endpoint, search)
        panel.locator("#nm-exit-search").click()
        expect(items.locator("button")).to_have_count(1)
        assert calls[-1] == ("POST", endpoint, folder)
        for depth in (2, 3, 4):
            items.locator("button").click()
            expect(items).to_have_count(1)
            assert calls[-1] == ("POST", endpoint, dict(root, path=folder["path"] + [
                {"key": key, "start": 1}
            ] * (depth - 1)))
            expect(panel.locator("#nm-term")).to_have_count(0)
        expect(items.locator("button")).to_have_count(0)
        expect(items).to_contain_text("Maximale Tiefe" if language == "de" else "Depth limit")
        panel.locator("#nm-up").click()
        expect(items.locator("button")).to_have_count(1)
        assert len(calls[-1][2]["path"]) == 3
        panel.locator("#nm-reset").click()
        expect(items).to_have_count(0)
        assert len(calls) == 11
        for status, code in ((409, "FOLDER_CHANGED"), (502, "BROWSE_UNAVAILABLE"), (422, "INVALID_BROWSE_REQUEST")):
            failures.append((status, code))
            load.click()
            expect(load).to_be_enabled()
            message = panel.locator("#nm-radio-status").inner_text()
            assert message and "PRIVATE" not in message and code not in message
        assert len(calls) == 14
        # A late response cannot restore a previous folder after a room change,
        # even if the user reselects the same room while the request is pending.
        page.evaluate("""async () => {
            const api = window.BasswiesnApi, original = api.postJson;
            let release;
            api.postJson = () => new Promise(resolve => { release = resolve; });
            document.getElementById("nm-root").click();
            api.postJson = original;
            const select = document.getElementById("fw-target");
            for (const id of ["B", "A"]) {
                select.value = id;
                select.dispatchEvent(new Event("change", {bubbles:true}));
            }
            release({kind:"navigate", total:1, items:[{name:"Stale title"}]});
            await new Promise(resolve => requestAnimationFrame(resolve));
        }""")
        expect(panel.locator("#nm-radio-results")).to_be_empty()
        expect(load).to_be_enabled()
        assert len(calls) == 14 and not errors
        watch = panel.locator("#nm-watch")
        watch.click()
        expect(watch).to_be_enabled()
        assert len(calls) == 14
        watch.click()
        expect(items).to_have_count(2)
        watch.click()
        expect(items).to_have_count(0)
        expect(watch).to_be_enabled()
        assert not samples and len(calls) == 15 and calls[-1] == ("POST",endpoint,root)
        status = panel.locator("#nm-radio-status")
        for sample in [
            {"reception": "CLOSED", "hints": []},
            {"reception": "LIMIT", "hints": ["catalog"]},
            {"reception": "WINDOW", "hints": ["connection"]},
            {"reception": "WINDOW", "hints": ["radio_error"]},
            {"hints": []},
            None,
        ]:
            load.click()
            expect(items).to_have_count(2)
            samples.append(sample)
            count = len(calls)
            watch.click()
            expect(status).to_contain_text("unvollständig" if language == "de" else "incomplete")
            expect(items).to_have_count(0)
            expect(load).to_be_enabled()
            assert not samples and len(calls) == count
        load.click()
        expect(items).to_have_count(2)
        samples.append({"reception": "WINDOW", "hints": []})
        watch.click()
        expect(status).to_contain_text("Keine Bibliotheksänderung" if language == "de" else "No library change")
        expect(items).to_have_count(2)
        select.select_option("B")
        assert not errors
        browser.close()


@pytest.mark.parametrize("engine,language", [("chromium", "de"), ("webkit", "en")])
def test_from_library_choice_to_browser_only_album(engine, language, monkeypatch):
    """Actual browse handler and browser, synthetic radio and two silent files."""
    fake = Library()
    fake.gets["/sources"] = MULTIPLE
    title = TRACK.replace("Track &amp; Song", "First")
    fake.replies = [xml.replace(ACCOUNT, SECOND) for xml in (
        catalog(ALBUM), catalog(ALBUM), catalog(MARKER + title, 3), catalog(title.replace("First", "Second"), 3)
    )]
    monkeypatch.setattr(native_media, "SoundTouchClient", fake.factory)
    with db.SessionLocal() as session:
        session.add(Device(device_id=DEVICE_ID, ip_address=ADDRESS, model="SoundTouch 30",
                           firmware=BUILD, info_xml=info()))
        session.commit()
    silent = io.BytesIO()
    with wave.open(silent, "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", "NONE"))
        wav.writeframes(bytes(8000 * 2 * 4))
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", trust_env=False, json={
            "ui_mode": "lab", "web_language": language, "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        requests, errors = [], []

        def intercept(route):
            request = route.request
            if request.url.startswith("blob:"):
                return route.continue_()
            if not request.url.startswith(server.url + "/"):
                return route.abort()
            if "/api/lab/workbench/devices" in request.url:
                return route.fulfill(json={"devices": [{"id": DEVICE_ID}, {"id": "B"}]})
            if "/api/lab/native-media/" in request.url:
                requests.append(request.post_data)
            return route.continue_()

        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("dialog", lambda dialog: dialog.accept())
        page.route("**/*", intercept)
        open_dashboard(page, server.url, mode="lab")
        page.locator("#mobile-pages").select_option("lab")
        page.locator("#fw-open").click()
        select = page.locator("#fw-target")
        select.select_option(DEVICE_ID)
        panel = page.locator("#nm-radio")
        panel.locator("summary").click()
        panel.locator("#nm-root").click()
        options = panel.locator("#nm-libraries button")
        expect(options).to_have_count(2)
        assert not fake.posts and SECOND not in panel.inner_text()
        options.nth(1).click()
        panel.locator("li button").click()
        files = panel.locator("#nm-album-files")
        play = panel.locator("#nm-album-play")
        expect(play).to_be_disabled()
        chosen = [{"name": name, "mimeType": "audio/wav", "buffer": silent.getvalue()}
                  for name in ("02 - Second.wav", "01 - First.wav")]
        files.set_input_files(chosen[:1])
        expect(play).to_be_disabled()
        files.set_input_files(chosen)
        play.click()
        status = panel.locator("#nm-album-status")
        expect(status).to_contain_text("1/2 · First")
        audio = panel.locator("#nm-audio")
        # The track label changes before WebKit has loaded the new blob.
        # Switch rooms during actual playback, not during the source handoff.
        playing = """previous => {
            const a = document.getElementById("nm-audio");
            return a && a.currentSrc !== previous && a.currentSrc === a.src &&
                a.readyState >= a.HAVE_CURRENT_DATA && !a.seeking && !a.paused && a.currentTime > 0;
        }"""
        page.wait_for_function(playing, arg="", timeout=4000)
        first = audio.evaluate("""a => {
            window.testAudio = a;
            const source = a.currentSrc;
            a.currentTime = a.duration - 0.1;
            return source;
        }""")
        expect(status).to_contain_text("2/2 · Second")
        page.wait_for_function(playing, arg=first, timeout=4000)
        select.select_option("B")
        expect(select).to_have_value("B")
        expect(audio).to_have_count(0)
        assert page.evaluate('window.testAudio.paused && !window.testAudio.hasAttribute("src")')
        assert len(requests) == 3 and all(SECOND not in body and ".wav" not in body for body in requests)
        assert len(fake.posts) == 4 and all(body.get("sourceAccount") == SECOND for _, body in fake.posts)
        assert not errors
        browser.close()


@pytest.mark.parametrize("engine,language", [("chromium", "de"), ("webkit", "en")])
def test_native_playback_is_separate_from_local_and_requires_approval(engine, language, monkeypatch):
    from test_native_album import install_album

    fake = install_album(Library())
    monkeypatch.setattr(native_media, "SoundTouchClient", fake.factory)
    with db.SessionLocal() as session:
        session.add(Device(device_id=DEVICE_ID, ip_address=ADDRESS, name="Office", model="SoundTouch 30",
                           firmware=BUILD, info_xml=info()))
        session.commit()
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", trust_env=False, json={
            "ui_mode": "lab", "web_language": language, "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        page.set_default_timeout(7000)
        errors = []

        def intercept(route):
            if not route.request.url.startswith(server.url + "/"):
                return route.abort()
            if "/api/lab/workbench/devices" in route.request.url:
                return route.fulfill(json={"devices": [{"id": DEVICE_ID, "name": "Office"}]})
            return route.continue_()

        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.route("**/*", intercept)
        open_dashboard(page, server.url, mode="lab")
        page.locator("#mobile-pages").select_option("lab")
        page.locator("#fw-open").click()
        page.locator("#fw-target").select_option(DEVICE_ID)
        panel = page.locator("#nm-radio")
        panel.locator("summary").click()
        panel.locator("#nm-root").click()
        panel.locator("li button").click()
        panel.locator("#nm-folder-album").click()
        prepare = panel.locator("#nm-album-check")
        act = panel.locator("#nm-album-apply")
        status = panel.locator("#nm-album-readback")
        prepare.click()
        expect(status).to_contain_text("Office")
        expect(act).to_be_visible()
        panel.locator("#nm-album-cancel").click()
        expect(act).not_to_be_visible()
        assert not fake.writes
        prepare.click()
        act.click()
        expect(status).to_contain_text("Titel 1" if language == "de" else "Track 1")
        prepare.click()
        expect(act).to_contain_text("stoppen" if language == "de" else "Stop")
        act.click()
        expect(status).to_contain_text("bestätigt" if language == "de" else "confirmed")
        assert [p for p, _ in fake.writes] == ["/select", "/key", "/key"]
        assert not errors
        browser.close()
