"""Human browser interaction with an offline synthetic ContentDirectory."""
import asyncio
from io import BytesIO
import os
from pathlib import Path
import wave
import xml.etree.ElementTree as ET
import httpx
import pytest
from playwright.sync_api import expect, sync_playwright
from test_dlna_library_300 import MediaFixture, BASE
from test_mobile_release import _LiveServer
from basswiesn.app.routers import dlna
from basswiesn.app.services.dlna_library import ContentDirectory, SOAP

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("engine,language", [("chromium", "de"), ("webkit", "en")])
def test_audio_profile_selection_is_bound_to_the_browsed_track(engine, language):
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844}, offline=True)
        errors, requests = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda request: requests.append(request.url))
        page.set_content(f'<html lang="{language}"><section id="dlna-library-panel"></section></html>')
        page.evaluate("""() => {
            window.BasswiesnI18n = {scoped: copy => copy[document.documentElement.lang]};
            window.imports = [];
            const mp3 = {format:"mp3", codec:"mp3", bitrate_bps:192000, sample_rate_hz:44100};
            const flac = {format:"flac", channels:2, bits_per_sample:24, sample_rate_hz:48000};
            window.BasswiesnApi = {
                getJson: async () => ({enabled:true, servers:[{id:"A", udn:"uuid:A", name:"A",
                    description_url:"http://example.invalid/a"}]}),
                postJson: async (path, body) => {
                    if (path.endsWith("/items")) {
                        imports.push(body);
                        if (imports.length===1) throw {payload:{detail:{code:"UNSUPPORTED_FORMAT"}}};
                        return {station_id:1, presets_changed:false, playback_verified:false, radio_contacted:false};
                    }
                    return {items:[
                        {id:"track", title:"Song", kind:"item", formats:["mp3","flac"],
                         audio:mp3, audio_by_format:{mp3,flac}, available_formats:["mp3","flac"],
                         importable:true, revision:"b".repeat(64)},
                        {id:"bad", title:"Mono", kind:"item", formats:["audio/flac"],
                         audio:{channels:1, codec:"<img src=oops>"}, reason:"CHANNELS", importable:false}
                    ]};
                }
            };
        }""")
        page.add_script_tag(path=Path("basswiesn/app/static/js/dlna-library.js"))
        browse = page.locator('[data-dlna="browse"]')
        browse.click()
        item = page.locator(".dlna-item").first
        blocked = page.locator(".dlna-item").last
        expect(blocked.locator("button")).to_be_disabled()
        expect(blocked.locator(".dlna-reason")).to_contain_text("Stereo" if language == "de" else "stereo")
        expect(blocked.locator("img")).to_have_count(0)
        choose = item.get_by_label("Audioformat" if language == "de" else "Audio format")
        expect(choose).to_have_value("")
        expect(item).to_contain_text("192 kbit/s")
        expect(item).to_contain_text("44,1 kHz" if language == "de" else "44.1 kHz")
        choose.select_option("flac")
        expect(item).to_contain_text("48 kHz")
        expect(item).to_contain_text("24 Bit" if language == "de" else "24 bit")
        expect(item).not_to_contain_text("192 kbit/s")
        assert page.evaluate("imports") == []
        item.locator("button").click()
        expect(page.locator("#dlna-status")).to_contain_text("Audioprofil" if language == "de" else "audio profile")
        expect(choose).to_have_value("flac")
        browse.click()
        expect(choose).to_have_value("")
        item.locator("button").click()
        auto = {"object_id":"track", "approve":True, "expected_revision":"b"*64}
        assert page.evaluate("imports") == [dict(auto, format="flac"), auto]
        assert not errors and not requests
        browser.close()


