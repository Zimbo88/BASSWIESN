"""Verify the opt-in media check against a loopback-only LAB application."""
import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.main import create_web_app
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration, pytest.mark.release]


def _check_window_panel(page, language, endpoint, calls, replies):
    de = language == "de"
    panel = page.locator("#media-window-lab")
    summary = panel.locator("summary")
    expect(summary).to_have_text("HLS-Wiedergabeliste simulieren" if de else "Check a live playlist")
    summary.click()
    select = panel.locator("#window-scenario")
    run = panel.locator("#window-check")
    result = panel.locator("#window-result")
    expect(panel.locator("input")).to_have_count(0)
    expect(select).to_have_value("NORMAL")
    expect(select.locator("option")).to_have_count(4)
    expect(result).to_be_empty()
    assert calls == []
    scenarios = [
        ("NORMAL", "COMPLETE", 4, 5, 7, 1, "bis zum Ende" if de else "through the end"),
        ("STALL", "STALLED", 5, 3, 9, 3, "Vier Aktualisierungen" if de else "Four consecutive updates"),
        ("GAP", "GAP", 2, 3, 0, 0, "fehlt ein Abschnitt" if de else "A segment is missing"),
        ("CONFLICT", "CONFLICT", 2, 3, 0, 0, "dieselbe Nummer" if de else "same sequence number"),
    ]
    for index, (scenario, status, windows, segments, repeats, unchanged, message) in enumerate(scenarios):
        select.select_option(scenario)
        expect(result).to_be_empty()
        assert len(calls) == index
        with page.expect_response(endpoint) as response:
            run.click()
        assert calls[-1] == ("POST", {"scenario": scenario})
        report = response.value.json()
        assert report == {
            "scenario": scenario, "synthetic": True, "radio_contacted": False, "status": status,
            "windows": windows, "segments": segments, "repeated_segments": repeats, "unchanged_windows": unchanged,
        }
        expect(result).to_contain_text(message)
        expect(result).to_contain_text(("Listen gelesen: " if de else "Playlists read: ") + str(windows))
        expect(result).to_contain_text(("Neue Abschnitte: " if de else "New segments: ") + str(segments))
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    # GAP and CONFLICT share all counts: numbers alone do not prove the scenario.
    replies.extend([
        report | {"status": "COMPLETE"}, report | {"scenario": "GAP", "status": "GAP"},
        report | {"repeated_segments": 1}, report | {"radio_contacted": True},
        {key: value for key, value in report.items() if key != "unchanged_windows"},
    ])
    for _ in range(len(replies)):
        with page.expect_response(endpoint):
            run.click()
        expect(run).to_be_enabled()
        expect(result).to_contain_text("Listenvergleich nicht bestätigt" if de else "Playlist comparison not verified")
        expect(result).not_to_contain_text("Listen gelesen" if de else "Playlists read")
    assert not replies


