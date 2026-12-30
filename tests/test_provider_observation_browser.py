"""Exercise the local LAB reports without reaching any provider or device."""

import pytest
from playwright.sync_api import expect

from test_ui_consistency_browser import session

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("language,engine", [("de", "chromium"), ("en", "webkit")])
def test_browser_separates_saved_reports_xml_and_explicit_sample_upload(language, engine):
    with session(language, engine) as (page, url):
        page.set_default_timeout(7000)
        requests = []
        path = url + "/api/lab/provider-observation"
        page.on(
            "request",
            lambda req: (
                requests.append(req.url) if "provider-observation" in req.url and "/api/" in req.url else None
            ),
        )
        page.route(
            path,
            lambda route: route.fulfill(
                json={
                    "origin": "DATABASE_ONLY",
                    "as_of": "2026-01-05T05:30:00Z",
                    "rooms": [
                        {
                            "name": "Room A",
                            "source_available": {"freshness": "STALE", "value": True},
                            "service_available": {"freshness": "RECENT", "value": True},
                        }
                    ],
                }
            ),
        )
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        page.locator("#ui-mode-switch").select_option("lab")
        page.locator("#mobile-pages").select_option("telemetry")
        page.locator("summary").filter(has_text="Spotify Connect ·").click()
        assert requests == []
        page.locator("#provider-snapshot-load").click()
        rooms = page.locator("#provider-snapshot-rooms")
        expect(rooms).to_contain_text("Room A")
        expect(rooms).to_contain_text("Veraltet" if language == "de" else "Stale")
        expect(rooms).to_contain_text(
            "Dienst verfügbar: Ja" if language == "de" else "Service available: Yes"
        )
        page.locator("summary").filter(
            has_text="Streamingqualität prüfen" if language == "de" else "Inspect streaming quality"
        ).click()
        xml = page.locator("#provider-quality-xml")
        output = page.locator("#provider-quality-reported")

        def select(text):
            xml.set_input_files({"name": "input.xml", "mimeType": "application/xml", "buffer": text.encode()})

        select(
            '<updates><serviceSettingsUpdated><serviceSettings source="SPOTIFY">'
            "<streamingQuality>2</streamingQuality></serviceSettings></serviceSettingsUpdated></updates>"
        )
        expect(output).to_contain_text("code: 2")
        select(
            "<spotifyIntrospectResponse><loggedInUser>PRIVATE</loggedInUser>"
            "<streamingQuality>7</streamingQuality></spotifyIntrospectResponse>"
        )
        expect(output).to_contain_text("Spotify")
        expect(output).not_to_contain_text("PRIVATE")
        select(
            '<DIDL-Lite><item><res bitrate="16000">https://example.invalid/PRIVATE</res></item></DIDL-Lite>'
        )
        expect(output).to_contain_text("res@bitrate: 16000")
        expect(output).not_to_contain_text("PRIVATE")
        for text in (
            "<!DOCTYPE x><serviceSettings><streamingQuality>1</streamingQuality></serviceSettings>",
            "<serviceSettings><streamingQuality>7</streamingQuality><streamingQuality>1</streamingQuality></serviceSettings>",
            "<serviceSettings><streamingQuality>4294967296</streamingQuality></serviceSettings>",
            '<DIDL-Lite><item><res bitrate="123"/><res bitrate="456"/></item></DIDL-Lite>',
        ):
            select(text)
            expect(output).to_contain_text(
                "Kein eindeutiger Wert" if language == "de" else "No unambiguous value"
            )
        data = (b"\xff\xfb\x94\x00" + bytes(380)) * 20
        page.locator("#provider-quality-file").set_input_files(
            {
                "name": "frames.mp3",
                "mimeType": "audio/mpeg",
                "buffer": data,
            }
        )
        assert requests == [path]
        page.locator("#provider-quality-measure").click()
        expect(page.locator("#provider-quality-result")).to_contain_text("128 kbit/s")
        assert requests == [path, path + "/sample"]
        page.locator("summary").filter(
            has_text="Modelle vergleichen" if language == "de" else "Compare models"
        ).click()
        profiles = page.locator("#provider-audio-profiles article")
        expect(profiles).to_have_count(3)
        expect(profiles.filter(has_text="mojo")).to_contain_text("5500")
        expect(profiles.filter(has_text="taigan")).to_contain_text("1080")
        expect(profiles.filter(has_text="spotty")).not_to_contain_text("1080")
        xml = page.locator("#provider-audio-xml")
        output = page.locator("#provider-audio-reported")
        select("<volume><targetvolume>45</targetvolume><actualvolume>7</actualvolume></volume>")
        expect(output).to_contain_text("7 / 100")
        select("<systemtimeout><powersaving_enabled>false</powersaving_enabled></systemtimeout>")
        expect(output).to_contain_text("Energiesparen: Aus" if language == "de" else "Power saving: Off")
        select("<systemtimeout>45</systemtimeout>")
        expect(output).to_contain_text("45 min")
        select('<rebroadcastlatencymode mode="SYNC_TO_ZONE"/>')
        expect(output).to_contain_text("SYNC_TO_ZONE")
        select("<volume><targetvolume>44</targetvolume></volume>")
        expect(output).to_contain_text(
            "Kein eindeutiger Wert" if language == "de" else "No unambiguous value"
        )
        assert requests == [path, path + "/sample"]
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
