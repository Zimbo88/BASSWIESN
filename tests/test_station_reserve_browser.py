import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from basswiesn.app import db as app_db
from basswiesn.app.models import Device, Station
from test_human_ui_160 import LiveServer


@pytest.mark.browser
@pytest.mark.integration
@pytest.mark.parametrize("engine", ["webkit", "chromium"])
def test_optional_reserve_is_scoped_to_one_form_start(engine):
    with app_db.SessionLocal() as db:
        db.add(Device(device_id="RESERVE-SIM", ip_address="192.0.2.42"))
        for i in [1, 2]:
            db.add(Station(name="Radio Example", stream_url=f"https://example.invalid/{i}.mp3",
                           stream_format="mp3", is_direct_audio=1))
        db.commit()
        primary, alternate = [s.id for s in db.query(Station).order_by(Station.id)]
    with LiveServer() as server, sync_playwright() as pw:
        httpx.post(server.url + "/api/system/settings", json={"ui_mode": "lab", "web_language": "en",
            "first_run_warning_required": "false", "show_startup_warning": "false"}).raise_for_status()
        browser = getattr(pw, engine).launch(headless=True)
        page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        calls, errors = [], []

        def intercept(route):
            req = route.request
            if not req.url.startswith(server.url + "/"):
                return route.abort()
            if req.url.endswith(f"/stations/{primary}/play"):
                calls.append(req.post_data_json)
                return route.fulfill(json={"device_id": "RESERVE-SIM", "ok": True, "dry_run": False,
                                           "station_id": alternate if "reserve" in req.post_data_json else primary,
                                           "verified": True, "status": "VERIFIED"})
            return route.continue_()

        page.route("**/*", intercept)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(server.url, wait_until="networkidle")
        page.locator("#mobile-pages").select_option("stations")
        page.locator("#station-play-device").select_option("RESERVE-SIM")
        page.locator("#station-play-select").select_option(str(primary))
        choice = page.locator("#station-reserve")
        expect(choice).to_have_value("")
        choice.select_option(str(alternate))
        form = page.locator("#station-play-form")
        form.locator('input[name="dry_run"]').uncheck()
        assert not calls
        confirmations = []
        page.once("dialog", lambda d: (confirmations.append(d.message), d.accept()))
        form.locator('button[type="submit"]').click()
        expect(page.locator("#station-play-output")).to_contain_text("backup stream playback")
        assert len(calls) == 1 and calls[0]["reserve"]["id"] == alternate
        assert "404/410" in confirmations[0] and not errors
        expect(choice).to_have_value("")
        consent = page.locator("#station-offer-both")
        expect(consent).to_be_hidden()
        choice.select_option(str(alternate))
        expect(consent).not_to_be_checked()
        consent.check()
        page.once("dialog", lambda d: (confirmations.append(d.message), d.dismiss()))
        form.locator('button[type="submit"]').click()
        assert len(calls) == 1 and "same programme" in confirmations[-1]
        expect(choice).to_have_value("")
        expect(consent).not_to_be_checked()
        choice.select_option(str(alternate))
        consent.check()
        page.once("dialog", lambda d: (confirmations.append(d.message), d.accept()))
        form.locator('button[type="submit"]').click()
        expect(page.locator("#station-play-output")).to_contain_text("active variant unknown")
        assert len(calls) == 2 and calls[1]["offer_both"] is True
        assert calls[1]["reserve"] == calls[0]["reserve"] and "offer_both" not in calls[0]
        assert not errors
        expect(consent).not_to_be_checked()
        expect(choice).to_have_value("")
        timing = page.locator("#station-timing")
        form.locator("summary").filter(has_text="Tune this start").click()
        timing.select_option("patient")
        page.locator("#station-metadata").select_option("REPLACE")
        page.once("dialog", lambda d: (confirmations.append(d.message), d.accept()))
        form.locator('button[type="submit"]').click()
        expect(page.locator("#station-play-output")).to_contain_text("Effect of stream settings not confirmed")
        assert calls[-1]["stream_tuning"]["metadata"] == "REPLACE"
        assert calls[-1]["stream_tuning"]["timing"] == "patient" and "reserve" not in calls[-1]
        assert "20 / 35 s" in confirmations[-1] and "Replace" in confirmations[-1]
        expect(timing).to_have_value("default")
        expect(page.locator("#station-metadata")).to_have_value("default")
        assert not errors
        browser.close()