@pytest.mark.parametrize("engine,language", [("chromium", "de"), ("webkit", "en")])
def test_rediscover_and_reopen_after_server_loss_before_an_import(engine, language):
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844}, offline=True)
        page.set_default_timeout(3000)
        page.set_content(f'<html lang="{language}"><button id="reload-media">Reload</button>'
                         '<section id="dlna-library-panel"></section></html>')
        page.evaluate("""() => {
            window.BasswiesnI18n = {scoped: copy => copy[document.documentElement.lang]};
            window.imports = [];
            window.errorCode = "";
            window.BasswiesnApi = {
                getJson: async () => window.unavailable ? null : ({enabled:true, servers:[{
                    id:"A", name:"A", udn:"uuid:A", description_url:"http://example.invalid/a"
                }]}),
                postJson: async (path, body) => {
                    if (path.endsWith("/items")) {
                        imports.push(body);
                        return {station_id:1, presets_changed:false, playback_verified:false, radio_contacted:false};
                    }
                    if (errorCode) throw {payload:{detail:{code:errorCode}}};
                    return {items:[{id:"old", title:"Old track", kind:"item", formats:["mp3"],
                        importable:true, revision:"b".repeat(64)}]};
                }
            };
        }""")
        page.add_script_tag(path=Path("basswiesn/app/static/js/dlna-library.js"))
        browse = page.locator('[data-dlna="browse"]')
        add = page.locator('[data-dlna="import"]')
        for error in ("TRANSPORT_ERROR", "SERVER_NOT_FOUND", "FEATURE_DISABLED"):
            browse.click()
            expect(add).to_be_enabled()
            page.evaluate("code => window.errorCode = code", error)
            page.locator('[data-dlna="root"]').click()
            expect(add).to_have_count(0, timeout=1000)
            if error == "FEATURE_DISABLED":
                expect(page.locator("#dlna-enabled")).not_to_be_checked()
            page.evaluate("window.errorCode = ''")
            page.locator("#reload-media").click()
            expect(browse).to_be_enabled()
            expect(add).to_have_count(0)
        assert page.evaluate("imports") == []
        browse.click()
        add.click()
        assert page.evaluate("imports") == [{"object_id": "old", "approve": True, "expected_revision": "b" * 64}]
        page.evaluate("window.unavailable = true")
        page.locator("#reload-media").click()
        expect(add).to_have_count(0, timeout=1000)
        browser.close()


