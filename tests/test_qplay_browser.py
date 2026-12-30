"""Synthetic local descriptors in the shared inspector; never a service call."""
import json

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.integration, pytest.mark.browser]


def descriptor() -> str:
    def reading(name: str, field: str, kind: str) -> str:
        return (
            f"<action><name>{name}</name><argumentList><argument>"
            f"<name>{field}</name><direction>{kind}</direction>"
            "<relatedStateVariable>A_ARG_TYPE_NumberOfTracks</relatedStateVariable>"
            "</argument></argumentList></action>"
        )

    return (
        "<scpd xmlns='urn:schemas-tencent-com:service-1-0'>"
        "<specVersion><major>1</major><minor>0</minor></specVersion>"
        "<actionList>" + reading("GetTracksCount", "NrTracks", "out") +
        reading("GetMaxTracks", "MaxTracks", "in") + "</actionList>"
        "<serviceStateTable><stateVariable><name>A_ARG_TYPE_NumberOfTracks</name>"
        "<dataType>string</dataType></stateVariable></serviceStateTable></scpd>"
    )


@pytest.mark.parametrize("engine,language", [("chromium", "de"), ("webkit", "en")])
def test_local_qplay_and_bmx_imports_show_schema_not_permission(engine, language):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": language, "first_run_warning_required": "false",
            "show_startup_warning": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.set_default_timeout(5000)
        calls, errors = [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", lambda route: route.continue_()
                   if route.request.url.startswith(server.url + "/") else route.abort())
        # Network silence is not a readiness signal for the dashboard. Wait
        # for the same completed first render as the other provider tests.
        page.goto(server.url, wait_until="domcontentloaded", timeout=15000)
        page.wait_for_function(
            "document.body.dataset.initialViewReady === 'true' && document.body.classList.contains('lab-mode')",
            timeout=15000,
        )
        page.locator(".advanced-nav > summary").click()
        page.locator('[data-view="media"]').click()
        panel = page.locator("#qplay-lab")
        panel.locator("summary").click()
        # Let media-view startup finish before asserting that both imports
        # are local. Keep every request and page error during the test.
        page.wait_for_load_state("networkidle", timeout=15000)
        page.on("request", lambda r: calls.append(r.url))

        def load(value):
            panel.locator("input").set_input_files({
                "name": "description.xml", "mimeType": "text/xml", "buffer": value.encode(),
            })

        de = language == "de"
        xml = descriptor()
        load(xml)
        status = panel.get_by_role("status")
        expect(status).to_contain_text("1 von 6" if de else "1 of 6")
        rows = panel.locator("li")
        expect(rows).to_have_count(6)
        for i, labels in enumerate([("stimmt überein", "matches"), ("abweichend", "differs"),
                                    ("nicht aufgeführt", "not listed")]):
            expect(rows.nth(i)).to_contain_text(labels[0 if de else 1])
        expect(panel.locator("button, a")).to_have_count(0)
        for bad in (xml.replace("GetMaxTracks", "GetTracksCount"), xml[:-5], "x" * 32769,
                    "<!DOCTYPE scpd>" + xml, xml.replace("tencent", "other"),
                    xml.replace("<actionList>", "<actionList><image src='https://example.invalid/a'/>")):
            load(bad)
            expect(rows).to_have_count(0)
            expect(status).to_contain_text("Keine lesbare" if de else "Cannot read")
        load(xml.replace(">in<", ">out<"))
        expect(status).to_contain_text("2 von 6" if de else "2 of 6")
        panel.locator("summary").click()
        expect(rows).to_have_count(0)
        bmx = page.locator("#bmx-tracklist-lab")
        bmx.locator("summary").click()
        data = {"tracks": [
            {"isSelected": True, "_embedded": {"bmx_track": {
                "name": "private", "audio": {"streamUrl": "https://example.invalid/stream"},
            }}},
            {"_links": {"bmx_track": {"href": "https://example.invalid/track"}}},
            {"name": "not resolvable"},
        ]}
        bmx.locator("input").set_input_files({
            "name": "list.json", "mimeType": "application/json", "buffer": json.dumps(data).encode(),
        })
        expect(bmx.locator("li")).to_have_count(3)
        expect(bmx.locator("li").first).to_contain_text("Adressfelder: 1" if de else "address fields: 1")
        expect(bmx.locator("li").nth(1)).to_contain_text("Titelverweis" if de else "Track link")
        expect(bmx.locator("li").last).to_contain_text("fehlen" if de else "missing")
        assert all(term not in bmx.inner_text() for term in ("example.invalid", "private"))
        expect(bmx.locator("audio, a, button")).to_have_count(0)
        bmx.locator("summary").click()
        expect(bmx.locator("li")).to_have_count(0)
        assert not calls and not errors
        browser.close()