@pytest.mark.parametrize("engine,language,width", [("chromium", "de", 390), ("webkit", "en", 430)])
def test_media_lab_is_opt_in_and_rejects_an_incomplete_success(engine, language, width):
    server = _LiveServer()
    server.server.config.app = create_web_app(background_tasks=False)
    endpoint = server.url + "/api/lab/learning/media-check"
    window_endpoint = server.url + "/api/lab/learning/window-check"
    with server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={
            "ui_mode": "lab", "web_language": language,
            "show_startup_warning": "false", "first_run_warning_required": "false",
        }).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 932})
        calls, errors, external = [], [], []
        window_calls, window_replies = [], []
        forged = None
        page.on("pageerror", lambda error: errors.append(str(error)))

        def intercept(route):
            request = route.request
            if not request.url.startswith(server.url + "/"):
                external.append(request.resource_type)
                return route.abort()
            if request.url == window_endpoint:
                window_calls.append((request.method, request.post_data_json))
                if window_replies:
                    return route.fulfill(status=200, json=window_replies.pop(0))
            if request.url == endpoint:
                calls.append((request.method, request.post_data_json))
                if forged is not None:
                    return route.fulfill(status=200, json=forged)
                if len(calls) == 3:
                    # All flags/counts match the choice, but no delivered byte count.
                    return route.fulfill(status=200, json={
                        "synthetic": True, "radio_contacted": False, "readers": 4,
                        "complete": 3, "dropped": 1, "source_bytes": 131072,
                    })
            return route.continue_()

        page.route("**/*", intercept)
        page.goto(server.url, wait_until="networkidle")
        page.wait_for_function("document.body.classList.contains('lab-mode')")
        page.locator(".advanced-nav summary").click()
        page.locator('[data-view="lab"]').click()
        panel = page.locator("#media-lab")
        expect(panel).to_be_visible()
        panel.locator("summary").click()
        readers = panel.locator("#media-readers")
        stall = panel.locator("#media-stall")
        late = panel.locator("#media-late-join")
        run = panel.locator("#media-check")
        result = panel.locator("#media-result")
        expect(readers).to_have_value("3")
        expect(stall).not_to_be_checked()
        expect(late).not_to_be_checked()
        expect(result).to_be_empty()
        assert calls == []

        with page.expect_response(endpoint) as response:
            run.click()
        assert response.value.json() == {
            "synthetic": True, "radio_contacted": False, "readers": 3,
            "complete": 3, "dropped": 0, "source_bytes": 131072, "delivered_bytes": 393216,
        }
        expect(result).to_contain_text("3/3")
        expect(result).to_contain_text("393216")
        stall.check()
        expect(result).to_be_empty()
        assert calls == [("POST", {"readers": 3, "stall_last": False})]
        run.click()
        expect(result).to_contain_text("2/3")
        expect(result).to_contain_text("262144")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        readers.select_option("4")
        expect(result).to_be_empty()
        assert len(calls) == 2

        run.click()
        failure = "Datenvergleich nicht bestätigt" if language == "de" else "Transfer not verified"
        expect(result).to_contain_text(failure)
        expect(result).not_to_contain_text("3/4")
        expect(run).to_be_enabled()
        _check_window_panel(page, language, window_endpoint, window_calls, window_replies)
        expect(result).to_contain_text(failure)
        page.locator("#ui-mode-switch").select_option("standard")
        expect(panel).not_to_be_visible()
        expect(page.locator("#media-window-lab")).to_be_hidden()
        expect(page.locator("#window-check")).to_have_count(0)
        expect(run).to_have_count(0)
        assert calls == [
            ("POST", {"readers": 3, "stall_last": False}),
            ("POST", {"readers": 3, "stall_last": True}),
            ("POST", {"readers": 4, "stall_last": True}),
        ]
        page.locator("#ui-mode-switch").select_option("lab")
        # Standard mode leaves the LAB view and returns to Controls.
        page.wait_for_function("document.body.classList.contains('lab-mode')")
        if not page.locator(".advanced-nav").evaluate("menu => menu.open"):
            page.locator(".advanced-nav summary").click()
        page.locator('[data-view="lab"]').click()
        panel.locator("summary").click()
        expect(late).not_to_be_checked()
        expect(result).to_be_empty()
        expect(page.locator("#window-result")).to_be_empty()
        expect(page.locator("#window-scenario")).to_have_value("NORMAL")
        expect(panel.locator("small")).to_contain_text(
            "MP3 ohne FFmpeg" if language == "de" else "MP3 without FFmpeg"
        )
        readers.select_option("4")
        stall.check()
        late.check()
        expect(stall).not_to_be_checked()
        stall.check()
        expect(late).not_to_be_checked()
        late.check()
        assert len(calls) == 3

        with page.expect_response(endpoint) as response:
            run.click()
        report = response.value.json()
        assert report == {
            "synthetic": True, "radio_contacted": False, "readers": 4,
            "initial_complete": 3, "late_complete": 1, "source_frames": 12,
            "late_frames": 9, "skipped_dependent_frames": 2, "source_bytes": 5004,
            "delivered_bytes": 18765, "source_opens": 1, "source_closed": True,
        }
        expect(result).to_contain_text("9/12")
        expect(result).to_contain_text("ab Frame 4" if language == "de" else "starting at frame 4")
        expect(result).to_contain_text("18765")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        stall.check()
        expect(result).to_be_empty()
        expect(late).not_to_be_checked()
        late.check()
        # A plausible 200 with missing, inconsistent, or differently typed
        # values is not proof of a completed transfer.
        bad_reports = [
            {key: value for key, value in report.items() if key != "source_closed"},
            report | {"skipped_dependent_frames": 1}, report | {"source_opens": 2},
            report | {"delivered_bytes": 20016}, report | {"late_complete": True},
            report | {"radio_contacted": True},
        ]
        for forged in bad_reports:
            with page.expect_response(endpoint):
                run.click()
            expect(run).to_be_enabled()
            expect(result).to_contain_text(failure)
            expect(result).not_to_contain_text("9/12")
        assert calls[3:] == [("POST", {"readers": 4, "stall_last": False, "late_join": True})] * (
            1 + len(bad_reports)
        )
        # A short source can still have a consistent byte total. The preset
        # fixture is only complete if all 32 blocks reached every fast reader.
        stall.check()
        forged = {
            "synthetic": True, "radio_contacted": False, "readers": 4,
            "dropped": 1, "complete": 3, "source_bytes": 1, "delivered_bytes": 3,
        }
        with page.expect_response(endpoint):
            run.click()
        expect(run).to_be_enabled()
        expect(result).to_contain_text(failure)
        page.locator("#ui-mode-switch").select_option("standard")
        expect(late).to_have_count(0)
        assert not errors and not external
        browser.close()