@pytest.mark.parametrize("language", ["de", "en"])
def test_changed_library_never_imports_stale_items_or_loses_discovery_results(language):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844}, offline=True)
        page.set_default_timeout(3000)
        errors, requests = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda r: requests.append(r.url))
        page.set_content(f'<html lang="{language}"><body class="lab-mode"><button id="reload-media">Reload</button>'
                         '<section id="dlna-library-panel"></section></body></html>')
        page.evaluate("""() => {
            window.BasswiesnI18n = {scoped: copy => copy[document.documentElement.lang]};
            window.calls = [];
            window.lib = {id:"old", name:"Old", udn:"uuid:old", description_url:"http://example.invalid/a"};
            window.found = [{description_url:"http://example.invalid/b"}];
            window.BasswiesnApi = {
                getJson: async () => ({enabled:true, servers:[lib]}),
                postJson: async (path, body) => {
                    calls.push(path);
                    if (path.endsWith("/discover")) return {candidates:found};
                    if (path.endsWith("/browse")) return {items:[
                        {id:"same-id", title:lib.name+" track", kind:"item", formats:["mp3"], importable:true,
                         revision:"a".repeat(64)}
                    ]};
                    if (path.endsWith("/servers")) return {...lib, id:"not-listed"};
                    if (path.endsWith("/items")) return window.receipt;
                    throw new Error("unexpected import");
                }
            };
        }""")
        page.add_script_tag(path=Path("basswiesn/app/static/js/dlna-library.js"))
        panel = page.locator("#dlna-library-panel")
        panel.locator('[data-dlna="browse"]').click()
        expect(panel.locator("#dlna-items")).to_contain_text("Old track")
        # A second tab removed this server. Another library may use the
        # very same object IDs; the old import button must not follow it.
        page.evaluate('lib = {...lib, id:"new", name:"New", udn:"uuid:new"}')
        page.locator("#reload-media").click()
        expect(panel.locator("#dlna-server-select")).to_have_value("new")
        expect(panel.locator('[data-dlna="import"]')).to_have_count(0)
        expect(panel.locator("#dlna-items")).not_to_contain_text("Old track")
        panel.locator("#dlna-server-setup summary").click()
        panel.locator('[data-dlna="search"]').click()
        choose = panel.locator('[data-dlna="choose"]')
        expect(choose).to_be_visible()
        choose.click()
        expect(panel.locator("#dlna-description-url")).to_have_value("http://example.invalid/b")
        page.evaluate("found = []")
        panel.locator('[data-dlna="search"]').click()
        expect(choose).to_have_count(0)
        expect(panel.locator("#dlna-status")).to_contain_text(
            "Kein Medienserver gefunden" if language == "de" else "No media server found")
        panel.locator("#dlna-connect-form button").click()
        expect(panel.locator("#dlna-status")).to_contain_text(
            "Serverliste" if language == "de" else "server list")
        # A successful connect followed by a missing server is NOT approval
        # to browse the first server still present.
        assert page.evaluate("calls") == [
            "/api/dlna/servers/old/browse", "/api/dlna/library/discover",
            "/api/dlna/library/discover", "/api/dlna/servers",
        ]
        panel.locator('[data-dlna="browse"]').click()
        page.evaluate("window.receipt = {station_id:1}")
        panel.locator('[data-dlna="import"]').click()
        expect(panel.locator("#dlna-status")).to_contain_text(
            "Import nicht bestätigt" if language == "de" else "Import not confirmed")
        page.evaluate("""() => {
            window.receipt = {station_id:1, presets_changed:false, playback_verified:false, radio_contacted:false};
            window.refreshStations = async () => { throw new Error("refresh failed"); };
        }""")
        panel.locator('[data-dlna="import"]').click()
        expect(panel.locator("#dlna-status")).to_contain_text(
            "gespeichert" if language == "de" else "Track saved")
        panel.locator("#dlna-description-url").fill("http://example.invalid/draft")
        page.evaluate("document.documentElement.lang = document.documentElement.lang === 'de' ? 'en' : 'de'")
        expect(panel.locator("#dlna-status")).to_contain_text(
            "Track saved" if language == "de" else "gespeichert")
        expect(panel.locator("#dlna-description-url")).to_be_visible()
        expect(panel.locator("#dlna-description-url")).to_have_value("http://example.invalid/draft")
        assert page.evaluate("calls.filter(path => path.endsWith('/items')).length") == 2
        # A stale tab may outlive a settings change or a server rollback.
        # Neither response should leave the previous import action available.
        page.evaluate("language => document.documentElement.lang = language", language)
        for code, de, en in [
            ("DLNA_LIBRARY_MODE_REQUIRED", "Standard oder LAB", "Standard or LAB"),
            ("LAB_MODE_REQUIRED", "ältere Server", "older server"),
        ]:
            page.evaluate("""code => {
                window.BasswiesnApi.getJson = async () => { throw {status:409, payload:{detail:{code}}}; };
            }""", code)
            page.locator("#reload-media").click()
            expect(panel.locator("#dlna-status")).to_contain_text(de if language == "de" else en)
            expect(panel.locator('[data-dlna="import"]')).to_have_count(0)
        assert not errors and not requests
        browser.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_refresh_during_delayed_folder_open_cannot_revive_a_forgotten_server(engine):
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844}, offline=True)
        page.set_default_timeout(3000)
        page.set_content('<html lang="en"><button id="reload-media">Reload</button>'
                         '<section id="dlna-library-panel"></section></html>')
        page.evaluate("""() => {
            window.BasswiesnI18n = {scoped: copy => copy.en};
            window.requests = [];
            window.servers = [{id:"A", udn:"uuid:A", name:"A", description_url:"http://example.invalid/a"}];
            window.BasswiesnApi = {
                getJson: async path => { requests.push(path); return {enabled:true, servers}; },
                postJson: async path => {
                    requests.push(path);
                    return new Promise(resolve => window.finishFolder = resolve);
                }
            };
        }""")
        page.add_script_tag(path=Path("basswiesn/app/static/js/dlna-library.js"))
        page.locator('[data-dlna="browse"]').click()
        page.evaluate('servers = [{id:"B", udn:"uuid:B", name:"B", description_url:"http://example.invalid/b"}]')
        page.locator("#reload-media").click()
        page.evaluate("""finishFolder({items:[{
            id:"one", title:"Old track", kind:"item", formats:["mp3"], importable:true, revision:"b".repeat(64)
        }]})""")
        expect(page.locator("#dlna-server-select")).to_have_value("B", timeout=1500)
        expect(page.locator('[data-dlna="import"]')).to_have_count(0)
        expect(page.locator("#dlna-status")).to_contain_text("server list")
        assert page.evaluate("requests") == [
            "/api/dlna/servers", "/api/dlna/servers/A/browse", "/api/dlna/servers",
        ]
        browser.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_unconfirmed_dlna_settings_and_forget_are_reconciled_without_retry(engine):
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844}, offline=True)
        page.set_default_timeout(3000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.set_content('<html lang="en"><section id="dlna-library-panel"></section></html>')
        page.evaluate("""() => {
            window.BasswiesnI18n = {scoped: copy => copy.en};
            window.writes = [];
            window.enabled = false;
            window.servers = ["A","B"].map(id => ({
                id, udn:"uuid:"+id, name:"Music", description_url:"http://example.invalid/"+id
            }));
            window.BasswiesnApi = {
                getJson: async () => ({enabled, servers}),
                postJson: async (path, body) => {
                    if (path.endsWith("/settings")) {
                        writes.push(path);
                        enabled = body.enabled;
                        throw new Error("response lost");
                    }
                    if (path.endsWith("/browse")) return window.malformed ? {items:[null]} :
                        {items:[{id:"track", title:"Song", kind:"item", formats:["mp3"],
                            importable:true, revision:"b".repeat(64)}]};
                    writes.push(path);
                    throw {payload:{detail:{code:"HOST_NOT_CONFIGURED"}}};
                },
                deleteJson: async path => {
                    writes.push(path);
                    servers = servers.filter(s => s.id !== "B");
                    throw new Error("response lost");
                }
            };
        }""")
        page.add_script_tag(path=Path("basswiesn/app/static/js/dlna-library.js"))
        page.locator("#dlna-enabled").check()
        select = page.locator("#dlna-server-select")
        expect(select).to_be_enabled()
        select.select_option("B")
        expect(select.locator("option:checked")).to_contain_text("example.invalid/B")
        browse = page.locator('[data-dlna="browse"]')
        browse.click()
        page.locator('[data-dlna="import"]').click()
        expect(page.locator("#dlna-status")).to_contain_text("LAN IP")
        page.evaluate("window.malformed = true")
        browse.click()
        expect(page.locator("#dlna-status")).to_contain_text("valid response")
        expect(page.locator('[data-dlna="import"]')).to_have_count(0)
        messages = []
        def accept(dialog):
            messages.append(dialog.message)
            dialog.accept()
        page.once("dialog", accept)
        page.locator('[data-dlna="forget"]').click()
        expect(select).to_have_value("A")
        assert len(messages) == 1 and "example.invalid/B" in messages[0]
        assert page.evaluate("writes") == ["/api/dlna/settings", "/api/dlna/servers/B/items", "/api/dlna/servers/B"]
        assert not errors
        browser.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_back_reopens_the_exact_page_but_never_an_outdated_snapshot(engine):
    with sync_playwright() as pw:
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844}, offline=True)
        page.set_default_timeout(3000)
        errors, requests = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda request: requests.append(request.url))
        page.set_content('<html lang="en"><section id="dlna-library-panel"></section></html>')
        page.evaluate("""() => {
            window.BasswiesnI18n = {scoped: copy => copy.en};
            window.reads = [];
            window.revision = 0;
            window.BasswiesnApi = {
                getJson: async () => ({enabled:true, servers:[{id:"A", udn:"uuid:A", name:"A",
                    description_url:"http://example.invalid/a"}]}),
                postJson: async (path, {object_id, start, expected_update_id}) => {
                    if (!path.endsWith("/browse")) throw new Error("unexpected write");
                    reads.push([object_id, start, expected_update_id]);
                    // This server returns fewer objects than requested and uses
                    // different UpdateIDs for the parent and child directories.
                    if (object_id === "0") {
                        const name = start === 0 ? "A" : "B";
                        return {items:[{id:name, title:"Album "+name, kind:"container", formats:[]}],
                            update_id:revision, start, total:2, next_start:start === 0 ? 1 : null};
                    }
                    return {items:[{id:"track", title:"Song "+object_id, kind:"item", formats:["aac"],
                        importable:true, revision:"a".repeat(64)}], start, total:1, update_id:3};
                }
            };
        }""")
        page.add_script_tag(path=Path("basswiesn/app/static/js/dlna-library.js"))
        items = page.locator("#dlna-items")
        back = page.locator('[data-dlna="back"]')
        browse = page.locator('[data-dlna="browse"]')
        browse.click()
        expect(back).to_be_disabled()
        page.locator('[data-dlna="next"]').click()
        expect(items).to_contain_text("Album B")
        expect(page.locator("#dlna-page")).to_contain_text("2 / 2")
        expect(page.locator("#dlna-page")).to_be_focused()
        page.locator('[data-dlna="open"]').click()
        expect(items).to_contain_text("Song B")
        expect(page.locator("#dlna-page")).to_contain_text("Album B")
        back.click()
        expect(items).to_contain_text("Album B", timeout=1000)
        back.click()
        expect(items).to_contain_text("Album A")
        expect(back).to_be_disabled()
        assert page.evaluate("reads") == [
            ["0", 0, None], ["0", 1, 0], ["B", 0, None], ["0", 1, 0], ["0", 0, 0],
        ]
        page.locator('[data-dlna="open"]').click()
        page.evaluate("revision = 1")
        back.click()
        expect(page.locator("#dlna-status")).to_contain_text("library changed")
        expect(back).to_be_disabled()
        expect(page.locator("[data-item]")).to_have_count(0)
        browse.click()
        expect(items).to_contain_text("Album A")
        assert not errors and not requests
        browser.close()


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
@pytest.mark.parametrize("language", ["de", "en"])
@pytest.mark.parametrize("unknown_total", [False, True])
@pytest.mark.parametrize("mode", ["standard", "lab"])
def test_dlna_enable_connect_browse_import_mobile(engine, language, unknown_total, mode, monkeypatch):
    fixture = MediaFixture()
    # Keep one branch as a single-resource MP3 server. The other advertises
    # two alternatives for the same object and serves a small PCM file.
    wav_reads = []
    if not unknown_total:
        initial = fixture.didl
        alt = (f'<res protocolInfo="http-get:*:audio/wav:*" sampleFrequency="48000" '
               f'nrAudioChannels="2" bitsPerSample="16">{BASE}/chosen.wav</res>')
        monkeypatch.setattr(fixture, "didl", lambda container=False:
                            initial(container).replace("</item>", alt + "</item>"))
    searches = []
    async def search():
        searches.append(1)
        return [{"description_url": BASE + "/root.xml", "advertised_udn": "uuid:example",
                 "verification": "UNVERIFIED"}]
    monkeypatch.setattr(dlna.dlna_discovery, "search", search)
    original = fixture.handle
    def handle(request):
        if request.url.path == "/chosen.wav":
            wav_reads.append((request.method, request.headers.get("range")))
            buffer = BytesIO()
            with wave.open(buffer, "wb") as track:
                track.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
                track.writeframes(bytes(1920))
            return httpx.Response(200, content=buffer.getvalue(), headers={"content-type":"audio/wav"})
        response = original(request)
        if unknown_total and request.url.path == "/ctl/ContentDir":
            action = ET.fromstring(request.content).find(f"{{{SOAP}}}Body")[0]
            if action.findtext("ObjectID") == "0":
                root = ET.fromstring(response.content)
                browse = root.find(f"{{{SOAP}}}Body")[0]
                browse.find("TotalMatches").text = "0"
                if action.findtext("StartingIndex") == "1":
                    browse.find("NumberReturned").text = "0"
                    browse.find("Result").text = ""
                return httpx.Response(200, content=ET.tostring(root))
        return response
    monkeypatch.setattr(fixture, "handle", handle)
    monkeypatch.setattr(dlna, "client_factory", lambda: ContentDirectory(transport=httpx.MockTransport(fixture.handle)))
    monkeypatch.setattr(dlna, "relay_slots", asyncio.Semaphore(4))
    with _LiveServer() as server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={"ui_mode":mode, "web_language":language, "lan_host": "192.0.2.80",
            "show_startup_warning":"false", "first_run_warning_required":"false"}).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width":430,"height":932}, is_mobile=True, has_touch=True)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(server.url + "/") else route.abort())
        # Background status reads are not a page-readiness contract. WebKit can
        # keep networkidle pending even when the UI is usable; assert the loaded
        # mode and visible navigation before exercising the real DLNA workflow.
        page.goto(server.url, wait_until="domcontentloaded")
        expect(page.locator("#ui-mode-switch")).to_have_value(mode)
        page.wait_for_function("(mode) => document.body.classList.contains(mode + '-mode')", arg=mode)
        expect(page.locator('#mobile-pages option[value="media"]')).to_have_count(1)
        expect(page.locator(".advanced-nav summary")).to_be_visible()
        specs = page.locator("#view-about .audio-specs")
        expect(specs.locator("summary")).to_contain_text(
            "Technische Daten" if language == "de" else "Technical specifications")
        expect(specs.locator("summary")).to_contain_text("DLNA: MP3")
        expect(specs).to_contain_text("Standard und LAB" if language == "de" else "Standard and LAB")
        expect(specs).to_contain_text("27.0.6")
        assert fixture.calls == []
        assert searches == []
        page.locator(".advanced-nav summary").click()
        page.locator('.advanced-nav [data-view="media"]').click()
        expect(page.locator("#dlna-enabled")).not_to_be_checked()
        expect(page.locator('[data-dlna="search"]')).to_be_disabled()
        if mode == "standard":
            expect(page.locator("#local-media-queue")).to_be_hidden()
            expect(page.locator("#media-technical-details")).to_be_hidden()
            expect(page.locator("#media-server-form")).to_be_hidden()
        page.locator('[data-guide-page="media"]').click()
        expect(page.locator("#page-help")).to_contain_text("DLNA")
        expect(page.locator("#page-help .guide-badge")).to_have_count(0)
        page.locator("#page-help-close").click()
        specs = page.locator("#view-media .audio-specs")
        expect(specs.locator("dl")).to_be_hidden()
        overview = specs.locator("summary .audio-specs-formats")
        expect(overview).to_be_visible()
        for label in ["MP3", "HE-AAC", "M4A", "ALAC", "FLAC", "WAV (PCM)", "Ogg Vorbis", "WMA"]:
            expect(overview).to_contain_text(label)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        specs.locator("summary").focus()
        page.keyboard.press("Enter")
        expect(specs.locator("dl")).to_be_visible()
        for label in ["320 kbit/s", "160 kbit/s", "HE-AAC", "ALAC", "FLAC", "WMA", "PCM", "Vorbis"]:
            expect(specs).to_contain_text(label)
        expect(specs).to_contain_text("Hörtests" if language == "de" else "Listening tests")
        expect(specs).to_contain_text("SoundTouch 30 (27.0.6.46330.5043500)")
        expect(specs).to_contain_text("79 Dateien" if language == "de" else "79 DLNA files")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not fixture.calls and not searches
        specs.locator("summary").click()
        page.locator("#dlna-enabled").check()
        field = page.locator("#dlna-description-url")
        expect(field).to_be_enabled()
        page.locator('[data-dlna="search"]').click()
        expect(page.locator('[data-dlna="choose"]')).to_be_enabled()
        assert searches == [1]
        assert fixture.calls == []  # Search is not permission to fetch descriptions.
        page.locator('[data-dlna="choose"]').click()
        expect(field).to_have_value(BASE + "/root.xml")
        assert fixture.calls == []
        page.locator("#dlna-connect-form button").click()
        expect(page.locator("#dlna-items")).to_contain_text("Music")
        if unknown_total:
            expect(page.locator("#dlna-library-panel")).to_contain_text("keine Gesamtzahl" if language=="de" else "not reported a total")
            page.locator('[data-dlna="next"]').click()
            expect(page.locator("#dlna-items")).to_contain_text("Keine weiteren Einträge" if language=="de" else "No more entries")
            expect(page.locator('[data-dlna="next"]')).to_be_disabled()
            page.locator('[data-dlna="back"]').click()
            expect(page.locator("#dlna-items")).to_contain_text("Music")
        page.locator('[data-dlna="open"]').click()
        expect(page.locator("#dlna-items")).to_contain_text("Example Artist")
        # A NAS rescan can reuse a track ID between browsing and importing.
        # Exercise the actual router's rejection, not just a mocked error code.
        if unknown_total:
            original_didl = fixture.didl
            with monkeypatch.context() as rescan:
                rescan.setattr(fixture, "didl", lambda container=False:
                               original_didl(container).replace("Example Track", "Reassigned track"))
                page.locator('[data-dlna="import"]').click()
                expect(page.locator("#dlna-status")).to_contain_text(
                    "Bibliothek hat sich geändert" if language == "de" else "library changed")
                expect(page.locator('[data-dlna="import"]')).to_have_count(0)
            page.locator('[data-dlna="browse"]').click()
            page.locator('[data-dlna="open"]').click()
            expect(page.locator("#dlna-items")).to_contain_text("Example Track")
        else:
            page.locator("[data-dlna-format]").select_option("wav")
            expect(page.locator("#dlna-items")).to_contain_text("48 kHz")
            assert wav_reads == []
        page.locator('[data-dlna="import"]').click()
        expect(page.locator("#dlna-status")).to_contain_text("gespeichert" if language=="de" else "saved")
        if not unknown_total:
            assert len(wav_reads) == 1
            assert wav_reads[0][0] == "GET" and wav_reads[0][1].startswith("bytes=0-")
        assert not any(path == "/audio.mp3" for _,path in fixture.calls)
        assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
        text = page.locator("#dlna-library-panel").inner_text()
        assert ("Musikbibliothek aktivieren" if language=="de" else "Enable media library") in text
        assert ("Enable media library" if language=="de" else "Musikbibliothek aktivieren") not in text
        if mode == "lab":
            expect(page.locator("#media-technical-details")).to_be_visible()
        else:
            expect(page.locator("#media-technical-details")).to_be_hidden()
        expect(page.locator("#media-technical-details summary")).to_contain_text(
            "Technische" if language == "de" else "Technical details")
        assert not page.locator("#media-technical-details").evaluate("node => node.open")
        for theme in ["light", "dark"]:
            page.locator("[data-theme-select]").select_option(theme)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            folder = os.environ.get("BASSWIESN_UI_ARTIFACT_DIR")
            if folder:
                Path(folder).mkdir(parents=True, exist_ok=True)
                page.evaluate("window.scrollTo(0, 0)")
                page.screenshot(path=str(Path(folder) / f"dlna-{engine}-{language}-{theme}.png"), full_page=True)
        page.locator('[data-dlna="back"]').click()
        expect(page.locator("#dlna-items")).to_contain_text("Music")
        if not unknown_total:
            forget = page.locator('[data-dlna="forget"]')
            page.once("dialog", lambda dialog: dialog.dismiss())
            forget.click()
            expect(page.locator("#dlna-items")).to_contain_text("Music")
            page.once("dialog", lambda dialog: dialog.accept())
            forget.click()
            expect(page.locator("#dlna-server-select option")).to_have_count(0)
            expect(page.locator("[data-item]")).to_have_count(0)
            expect(forget).to_be_disabled()
            assert httpx.get(server.url + "/api/dlna/servers").json()["servers"] == []
        page.locator("#dlna-enabled").uncheck()
        expect(page.locator('[data-dlna="browse"]')).to_be_disabled()
        page.locator("#ui-mode-switch").select_option("lab")
        expect(page.locator("#media-technical-details")).to_be_visible()
        assert not page.locator("#media-technical-details").evaluate("node => node.open")
        page.locator("#ui-mode-switch").select_option("standard")
        expect(page.locator("#media-technical-details")).to_be_hidden()
        expect(page.locator("#view-media")).to_be_visible()
        expect(page.locator("#dlna-enabled")).not_to_be_checked()
        page.locator("#ui-mode-switch").select_option("easy")
        expect(page.locator("#view-media")).to_be_hidden()
        expect(page.locator('[data-view="media"]')).to_be_hidden()
        expect(page.locator('#mobile-pages option[value="media"]')).to_have_count(0)
        assert searches == [1]
        assert errors == []
        browser.close()
