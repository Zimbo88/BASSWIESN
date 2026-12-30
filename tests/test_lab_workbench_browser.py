"""Real browser clicks against synthetic local state, no radio transport."""
from datetime import UTC, datetime, timedelta
import json

import httpx
from playwright.sync_api import expect, sync_playwright
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device, DiagnosticEvent, MetadataState, PlayHistory, RuntimeState, Setting, Station
from basswiesn.app.services.station_metadata import cache_key
from test_mobile_release import _LiveServer

pytestmark = [pytest.mark.browser, pytest.mark.integration]


def seed():
    now = datetime.now(UTC)
    with app_db.SessionLocal() as db:
        station=Station(name="Example Station",stream_url="https://example.invalid/live.mp3",stream_format="mp3")
        db.add_all([station,Device(device_id="LAB-BROWSER",name="Example Radio",ip_address="192.0.2.42")])
        db.add(Device(device_id="OTHER", name="Other Radio", ip_address="192.0.2.43"))
        db.flush()
        db.add(PlayHistory(device_id="LAB-BROWSER",station_id=station.id,station_name=station.name,
                           stream_url=station.stream_url,last_confirmed_playing_at=now-timedelta(minutes=2),
                           started_at=now-timedelta(minutes=10),ended_at=now-timedelta(minutes=1)))
        db.add(PlayHistory(device_id="LAB-BROWSER",station_id=station.id,station_name=station.name,
                           started_at=now-timedelta(minutes=40),ended_at=now-timedelta(minutes=30)))
        db.add(MetadataState(device_id="LAB-BROWSER",track="Example Track",artist="Example Artist",
                             source="LOCAL_INTERNET_RADIO",station_id=str(station.id),
                             provenance="STREAM",updated_at=now,stale=False))
        db.add(Setting(key="radio_display:LAB-BROWSER",value='{"mode":"TRACK_ARTIST"}'))
        db.add(Setting(key="research.clock_metadata.LAB-BROWSER",value='{"enabled":false,"mode":"OFF"}'))
        db.add(RuntimeState(key=cache_key(station.stream_url),value=json.dumps({
            "status":"EMPTY_METADATA","source":"ANTENNE_PROGRAMME_API","observed_timestamp":now.timestamp(),
        })))
        for minute in (33, 4, 3):
            db.add(DiagnosticEvent(device_id="LAB-BROWSER", event_id=f"local-{minute}",
                                   occurred_at=now-timedelta(minutes=minute), domain="PLAYBACK",
                                   code="PLAYBACK_STALLED", message="must-not-leak"))
        db.commit()
        return station.id


