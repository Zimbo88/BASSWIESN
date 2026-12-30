"""Network panel on real FastAPI projections; emulated XML, no network listener."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from basswiesn.app.config import get_settings
from basswiesn.app.main import create_web_app
from basswiesn.app.models import Device, DeviceActionJournal, DeviceInteraction, Setting, TelemetryEvent
from basswiesn.app.routers import lab_tools
from basswiesn.app.repositories.research_state_repository import ResearchStateRepository
from basswiesn.app.services import lab_echo, lab_link_trace

if TYPE_CHECKING:
    from tests.test_maintenance_reboot_safety import ID
else:
    from test_maintenance_reboot_safety import ID
    from test_station_playback_safety import rig as rig

pytestmark = [pytest.mark.browser, pytest.mark.integration]
JS = Path(__file__).parents[1] / "basswiesn/app/static/js/lab-tools"


def _ledger(rig: Any) -> None:
    now = datetime.now(UTC)
    rig.db.add(Setting(key="ui_mode", value="lab"))
    rig.db.add(TelemetryEvent(device_id=ID, event_type="radio_log_ssh:manual", endpoint="ssh-readonly",
                              ts=now - timedelta(minutes=12), payload=json.dumps({
                                  "command": "logread | tail -300", "returncode": 0,
                                  "stdout": "private-secret\nBoseApp[5]: [(1):HSM:INFO]"
                                            "DisplayController: HandleMessage(EVT_DISPLAY_STANDBY_NO_CLOCK)\n"
                                            "APServer[7]: [(1):ClockSync:INFO] CONVERGED"})))
    rig.db.add(DeviceActionJournal(action="live_radio_reconnect", device_id=ID, phase="READBACK_COMPLETE",
                                  trigger="confirmed_live_eos", result="PLAYBACK_VERIFIED", verified=True))
    rig.db.add(TelemetryEvent(device_id=ID, event_type="radio_log_cli17000:manual",
                            endpoint="cli17000", ts=now - timedelta(days=2),
                            payload="Battery voltage: 12.35 V\nBattery serial number: private-secret"))
    rig.db.add(Device(device_id="SECOND", name="Room B", ip_address="192.0.2.43", model="SoundTouch 20"))
    other_at = now - timedelta(hours=5, seconds=38)
    ResearchStateRepository(rig.db).record_reporting_success(
        ID, "LOCAL_INTERNET_RADIO", next_due_at=None, report_url=None, observed_at=other_at,
        evidence={"station_id": "private-secret", "transport": "HTTP_POST", "http_status": 200,
                  "fields": {"eventType": "STOP", "reason": "FINISH", "timeIntoTrack": 21604}})
    rig.db.add(DeviceInteraction(device_id="SECOND", event_id="other-room",
                                started_at=other_at, ended_at=other_at, result="ok", status_code=200))
    for i, status in enumerate([200, 200, 500, 0, 200, 200, 200]):
        rig.db.add(DeviceInteraction(
            device_id=ID, event_id=f"network-{i}", started_at=now - timedelta(hours=8-i),
            ended_at=now - timedelta(hours=8-i) + timedelta(seconds=1),
            result="ok" if status == 200 else "error", status_code=status, duration_ms=10 + i * 10,
            skipped=i == 4, cache_hit=i == 5,
        ))
    rig.db.commit()
    rig.raw["/now_playing"] = (
        f'<nowPlaying deviceID="{ID}" source="LOCAL_INTERNET_RADIO">'
        '<ContentItem source="LOCAL_INTERNET_RADIO" location="http://example.invalid/live.mp3">'
        '<itemName>Test</itemName></ContentItem><playStatus>PLAY_STATE</playStatus></nowPlaying>')
    rig.raw["/netStats"] = (
        f'<network-data><devices><device deviceID="{ID}"><interfaces><interface>'
        '<kind>Wireless</kind><running>true</running><rssi>Good</rssi><frequencyKHz>2412000</frequencyKHz>'
        '<ssid>private-name</ssid></interface></interfaces></device></devices></network-data>')


@pytest.mark.parametrize("language,width", [("en", 390), ("de", 1440)])
def test_network_history_and_manual_read(
    rig: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, language: str, width: int,
) -> None:
    monkeypatch.setattr(get_settings(), "data_dir", tmp_path)
    monkeypatch.setattr(lab_tools, "_client", rig.factory)
    _ledger(rig)
    failures: list[str] = []
    calls: list[str] = []
    with TestClient(create_web_app(background_tasks=False)) as web, sync_playwright() as pw:
        # Playwright itself launches a driver during startup. Replace process
        # creation before enabling the fixture's LAN address or rendering UI.
        summary = (b"3 packets transmitted, 2 received, 33.3% packet loss\n"
                   b"rtt min/avg/max/mdev = 1.01/2.5/3.99/0.4 ms\n")
        child = MagicMock(returncode=0, communicate=AsyncMock(return_value=(summary, None)))
        spawn = AsyncMock(return_value=child)
        monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
        rig.device.ip_address = str(lab_echo._LAN[1].network_address + 42)
        rig.db.commit()
        opted_in = False
        share_address = True

        def request(url: str, data: dict[str, Any] | None = None) -> Any:
            calls.append(url)
            if data is None:
                assert "/network?hours=" in url
                response = web.get(url)
            elif url.endswith("/network/clear"):
                assert data["confirm"] and data["revision"]
                response = web.post(url, json=data)
            else:
                assert url == f"/api/lab/tools/{ID}/observe"
                assert data == {"confirm": True, "diagnostics": True,
                                **({"display_address": True} if share_address else {}),
                                **({"echo": True, "save_reading": True} if opted_in else {})}
                response = web.post(url, json=data)
            response.raise_for_status()
            return response.json()

        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": width, "height": 844}, offline=True)
        page.set_default_timeout(4000)
        page.on("pageerror", lambda exc: failures.append(str(exc)))
        page.on("request", lambda r: None if r.url.startswith("data:") else failures.append(r.url))
        page.expose_function("runApi", request)
        page.set_content('<section id="lab-tools"></section>')
        page.add_style_tag(content=(JS / "tools.css").read_text())
        page.evaluate("""async ({network,observe,trace,language,id}) => {
            const src = data => 'data:text/javascript;charset=utf-8,' + encodeURIComponent(data);
            const {render} = await import(src(network.replace('./observe.mjs',src(observe)).replace('./link-trace.mjs',src(trace))));
            window.owner = new AbortController();
            const api = {getJson:url=>runApi(url), postJson:(url,body)=>runApi(url,body)};
            await render({root:document.querySelector('#lab-tools'), signal:owner.signal, rooms:[
              {device_id:id,name:language==='de'?'Room B':'Test'}, {device_id:'SECOND',name:'Room B'},
              {device_id:'IGNORE',name:'Excluded',protected:true}
            ], t:(a,b)=>language==='de'?a:b, esc:String, id, api});
        }""", {"network": (JS / "network.mjs").read_text(), "observe": (JS / "observe.mjs").read_text(),
                "trace": (JS / "link-trace.mjs").read_text(), "language": language, "id": ID})
        history = page.locator("[data-history]")
        trace = page.locator("[data-link-trace]")
        expect(history).to_contain_text("WLAN: — · ICMP: —" if language == "de" else "Wi-Fi: — · ICMP: —")
        expect(trace).to_be_empty()
        expect(history.locator("svg")).to_have_count(2)
        expect(history).to_contain_text("33.3 ms")
        expect(history).to_contain_text("1 / 1")
        expect(page.locator("[data-diagnostics]")).to_contain_text("12.35 V")
        notes = page.locator("[data-firmware-messages]")
        notes.locator("summary").click()
        expect(notes.locator("dt")).to_have_text(["Standby ohne Uhr", "Taktmodell hat sich eingependelt"]
            if language == "de" else ["Standby without clock", "Clock model converged"])
        expect(notes.locator("dd")).to_have_text(["1", "1"])
        expect(notes).to_contain_text("keine hörbar" if language == "de" else "does not prove")
        assert "HandleMessage" not in page.content()
        expect(page.locator("[data-watchdog]")).to_contain_text(
            "Radio meldete wieder Wiedergabe" if language == "de" else "Radio reported playback again")
        assert "private-secret" not in page.content()
        history.locator("summary").click()
        expect(history.locator("li")).to_have_count(2)
        expect(history).to_contain_text("HTTP 500")
        history.locator("[data-errors]").uncheck()
        expect(history.locator("li")).to_have_count(5)
        page.locator("[data-overview]").click()
        labels = [f"Room B · {ID}", "Room B · SECOND"] if language == "de" else ["Test", "Room B"]
        expect(page.locator("#lab-tools h3")).to_contain_text(labels[0])
        expect(page.locator("[data-comparison] dt")).to_have_text(labels)
        assert len(calls) == 3 and not any("IGNORE" in url for url in calls)
        assert "summary" not in calls[0] and all(url.endswith("&summary=true") for url in calls[1:])
        picker = page.locator("[data-around]")
        expect(picker.locator("option")).to_have_count(4)
        assert all("&around=" + picker.input_value() in call for call in calls[1:])
        replies = "HTTP-Antworten: " if language == "de" else "HTTP replies: "
        rows = page.locator("[data-comparison] dd")
        expect(rows.nth(0)).to_contain_text(replies + "0")
        expect(rows.nth(1)).to_contain_text(replies + "1")
        picker.select_option(index=2)
        expect(page.locator("[data-comparison]")).to_be_empty()
        page.locator("[data-overview]").click()
        expect(rows.nth(0)).to_contain_text(replies + "1")
        expect(rows.nth(0)).to_contain_text("(Fehler: 1)" if language == "de" else "(Errors: 1)")
        expect(rows.nth(1)).to_have_text("Keine Abfragen" if language == "de" else "No requests")
        expect(page.locator("[data-reports]")).to_contain_text("06:00:00 ±60 s")
        expect(picker.locator("option").last).to_contain_text("06:00:04")
        picker.select_option(index=3)
        expect(page.locator("[data-comparison]")).to_be_empty()
        page.locator("[data-overview]").click()
        expect(rows.nth(0)).to_contain_text(replies + "0")
        expect(rows.nth(1)).to_contain_text(replies + "1")
        picker.select_option(index=0)
        page.locator("[data-overview]").click()
        expect(rows.nth(0)).to_contain_text("Abfragen: 5" if language == "de" else "Requests: 5")
        assert all("&around=" not in call for call in calls[-2:])
        # A trace exists, but its only point is outside the chosen hour.
        assert lab_link_trace.append(rig.db, ID, {
            "observed_at": int((datetime.now(UTC) - timedelta(hours=2)).timestamp()),
            "observed_ms": 40, "status": "PLAY_STATE",
        })
        rig.db.commit()
        page.locator("[data-hours]").select_option("1")
        expect(history).to_contain_text("Keine abgeschlossenen" if language == "de" else "No completed")
        assert history.locator("dd").all_text_contents()[-5:] == ["0", "—", "— / —", "— / —", "—"]
        expect(history.locator("svg")).to_have_count(0)
        expect(trace).to_contain_text("Puffert: —" if language == "de" else "Buffering: —")
        expect(picker).not_to_be_visible()
        expect(page.locator("[data-reports]")).to_be_empty()
        expect(page.locator("[data-comparison]")).to_be_empty()
        expect(page.locator("[data-diagnostics]")).to_contain_text("12.35 V")
        assert not rig.constructed
        live = page.locator("[data-live]")
        echo = page.locator("[data-echo]")
        expect(echo).not_to_be_checked()
        address = page.locator("[data-address]")
        expect(address).not_to_be_checked()
        address.check()
        page.locator("[data-sample]").click()
        expect(live).to_contain_text("2.4 GHz · 1")
        expect(live).to_contain_text("Gut" if language == "de" else "Good")
        status = live.locator("[data-status-pages]")
        status.locator("summary").click()
        expect(status.locator(".tools-display")).to_have_count(3)
        expect(status).to_contain_text(rig.device.ip_address)
        expect(status).to_contain_text("LOCAL_INTERNET_RADIO")
        address.uncheck()
        share_address = False
        expect(status).to_contain_text("LOCAL_INTERNET_RADIO")
        assert rig.device.ip_address not in page.content()
        assert "private-name" not in page.content() and "dBm" not in page.content()
        assert rig.reads == ["/info", "/now_playing", "/netStats", "/getZone", "/info"]
        echo.check()
        save = page.locator("[data-save-reading]")
        expect(save).not_to_be_checked()
        save.check()
        spawn.assert_not_awaited()
        opted_in = True
        watch = page.locator("[data-watch]")
        watch.click()
        expect(watch).to_have_attribute("aria-pressed", "true")
        expect(live).to_contain_text("2/3")
        expect(live).to_contain_text("33.3")
        spawn.assert_awaited_once()
        page.locator("[data-refresh-history]").click()
        expect(trace).to_contain_text("ICMP: 2/3")
        expect(trace.locator("li")).to_have_count(1)
        assert rig.device.ip_address not in trace.inner_text() and "private-name" not in trace.inner_text()
        recorded = rig.reads.copy()
        confirmations: list[str] = []
        page.once("dialog", lambda dialog: (confirmations.append(dialog.message), dialog.dismiss()))
        trace.locator("[data-clear-trace]").click()
        assert len(confirmations) == 1 and confirmations[0].startswith(labels[0] + ": ")
        expect(watch).to_have_attribute("aria-pressed", "true")
        expect(save).to_be_checked()
        page.once("dialog", lambda dialog: dialog.accept())
        trace.locator("[data-clear-trace]").click()
        expect(trace).to_be_empty()
        expect(watch).to_have_attribute("aria-pressed", "false")
        expect(watch).to_be_enabled()
        expect(save).not_to_be_checked()
        expect(save).to_be_enabled()
        expect(live).to_be_empty()
        assert rig.reads == recorded
        echo.uncheck()
        page.locator("[data-hours]").select_option("24")
        expect(history).to_contain_text("33.3 ms")
        # One successful HTTP request is not a Wi-Fi signal or an echo sample.
        recent = datetime.now(UTC) - timedelta(minutes=10)
        rig.db.add(DeviceInteraction(device_id=ID, event_id="only-http", started_at=recent,
                                     ended_at=recent, result="ok", status_code=200, duration_ms=40))
        assert lab_link_trace.append(rig.db, ID, {
            "observed_at": int(recent.timestamp()), "observed_ms": 40, "status": "PLAY_STATE",
        })
        rig.db.commit()
        page.locator("[data-hours]").select_option("1")
        expect(history).to_contain_text("HTTP: Keine Fehler erfasst." if language == "de" else "HTTP: No errors recorded.")
        assert history.locator("dd").all_text_contents()[-5:] == ["1", "0", "0 / 0", "40 ms / —", "0"]
        expect(trace).to_contain_text("Schwaches Signal: —" if language == "de" else "Weak signal: —")
        expect(trace).to_contain_text("Ohne Ping-Antwort: —" if language == "de" else "Missing echo replies: —")
        expect(trace).to_contain_text("Puffert: 0" if language == "de" else "Buffering: 0")
        opted_in = False
        rig.raw["/netStats"] = OSError("no wireless endpoint")
        page.locator("[data-sample]").click()
        expect(live).to_contain_text("LOCAL_INTERNET_RADIO")
        status.locator("summary").click()
        watch.click()
        expect(live.locator("svg")).to_have_count(1)
        expect(live.locator(".tools-display").first).to_be_visible()
        expect(live.locator(":scope > dl")).not_to_contain_text("2/3")
        watch.click()
        expect(live).not_to_contain_text("2.4 GHz")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        rig.raw["/info"] = '<info deviceID="OTHER"/>'
        page.locator("[data-sample]").click()
        expect(live).to_be_empty()
        spawn.assert_awaited_once()
        assert not rig.posts and not failures
        browser.close()