@pytest.mark.parametrize("language", ["de", "en"])
@pytest.mark.parametrize("engine,width", [("chromium",1440),("chromium",390),("webkit",430)])
def test_workbench_clicks_downloads_and_mobile_layout(language, engine, width, tmp_path):
    station_id=seed()
    server=_LiveServer()
    server.server.config.app=create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url+"/api/system/settings",json={"ui_mode":"lab","web_language":language,
            "show_startup_warning":"false","first_run_warning_required":"false"}).raise_for_status()
        browser=getattr(pw,engine).launch(headless=True)
        page=browser.new_page(viewport={"width":width,"height":932},has_touch=width<500,is_mobile=width<500)
        requests, errors, plays=[],[],[]
        reply_id="LAB-BROWSER"
        refusal=None
        page.on("pageerror",lambda error:errors.append(str(error)))
        def route(r):
            if not r.request.url.startswith(server.url+"/"):
                return r.abort()
            path=r.request.url.removeprefix(server.url)
            if path.startswith("/api/lab/workbench"):
                requests.append(path)
            if path.endswith("/play"):
                plays.append(r.request.post_data_json)
                if refusal:
                    status,code,phase=refusal
                    return r.fulfill(status=status,json={"detail":{"code":code,"status":phase}})
                maximum=plays[-1]["safe_volume"]["ceiling"]
                return r.fulfill(json={"ok":True,"status":"VERIFIED","verified":True,"dry_run":False,
                    "device_id":"LAB-BROWSER","station_id":station_id,"confirmed_volume":maximum,"volume_ceiling":maximum,
                    "readback":{"device_id":reply_id,"volume":maximum,"confirmed_playing":True}})
            return r.continue_()
        page.route("**/*",route)
        page.clock.install()
        page.goto(server.url,wait_until="networkidle")
        page.wait_for_function('document.body.classList.contains("lab-mode")')
        assert requests==[]  # no workbench fetch on application startup
        page.locator(".advanced-nav summary").click()
        page.locator('[data-view="lab"]').click()
        panel=page.locator("#lab-workbench")
        expect(panel).to_be_visible()
        panel.locator('[data-workbench="load"]').click()
        expect(panel.locator("#workbench-recents")).to_contain_text("Example Station")
        expect(panel).to_contain_text("Example Track")
        before_display=list(requests)
        display=panel.locator("#workbench-display")
        display.locator("summary").click()
        expect(display).to_contain_text("Moderationen" if language=="de" else "announcements")
        expect(display).to_contain_text("Programmdaten des Senders" if language=="de" else "Station programme feed")
        expect(display).to_contain_text("Standby-Uhr" if language=="de" else "standby clock")
        expect(display).not_to_contain_text("Example Track")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert requests==before_display
        display.locator("summary").click()
        connection=panel.locator("#workbench-connection")
        connection.locator("summary").click()
        expect(connection).to_contain_text("WLAN-Kanalwechsel" if language=="de" else "Wi-Fi channel change")
        expect(connection).not_to_contain_text("192.0.2.")
        expect(connection).not_to_contain_text("LAB-BROWSER")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        connection.locator("summary").click()
        before_preview=list(requests)
        panel.locator("#workbench-transfer > summary").click()
        check=panel.locator('[data-workbench="transfer"]')
        expect(check).to_be_disabled()
        target=panel.locator("#workbench-target")
        expect(target.locator("option")).to_have_count(2)
        target.select_option("OTHER")
        assert requests==before_preview
        with page.expect_request("**/room-transfer-preview") as sent:
            check.click()
        assert sent.value.post_data_json=={"source_device_id":"LAB-BROWSER","target_device_id":"OTHER"}
        result=panel.locator("#workbench-transfer-result")
        expect(result).to_contain_text("Gespeicherte Daten reichen nicht aus" if language=="de" else "Insufficient saved data")
        assert not plays and requests==before_preview+["/api/lab/workbench/room-transfer-preview"]
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        target.select_option("")
        expect(result).to_be_empty()
        expect(check).to_be_disabled()
        panel.locator("#workbench-transfer > summary").click()
        # A failed time-window switch must leave the label and export truthful.
        if width == 390:
            page.route("**/overview?hours=168", lambda r: r.fulfill(status=503, json={"detail":"unavailable"}))
            panel.locator("#workbench-timeline > summary").click()
            panel.locator("#workbench-hours").select_option("168")
            expect(panel.locator("#workbench-hours")).to_be_enabled()
            expect(panel.locator("#workbench-hours")).to_have_value("24")
            panel.locator("#workbench-timeline > summary").click()
        assert plays==[]
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        panel.screenshot(path=str(tmp_path/"workbench.png"))

        # Each new tool is operated by an actual browser click.
        panel.locator("#workbench-timeline > summary").click()
        # Three events, but only two distinct sessions. Use the first event in each.
        expect(panel.locator("#workbench-repeats")).to_contain_text("2× · 00:06:00 – 00:07:00")
        group=panel.locator("#workbench-notices summary").filter(has_text="2×")
        expect(group).to_contain_text("2× Wiedergabe stockt" if language=="de" else "2× Playback stalled")
        expect(group).to_contain_text("00:06:00")
        group.click()
        expect(panel.locator("#workbench-notices details[open] code")).to_contain_text("PLAYBACK_STALLED")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        before_export=list(requests)
        with page.expect_download() as info:
            panel.locator('[data-workbench="notice-export"]').click()
        info.value.save_as(tmp_path/"notices.json")
        report=json.loads((tmp_path/"notices.json").read_text())
        assert report["hours"] == 24
        assert set(report)=={"hours","truncated","intervals_truncated","max_gap_seconds","event_count","series"}
        assert report["event_count"]==3
        assert report["series"]==[
            dict(domain="PLAYBACK",code="PLAYBACK_STALLED",count=2,offset_seconds=360,span_seconds=60),
            dict(domain="PLAYBACK",code="PLAYBACK_STALLED",count=1,offset_seconds=420,span_seconds=0),
        ]
        assert requests==before_export and not plays

        panel.get_by_text("Fernbedienungs-Direktzugang" if language=="de" else "Remote shortcut",exact=True).click()
        panel.locator('[data-workbench="qr"]').click()
        expect(panel.locator(".workbench-qr")).to_be_visible()
        page.wait_for_function('document.querySelector(".workbench-qr")?.naturalWidth > 0')
        expect(panel.locator('a[href$="/remote/LAB-BROWSER"]')).to_be_visible()

        panel.locator("#workbench-snapshots summary").click()
        panel.locator("#workbench-label").fill("Before test")
        panel.locator('[data-workbench="capture"]').click()
        expect(panel.locator("#workbench-snapshots")).to_contain_text("Before test")
        panel.locator('[data-workbench="compare"]').click()
        expect(panel.locator("#workbench-snapshots")).to_contain_text("Keine inhaltlichen Unterschiede" if language=="de" else "No content differences")
        with page.expect_download() as info:
            panel.locator('[data-workbench="download"]').click()
        info.value.save_as(tmp_path/"snapshot.json")
        assert "LAB-BROWSER" not in (tmp_path/"snapshot.json").read_text()

        panel.get_by_text("Hörzeiten exportieren" if language=="de" else "Export listening times",exact=True).click()
        with page.expect_download() as info:
            panel.locator('[data-workbench="csv"]').click()
        info.value.save_as(tmp_path/"listening.csv")
        assert "Example Station" in (tmp_path/"listening.csv").read_text()

        replay=panel.locator('[data-workbench="play"]')
        expect(panel.locator("#workbench-recents")).to_contain_text(
            "eingeschaltetes Radio" if language=="de" else "switched-on radio")
        prompts=[]
        def accept(dialog):
            prompts.append(dialog.message)
            dialog.accept()
        page.evaluate("""() => {
          localStorage.setItem("basswiesn:evening-limit:OTHER", "0");
          localStorage.setItem("basswiesn:evening-limit:LAB-BROWSER", "4");
        }""")
        page.once("dialog",lambda dialog:dialog.dismiss())
        replay.click()
        expect(replay).to_be_enabled()
        assert plays==[]
        page.once("dialog",accept)
        replay.click()
        status=panel.locator("#workbench-status")
        expect(status).to_contain_text("Wiedergabeanfrage abgeschlossen" if language=="de" else "Playback request completed")
        assert len(plays)==1 and plays[0]["safe_volume"]=={"ceiling":1} and plays[0]["approve"] is True
        assert "Example Radio" in prompts[0] and "Example Station" in prompts[0] and ": 1" in prompts[0]
        assert any("/devices/LAB-BROWSER/recent/" in path for path in requests)
        if width < 500:
            page.evaluate("localStorage.setItem('basswiesn:evening-limit:LAB-BROWSER', '0')")
            reply_id="OTHER"
            page.once("dialog",accept)
            replay.click()
            expect(status).to_contain_text("Wiedergabe nicht bestätigt" if language=="de" else "Playback not confirmed")
            assert len(plays)==2 and plays[1]["safe_volume"]=={"ceiling":0} and ": 0" in prompts[1]
            page.evaluate("localStorage.setItem('basswiesn:evening-limit:LAB-BROWSER', '??')")
            replay.click()
            expect(status).to_contain_text("Abendlimit" if language=="de" else "evening limit")
            assert len(plays)==2
        page.evaluate("localStorage.setItem('basswiesn:evening-limit:LAB-BROWSER', '1')")
        reply_id="LAB-BROWSER"
        resume=panel.locator('[data-workbench="return"]')
        expect(resume).to_contain_text("Example Station")
        expect(resume).to_contain_text("Letzte Auswahl" if language=="de" else "Last selection")
        expect(resume).to_have_attribute("aria-describedby", "workbench-return-limit")
        expect(resume).to_be_disabled()
        expect(panel.locator("#workbench-return-limit")).to_contain_text(
            "Zuletzt gehört" if language=="de" else "Recently listened")
        count=len(plays)
        resume.dispatch_event("click")
        assert len(plays)==count
        if width == 390 and language == "en":
            # Switching locale must not substitute a different station or
            # turn the disabled selection into a replay. Cancel the real
            # confirmation and assert the translated limit is still 1.
            before = list(requests)
            for lang, selection, limit, ask in [
                ("fr", "Dernière sélection", "Volume maximal au démarrage", "Radio déjà allumée"),
                ("ja", "前回の選択", "開始時の音量上限", "電源が入っているラジオ"),
            ]:
                page.evaluate("lang => BasswiesnI18n.setLanguage(lang)", lang)
                expect(resume).to_contain_text(selection)
                expect(resume).to_be_disabled()
                expect(panel.locator("#workbench-snapshots[open]")).to_be_visible()
                expect(panel.locator("#workbench-notices details[open] code")).to_have_text("PLAYBACK / PLAYBACK_STALLED")
                expect(panel.locator("#workbench-recents")).to_contain_text(ask)
                page.once("dialog", lambda d: (prompts.append(d.message), d.dismiss()))
                replay.click()
                expect(replay).to_be_enabled()
                assert f"{limit}: 1" in prompts[-1] and "Example Station" in prompts[-1]
                assert requests == before and len(plays) == count
            page.evaluate("BasswiesnI18n.setLanguage('en')")
            expect(resume).to_contain_text("Last selection")
        for refusal,phrase in [
            ((409,"STATION_CEILING_WAKE_UNSAFE","BLOCKED"),"Kein Startversuch" if language=="de" else "No start attempted"),
            ((502,"STATION_CEILING_EXCEEDED","DIVERGED"),"Stummschaltung" if language=="de" else "unmuted"),
        ]:
            page.once("dialog",accept)
            replay.click()
            expect(status).to_contain_text(phrase)
            count+=1
            assert len(plays)==count and "return_to_radio" not in plays[-1]
        expect(status).to_contain_text("DIVERGED")
        refusal=None
        # A failed cache request after a verified readback must not suggest
        # that the command itself failed or encourage sending it again.
        count=len(plays)
        page.route("**/overview?hours=24",lambda r:r.fulfill(status=503,json={}),times=1)
        page.once("dialog",accept)
        replay.click()
        expect(status).to_contain_text("Übersicht nicht aktualisiert" if language=="de" else "Overview not refreshed")
        expect(status).not_to_contain_text("Wiedergabe nicht bestätigt" if language=="de" else "Playback not confirmed")
        assert len(plays)==count+1
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

        page.once("dialog",lambda dialog:dialog.accept())
        panel.locator('[data-workbench="remove"]').click()
        expect(panel.locator("#workbench-snapshots")).not_to_contain_text("Before test")
        label = panel.locator("#workbench-label")
        label.fill("Draft for Example Radio")
        radio = panel.locator("#workbench-device")
        radio.select_option("OTHER")
        expect(label).to_have_value("")
        expect(resume).to_have_count(0)
        expect(panel.locator("#workbench-recents")).not_to_contain_text("Example Station")
        radio.select_option("LAB-BROWSER")
        expect(panel.locator("#workbench-recents")).to_contain_text("Example Station")
        expect(panel.locator('#workbench-hours option[value="1"]')).to_have_text("1 Stunde" if language=="de" else "1 hour")
        # Optional browser refresh hits only cache routes, and stops outside LAB.
        # A real timer tick between checking the box and counting the reads
        # could leave the first fetch in flight when we advance another tick.
        page.clock.pause_at(datetime.now(UTC) + timedelta(seconds=5))
        auto = panel.locator("#workbench-auto")
        auto.check()
        before_tick = len(requests)
        with (page.expect_response("**/overview?hours=24") as refreshed,
              page.expect_response("**/devices/LAB-BROWSER/snapshots") as snapshots):
            page.clock.fast_forward(10100)
        assert refreshed.value.ok and snapshots.value.ok
        expect(auto).to_be_checked()
        assert sorted(requests[before_tick:]) == [
            "/api/lab/workbench/devices/LAB-BROWSER/overview?hours=24",
            "/api/lab/workbench/devices/LAB-BROWSER/snapshots",
        ]
        page.locator("#ui-mode-switch").select_option("standard")
        expect(panel).not_to_be_visible()
        last_count=len(requests)
        page.clock.fast_forward(20100)
        assert len(requests)==last_count
        assert httpx.get(server.url+"/api/lab/workbench/devices").status_code==409
        assert errors==[]
        browser.close()


@pytest.mark.parametrize("mode", ["easy","standard"])
def test_workbench_is_absent_from_normal_modes_and_no_background_calls(mode):
    server=_LiveServer();server.server.config.app=create_web_app(background_tasks=False)
    with server, sync_playwright() as pw:
        httpx.post(server.url+"/api/system/settings",json={"ui_mode":mode,
            "show_startup_warning":"false","first_run_warning_required":"false"}).raise_for_status()
        browser=pw.chromium.launch(headless=True)
        page=browser.new_page()
        calls=[]
        page.on("request",lambda req:calls.append(req.url) if "/api/lab/workbench" in req.url else None)
        page.goto(server.url,wait_until="networkidle")
        expect(page.locator("#lab-workbench")).not_to_be_visible()
        assert calls==[]
        browser.close()
